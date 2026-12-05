"""Shared persona roster preparation for preflight and queue (M-SAMPLING)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from senna_backend.scenarios.registry import PersonaTemplate, ScenarioConfig
from senna_backend.simulation.inclusion_sampling import (
    InclusionDraw,
    build_inclusion_sampling_audit,
    filter_network_edges_for_inclusion,
    is_inclusion_sampling_strategy,
)
from senna_backend.simulation.remainder import is_synthetic_remainder_persona
from senna_backend.simulation.sampling_strategy import (
    build_sampling_audit_extended,
    compute_fidelity_tiers,
    unique_roles_from_scenario,
)


@dataclass(frozen=True)
class PreparedRunRoster:
    personas: list[PersonaTemplate]
    slot_overrides: list[dict[str, Any]] | None
    roster_slot_indices: list[int]
    agent_ids: list[str]
    inclusion_draw: dict[str, Any] | None
    network_edges_dropped: int
    tier_list: list[int]
    tier_rationales: list[str]
    sampling_audit: dict[str, Any]
    filtered_edges: list[tuple[str, str, float]] | None


def agent_ids_for_slots(personas: list[PersonaTemplate], slot_indices: list[int]) -> list[str]:
    return [f"{personas[si].persona_id}_{si:03d}" for si in slot_indices]


def prepare_run_roster(
    *,
    sampling_strategy: str,
    scenario: ScenarioConfig,
    personas_core: list[PersonaTemplate],
    slot_overrides_core: list[dict[str, Any]] | None,
    remainder_personas: list[PersonaTemplate],
    remainder_slot_overrides: list[dict[str, Any]] | None,
    inclusion_size: int,
    replicate_id: int,
    roster_by_slot: dict | None,
    network_edges: list[tuple[str, str, float]] | None,
    network_centrality_by_agent: dict[str, float] | None = None,
) -> PreparedRunRoster:
    pool_indices = [i for i, p in enumerate(personas_core) if not is_synthetic_remainder_persona(p)]
    pool_personas = [personas_core[i] for i in pool_indices]
    pool_agent_ids = tuple(agent_ids_for_slots(personas_core, pool_indices))

    personas = list(personas_core)
    slot_overrides = slot_overrides_core
    inclusion_draw_snap: dict[str, Any] | None = None
    edges_dropped = 0
    filtered_edges = network_edges

    if is_inclusion_sampling_strategy(sampling_strategy):
        from senna_backend.simulation.inclusion_sampling import draw_inclusion_for_core_pool

        draw: InclusionDraw = draw_inclusion_for_core_pool(
            strategy=sampling_strategy,
            scenario=scenario,
            personas_core=personas_core,
            inclusion_size=inclusion_size,
            replicate_id=replicate_id,
            network_edges=network_edges,
        )
        aid_to_pool_idx = {pool_agent_ids[j]: pool_indices[j] for j in range(len(pool_indices))}
        included_slots = sorted(aid_to_pool_idx[aid] for aid in draw.included_agent_ids)

        if filtered_edges is not None:
            filtered_edges, edges_dropped = filter_network_edges_for_inclusion(
                filtered_edges,
                frozenset(draw.included_agent_ids),
            )

        personas = [personas_core[i] for i in included_slots]
        if slot_overrides is not None:
            slot_overrides = [slot_overrides[i] for i in included_slots]
        roster_slot_indices = included_slots
        agent_ids = list(draw.included_agent_ids)
        tier_list = [1] * len(personas)
        tier_rationales = [f"{sampling_strategy}: included (draw {draw.draw_sha256[:12]})"] * len(personas)
        sampling_audit = build_inclusion_sampling_audit(
            strategy=sampling_strategy,
            draw=draw,
            agent_ids=agent_ids,
        )
        for row, pers in zip(sampling_audit.get("per_agent", []), personas, strict=True):
            if isinstance(row, dict):
                row["role"] = pers.role
                row["implementation_posture"] = (pers.implementation_posture or "").strip() or None
        inclusion_draw_snap = draw.to_snapshot_dict(network_edges_dropped=edges_dropped)
    else:
        roster_slot_indices = list(range(len(personas_core)))
        agent_ids = agent_ids_for_slots(personas_core, roster_slot_indices)
        tier_list, tier_rationales = compute_fidelity_tiers(
            sampling_strategy=sampling_strategy,
            scenario=scenario,
            personas_for_run=personas,
            roster_by_slot=roster_by_slot,
            agent_ids_in_order=agent_ids if sampling_strategy == "network_centrality" else None,
            network_centrality_by_agent=network_centrality_by_agent
            if sampling_strategy == "network_centrality"
            else None,
        )
        sampling_audit = build_sampling_audit_extended(
            sampling_strategy=sampling_strategy,
            tiers=tier_list,
            rationales=tier_rationales,
            agent_ids=agent_ids,
            scenario=scenario,
            personas_for_run=personas,
        )

    if remainder_personas:
        strat_norm = (sampling_strategy or "").strip().lower().replace("-", "_")
        if strat_norm != "hybrid_core_remainder":
            raise ValueError(
                "remainder personas are only valid with sampling_strategy hybrid_core_remainder"
            )
        core_len = len(personas_core)
        rem_slots = list(range(core_len, core_len + len(remainder_personas)))
        personas = personas + list(remainder_personas)
        roster_slot_indices = roster_slot_indices + rem_slots
        agent_ids = agent_ids + [
            f"{remainder_personas[j].persona_id}_{rem_slots[j]:03d}" for j in range(len(remainder_personas))
        ]
        if slot_overrides is not None and remainder_slot_overrides is not None:
            slot_overrides = list(slot_overrides) + list(remainder_slot_overrides)
        elif remainder_slot_overrides is not None:
            slot_overrides = [{}] * (len(personas) - len(remainder_personas)) + list(remainder_slot_overrides)
        tier_list = tier_list + [3] * len(remainder_personas)
        tier_rationales = tier_rationales + ["synthetic remainder (Tier 3)"] * len(remainder_personas)

    return PreparedRunRoster(
        personas=personas,
        slot_overrides=slot_overrides,
        roster_slot_indices=roster_slot_indices,
        agent_ids=agent_ids,
        inclusion_draw=inclusion_draw_snap,
        network_edges_dropped=edges_dropped,
        tier_list=tier_list,
        tier_rationales=tier_rationales,
        sampling_audit=sampling_audit,
        filtered_edges=filtered_edges,
    )