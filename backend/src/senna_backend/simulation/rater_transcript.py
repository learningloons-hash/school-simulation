"""Arm-neutral rater transcript renderer (M-BASELINE)."""

from __future__ import annotations

import re
from typing import Any

from senna_backend.db.repo import get_agent_turns_for_rater, get_round_summaries

_STATE_WRAPPER = re.compile(r"<state>\s*[\s\S]*?\s*</state>", re.IGNORECASE)

FORBIDDEN_RATER_KEYS = frozenset(
    {
        "config_snapshot",
        "economics",
        "agent_state_snapshots",
        "random_seed",
        "simulation_id",
        "seed",
        "scenario_yaml",
        "preflight",
        "run_id",
        "condition",
        "condition_label",
        "trial_number",
        "run_arm",
        "model_id",
    }
)

FORBIDDEN_RATER_SUBSTRINGS = (
    "config_snapshot",
    "economics",
    "random_seed",
    "simulation_id",
    "condition_label",
    "phase_v_seed",
    "run arm",
    "single_author",
    "baseline",
    "model:",
    "claude",
    "gpt",
    "sonnet",
    "seed",
    "support=",
    "resistance=",
    "<state>",
    "likert",
)


def assert_rater_payload_clean(
    payload: Any,
    *,
    label: str = "payload",
    substring_allowlist: frozenset[str] | None = None,
) -> None:
    allow = substring_allowlist or frozenset()
    if isinstance(payload, dict):
        for key in payload:
            if key in FORBIDDEN_RATER_KEYS:
                raise ValueError(f"{label} contains forbidden key {key!r}")
        for value in payload.values():
            assert_rater_payload_clean(
                value,
                label=label,
                substring_allowlist=substring_allowlist,
            )
    elif isinstance(payload, list):
        for item in payload:
            assert_rater_payload_clean(item, label=label, substring_allowlist=substring_allowlist)
    elif isinstance(payload, str):
        lowered = payload.lower()
        for token in FORBIDDEN_RATER_SUBSTRINGS:
            if token in allow:
                continue
            if token in lowered:
                raise ValueError(f"{label} contains forbidden substring {token!r}")


def _strip_state(text: str) -> str:
    return _STATE_WRAPPER.sub("", text or "").strip()


_POLICY_HEAD = re.compile(r"^\[Round\s+\d+\s+—\s+(.+?)\]\s*$", re.MULTILINE)


def _policy_from_summary(summary_text: str, *, round_number: int) -> str:
    m = _POLICY_HEAD.search(summary_text or "")
    if m:
        return m.group(1).strip()
    return f"Round {round_number}"


async def render_rater_transcript(sqlite_path: str, *, simulation_id: str) -> str:
    turns = await get_agent_turns_for_rater(sqlite_path, simulation_id=simulation_id)
    summaries = await get_round_summaries(sqlite_path, simulation_id=simulation_id)
    summary_by_round = {
        int(s["round_number"]): _policy_from_summary(str(s["summary_text"]), round_number=int(s["round_number"]))
        for s in summaries
    }
    # Group turns by round
    by_round: dict[int, list[dict[str, Any]]] = {}
    for turn in turns:
        rnd = int(turn["round_number"])
        by_round.setdefault(rnd, []).append(turn)

    lines = ["# Transcript", ""]
    for rnd in sorted(by_round.keys()):
        policy = summary_by_round.get(rnd) or f"Round {rnd}"
        lines.append(f"## Round {rnd} — {policy}")
        for turn in sorted(by_round[rnd], key=lambda t: int(t["turn_index"])):
            name = str(turn.get("agent_name") or "?")
            role = str(turn.get("agent_role") or "?")
            body = _strip_state(str(turn.get("raw_response") or ""))
            lines.append(f"**{name}** *({role})*")
            lines.append("")
            lines.append(f"> {body}")
            lines.append("")
    out = "\n".join(lines).rstrip() + "\n"
    assert_rater_payload_clean(out, label="rater_transcript")
    return out