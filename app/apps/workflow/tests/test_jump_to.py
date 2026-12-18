from unittest.mock import patch

from apps.cases.models import Case, CaseReason, CaseTheme
from apps.schedules.models import Action, DaySegment, Priority, Schedule, WeekSegment
from apps.workflow.jump_to import (
    AUTO_SCHEDULE_DESCRIPTION,
    JUMP_EVENT_DESCRIPTION,
    JUMP_EVENT_TASK_NAME,
    JUMP_TO_KEY,
    JUMP_TO_TARGETS,
    JUMPED_TO_SUBWORKFLOW_KEY,
    get_jump_to_routing_data,
    get_jump_to_subworkflow_data,
    get_jump_to_targets,
    is_auto_schedule_target,
)
from apps.workflow.models import CaseUserTask, CaseWorkflow, GenericCompletedTask
from apps.workflow.tasks import task_auto_schedule
from django.contrib.auth import get_user_model
from django.core import management
from django.test import TestCase
from django.urls import reverse
from model_bakery import baker
from rest_framework import status
from rest_framework.test import APITestCase
from SpiffWorkflow import TaskState
from utils.unittest_helpers import get_authenticated_client, get_unauthenticated_client

# First user task of each allowed target, when started without any form data
FIRST_TASKS = {
    "visit": "task_create_schedule",
    "summon": "task_create_concept_summons",
    "unoccupied": "task_opstellen_aanschrijving_eigenaar",
    "debrief": "task_create_debrief",
}


def create_case(author=None, theme_name="Kamerverhuur", reason_name="Eigen onderzoek"):
    theme, _ = CaseTheme.objects.get_or_create(name=theme_name)
    reason, _ = CaseReason.objects.get_or_create(name=reason_name, theme=theme)
    return baker.make(Case, theme=theme, reason=reason, author=author)


def create_director(case, data=None):
    return baker.make(
        CaseWorkflow,
        case=case,
        workflow_type=CaseWorkflow.WORKFLOW_TYPE_DIRECTOR,
        main_workflow=True,
        workflow_message_name="main_process",
        data=data or {},
    )


# Data a director passes to every subworkflow it starts (WORKFLOW_DIRECTOR_INITIAL_DATA)
DIRECTOR_DATA = {"bepalen_processtap": {"value": "ja"}}


def jumped_data(target):
    """Data of a subworkflow started by a director via jump_to, see task_start_subworkflow"""
    return {
        **DIRECTOR_DATA,
        **get_jump_to_subworkflow_data(target),
        JUMPED_TO_SUBWORKFLOW_KEY: True,
    }


def waiting_messages(workflow):
    wf = workflow.get_or_restore_workflow_state()
    return [
        getattr(getattr(t.task_spec, "event_definition", None), "name", None)
        for t in wf.get_tasks(state=TaskState.WAITING)
    ]


class JumpToTargetsTest(TestCase):
    def test_targets_match_first_tasks(self):
        """Every allowed target is covered by the tests below"""
        self.assertEqual(set(JUMP_TO_TARGETS), set(FIRST_TASKS))

    def test_get_jump_to_targets(self):
        self.assertIn(
            {
                "value": "summon",
                "label": "Aanschrijving",
                "themes": None,
            },
            get_jump_to_targets(),
        )
        unoccupied = next(
            t for t in get_jump_to_targets() if t["value"] == "unoccupied"
        )
        self.assertEqual(unoccupied["themes"], ["Leegstand"])
        self.assertNotIn("decision", [t["value"] for t in get_jump_to_targets()])

    def test_auto_schedule_only_for_visit(self):
        self.assertTrue(is_auto_schedule_target("visit"))
        self.assertFalse(is_auto_schedule_target("summon"))
        self.assertFalse(is_auto_schedule_target("decision"))

    def test_routing_data_is_a_copy(self):
        get_jump_to_routing_data("summon")["debrief_next_step"]["value"] = "changed"
        self.assertEqual(
            get_jump_to_routing_data("summon"),
            {"debrief_next_step": {"value": "summon"}},
        )


class AllowedJumpWorkflowsApiTest(APITestCase):
    def test_unauthenticated_get(self):
        response = get_unauthenticated_client().get(
            reverse("cases-allowed-jump-workflows")
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_get_targets(self):
        response = get_authenticated_client().get(
            reverse("cases-allowed-jump-workflows")
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), get_jump_to_targets())


@patch("apps.workflow.models.task_start_subworkflow.delay")
@patch("apps.workflow.signals.task_start_worflow.delay")
@patch("apps.workflow.tasks.task_create_main_worflow_for_case.delay")
class JumpToDirectorTest(TestCase):
    def setUp(self):
        management.call_command("flush", verbosity=0, interactive=False)
        super().setUp()

    def test_director_jumps_to_each_target(self, _, __, start_subworkflow):
        for target in JUMP_TO_TARGETS:
            with self.subTest(target=target):
                start_subworkflow.reset_mock()
                director = create_director(create_case(), {JUMP_TO_KEY: target})

                with self.captureOnCommitCallbacks(execute=True):
                    director.start()

                # Only the target subworkflow is started, with the one-off marker
                start_subworkflow.assert_called_once_with(
                    target,
                    director.id,
                    {
                        **get_jump_to_subworkflow_data(target),
                        JUMPED_TO_SUBWORKFLOW_KEY: True,
                    },
                )
                director.refresh_from_db()
                # Matched on message name: resume_after_debrief has a generated id
                self.assertIn(f"resume_after_{target}", waiting_messages(director))
                self.assertNotIn(JUMP_TO_KEY, director.data)

    def test_director_jumps_to_visit_for_themes_with_other_first_step(
        self, _, __, start_subworkflow
    ):
        """The theme specific first steps are skipped, like for the other targets"""
        for theme_name, reason_name in (
            ("Onderhuur", "Eigen onderzoek"),
            ("Kamerverhuur", "Digitaal toezicht"),
        ):
            with self.subTest(theme=theme_name, reason=reason_name):
                start_subworkflow.reset_mock()
                case = create_case(theme_name=theme_name, reason_name=reason_name)
                director = create_director(case, {JUMP_TO_KEY: "visit"})

                with self.captureOnCommitCallbacks(execute=True):
                    director.start()

                start_subworkflow.assert_called_once_with(
                    "visit",
                    director.id,
                    {
                        **get_jump_to_subworkflow_data("visit"),
                        JUMPED_TO_SUBWORKFLOW_KEY: True,
                    },
                )

    def test_not_allowed_target_starts_director_normally(
        self, _, __, start_subworkflow
    ):
        director = create_director(create_case(), {JUMP_TO_KEY: "decision"})

        with self.assertLogs("apps.workflow.models", level="ERROR"):
            with self.captureOnCommitCallbacks(execute=True):
                director.start()

        # Normal start of the director: the first subworkflow is visit
        self.assertEqual(start_subworkflow.call_args.args[0], "visit")
        director.refresh_from_db()
        self.assertNotIn(JUMP_TO_KEY, director.data)

    def test_director_without_jump_to_starts_normally(self, _, __, start_subworkflow):
        director = create_director(create_case())

        with self.captureOnCommitCallbacks(execute=True):
            director.start()

        self.assertEqual(start_subworkflow.call_args.args[0], "visit")


@patch("apps.workflow.models.task_auto_schedule.delay")
@patch("apps.workflow.models.task_start_subworkflow.delay")
@patch("apps.workflow.models.task_complete_worflow.delay")
@patch("apps.workflow.signals.task_start_worflow.delay")
@patch("apps.workflow.tasks.task_create_main_worflow_for_case.delay")
class JumpedSubworkflowTest(TestCase):
    def setUp(self):
        management.call_command("flush", verbosity=0, interactive=False)
        super().setUp()

    def start_subworkflow(self, case, workflow_type, data):
        director = create_director(case)
        subworkflow = baker.make(
            CaseWorkflow,
            case=case,
            parent_workflow=director,
            workflow_type=workflow_type,
            data=data,
        )
        with self.captureOnCommitCallbacks(execute=True):
            subworkflow.start()
        subworkflow.refresh_from_db()
        return subworkflow

    def test_jumped_subworkflow_starts_at_first_task_with_event(self, *args):
        author = baker.make(get_user_model())
        for target, first_task in FIRST_TASKS.items():
            with self.subTest(target=target):
                case = create_case(author=author)
                subworkflow = self.start_subworkflow(case, target, jumped_data(target))

                open_tasks = CaseUserTask.objects.filter(
                    workflow=subworkflow, completed=False
                )
                self.assertEqual(
                    list(open_tasks.values_list("task_name", flat=True)), [first_task]
                )
                # The subworkflow runs its own set_status scripts
                self.assertIsNotNone(subworkflow.case_state_type)
                self.assertNotIn(JUMPED_TO_SUBWORKFLOW_KEY, subworkflow.data)

                event = GenericCompletedTask.objects.get(
                    case=case, task_name=JUMP_EVENT_TASK_NAME
                )
                self.assertEqual(event.description, JUMP_EVENT_DESCRIPTION)
                self.assertEqual(event.author, author)
                self.assertEqual(
                    event.variables["mapped_form_data"][JUMP_TO_KEY]["value"],
                    open_tasks.get().name,
                )

    def test_visit_without_jump_starts_at_bepalen_processtap(self, *args):
        """Without jump_to the director data asks for Bepalen processtap first"""
        case = create_case()
        subworkflow = self.start_subworkflow(case, "visit", dict(DIRECTOR_DATA))

        self.assertEqual(
            list(
                CaseUserTask.objects.filter(
                    workflow=subworkflow, completed=False
                ).values_list("task_name", flat=True)
            ),
            ["task_bepalen_processtap_standaard"],
        )

    def test_jumped_visit_skips_bureauonderzoek(self, *args):
        """Goed verhuurderschap starts with Bureauonderzoek, unless jumped"""
        theme = {"theme": {"value": "theme_goed_verhuurderschap"}}
        for data, first_task in (
            (DIRECTOR_DATA, "task_bureauonderzoek"),
            (jumped_data("visit"), "task_create_schedule"),
        ):
            with self.subTest(first_task=first_task):
                case = create_case(theme_name="Goed verhuurderschap")
                subworkflow = self.start_subworkflow(case, "visit", {**data, **theme})

                self.assertEqual(
                    list(
                        CaseUserTask.objects.filter(
                            workflow=subworkflow, completed=False
                        ).values_list("task_name", flat=True)
                    ),
                    [first_task],
                )

    def test_no_event_without_jump_marker(self, *args):
        case = create_case(author=baker.make(get_user_model()))
        self.start_subworkflow(case, "summon", {})

        self.assertFalse(
            GenericCompletedTask.objects.filter(
                case=case, task_name=JUMP_EVENT_TASK_NAME
            ).exists()
        )

    def test_no_event_without_author(self, *args):
        case = create_case(author=None)
        with self.assertLogs("apps.workflow.models", level="WARNING"):
            self.start_subworkflow(case, "summon", {JUMPED_TO_SUBWORKFLOW_KEY: True})

        self.assertFalse(GenericCompletedTask.objects.filter(case=case).exists())

    def test_auto_schedule_only_for_visit(self, *args):
        auto_schedule = args[-1]
        for target in FIRST_TASKS:
            with self.subTest(target=target):
                auto_schedule.reset_mock()
                case = create_case(author=baker.make(get_user_model()))
                subworkflow = self.start_subworkflow(case, target, jumped_data(target))

                if target == "visit":
                    auto_schedule.assert_called_once_with(subworkflow.id)
                else:
                    auto_schedule.assert_not_called()

    def test_no_auto_schedule_without_jump_marker(self, *args):
        auto_schedule = args[-1]
        self.start_subworkflow(create_case(), "visit", dict(DIRECTOR_DATA))

        auto_schedule.assert_not_called()


@patch("apps.workflow.models.CaseWorkflow.complete_user_task")
@patch("apps.workflow.models.task_start_subworkflow.delay")
@patch("apps.workflow.models.task_complete_worflow.delay")
@patch("apps.workflow.signals.task_start_worflow.delay")
@patch("apps.workflow.tasks.task_create_main_worflow_for_case.delay")
class AutoScheduleTest(TestCase):
    def setUp(self):
        management.call_command("flush", verbosity=0, interactive=False)
        super().setUp()

    def create_options(self, theme):
        for model, name in (
            (Action, "Huisbezoek"),
            (WeekSegment, "Doordeweeks"),
            (WeekSegment, "Weekend"),
            (DaySegment, "Overdag"),
            (DaySegment, "Avond"),
            (Priority, "Hoog"),
            (Priority, "Normaal"),
        ):
            baker.make(model, theme=theme, name=name)

    def start_visit(self, case):
        """A visit workflow waiting at 'Inplannen huisbezoek'"""
        visit = baker.make(
            CaseWorkflow,
            case=case,
            parent_workflow=create_director(case),
            workflow_type="visit",
            data=jumped_data("visit"),
        )
        with patch("apps.workflow.models.task_auto_schedule.delay"):
            with self.captureOnCommitCallbacks(execute=True):
                visit.start()
        task = CaseUserTask.objects.get(workflow=visit, completed=False)
        self.assertEqual(task.task_name, "task_create_schedule")
        return visit, task

    def test_schedule_with_defaults_completes_task(self, *args):
        complete_user_task = args[-1]
        author = baker.make(get_user_model())
        case = create_case(author=author)
        self.create_options(case.theme)
        visit, task = self.start_visit(case)

        task_auto_schedule(visit.id)

        schedule = Schedule.objects.get(case=case)
        self.assertEqual(schedule.action.name, "Huisbezoek")
        self.assertEqual(schedule.week_segment.name, "Doordeweeks")
        self.assertEqual(schedule.day_segment.name, "Overdag")
        self.assertEqual(schedule.priority.name, "Normaal")
        self.assertEqual(schedule.description, AUTO_SCHEDULE_DESCRIPTION)
        self.assertIsNone(schedule.visit_from_datetime)
        self.assertEqual(schedule.author, author)
        self.assertEqual(schedule.case_user_task_id, str(task.id))
        # Within a Celery task the completion is never awaited
        complete_user_task.assert_called_once_with(str(task.id), {}, wait=False)

    def test_runs_once(self, *args):
        complete_user_task = args[-1]
        case = create_case(author=baker.make(get_user_model()))
        self.create_options(case.theme)
        visit, _ = self.start_visit(case)

        task_auto_schedule(visit.id)
        task_auto_schedule(visit.id)

        self.assertEqual(Schedule.objects.filter(case=case).count(), 1)
        complete_user_task.assert_called_once()

    def test_no_open_task(self, *args):
        complete_user_task = args[-1]
        case = create_case()
        self.create_options(case.theme)
        visit, task = self.start_visit(case)
        CaseUserTask.objects.filter(id=task.id).update(completed=True)

        task_auto_schedule(visit.id)

        self.assertFalse(Schedule.objects.filter(case=case).exists())
        complete_user_task.assert_not_called()

    def test_missing_option_of_theme(self, *args):
        complete_user_task = args[-1]
        case = create_case()
        visit, _ = self.start_visit(case)

        with self.assertLogs("apps.workflow.tasks", level="WARNING"):
            task_auto_schedule(visit.id)

        self.assertFalse(Schedule.objects.filter(case=case).exists())
        complete_user_task.assert_not_called()
