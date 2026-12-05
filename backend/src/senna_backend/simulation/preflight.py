"""Pre-run context and cost estimates (Senna Arc 8, iter-38)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from senna_backend.llm.model_profiles import ModelProfile, RunProfileResolution, resolve_anthropic_pricing_key
from senna_backend.llm.routing_policies import (
    llm_provider_to_routing_policy,
    routing_policy_from_mode,
)
from senna_backend.simulation.economics import estimate_cost_usd

# Conservative per-LLM-turn token envelope (no tokenizer).
_DEFAULT_AVG_INPUT_TOKENS = 2500


@dataclass(frozen=True)
class PreflightEstimate:
    total_speaking_turns: int
    llm_turns: int
    heuristic_turns: int
    anthropic_llm_turns: int
    openai_compatible_llm_turns: int
    estimated_input_tokens: int
    estimated_output_tokens: int
    estimated_cost_usd: float
    context_window: int | None
    context_pressure_ratio: float | None
    warnings: tuple[str, ...]
    active_window_adjusted: dict[str, Any] | None = None

    def to_snapshot(self) -> dict[str, Any]:
        snap = {
            "total_speaking_turns": self.total_speaking_turns,
            "llm_turns": self.llm_turns,
            "heuristic_turns": self.heuristic_turns,
            "anthropic_llm_turns": self.anthropic_llm_turns,
            "openai_compatible_llm_turns": self.openai_compatible_llm_turns,
            "estimated_input_tokens": self.estimated_input_tokens,
            "estimated_output_tokens": self.estimated_output_tokens,
            "estimated_cost_usd": self.estimated_cost_usd,
            "context_window": self.context_window,
            "context_pressure_ratio": self.context_pressure_ratio,
        }
        if self.active_window_adjusted is not None:
            snap["active_window_adjusted"] = dict(self.active_window_adjusted)
        return snap


def speakers_per_round_count(
    *,
    agent_count: int,
    simulation_mode: str,
    speakers_per_round: int,
) -> int:
    mode = (simulation_mode or "full_round_robin").strip().lower()
    n = max(0, agent_count)
    if mode == "sample_k_per_round":
        return max(0, min(max(1, speakers_per_round), n)) if n else 0
    return n


def estimate_run_preflight(
    *,
    total_rounds: int,
    agent_count: int,
    simulation_mode: str,
    speakers_per_round: int,
    fidelity_tiers: list[int],
    llm_provider: str,
    profile_resolution: RunProfileResolution,
    llm_max_tokens: int,
    round_summary_enabled: bool,
    peer_context_max_chars: int,
    working_memory_last_k: int,
    run_arm: str = "simulation",
    single_author_max_tokens: int | None = None,
    active_counts_per_round: list[int] | None = None,
    likert_eligible_per_round: list[int] | None = None,
    likert_self_report_enabled: bool = False,
    importance_scoring_enabled: bool = False,
    importance_scoring_mode: str = "per_turn",
    weighted_retrieval_enabled: bool = False,
    memory_embedding_model: str = "",
    reflection_enabled: bool = False,
) -> PreflightEstimate:
    """
    Pure preflight estimator: turn counts, rough token/cost envelope, context pressure warnings.
    """
    rounds = max(1, int(total_rounds))
    agents = max(0, int(agent_count))
    arm = (run_arm or "simulation").strip().lower()
    per_round = speakers_per_round_count(
        agent_count=agents,
        simulation_mode=simulation_mode,
        speakers_per_round=speakers_per_round,
    )

    def _baseline_speaking_in_round(round_index: int) -> int:
        active_n = agents
        if active_counts_per_round is not None and round_index - 1 < len(active_counts_per_round):
            active_n = int(active_counts_per_round[round_index - 1])
        return min(per_round, max(0, active_n))

    per_round_speaking_baseline = [_baseline_speaking_in_round(i) for i in range(1, rounds + 1)]

    if arm == "single_author_baseline":
        total_speaking = sum(per_round_speaking_baseline)
    else:
        total_speaking = rounds * per_round

    tiers = list(fidelity_tiers[:agents]) if fidelity_tiers else [1] * agents
    while len(tiers) < agents:
        tiers.append(1)

    if arm == "single_author_baseline":
        llm_turns = rounds
        heuristic_turns = 0
        likert_llm_turns = 0
    else:
        llm_turns = 0
        heuristic_turns = 0
        for r in range(rounds):
            for ti in range(per_round):
                slot = ti if ti < len(tiers) else 1
                tier = tiers[slot] if slot < len(tiers) else 1
                if tier == 3:
                    heuristic_turns += 1
                else:
                    llm_turns += 1

        if likert_self_report_enabled and agents > 0:
            if likert_eligible_per_round is not None:
                likert_llm_turns = sum(int(x) for x in likert_eligible_per_round)
            else:
                non_t3_agents = sum(1 for t in tiers if int(t) != 3)
                likert_llm_turns = rounds * non_t3_agents
        else:
            likert_llm_turns = 0
        llm_turns += likert_llm_turns

    if arm != "single_author_baseline" and importance_scoring_enabled and llm_turns > 0:
        mode = (importance_scoring_mode or "per_turn").strip().lower()
        llm_speaking = llm_turns - likert_llm_turns
        if mode == "per_round_batch":
            llm_turns += rounds
        else:
            llm_turns += llm_speaking

    if arm != "single_author_baseline" and weighted_retrieval_enabled and total_speaking > 0:
        mem_embed = (memory_embedding_model or "").strip()
        if not mem_embed:
            warnings_extra_embed = (
                "preflight: weighted_retrieval_enabled requires embedding_model or lmstudio_model; "
                "run will be rejected."
            )
        else:
            llm_speaking = max(
                0,
                llm_turns - likert_llm_turns - (rounds if importance_scoring_enabled else 0),
            )
            embed_calls = total_speaking + llm_speaking
            warnings_extra_embed = (
                f"preflight: weighted retrieval adds ~{embed_calls} embedding API calls "
                "(turn writes + situation queries; local LM Studio /v1/embeddings)."
            )
    else:
        warnings_extra_embed = None

    warnings_extra_reflection: str | None = None
    if arm != "single_author_baseline" and reflection_enabled and total_speaking > 0:
        llm_speaking = max(0, llm_turns - likert_llm_turns)
        est_reflections = max(0, llm_speaking // 5)
        if est_reflections:
            llm_turns += est_reflections
            warnings_extra_reflection = (
                f"preflight: reflection adds up to ~{est_reflections} synthesis LLM calls "
                "(depends on accumulated importance vs threshold)."
            )

    policy = routing_policy_from_mode(llm_provider_to_routing_policy(llm_provider))
    anthropic_llm = 0
    openai_compat_llm = 0
    if policy == "frontier_only":
        anthropic_llm = llm_turns
    elif policy == "hybrid_first_turn":
        # One frontier turn per round when first speaker uses LLM (turn_index == 1).
        first_slot_tier = tiers[0] if tiers else 1
        frontier_per_round = 1 if first_slot_tier in (1, 2) else 0
        anthropic_llm = rounds * frontier_per_round
        openai_compat_llm = max(0, llm_turns - anthropic_llm)
    else:
        openai_compat_llm = llm_turns

    if arm == "single_author_baseline":
        avg_out = max(64, min(int(llm_max_tokens), 8192)) // 2
        bound_agents = (
            max(active_counts_per_round) if active_counts_per_round else max(per_round, agents)
        )
        peer_lim = max(1, int(peer_context_max_chars))
        avg_in = (
            peer_lim * bound_agents * 2
            + bound_agents * 1500
            + rounds * bound_agents * 120
        ) // 4
        est_in = llm_turns * avg_in
        est_out = sum(n * avg_out for n in per_round_speaking_baseline)
    else:
        avg_out = max(64, min(int(llm_max_tokens), 8192)) // 2
        avg_in = _DEFAULT_AVG_INPUT_TOKENS
        est_in = llm_turns * avg_in
        est_out = llm_turns * avg_out

    local_pricing = profile_resolution.local_profile.pricing_key
    anthropic_model = profile_resolution.frontier_profile.model_id
    if profile_resolution.primary_profile.provider_type == "anthropic":
        anthropic_model = profile_resolution.primary_profile.model_id
    anthropic_pricing = resolve_anthropic_pricing_key(anthropic_model)
    cost = 0.0
    if arm == "single_author_baseline":
        for n_spk in per_round_speaking_baseline:
            out_call = n_spk * avg_out
            if anthropic_llm > 0:
                cost += estimate_cost_usd(
                    input_tokens=avg_in,
                    output_tokens=out_call,
                    provider_key=anthropic_pricing,
                )
            elif openai_compat_llm > 0:
                cost += estimate_cost_usd(
                    input_tokens=avg_in,
                    output_tokens=out_call,
                    provider_key=local_pricing,
                )
    else:
        if anthropic_llm > 0:
            cost += anthropic_llm * estimate_cost_usd(
                input_tokens=avg_in,
                output_tokens=avg_out,
                provider_key=anthropic_pricing,
            )
        if openai_compat_llm > 0:
            cost += openai_compat_llm * estimate_cost_usd(
                input_tokens=avg_in,
                output_tokens=avg_out,
                provider_key=local_pricing,
            )
    cost = round(cost, 4)

    context_window = _effective_context_window(profile_resolution, llm_provider)
    pressure = _context_pressure_ratio(
        total_rounds=rounds,
        turns_per_round=per_round,
        context_window=context_window,
        round_summary_enabled=round_summary_enabled,
        peer_context_max_chars=peer_context_max_chars,
        working_memory_last_k=working_memory_last_k,
        llm_max_tokens=llm_max_tokens,
    )

    warnings = list(
        _build_warnings(
            profile_resolution=profile_resolution,
            llm_turns=llm_turns,
            context_window=context_window,
            context_pressure_ratio=pressure,
            estimated_cost_usd=cost,
            llm_provider=llm_provider,
        )
    )
    if warnings_extra_embed:
        warnings.append(warnings_extra_embed)
    if warnings_extra_reflection:
        warnings.append(warnings_extra_reflection)
    if arm == "single_author_baseline":
        cap = int(single_author_max_tokens or 16384)
        per_round_speaking = per_round_speaking_baseline
        worst_round_out = max((n * avg_out for n in per_round_speaking), default=0)
        if worst_round_out > cap:
            warnings.append(
                f"preflight: estimated single-author round output (~{worst_round_out} tokens for "
                f"the busiest round) exceeds single_author_max_tokens={cap}; truncation risk."
            )
        if context_window and avg_in > int(context_window * 0.75):
            warnings.append(
                "preflight: estimated single-author input may exceed ~75% of model context window."
            )

    active_window_adjusted: dict[str, Any] | None = None
    if active_counts_per_round is not None and active_counts_per_round:
        counts = list(active_counts_per_round)
        speaking_adj = sum(per_round_speaking_baseline) if arm == "single_author_baseline" else sum(
            min(per_round, c) for c in counts
        )
        if arm == "single_author_baseline":
            est_in_adj = rounds * avg_in
            est_out_adj = speaking_adj * avg_out
            adj_llm = rounds
            likert_adj = 0
            adj_cost = 0.0
            for n_spk in per_round_speaking_baseline:
                out_call = n_spk * avg_out
                if anthropic_llm > 0:
                    adj_cost += estimate_cost_usd(
                        input_tokens=avg_in,
                        output_tokens=out_call,
                        provider_key=anthropic_pricing,
                    )
                elif openai_compat_llm > 0:
                    adj_cost += estimate_cost_usd(
                        input_tokens=avg_in,
                        output_tokens=out_call,
                        provider_key=local_pricing,
                    )
            adj_cost = round(adj_cost, 4)
        else:
            if likert_self_report_enabled:
                if likert_eligible_per_round is not None:
                    likert_adj = sum(int(x) for x in likert_eligible_per_round)
                else:
                    non_t3 = sum(1 for t in tiers if int(t) != 3)
                    if non_t3 == agents:
                        likert_adj = sum(counts)
                    else:
                        likert_adj = rounds * non_t3
            else:
                likert_adj = 0
            adj_llm = speaking_adj + likert_adj
            if importance_scoring_enabled and adj_llm > 0:
                mode = (importance_scoring_mode or "per_turn").strip().lower()
                llm_speaking_adj = speaking_adj
                if mode == "per_round_batch":
                    adj_llm += rounds
                else:
                    adj_llm += llm_speaking_adj
            if weighted_retrieval_enabled and speaking_adj > 0:
                llm_speaking_adj = max(
                    0,
                    adj_llm - likert_adj - (rounds if importance_scoring_enabled else 0),
                )
                _ = llm_speaking_adj
            if reflection_enabled and speaking_adj > 0:
                llm_speaking_adj = max(0, adj_llm - likert_adj)
                est_reflections = max(0, llm_speaking_adj // 5)
                adj_llm += est_reflections
            est_in_adj = adj_llm * avg_in
            est_out_adj = adj_llm * avg_out
            adj_cost = 0.0
            if anthropic_llm > 0 and llm_turns > 0:
                anth_ratio = anthropic_llm / llm_turns
                anth_adj = int(round(adj_llm * anth_ratio))
                openai_adj = max(0, adj_llm - anth_adj)
                adj_cost += anth_adj * estimate_cost_usd(
                    input_tokens=avg_in,
                    output_tokens=avg_out,
                    provider_key=anthropic_pricing,
                )
                if openai_adj > 0:
                    adj_cost += openai_adj * estimate_cost_usd(
                        input_tokens=avg_in,
                        output_tokens=avg_out,
                        provider_key=local_pricing,
                    )
            adj_cost = round(adj_cost, 4)
        active_window_adjusted = {
            "active_agents_per_round": counts,
            "speaking_turns": speaking_adj,
            "likert_llm_turns": likert_adj,
            "llm_turns": adj_llm,
            "estimated_input_tokens": est_in_adj,
            "estimated_output_tokens": est_out_adj,
            "estimated_cost_usd": adj_cost,
        }

    return PreflightEstimate(
        total_speaking_turns=total_speaking,
        llm_turns=llm_turns,
        heuristic_turns=heuristic_turns,
        anthropic_llm_turns=anthropic_llm,
        openai_compatible_llm_turns=openai_compat_llm,
        estimated_input_tokens=est_in,
        estimated_output_tokens=est_out,
        estimated_cost_usd=cost,
        context_window=context_window,
        context_pressure_ratio=pressure,
        warnings=tuple(warnings),
        active_window_adjusted=active_window_adjusted,
    )


def _effective_context_window(resolution: RunProfileResolution, llm_provider: str) -> int | None:
    mode = (llm_provider or "lmstudio").strip().lower()
    if mode == "hybrid":
        windows = [
            resolution.local_profile.context_window,
            resolution.frontier_profile.context_window,
        ]
        known = [w for w in windows if w is not None]
        return min(known) if known else None
    if mode == "anthropic":
        return resolution.frontier_profile.context_window
    return resolution.local_profile.context_window


def _context_pressure_ratio(
    *,
    total_rounds: int,
    turns_per_round: int,
    context_window: int | None,
    round_summary_enabled: bool,
    peer_context_max_chars: int,
    working_memory_last_k: int,
    llm_max_tokens: int,
) -> float | None:
    if context_window is None or context_window <= 0:
        return None
    base = 900 + (working_memory_last_k * max(200, peer_context_max_chars // 3))
    if round_summary_enabled:
        base += 400
    growth_per_prior_turn = max(150, peer_context_max_chars // 6)
    prior_turns = max(0, (total_rounds - 1) * turns_per_round)
    peak_estimate = base + prior_turns * growth_per_prior_turn + min(llm_max_tokens, 2048)
    return round(peak_estimate / float(context_window), 4)


def _build_warnings(
    *,
    profile_resolution: RunProfileResolution,
    llm_turns: int,
    context_window: int | None,
    context_pressure_ratio: float | None,
    estimated_cost_usd: float,
    llm_provider: str,
) -> list[str]:
    warnings: list[str] = []
    primary: ModelProfile = profile_resolution.primary_profile

    if llm_turns > 0 and context_window is None:
        warnings.append(
            "preflight: model context window is unknown — context pressure cannot be estimated; "
            "use a profile with a known window or fewer rounds if outputs truncate."
        )

    if context_pressure_ratio is not None and context_pressure_ratio >= 0.75:
        pct = int(round(context_pressure_ratio * 100))
        warnings.append(
            f"preflight: estimated context pressure is high (~{pct}% of model window) — "
            "consider fewer rounds, fewer speakers per round, or a larger-context model."
        )

    if llm_turns > 0 and not primary.capabilities.supports_usage:
        warnings.append(
            "preflight: selected profile may not report token usage — cost and economics totals may be incomplete."
        )

    if estimated_cost_usd > 0:
        warnings.append(
            f"preflight: estimated run cost envelope ~${estimated_cost_usd:.2f} "
            f"({llm_provider} routing; list-price defaults, not a hard cap)."
        )
    elif llm_turns > 0 and (llm_provider or "").strip().lower() == "lmstudio":
        pass  # local-only $0 is expected

    return warnings


def preflight_cost_for_estimate(est: PreflightEstimate) -> float:
    """M5 hook: USD envelope from a preflight estimate snapshot."""
    return float(est.estimated_cost_usd)


async def preflight_cost_for_request_async(req: Any, settings: Any | None = None) -> float:
    """M5 hook (§9.3): USD envelope from a run request (matches POST /simulations/preflight)."""
    from senna_backend.api.simulations import SimulationRunRequest, build_preflight_response
    from senna_backend.config import get_settings

    settings = settings or get_settings()
    if not isinstance(req, SimulationRunRequest):
        req = SimulationRunRequest.model_validate(req)
    resp = await build_preflight_response(settings, req)
    return float(resp.preflight.get("estimated_cost_usd") or 0.0)


def preflight_cost_for_request(req: Any, settings: Any | None = None) -> float:
    """Sync wrapper; safe inside or outside a running event loop (M5 N2)."""
    import asyncio
    import concurrent.futures

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(preflight_cost_for_request_async(req, settings=settings))

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(lambda: asyncio.run(preflight_cost_for_request_async(req, settings=settings)))
        return float(fut.result())
