# Jump to a subworkflow (`jump_to`)

A new case normally starts at the beginning of the director (`director.bpmn`). With
`jump_to`, a new case starts at the **first task of a chosen subworkflow** instead,
e.g. straight to "Opstellen concept aanschrijving" (summon). This is the building block
for bulk creating cases (Excel upload) that should skip the first steps.

## Usage

Add `jump_to` when creating a case:

```
POST /api/v1/cases/
{
  "bag_id": "0363010000874274",
  "theme_id": 3,
  "reason_id": 32,
  "description": "...",
  "jump_to": "summon"
}
```

Or in Python, e.g. per row of a bulk import:

```python
serializer = CaseCreateSerializer(data={..., "jump_to": "summon"}, context=...)
serializer.is_valid(raise_exception=True)
serializer.save()

# or without the serializer
Case.objects.create(..., initial_workflow_data={"jump_to": "summon"})
```

- `jump_to` is optional. Without it nothing changes.
- A value that is not an allowed target gives a validation error (400).
- A target that belongs to other themes (see `themes` below) gives a validation error
  (400) too, when creating a case and when importing cases in bulk.
- `jump_to` is ignored on update; it only applies when a case is created.
- The allowed targets (`value`, `label` and `themes`, e.g. for a select) are returned
  by `apps.workflow.jump_to.get_jump_to_targets()` and by
  `GET /cases/allowed-jump-workflows/`.

## Allowed targets

Defined in `JUMP_TO_TARGETS` in `app/apps/workflow/jump_to.py`, the only place to add
or remove a target.

| Target | Label | Themes | Director routing data |
|---|---|---|---|
| `visit` | Huisbezoek | all | `debrief_next_step=visit` |
| `debrief` | Debrief | all | none (default path) |
| `unoccupied` | Leegstandsmelding | Leegstand | `debrief_next_step=unoccupied` |
| `summon` | Aanschrijving | all | `debrief_next_step=summon` |

The order is the order of the director and of `GET /cases/allowed-jump-workflows/`.

`themes` limits a target to the themes (names) it belongs to; `None` is every theme.

Optional keys of a target:

- `subworkflow_data`: extra data for the started subworkflow only (not the director),
  to skip steps at the start of that subworkflow. Only `visit` uses it.
- `auto_schedule`: complete "Inplannen huisbezoek" right away, see below. Only `visit`.

Tested for Kamerverhuur, Leegstand, Onderhuur and reason Digitaal toezicht: the
theme specific first steps (housing_corporation, digital_surveillance) are skipped
along with the steps before the target, the routing data is the same for every
theme. For `visit` also Goed verhuurderschap (Bureauonderzoek). All themes use the
same director (8.3.0) and visit (8.4.0).

### Huisbezoek: straight to "Inplannen huisbezoek", planned right away

Choosing Huisbezoek means the next step is already decided, so the jumped visit
subworkflow skips the steps before "Inplannen huisbezoek" via its `subworkflow_data`:

| Data | Skips |
|---|---|
| `bepalen_processtap=default` | "Bepalen processtap" (every theme, incl. the theme specific ones of Ondermijning, Vakantieverhuur and Huisvestingsvergunning). The director data has `bepalen_processtap=ja`, which the subworkflow would otherwise take over. |
| `direct_inplannen=ja` | "Bureauonderzoek" of Goed verhuurderschap. The gateway in `visit.bpmn` (8.4.0) checks `theme == "theme_goed_verhuurderschap" and direct_inplannen != "ja"`; without the value nothing changes. |

When the visit subworkflow has started, `task_auto_schedule` (`auto_schedule`)
creates a `Schedule` for the open "Inplannen huisbezoek" task with the theme's options
in `AUTO_SCHEDULE_DEFAULTS`:

| Field | Value |
|---|---|
| action | Huisbezoek |
| week_segment | Doordeweeks |
| day_segment | Overdag |
| priority | Normaal |
| visit_from_datetime | empty |
| description | Automatisch ingepland |
| author | author of the case |

Creating the schedule completes the task (without waiting, as it runs in a Celery
task), so the case continues at "Doorgeven huisbezoek TOP". The schedule is on the
timeline like a manual one.

Nothing is scheduled and the task stays open for a user when:

- the visit doesn't wait at "Inplannen huisbezoek", e.g. "Machtiging nodig = YES"
  (not for a new case: `authorization` starts as "No");
- the theme lacks one of the options (logged as a warning).

The routing data `debrief_next_step=visit` is needed for reason Digitaal toezicht
only (digital_surveillance -> debrief -> visit); for the other cases visit is
already the first subworkflow. Like the other targets, the director's theme
specific first steps (Onderhuur: housing_corporation) are skipped. Project
omzettingsvergunning is not covered by a test.

### Not allowed, and why

A target must be able to start without data or objects from earlier steps.

| Subworkflow | Reason |
|---|---|
| `decision`, `renounce_decision` | Needs a summon: the decision is linked to it via `summon_id` (persons, names). Without one the decision is saved without persons. |
| `closing_procedure` | Follows a summon of type "sluiting". |
| `close_case` | Closing a case is a different use case. Uses `decision_count`/`next_step` collected from the summons. |
| `housing_corporation`, `omzettingsvergunning`, `digital_surveillance` | Already the first step of the director (for a theme / reason / project), no jump needed. For digital surveillance create the case with reason "Digitaal toezicht". |

### Adding a target

1. Find in `director.bpmn` the gateway values (`*_next_step`) that lead to
   `start_subworkflow("<target>")` and add them as `routing_data`. Never add form data
   of a subworkflow there: data to skip steps of the subworkflow goes in
   `subworkflow_data` (see Huisbezoek).
2. Check that the first task of the target doesn't depend on earlier steps.
3. Set `themes` when the target only makes sense for some themes (e.g. `unoccupied`
   for Leegstand), else `None`.
4. Add the target and its first task to `FIRST_TASKS` in
   `app/apps/workflow/tests/test_jump_to.py`. The subworkflow tests start with the
   real director data (`DIRECTOR_DATA`), so steps that data leads to are caught.

## How it works

```
POST /cases/ {jump_to}          CaseCreateSerializer: validates jump_to
        │                        -> Case(initial_workflow_data={"jump_to": ...})
        ▼
start_workflow_for_case          signal: passes initial_workflow_data once
        ▼
director CaseWorkflow.start()    pops jump_to, adds the routing data and
        │                        fast-forwards (ff_to_subworkflow) to
        │                        start_subworkflow("<target>"); the skipped
        │                        steps are completed without side effects
        ▼
<target> CaseWorkflow.start()    starts normally at its first task with the
                                 real script engine (set_status, timers) and
                                 creates the timeline event; visit gets its
                                 subworkflow_data and is scheduled by
                                 task_auto_schedule
```

- The director waits for `resume_after_<target>` and continues as usual afterwards.
- `jump_to` and the one-off marker `jumped_to_subworkflow` are never kept in the
  workflow data. `subworkflow_data` is passed with the marker and stays in the data
  of that subworkflow only.
- Timeline: a `GENERIC_TASK` event "Automatisch verwerkt via bulkimport", with
  "Doorgezet naar: <first task>", authored by the case author (no event when the case has no author).
- If jumping fails anyway (e.g. after a BPMN change) an error is logged and the
  director starts at the beginning. The tests per target guard against this.

## Bulk import (Excel upload)

`POST /cases/process-file/` creates a case per row of an Excel file, with one
`jump_to` for the whole upload (`app/utils/bulk_case_importer.py`):

- With `dry_run=true` (the default) it only checks the rows and returns the result
  per row. It needs only the theme.
- With `dry_run=false` it needs what creating one case needs (the reason, a project for
  the reason "Project", a `jump_to` of the theme) and creates the cases in a Celery
  task. Reasons that ask for something of one case (MMA, SIG melding, Digitaal
  toezicht) cannot be used.
- `GET /cases/process-file/<task_id>/status/` gives the state and the result of that
  task, for 24 hours and only to the user who started it.
