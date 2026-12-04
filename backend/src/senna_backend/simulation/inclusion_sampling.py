"""M2 true inclusion sampling draws (local RNG only; does not touch global random)."""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import asdict, dataclass
from typing import Any, Iterable

from senna_backend.scenarios.registry import PersonaTemplate, ScenarioConfig
from senna_backend.simulation.remainder import is_synthetic_remainder_persona
from senna_backend.simulation.sampling_strategy import INCLUSION_SAMPLING_STRATEGIES

ALGORITHM_VERSION = "v1"


@dataclass(frozen=True)
class InclusionDraw:
    strategy: str
    inclusion_size: int
    pool_agent_ids: tuple[str, ...]
    included_agent_ids: tuple[str, ...]
    excluded_agent_ids: tuple[str, ...]
    roles_in_pool: tuple[str, ...]
    roles_missing: tuple[str, ...]
    rng_key: str | None
    algorithm_version: str
    draw_sha256: str

    def to_snapshot_dict(self, *, network_edges_dropped: int = 0) -> dict[str, Any]:
        out = {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(self).items()}
        out["network_edges_dropped"] = int(network_edges_dropped)
        return out


def draw_inclusion_for_core_pool(
    *,
    strategy: str,
    scenario: ScenarioConfig,
    personas_core: list[PersonaTemplate],
    inclusion_size: int,
    replicate_id: int,
    network_edges: Iterable[tuple[str, str, float]] | None,
) -> InclusionDraw:
    """Single draw entry point shared by runtime roster prep and matrix --draws audit."""
    from senna_backend.simulation.remainder import is_synthetic_remainder_persona
    from senna_backend.simulation.sampling_strategy import unique_roles_from_scenario

    pool_indices = [i for i, p in enumerate(personas_core) if not is_synthetic_remainder_persona(p)]
    pool_personas = [personas_core[i] for i in pool_indices]
    pool_agent_ids = tuple(f"{personas_core[i].persona_id}_{i:03d}" for i in pool_indices)
    return draw_inclusion(
        strategy=strategy,
        personas=pool_personas,
        pool_agent_ids=pool_agent_ids,
        inclusion_size=inclusion_size,
        replicate_id=replicate_id,
        network_edges=network_edges,
        formal_role_holders=formal_role_holder_agent_ids(
            pool_agent_ids=pool_agent_ids,
            personas=pool_personas,
        ),
        scenario_roles_ordered=unique_roles_from_scenario(scenario),
    )


def is_inclusion_sampling_strategy(strategy: str) -> bool:
    s = (strategy or "").strip().lower().replace("-", "_")
    return s in INCLUSION_SAMPLING_STRATEGIES


def _inclusion_rng_key(*, strategy: str, replicate_id: int) -> str:
    return f"m2-inclusion|{ALGORITHM_VERSION}|{strategy}|{replicate_id}"


def _inclusion_rng(*, strategy: str, replicate_id: int) -> random.Random:
    digest = hashlib.sha256(_inclusion_rng_key(strategy=strategy, replicate_id=replicate_id).encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _canonical_draw_payload(draw: InclusionDraw) -> dict[str, Any]:
    return {
        "strategy": draw.strategy,
        "inclusion_size": draw.inclusion_size,
        "pool_agent_ids": list(draw.pool_agent_ids),
        "included_agent_ids": list(draw.included_agent_ids),
        "excluded_agent_ids": list(draw.excluded_agent_ids),
        "roles_in_pool": list(draw.roles_in_pool),
        "roles_missing": list(draw.roles_missing),
        "rng_key": draw.rng_key,
        "algorithm_version": draw.algorithm_version,
    }


def _finalize_draw(
    *,
    strategy: str,
    inclusion_size: int,
    pool_agent_ids: tuple[str, ...],
    included_indices: list[int],
    personas: list[PersonaTemplate],
    scenario_roles: tuple[str, ...],
    rng_key: str | None,
) -> InclusionDraw:
    included_set = set(included_indices)
    included_agent_ids = tuple(pool_agent_ids[i] for i in range(len(pool_agent_ids)) if i in included_set)
    excluded_agent_ids = tuple(pool_agent_ids[i] for i in range(len(pool_agent_ids)) if i not in included_set)
    roles_in_pool = tuple(sorted({personas[i].role for i in range(len(personas))}))
    included_roles = {personas[i].role for i in included_indices}
    roles_missing = tuple(r for r in scenario_roles if r in roles_in_pool and r not in included_roles)
    draft = InclusionDraw(
        strategy=strategy,
        inclusion_size=inclusion_size,
        pool_agent_ids=pool_agent_ids,
        included_agent_ids=included_agent_ids,
        excluded_agent_ids=excluded_agent_ids,
        roles_in_pool=roles_in_pool,
        roles_missing=roles_missing,
        rng_key=rng_key,
        algorithm_version=ALGORITHM_VERSION,
        draw_sha256="",
    )
    payload = _canonical_draw_payload(draft)
    sha = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return InclusionDraw(
        strategy=draft.strategy,
        inclusion_size=draft.inclusion_size,
        pool_agent_ids=draft.pool_agent_ids,
        included_agent_ids=draft.included_agent_ids,
        excluded_agent_ids=draft.excluded_agent_ids,
        roles_in_pool=draft.roles_in_pool,
        roles_missing=draft.roles_missing,
        rng_key=draft.rng_key,
        algorithm_version=draft.algorithm_version,
        draw_sha256=sha,
    )


def _tie_counts(pool_agent_ids: tuple[str, ...], network_edges: Iterable[tuple[str, str, float]] | None) -> dict[str, int]:
    counts = {aid: 0 for aid in pool_agent_ids}
    if not network_edges:
        return counts
    pool_set = set(pool_agent_ids)
    seen: set[tuple[str, str]] = set()
    for src, tgt, _w in network_edges:
        if src not in pool_set or tgt not in pool_set:
            continue
        pair = (min(src, tgt), max(src, tgt))
        if pair in seen:
            continue
        seen.add(pair)
        counts[src] = counts.get(src, 0) + 1
        counts[tgt] = counts.get(tgt, 0) + 1
    return counts


def draw_inclusion(
    *,
    strategy: str,
    personas: list[PersonaTemplate],
    pool_agent_ids: tuple[str, ...],
    inclusion_size: int,
    replicate_id: int,
    network_edges: Iterable[tuple[str, str, float]] | None = None,
    role_key: str = "role",
    formal_role_holders: frozenset[str] | None = None,
    scenario_roles_ordered: tuple[str, ...] | None = None,
) -> InclusionDraw:
    _ = role_key  # reserved; roles read from PersonaTemplate.role
    strat = (strategy or "").strip().lower().replace("-", "_")
    if strat not in INCLUSION_SAMPLING_STRATEGIES:
        raise ValueError(f"draw_inclusion requires an inclusion strategy; got {strategy!r}")
    n_pool = len(pool_agent_ids)
    if n_pool == 0:
        raise ValueError("inclusion pool is empty")
    if inclusion_size < 1 or inclusion_size > n_pool:
        raise ValueError(f"inclusion_size must be between 1 and pool size ({n_pool}); got {inclusion_size}")
    if len(personas) != n_pool:
        raise ValueError("personas length must match pool_agent_ids")
    if any(is_synthetic_remainder_persona(p) for p in personas):
        raise ValueError("synthetic remainder personas must not be in the inclusion pool")

    roles_order = scenario_roles_ordered or unique_roles_from_scenario_from_personas(personas)

    if strat == "random_inclusion":
        rng = _inclusion_rng(strategy=strat, replicate_id=replicate_id)
        chosen = sorted(rng.sample(range(n_pool), inclusion_size))
        return _finalize_draw(
            strategy=strat,
            inclusion_size=inclusion_size,
            pool_agent_ids=pool_agent_ids,
            included_indices=chosen,
            personas=personas,
            scenario_roles=roles_order,
            rng_key=_inclusion_rng_key(strategy=strat, replicate_id=replicate_id),
        )

    if strat == "role_stratified_inclusion":
        roles_in_pool = sorted({p.role for p in personas})
        if len(roles_in_pool) > inclusion_size:
            raise ValueError(
                f"role_stratified_inclusion: distinct roles ({len(roles_in_pool)}) exceed inclusion_size ({inclusion_size})"
            )
        rng = _inclusion_rng(strategy=strat, replicate_id=replicate_id)
        included: list[int] = []
        for role in roles_order:
            if role not in roles_in_pool:
                continue
            candidates = [i for i, p in enumerate(personas) if p.role == role and i not in included]
            if not candidates:
                continue
            pick = rng.choice(candidates)
            included.append(pick)
        remaining = [i for i in range(n_pool) if i not in included]
        rng.shuffle(remaining)
        need = inclusion_size - len(included)
        if need > 0:
            included.extend(remaining[:need])
        included.sort()
        return _finalize_draw(
            strategy=strat,
            inclusion_size=inclusion_size,
            pool_agent_ids=pool_agent_ids,
            included_indices=included,
            personas=personas,
            scenario_roles=roles_order,
            rng_key=_inclusion_rng_key(strategy=strat, replicate_id=replicate_id),
        )

    if strat == "network_priority":
        if network_edges is None:
            raise ValueError("network_priority requires network_edges from a network file")
        holders = formal_role_holders or frozenset()
        ties = _tie_counts(pool_agent_ids, network_edges)
        ranked = sorted(
            range(n_pool),
            key=lambda i: (
                0 if pool_agent_ids[i] in holders else 1,
                -ties.get(pool_agent_ids[i], 0),
                i,
            ),
        )
        chosen = sorted(ranked[:inclusion_size])
        return _finalize_draw(
            strategy=strat,
            inclusion_size=inclusion_size,
            pool_agent_ids=pool_agent_ids,
            included_indices=chosen,
            personas=personas,
            scenario_roles=roles_order,
            rng_key=None,
        )

    raise ValueError(f"Unknown inclusion strategy {strategy!r}")


def unique_roles_from_scenario_from_personas(personas: list[PersonaTemplate]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for p in personas:
        if p.role not in seen:
            seen.add(p.role)
            out.append(p.role)
    return tuple(out)


def formal_role_holder_agent_ids(
    *,
    pool_agent_ids: tuple[str, ...],
    personas: list[PersonaTemplate],
) -> frozenset[str]:
    out: set[str] = set()
    for i, p in enumerate(personas):
        if getattr(p, "formal_role_holder", False):
            out.add(pool_agent_ids[i])
    return frozenset(out)


def filter_network_edges_for_inclusion(
    edges: list[tuple[str, str, float]],
    included_agent_ids: frozenset[str],
) -> tuple[list[tuple[str, str, float]], int]:
    kept: list[tuple[str, str, float]] = []
    dropped = 0
    for src, tgt, w in edges:
        if src in included_agent_ids and tgt in included_agent_ids:
            kept.append((src, tgt, w))
        else:
            dropped += 1
    return kept, dropped


def build_inclusion_sampling_audit(
    *,
    strategy: str,
    draw: InclusionDraw,
    agent_ids: list[str],
) -> dict[str, Any]:
    short = draw.draw_sha256[:12]
    per_agent = [
        {
            "agent_id": aid,
            "tier": 1,
            "rationale": f"{strategy}: included (draw {short})",
        }
        for aid in agent_ids
    ]
    roles_order = list(draw.roles_in_pool)
    return {
        "sampling_strategy": strategy,
        "tier_counts": {1: len(agent_ids), 2: 0, 3: 0},
        "per_agent": per_agent,
        "scenario_roles_ordered": roles_order,
        "scenario_roles_not_represented": list(draw.roles_missing),
    }