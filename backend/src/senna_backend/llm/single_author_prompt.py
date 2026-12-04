"""Single-author baseline: round prompt and response parser (M-BASELINE)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

SINGLE_AUTHOR_PROMPT_VERSION = "v1"

SINGLE_AUTHOR_OUTPUT_INSTRUCTION_BLOCK: tuple[str, ...] = (
    "Write every actor's contribution for this round.",
    "Output style per slot: 3–6 concise in-character sentences only, then a <state> block:",
    '<state>{"support_level": <0-1>, "resistance_level": <0-1>, '
    '"workload_stress": <0-1>, "belief_posture": "<label>", "perceived_conflict": <true|false>}</state>',
    "",
    "Use this delimiter format for each slot in turn order:",
    "=== TURN <turn_index> | <agent_id> ===",
    "<lines>",
    "=== END TURN <turn_index> ===",
)

DEFAULT_FORBIDDEN_PROMPT_SUBSTRINGS: tuple[str, ...] = (
    "correspondence",
    "true item",
    "contrast pair",
    "proposition",
)

_BLOCK_START = re.compile(
    r"^===\s*TURN\s+(\d+)\s*\|\s*([^\s=]+)\s*===\s*$",
    re.MULTILINE | re.IGNORECASE,
)
_BLOCK_END = re.compile(r"^===\s*END\s+TURN\s+(\d+)\s*===\s*$", re.MULTILINE | re.IGNORECASE)


@dataclass(frozen=True)
class SingleAuthorSlot:
    turn_index: int
    agent_id: str
    agent_name: str
    system_prompt: str
    interaction_type: str
    target_scope: str
    target_agent_name: str | None
    intent_tag: str
    handover_note: str | None
    known_turn_ids: tuple[str, ...]
    known_summary_rounds: tuple[int, ...]


@dataclass(frozen=True)
class ParsedSingleAuthorTurn:
    turn_index: int
    agent_id: str
    raw_response: str


@dataclass(frozen=True)
class RoundParseResult:
    turns: tuple[ParsedSingleAuthorTurn, ...]
    complete: bool
    outside_text_chars: int
    missing_slots: tuple[tuple[int, str], ...]


def assert_prompt_forbidden_substrings(
    text: str,
    extra: Iterable[str] | None = None,
) -> None:
    lowered = text.lower()
    for token in DEFAULT_FORBIDDEN_PROMPT_SUBSTRINGS:
        if token in lowered:
            raise ValueError(f"prompt contains forbidden substring {token!r}")
    if extra:
        for token in extra:
            t = str(token).strip().lower()
            if t and t in lowered:
                raise ValueError(f"prompt contains forbidden substring {t!r}")


def _scope_tag(seen_by: Iterable[str]) -> str:
    agents = sorted({str(a) for a in seen_by if a})
    return f"[seen by: {', '.join(agents)}]" if agents else "[seen by: —]"


def build_single_author_system_prompt(*, scenario_title: str, programme_type: str) -> str:
    return (
        "You are writing the contributions of every participant in a school-programme setting, "
        "round by round. Stay grounded in the scenario and each actor's role. "
        "Do not break character or add meta commentary.\n\n"
        f"Organisational context: {scenario_title}\n"
        f"Programme type: {programme_type}\n"
    )


def build_single_author_user_prompt(
    *,
    round_number: int,
    policy_event: str,
    policy_schedule_text: str,
    activity_windows_text: str,
    absence_notice: str | None,
    summary_lines: list[str],
    union_turn_lines: list[str],
    slots: list[SingleAuthorSlot],
    same_round_instruction: bool = True,
) -> str:
    parts: list[str] = [
        f"Round: {round_number}",
        f"Policy event: {policy_event}",
        "",
        "Policy event schedule (all rounds):",
        policy_schedule_text,
        "",
        "Activity windows:",
        activity_windows_text,
        "",
    ]
    if absence_notice:
        parts.extend([absence_notice, ""])
    parts.extend(
        [
            "Prior rounds — compact summaries (all agents, structured):",
            "\n\n".join(summary_lines) if summary_lines else "(none)",
            "",
            "Earlier lines (each clipped as participants saw them):",
            "\n".join(union_turn_lines) if union_turn_lines else "(none)",
            "",
        ]
    )
    if same_round_instruction:
        parts.extend(
            [
                "Important: each person listed below has not heard the other lines from this round.",
                "",
            ]
        )
    for slot in slots:
        target = slot.target_agent_name or "all stakeholders"
        known_ids = ", ".join(slot.known_turn_ids) if slot.known_turn_ids else "(none)"
        known_sums = (
            ", ".join(str(r) for r in slot.known_summary_rounds) if slot.known_summary_rounds else "(none)"
        )
        block = [
            f"--- Actor slot {slot.turn_index}: {slot.agent_id} ({slot.agent_name}) ---",
            slot.system_prompt,
            "",
            "Interaction task:",
            f"- Type: {slot.interaction_type}",
            f"- Target scope: {slot.target_scope}",
            f"- Target: {target}",
            f"- Intent: {slot.intent_tag}",
        ]
        if slot.handover_note:
            block.extend(
                [
                    "",
                    "Handover note (join round only; only this actor sees this):",
                    slot.handover_note,
                ]
            )
        block.extend(
            [
                "",
                f"Items this person knows: T-ids {known_ids}; summaries from rounds {known_sums}",
                "",
            ]
        )
        parts.extend(block)
    parts.extend(list(SINGLE_AUTHOR_OUTPUT_INSTRUCTION_BLOCK))
    return "\n".join(parts)


def validate_frozen_single_author_material(
    *,
    scenario_title: str,
    programme_type: str,
    policy_schedule_text: str,
    activity_windows_text: str,
    slot_persona_blocks: list[str],
    handover_notes: list[str],
    extra_forbidden: Iterable[str] | None = None,
) -> None:
    """C6: check static prompt material once (no echoed dialogue / union lines)."""
    blob = "\n".join(
        [
            scenario_title,
            programme_type,
            policy_schedule_text,
            activity_windows_text,
            *SINGLE_AUTHOR_OUTPUT_INSTRUCTION_BLOCK,
            build_single_author_system_prompt(
                scenario_title=scenario_title,
                programme_type=programme_type,
            ),
            *slot_persona_blocks,
            *[n for n in handover_notes if n],
        ]
    )
    assert_prompt_forbidden_substrings(blob, extra=extra_forbidden)


def format_union_turn_line(*, turn: dict[str, Any], clipped_text: str, seen_by: Iterable[str]) -> str:
    r = int(turn["round_number"])
    t = int(turn["turn_index"])
    name = str(turn["agent_name"])
    it = str(turn.get("interaction_type") or "broadcast")
    tgt = str(turn.get("target_agent_name") or "all")
    tid = str(turn.get("id") or "")
    tag = _scope_tag(seen_by)
    body = clipped_text if clipped_text else str(turn.get("raw_response") or "")
    return f"- [Round {r}, turn {t}] {name} [{it} to {tgt}] [T-{tid}] {tag} -> {body}"


def format_summary_with_scope(*, summary_text: str, seen_by: Iterable[str]) -> str:
    return f"{summary_text} {_scope_tag(seen_by)}"


def parse_single_author_round(
    text: str,
    expected_slots: list[tuple[int, str]],
) -> RoundParseResult:
    """Parse delimiter blocks; require exact slot list in order."""
    expected = [(int(ti), str(aid)) for ti, aid in expected_slots]
    stripped = text or ""
    # Outside text: chars not inside any block body.
    blocks: list[tuple[int, str, str, int, int]] = []
    pos = 0
    outside = 0
    for m in _BLOCK_START.finditer(stripped):
        outside += m.start() - pos
        turn_index = int(m.group(1))
        agent_id = str(m.group(2)).strip()
        body_start = m.end()
        end_m = _BLOCK_END.search(stripped, body_start)
        if end_m is None or int(end_m.group(1)) != turn_index:
            return RoundParseResult(
                turns=(),
                complete=False,
                outside_text_chars=len(stripped),
                missing_slots=tuple(expected),
            )
        body = stripped[body_start : end_m.start()].strip()
        blocks.append((turn_index, agent_id, body, m.start(), end_m.end()))
        pos = end_m.end()
    outside += len(stripped) - pos

    if len(blocks) != len(expected):
        missing = _missing_slots(blocks, expected)
        return RoundParseResult(
            turns=_to_parsed(blocks),
            complete=False,
            outside_text_chars=outside,
            missing_slots=missing,
        )

    parsed_turns: list[ParsedSingleAuthorTurn] = []
    for (exp_ti, exp_aid), (got_ti, got_aid, body, _, _) in zip(expected, blocks, strict=False):
        if exp_ti != got_ti or exp_aid != got_aid:
            return RoundParseResult(
                turns=(),
                complete=False,
                outside_text_chars=outside,
                missing_slots=tuple(expected),
            )
        parsed_turns.append(ParsedSingleAuthorTurn(turn_index=got_ti, agent_id=got_aid, raw_response=body))

    return RoundParseResult(
        turns=tuple(parsed_turns),
        complete=True,
        outside_text_chars=outside,
        missing_slots=(),
    )


def _to_parsed(blocks: list[tuple[int, str, str, int, int]]) -> tuple[ParsedSingleAuthorTurn, ...]:
    return tuple(
        ParsedSingleAuthorTurn(turn_index=ti, agent_id=aid, raw_response=body) for ti, aid, body, _, _ in blocks
    )


def _missing_slots(
    blocks: list[tuple[int, str, str, int, int]],
    expected: list[tuple[int, str]],
) -> tuple[tuple[int, str], ...]:
    got = {(ti, aid) for ti, aid, _, _, _ in blocks}
    return tuple(slot for slot in expected if slot not in got)