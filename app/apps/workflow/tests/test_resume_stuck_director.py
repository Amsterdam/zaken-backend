import datetime
from unittest.mock import patch

from apps.workflow.models import MESSAGE_WAIT_FOR_SUMMONS, CaseWorkflow
from apps.workflow.tasks import (
    task_accept_message_for_workflow,
    task_start_subworkflow,
    task_wait_for_workflows_and_send_message,
)
from django.contrib.auth import get_user_model
from django.core import management
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from model_bakery import baker
from SpiffWorkflow import TaskState

from .test_jump_to import create_case

DONE = "done"
# Format of flags that were set before the migration to SpiffWorkflow 3
MIGRATED_DONE = {"value": "done"}


# Own cache: clearing the default one also empties the Celery queue, both use Redis
@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class StuckDirectorTestCase(TestCase):
    def setUp(self):
        management.call_command("flush", verbosity=0, interactive=False)
        cache.clear()
        super().setUp()

        # Celery tasks are never sent, the tests call them when needed
        for attribute, target in (
            ("start_workflow", "apps.workflow.signals.task_start_worflow.delay"),
            ("start_subworkflow", "apps.workflow.models.task_start_subworkflow.delay"),
            (
                "wait_for_workflows",
                "apps.workflow.models.task_wait_for_workflows_and_send_message.delay",
            ),
            ("complete", "apps.workflow.models.task_complete_worflow.delay"),
            (
                "accept_message",
                "apps.workflow.tasks.task_accept_message_for_workflow.delay",
            ),
            (
                "create_main",
                "apps.workflow.tasks.task_create_main_worflow_for_case.delay",
            ),
        ):
            patcher = patch(target)
            setattr(self, attribute, patcher.start())
            self.addCleanup(patcher.stop)

        self.case = create_case()

    def create_director(self, main=True):
        director = baker.make(
            CaseWorkflow,
            case=self.case,
            workflow_type=CaseWorkflow.WORKFLOW_TYPE_DIRECTOR,
            main_workflow=main,
            workflow_message_name="main_process" if main else "aanschrijving_toevoegen",
            data={},
        )
        director.start()
        return director

    def create_waiting_director(self, main=True, flag=None):
        """Director that waits for message_wait_for_summons"""
        director = self.create_director(main)
        if main:
            director.accept_message("resume_after_visit", {})
            director.accept_message(
                "resume_after_debrief", {"debrief_next_step": {"value": "close_case"}}
            )
        else:
            director.accept_message(
                "resume_after_summon", {"summon_next_step": {"value": "close_case"}}
            )
        self.assertEqual(self.waiting_for(director), MESSAGE_WAIT_FOR_SUMMONS)
        self.set_flag(director, flag)
        self.reset_mocks()
        return director

    def create_director_waiting_for_close_case(self):
        director = self.create_waiting_director(flag=DONE)
        director.accept_message(MESSAGE_WAIT_FOR_SUMMONS, {})
        self.assertEqual(self.waiting_for(director), "resume_after_close_case")
        self.reset_mocks()
        return director

    def create_subworkflow(self, director, workflow_type, completed=True):
        return baker.make(
            CaseWorkflow,
            case=self.case,
            parent_workflow=director,
            workflow_type=workflow_type,
            completed=completed,
            data={},
        )

    def set_flag(self, director, flag):
        director.data.pop(MESSAGE_WAIT_FOR_SUMMONS, None)
        if flag:
            director.data[MESSAGE_WAIT_FOR_SUMMONS] = flag
        director.save()

    def reset_mocks(self):
        self.start_subworkflow.reset_mock()
        self.wait_for_workflows.reset_mock()
        self.accept_message.reset_mock()

    def waiting_for(self, director):
        director.refresh_from_db()
        task = director._get_director_waiting_task()
        return task.task_spec.event_definition.name if task else None

    def run_wait_for_workflows(self):
        """Runs the Celery tasks that are sent by resume_stuck_director"""
        with self.captureOnCommitCallbacks(execute=True):
            task_wait_for_workflows_and_send_message(
                *self.wait_for_workflows.call_args.args
            )
        if self.accept_message.called:
            with self.captureOnCommitCallbacks(execute=True):
                task_accept_message_for_workflow(*self.accept_message.call_args.args)


class WaitForSummonsFlagTest(StuckDirectorTestCase):
    def handle(self, director):
        with self.captureOnCommitCallbacks(execute=True):
            return director.handle_message_wait_for_summons(director)

    def test_flag_of_other_director(self):
        """The last director is done, all formats of the flag of the other count"""
        main = self.create_waiting_director()
        other = self.create_waiting_director(main=False)
        for flag, expected in ((DONE, True), (MIGRATED_DONE, True), (None, False)):
            with self.subTest(flag=flag):
                self.set_flag(other, flag)
                self.assertEqual(bool(self.handle(main)), expected)


class ResumeStuckDirectorTest(StuckDirectorTestCase):
    def test_resume_with_migrated_flags_starts_close_case(self):
        main = self.create_waiting_director(flag=DONE)
        self.create_waiting_director(main=False, flag=MIGRATED_DONE)

        resumed, _ = main.resume_stuck_director()
        self.assertTrue(resumed)
        self.wait_for_workflows.assert_called_once_with(
            main.id, MESSAGE_WAIT_FOR_SUMMONS
        )

        self.run_wait_for_workflows()
        self.assertEqual(self.waiting_for(main), "resume_after_close_case")
        self.assertEqual(self.start_subworkflow.call_args.args[0], "close_case")

    def test_resume_from_other_director(self):
        main = self.create_waiting_director(flag=MIGRATED_DONE)
        other = self.create_waiting_director(main=False, flag=DONE)

        self.assertTrue(other.resume_stuck_director()[0])
        self.run_wait_for_workflows()
        self.assertEqual(self.waiting_for(main), "resume_after_close_case")

    def test_missing_flags_are_restored(self):
        """Resuming all directors of a case works if the flags were lost"""
        main = self.create_waiting_director()
        other = self.create_waiting_director(main=False)

        for director in (main, other):
            director.refresh_from_db()
            director.resume_stuck_director()
            self.run_wait_for_workflows()
        self.assertEqual(self.waiting_for(main), "resume_after_close_case")

    def test_keeps_waiting_for_busy_director(self):
        main = self.create_waiting_director(flag=DONE)
        busy = self.create_director(main=False)

        resumed, message = main.resume_stuck_director()
        self.assertFalse(resumed)
        self.assertIn(str(busy.id), message)

        self.run_wait_for_workflows()
        self.accept_message.assert_not_called()
        self.assertEqual(self.waiting_for(main), MESSAGE_WAIT_FOR_SUMMONS)

    def test_main_director_does_not_wait_for_message(self):
        self.create_director()
        other = self.create_waiting_director(main=False, flag=DONE)

        self.assertFalse(other.resume_stuck_director()[0])
        self.wait_for_workflows.assert_not_called()

    def test_waiting_task_of_unstarted_branch_is_ignored(self):
        """Migrated states can have a WAITING task below a parent that never started"""
        main = self.create_waiting_director(flag=DONE)
        wf = main.get_or_restore_workflow_state()
        waiting = main._get_director_waiting_task()
        for task in wf.get_tasks(state=TaskState.WAITING):
            if task.id == waiting.id:
                task.parent._set_state(TaskState.FUTURE)
        with patch.object(main, "get_or_restore_workflow_state", return_value=wf):
            self.assertIsNone(main._get_director_waiting_task())

    def test_start_missing_subworkflow(self):
        director = self.create_director_waiting_for_close_case()

        resumed, _ = director.resume_stuck_director()
        self.assertTrue(resumed)
        self.start_subworkflow.assert_called_once_with("close_case", director.id)

        task_start_subworkflow(*self.start_subworkflow.call_args.args)
        close_case = director.child_workflows.get(workflow_type="close_case")
        close_case.start()
        self.assertEqual(
            list(close_case.tasks.values_list("task_name", flat=True)),
            ["task_set_next_step"],
        )

    def test_start_missing_subworkflow_after_earlier_round(self):
        director = self.create_director_waiting_for_close_case()
        earlier = self.create_subworkflow(director, "close_case")
        last_year = timezone.now() - datetime.timedelta(days=365)
        CaseWorkflow.objects.filter(id=earlier.id).update(
            created=last_year, date_modified=last_year
        )

        self.assertTrue(director.resume_stuck_director()[0])
        self.start_subworkflow.assert_called_once_with("close_case", director.id)

    def test_existing_subworkflow_is_not_started_again(self):
        for completed in (False, True):
            with self.subTest(completed=completed):
                director = self.create_director_waiting_for_close_case()
                self.create_subworkflow(director, "close_case", completed)

                self.assertFalse(director.resume_stuck_director()[0])
                self.start_subworkflow.assert_not_called()
                self.case = create_case()

    def test_resume_twice(self):
        for create in (
            lambda: self.create_waiting_director(flag=DONE),
            self.create_director_waiting_for_close_case,
        ):
            director = create()
            self.assertTrue(director.resume_stuck_director()[0])
            self.assertFalse(director.resume_stuck_director()[0])
            self.assertEqual(
                self.start_subworkflow.call_count + self.wait_for_workflows.call_count,
                1,
            )
            self.case = create_case()

    def test_nothing_is_deleted(self):
        director = self.create_director_waiting_for_close_case()
        self.create_subworkflow(director, "visit")
        ids = set(CaseWorkflow.objects.values_list("id", flat=True))

        director.resume_stuck_director()
        self.assertEqual(ids, set(CaseWorkflow.objects.values_list("id", flat=True)))

    def test_not_resumable(self):
        director = self.create_waiting_director(flag=DONE)
        visit = self.create_subworkflow(director, "visit")
        self.assertFalse(visit.resume_stuck_director()[0])

        self.case.end_date = timezone.now().date()
        self.case.save()
        director.refresh_from_db()
        self.assertFalse(director.resume_stuck_director()[0])
        self.wait_for_workflows.assert_not_called()

    def test_admin_action(self):
        director = self.create_director_waiting_for_close_case()
        self.client.force_login(
            get_user_model().objects.create_superuser(
                "admin@example.com", email="admin@example.com", password="secret"
            ),
            backend="django.contrib.auth.backends.ModelBackend",
        )

        response = self.client.post(
            reverse("admin:workflow_caseworkflow_changelist"),
            {"action": "resume_stuck_directors", "_selected_action": [director.id]},
        )
        self.assertEqual(response.status_code, 302)
        self.start_subworkflow.assert_called_once_with("close_case", director.id)
