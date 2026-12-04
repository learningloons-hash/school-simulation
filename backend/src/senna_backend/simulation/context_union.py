"""Collective context union for single-author baseline (M-BASELINE)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from senna_backend.db.repo import get_last_agent_turn_rows, get_recent_interactions, get_round_summaries
from senna_backend.llm.context_clip import clip_memory_lines, clip_recent_interactions
from senna_backend.llm.single_author_prompt import format_summary_with_scope, format_union_turn_line
from senna_backend.simulation.interaction_policy import InteractionPolicy, VisibilityPolicy, visible_turns_for_agent
from senna_backend.simulation.orchestrator import (
    AgentInstance,
    _peer_turns_for_prompt,
    compute_interaction_last_k,
)
from senna_backend.simulation.reflection import format_self_memory_line
from senna_backend.simulation.roster_windows import filter_turns_min_round, join_round


@dataclass(frozen=True)
class AgentContextSlice:
    agent_id: str
    own_turn_ids: frozenset[str]
    peer_turn_ids: frozenset[str]
    own_clipped_rows: list[dict[str, Any]]
    peer_rows: list[dict[str, Any]]
    summary_texts: list[str]
    summary_rounds: list[int]


@dataclass(frozen=True)
class ContextUnionBuild:
    """Union of turns and summaries with per-item scope tags."""

    union_turn_lines: list[str]
    summary_lines: list[str]
    turn_scope_by_id: dict[str, frozenset[str]]
    summary_scope_by_round: dict[int, frozenset[str]]
    union_turn_rows: list[dict[str, Any]]
    per_agent: dict[str, AgentContextSlice]


async def _peer_rows_for_agent(
    *,
    sqlite_path: str,
    simulation_id: str,
    round_number: int,
    agent: AgentInstance,
    interaction_last_k: int,
    peer_limit: int,
    interaction_policy: InteractionPolicy,
    effective_visibility: VisibilityPolicy,
    network_neighbors: dict[str, frozenset[str]] | None,
    spoke_ids: frozenset[str],
    join_round: int | None,
) -> list[dict[str, Any]]:
    recent_raw = await get_recent_interactions(
        sqlite_path,
        simulation_id=simulation_id,
        last_k=interaction_last_k,
        before_round=round_number,
        exclude_agent_id=agent.agent_id,
    )
    recent_clipped = clip_recent_interactions(recent_raw, max_chars=peer_limit)
    recent_visible = visible_turns_for_agent(
        recent_clipped,
        agent,
        interaction_policy,
        effective_visibility=effective_visibility,
        network_neighbors=network_neighbors,
        round_speaker_ids=spoke_ids,
    )
    peer_rows = _peer_turns_for_prompt(
        recent_visible,
        observer_agent_id=agent.agent_id,
        round_number=round_number,
    )
    if join_round is not None:
        peer_rows = filter_turns_min_round(peer_rows, join_round)
    return peer_rows


async def build_agent_context_slice(
    *,
    sqlite_path: str,
    simulation_id: str,
    round_number: int,
    agent: AgentInstance,
    turn_index: int,
    sim_mode: str,
    working_memory_last_k: int,
    round_agents: list[AgentInstance],
    full_roster_len: int,
    peer_limit: int,
    interaction_policy: InteractionPolicy,
    effective_visibility: VisibilityPolicy,
    network_neighbors: dict[str, frozenset[str]] | None,
    spoke_ids: frozenset[str],
    round_summary_enabled: bool,
    join_round: int | None,
) -> AgentContextSlice:
    interaction_last_k = compute_interaction_last_k(
        turn_index=turn_index,
        round_number=round_number,
        sim_mode=sim_mode,
        working_memory_last_k=working_memory_last_k,
        round_agents_len=len(round_agents),
        full_roster_len=full_roster_len,
    )
    self_rows = await get_last_agent_turn_rows(
        sqlite_path,
        simulation_id=simulation_id,
        agent_id=agent.agent_id,
        last_k=working_memory_last_k,
    )
    own_clipped_rows: list[dict[str, Any]] = []
    for row in self_rows:
        clipped = clip_memory_lines([format_self_memory_line(row)], max_chars=peer_limit)
        if len(clipped) != 1:
            raise RuntimeError(
                f"expected one clipped own-memory line for agent {agent.agent_id} "
                f"turn {row.get('id')!r}, got {len(clipped)}"
            )
        own_clipped_rows.append({**row, "raw_response": clipped[0]})
    own_ids = frozenset(str(r["id"]) for r in self_rows if r.get("id"))
    peer_rows = await _peer_rows_for_agent(
        sqlite_path=sqlite_path,
        simulation_id=simulation_id,
        round_number=round_number,
        agent=agent,
        interaction_last_k=interaction_last_k,
        peer_limit=peer_limit,
        interaction_policy=interaction_policy,
        effective_visibility=effective_visibility,
        network_neighbors=network_neighbors,
        spoke_ids=spoke_ids,
        join_round=join_round,
    )
    peer_ids = frozenset(str(r["id"]) for r in peer_rows if r.get("id"))

    summary_texts: list[str] = []
    summary_rounds: list[int] = []
    if round_summary_enabled and round_number > 1:
        summary_rows = await get_round_summaries(
            sqlite_path,
            simulation_id=simulation_id,
            up_to_round=round_number,
        )
        for row in summary_rows:
            rnd = int(row["round_number"])
            if join_round is not None and rnd < join_round:
                continue
            summary_rounds.append(rnd)
            summary_texts.append(str(row["summary_text"]))

    return AgentContextSlice(
        agent_id=agent.agent_id,
        own_turn_ids=own_ids,
        peer_turn_ids=peer_ids,
        own_clipped_rows=own_clipped_rows,
        peer_rows=peer_rows,
        summary_texts=summary_texts,
        summary_rounds=summary_rounds,
    )


def _merge_union_turns(
    per_agent: dict[str, AgentContextSlice],
) -> tuple[dict[str, frozenset[str]], dict[str, dict[str, Any]]]:
    """Dedupe by turn id; peer clip wins over own-memory clip when both apply."""
    turn_scope: dict[str, frozenset[str]] = {}
    turn_meta: dict[str, dict[str, Any]] = {}

    def _maybe_set(tid: str, agent_id: str, row: dict[str, Any]) -> None:
        turn_scope[tid] = turn_scope.get(tid, frozenset()) | {agent_id}
        new_body = str(row.get("raw_response") or "")
        if tid not in turn_meta:
            turn_meta[tid] = dict(row)
            return
        old_body = str(turn_meta[tid].get("raw_response") or "")
        if len(new_body) > len(old_body):
            turn_meta[tid] = dict(row)

    for agent_id, slice_ in per_agent.items():
        for row in slice_.peer_rows:
            tid = str(row.get("id") or "")
            if tid:
                _maybe_set(tid, agent_id, row)

    for agent_id, slice_ in per_agent.items():
        for row in slice_.own_clipped_rows:
            tid = str(row.get("id") or "")
            if tid:
                _maybe_set(tid, agent_id, row)

    return turn_scope, turn_meta


async def build_round_context_union(
    *,
    sqlite_path: str,
    simulation_id: str,
    round_number: int,
    round_agents: list[AgentInstance],
    full_roster_len: int,
    sim_mode: str,
    working_memory_last_k: int,
    peer_context_max_chars: int,
    interaction_policy: InteractionPolicy,
    effective_visibility: VisibilityPolicy,
    network_neighbors: dict[str, frozenset[str]] | None,
    spoke_ids: frozenset[str],
    round_summary_enabled: bool,
    activity_windows: dict[str, Any] | None,
    roster_windowing: bool,
) -> ContextUnionBuild:
    per_agent: dict[str, AgentContextSlice] = {}
    for turn_index, agent in enumerate(round_agents, start=1):
        jr = None
        if roster_windowing and activity_windows is not None:
            jr = join_round(activity_windows[agent.agent_id])
        tier = agent.fidelity_tier if agent.fidelity_tier else 1
        peer_limit = max(1, peer_context_max_chars // 2) if tier == 2 else peer_context_max_chars
        per_agent[agent.agent_id] = await build_agent_context_slice(
            sqlite_path=sqlite_path,
            simulation_id=simulation_id,
            round_number=round_number,
            agent=agent,
            turn_index=turn_index,
            sim_mode=sim_mode,
            working_memory_last_k=working_memory_last_k,
            round_agents=round_agents,
            full_roster_len=full_roster_len,
            peer_limit=peer_limit,
            interaction_policy=interaction_policy,
            effective_visibility=effective_visibility,
            network_neighbors=network_neighbors,
            spoke_ids=spoke_ids,
            round_summary_enabled=round_summary_enabled,
            join_round=jr,
        )

    turn_scope, turn_meta = _merge_union_turns(per_agent)

    summary_scope: dict[int, frozenset[str]] = {}
    summary_text: dict[int, str] = {}
    for agent_id, slice_ in per_agent.items():
        for rnd, txt in zip(slice_.summary_rounds, slice_.summary_texts, strict=True):
            summary_text[rnd] = txt
            summary_scope.setdefault(rnd, frozenset())
            summary_scope[rnd] = frozenset(set(summary_scope[rnd]) | {agent_id})

    ordered_turns = sorted(
        turn_meta.values(),
        key=lambda t: (int(t.get("round_number") or 0), int(t.get("turn_index") or 0)),
    )
    union_turn_lines = [
        format_union_turn_line(
            turn=row,
            clipped_text=str(row.get("raw_response") or ""),
            seen_by=turn_scope.get(str(row.get("id") or ""), frozenset()),
        )
        for row in ordered_turns
    ]
    summary_lines = [
        format_summary_with_scope(
            summary_text=summary_text[rnd],
            seen_by=summary_scope.get(rnd, frozenset()),
        )
        for rnd in sorted(summary_text.keys())
    ]
    return ContextUnionBuild(
        union_turn_lines=union_turn_lines,
        summary_lines=summary_lines,
        turn_scope_by_id=turn_scope,
        summary_scope_by_round=summary_scope,
        union_turn_rows=ordered_turns,
        per_agent=per_agent,
    )