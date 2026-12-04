"""Arm-neutral rater transcript renderer (M-BASELINE)."""

from __future__ import annotations

import json
import re
from typing import Any

from senna_backend.db.repo import get_agent_turns_for_rater, get_round_summaries, get_simulation_status_and_config_snapshot
from senna_backend.simulation.roster_windows import ActivityWindow, active_agent_ids_for_round

_STATE_WRAPPER = re.compile(r"<state>\s*[\s\S]*?\s*</state>", re.IGNORECASE)
_STATE_FIELD_NAMES = (
    "support_level",
    "resistance_level",
    "workload_stress",
    "belief_posture",
    "perceived_conflict",
)
_UNTAGGED_STATE_JSON = re.compile(
    r"\{[^{}]*?(?:"
    + "|".join(re.escape(f'"{k}"') for k in _STATE_FIELD_NAMES)
    + r")[^{}]*\}",
    re.DOTALL | re.IGNORECASE,
)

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

# D7 hard-forbidden in rendered text (never allowlisted).
HARD_FORBIDDEN_RATER_SUBSTRINGS = frozenset(
    {
        "config_snapshot",
        "economics",
        "random_seed",
        "simulation_id",
        "condition_label",
        "phase_v_seed",
        "run arm",
        "run_arm",
        "model_id",
        "single_author",
        "model:",
        "claude",
        "gpt",
        "sonnet",
        "support=",
        "resistance=",
        "<state>",
    }
)

# May appear in dialogue when allowlisted at fixture time.
ALLOWLISTABLE_RATER_SUBSTRINGS = frozenset(
    {
        "baseline",
        "seed",
        "likert",
    }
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
        for token in HARD_FORBIDDEN_RATER_SUBSTRINGS:
            if token in lowered:
                raise ValueError(f"{label} contains forbidden substring {token!r}")
        for token in ALLOWLISTABLE_RATER_SUBSTRINGS:
            if token in allow:
                continue
            if token in lowered:
                raise ValueError(f"{label} contains forbidden substring {token!r}")


def _strip_state_exhibits(text: str) -> str:
    raw = text or ""
    t = _STATE_WRAPPER.sub("", raw)
    lower = t.lower()
    if "<state>" in lower:
        idx = lower.find("<state>")
        t = t[:idx].rstrip()
    t = _UNTAGGED_STATE_JSON.sub("", t)
    return t.strip()


_POLICY_HEAD = re.compile(r"^\[Round\s+\d+\s+—\s+(.+?)\]\s*$", re.MULTILINE)


def _policy_from_summary(summary_text: str, *, round_number: int) -> str:
    m = _POLICY_HEAD.search(summary_text or "")
    if m:
        return m.group(1).strip()
    return f"Round {round_number}"


def _roster_from_config(config: dict[str, Any], turns: list[dict[str, Any]]) -> tuple[list[str], dict[str, tuple[str, str]]]:
    rw = config.get("roster_windows") if isinstance(config.get("roster_windows"), dict) else None
    window_rows = (rw or {}).get("windows") if rw else None
    if isinstance(window_rows, list) and window_rows:
        ordered_ids = [str(w["agent_id"]) for w in window_rows if w.get("agent_id")]
        agents_by_id = {
            str(w["agent_id"]): (str(w["agent_id"]), str(w.get("name") or w["agent_id"]))
            for w in window_rows
            if w.get("agent_id")
        }
        return ordered_ids, agents_by_id

    seen: dict[str, tuple[str, str]] = {}
    for turn in sorted(turns, key=lambda t: (int(t["round_number"]), int(t["turn_index"]))):
        aid = str(turn.get("agent_id") or "")
        if not aid or aid in seen:
            continue
        seen[aid] = (aid, str(turn.get("agent_name") or aid))
    return list(seen.keys()), seen


def _activity_windows_from_config(config: dict[str, Any]) -> dict[str, ActivityWindow] | None:
    rw = config.get("roster_windows")
    if not isinstance(rw, dict):
        return None
    rows = rw.get("windows")
    if not isinstance(rows, list) or not rows:
        return None
    windows: dict[str, ActivityWindow] = {}
    for w in rows:
        aid = str(w.get("agent_id") or "")
        if not aid:
            continue
        windows[aid] = ActivityWindow(
            active_from_round=int(w.get("active_from_round") or 1),
            active_until_round=int(w.get("active_until_round") or 10**9),
            absence_reason=str(w.get("absence_reason") or ""),
            window_basis=str(w.get("window_basis") or "persona"),
        )
    return windows or None


def _membership_line(
    *,
    round_number: int,
    ordered_ids: list[str],
    agents_by_id: dict[str, tuple[str, str]],
    activity_windows: dict[str, ActivityWindow] | None,
    round_turns: list[dict[str, Any]],
) -> str:
    if activity_windows and ordered_ids:
        active_ids = active_agent_ids_for_round(activity_windows, ordered_ids, round_number)
        active_names = [agents_by_id[aid][1] for aid in active_ids if aid in agents_by_id]
        inactive_ids = [aid for aid in ordered_ids if aid not in active_ids]
        inactive_names = [agents_by_id[aid][1] for aid in inactive_ids if aid in agents_by_id]
        if inactive_names:
            return (
                f"*Active: {', '.join(active_names)}. "
                f"Not present: {', '.join(inactive_names)}.*"
            )
        return f"*Active: {', '.join(active_names)}.*"

    spoke = sorted(
        {str(t.get("agent_name") or "?") for t in round_turns},
        key=str.casefold,
    )
    return f"*Active: {', '.join(spoke)}.*"


def _rater_substring_allowlist(config: dict[str, Any]) -> frozenset[str]:
    raw = config.get("rater_dialogue_allowlist")
    if isinstance(raw, list):
        return frozenset(str(x).strip().lower() for x in raw if str(x).strip())
    return frozenset()


async def render_rater_transcript(
    sqlite_path: str,
    *,
    simulation_id: str,
    substring_allowlist: frozenset[str] | None = None,
) -> str:
    turns = await get_agent_turns_for_rater(sqlite_path, simulation_id=simulation_id)
    summaries = await get_round_summaries(sqlite_path, simulation_id=simulation_id)
    summary_by_round = {
        int(s["round_number"]): _policy_from_summary(str(s["summary_text"]), round_number=int(s["round_number"]))
        for s in summaries
    }
    config: dict[str, Any] = {}
    row = await get_simulation_status_and_config_snapshot(sqlite_path, simulation_id=simulation_id)
    if row and row.get("config_snapshot"):
        try:
            config = json.loads(str(row["config_snapshot"]))
        except json.JSONDecodeError:
            config = {}
    allow = substring_allowlist if substring_allowlist is not None else _rater_substring_allowlist(config)
    ordered_ids, agents_by_id = _roster_from_config(config, turns)
    activity_windows = _activity_windows_from_config(config)

    by_round: dict[int, list[dict[str, Any]]] = {}
    for turn in turns:
        rnd = int(turn["round_number"])
        by_round.setdefault(rnd, []).append(turn)

    lines = ["# Transcript", ""]
    for rnd in sorted(by_round.keys()):
        policy = summary_by_round.get(rnd) or f"Round {rnd}"
        lines.append(f"## Round {rnd} — {policy}")
        lines.append(
            _membership_line(
                round_number=rnd,
                ordered_ids=ordered_ids,
                agents_by_id=agents_by_id,
                activity_windows=activity_windows,
                round_turns=by_round[rnd],
            )
        )
        lines.append("")
        for turn in sorted(by_round[rnd], key=lambda t: int(t["turn_index"])):
            name = str(turn.get("agent_name") or "?")
            role = str(turn.get("agent_role") or "?")
            body = _strip_state_exhibits(str(turn.get("raw_response") or ""))
            lines.append(f"**{name}** *({role})*")
            lines.append("")
            lines.append(f"> {body}")
            lines.append("")
    out = "\n".join(lines).rstrip() + "\n"
    assert_rater_payload_clean(out, label="rater_transcript", substring_allowlist=allow)
    return out