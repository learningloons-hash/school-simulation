"""Builtin synthetic scenario for single-author CLI dry-run (M-BASELINE)."""

from __future__ import annotations

from typing import Any

from senna_backend.scenarios.registry import ScenarioConfig, scenario_from_mapping

SYNTHETIC_BASELINE_DRY_RUN_ID = "synthetic_baseline_dry_run"

_SYNTHETIC_MAPPING: dict[str, Any] = {
    "scenario_id": SYNTHETIC_BASELINE_DRY_RUN_ID,
    "name": "Synthetic programme (baseline dry-run)",
    "context": {"programme_type": "professional_learning"},
    "policy_events": {
        1: "Synthetic round-1 policy bulletin for dry-run prompt assembly.",
        2: "Synthetic round-2 policy bulletin.",
        3: "Synthetic round-3 policy bulletin.",
        4: "Synthetic round-4 policy bulletin.",
    },
    "personas": [
        {
            "persona_id": "synthetic_lead",
            "role": "lead",
            "name": "Lead Facilitator",
            "role_level": 2,
            "style_cues": "Synthetic collegial tone.",
            "beliefs": {"practice_change": 0.5},
        },
        {
            "persona_id": "synthetic_teacher_a",
            "role": "teacher",
            "name": "Teacher Alpha",
            "role_level": 3,
            "style_cues": "Synthetic classroom voice.",
            "beliefs": {"practice_change": 0.55},
        },
        {
            "persona_id": "synthetic_teacher_b",
            "role": "teacher",
            "name": "Teacher Beta",
            "role_level": 3,
            "style_cues": "Synthetic concise voice.",
            "beliefs": {"practice_change": 0.45},
        },
    ],
}


def synthetic_baseline_dry_run_scenario() -> ScenarioConfig:
    return scenario_from_mapping(_SYNTHETIC_MAPPING)