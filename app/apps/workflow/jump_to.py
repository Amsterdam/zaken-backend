"""
Jump a new case to the start of a subworkflow ("doorzetten").

A case created with `jump_to` does not start at the beginning of the director, but the
director is fast-forwarded until it starts the chosen subworkflow. That subworkflow then
starts normally at its first task, with only its configured initial data. The director
waits for `resume_after_<subworkflow>` and continues as usual afterwards.

Only subworkflows listed in JUMP_TO_TARGETS are allowed. A target needs no data from
earlier steps; e.g. `decision` is excluded because it depends on a summon (summon_id).
See docs/jump_to.md.
"""

import copy

JUMP_TO_KEY = "jump_to"

# One-off marker passed by the director to the subworkflow it started via jump_to.
JUMPED_TO_SUBWORKFLOW_KEY = "jumped_to_subworkflow"

# Timeline event created when the jumped-to subworkflow has started.
JUMP_EVENT_TASK_NAME = "bulk_jump_to"
JUMP_EVENT_DESCRIPTION = "Automatisch verwerkt via bulkimport"
JUMP_EVENT_LABEL = "Doorgezet naar"

# Schedule created for a target with `auto_schedule`, names of the theme's options.
AUTO_SCHEDULE_TASK_NAME = "task_create_schedule"
AUTO_SCHEDULE_DEFAULTS = {
    "action": "Huisbezoek",
    "week_segment": "Doordeweeks",
    "day_segment": "Overdag",
    "priority": "Normaal",
}
AUTO_SCHEDULE_DESCRIPTION = "Automatisch ingepland"

# Allowed targets. `routing_data` holds only the director gateway values (*_next_step)
# needed to reach start_subworkflow("<target>"), never form data of subworkflows.
# `themes` limits a target to the themes (names) it belongs to; None is every theme.
# `subworkflow_data` is extra data for the started subworkflow only (not the director).
# `auto_schedule` plans the visit right away with the defaults in AUTO_SCHEDULE_DEFAULTS.
# The order is the order of the director (visit -> debrief -> unoccupied -> summon), also
# of GET /cases/allowed-jump-workflows/.
JUMP_TO_TARGETS = {
    "visit": {
        "label": "Huisbezoek",
        "themes": None,
        # Default director path starts with visit; needed for reason Digitaal toezicht
        # (digital_surveillance -> debrief -> visit)
        "routing_data": {"debrief_next_step": {"value": "visit"}},
        # Huisbezoek is chosen, skip the steps before 'Inplannen huisbezoek': Bepalen
        # processtap (the director data has bepalen_processtap=ja) and Bureauonderzoek
        # (Goed verhuurderschap, see visit.bpmn 8.4.0)
        "subworkflow_data": {
            "bepalen_processtap": {"value": "default"},
            "direct_inplannen": {"value": "ja"},
        },
        "auto_schedule": True,
    },
    "debrief": {
        "label": "Debrief",
        "themes": None,
        # Default director path: visit -> debrief
        "routing_data": {},
    },
    "unoccupied": {
        "label": "Leegstandsmelding",
        "themes": ("Leegstand",),
        "routing_data": {"debrief_next_step": {"value": "unoccupied"}},
    },
    "summon": {
        "label": "Aanschrijving",
        "themes": None,
        "routing_data": {"debrief_next_step": {"value": "summon"}},
    },
}


def get_jump_to_targets():
    """Allowed targets, e.g. for a choice field or a select in the frontend."""
    return [
        {
            "value": name,
            "label": target["label"],
            "themes": list(target["themes"]) if target["themes"] else None,
        }
        for name, target in JUMP_TO_TARGETS.items()
    ]


def is_jump_to_target(name):
    return name in JUMP_TO_TARGETS


def is_jump_to_target_for_theme(name, theme):
    """Whether a case of this theme may jump to the target."""
    themes = JUMP_TO_TARGETS[name]["themes"]
    return themes is None or (theme is not None and theme.name in themes)


def is_auto_schedule_target(name):
    """Whether the first task of this target (Inplannen huisbezoek) is completed right away."""
    return JUMP_TO_TARGETS.get(name, {}).get("auto_schedule", False)


def get_jump_to_subworkflow_data(name):
    return copy.deepcopy(JUMP_TO_TARGETS[name].get("subworkflow_data", {}))


def get_jump_to_routing_data(name):
    return copy.deepcopy(JUMP_TO_TARGETS[name]["routing_data"])
