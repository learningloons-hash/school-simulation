#!/usr/bin/env python3
"""Queue or dry-run a single-author baseline simulation (M-BASELINE)."""

from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from senna_backend.api.simulations import (
    SimulationRunRequest,
    build_preflight_response,
    queue_simulation_run,
    resolve_run_llm_provider,
    wait_for_simulation_terminal,
)
from senna_backend.llm.model_profiles import run_openai_compatible_api_key
from senna_backend.spend.errors import SpendGuardRefused
from senna_backend.spend.guard import (
    collect_pricing_keys_for_run,
    evaluate_spend_guard,
    gate_batch_or_refuse,
    is_run_paid,
    resolve_study_label,
)
from senna_backend.spend.run_hooks import spend_guard_preflight_block
from senna_backend.config import Settings, get_settings
from senna_backend.db import schema as schema_mod
from senna_backend.db.repo import create_simulation_run
from senna_backend.llm.model_profiles import resolve_run_profiles
from senna_backend.llm.single_author_prompt import (
    SingleAuthorSlot,
    build_single_author_system_prompt,
    build_single_author_user_prompt,
)
from senna_backend.llm.prompt_templates import build_system_prompt
from senna_backend.scenarios.registry import get_scenario
from senna_backend.scenarios.synthetic_baseline_dry_run import (
    SYNTHETIC_BASELINE_DRY_RUN_ID,
    synthetic_baseline_dry_run_scenario,
)
from senna_backend.scenarios.registry import ScenarioConfig
from senna_backend.simulation.orchestrator import _group_labels_for_persona
from senna_backend.simulation.context_union import build_round_context_union
from senna_backend.simulation.interaction_policy import apply_turn_order, build_interaction_policy
from senna_backend.simulation.orchestrator import (
    _agents_for_round,
    _build_agent_instances,
    _build_interaction_plan,
    _policy_event_for_round,
)
from senna_backend.simulation.roster_windows import resolve_activity_windows, windowing_active
from senna_backend.simulation.preflight import estimate_run_preflight


def _resolve_baseline_scenario(scenario_id: str, *, cli_dry_run: bool) -> ScenarioConfig:
    if scenario_id == SYNTHETIC_BASELINE_DRY_RUN_ID:
        if not cli_dry_run:
            print(
                f"Scenario {SYNTHETIC_BASELINE_DRY_RUN_ID!r} is for CLI --dry-run only "
                "(not registered in GET /scenarios). Choose a built-in scenario id to queue a run.",
                file=sys.stderr,
            )
            raise SystemExit(1)
        return synthetic_baseline_dry_run_scenario()
    try:
        return get_scenario(scenario_id)
    except KeyError:
        print(f"Unknown scenario_id: {scenario_id!r}", file=sys.stderr)
        print(
            "Use a built-in scenario id from GET /scenarios, or "
            f"{SYNTHETIC_BASELINE_DRY_RUN_ID!r} with --dry-run.",
            file=sys.stderr,
        )
        raise SystemExit(1)


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run single-author baseline arm (M-BASELINE)")
    p.add_argument(
        "--scenario",
        default=SYNTHETIC_BASELINE_DRY_RUN_ID,
        help=f"Scenario id (default: {SYNTHETIC_BASELINE_DRY_RUN_ID})",
    )
    p.add_argument("--rounds", type=int, default=4)
    p.add_argument("--agents", type=int, default=3)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument(
        "--seeds",
        default="",
        help="Comma-separated random seeds (one completed run per seed, sequential)",
    )
    p.add_argument("--model-profile-id", default="local_lmstudio_default")
    p.add_argument("--dry-run", action="store_true", help="Print preflight and sample prompt; no network")
    p.add_argument("--yes-spend", action="store_true", help="Required for non-local paid providers")
    p.add_argument("--study-label", default=None, help="Registered M5 study label (paid runs)")
    p.add_argument("--spend-cap-sgd", type=float, default=None, help="Optional per-run cap (SGD)")
    return p.parse_args()


def _seed_list(args: argparse.Namespace) -> list[int]:
    if args.seeds and args.seeds.strip():
        return [int(x.strip()) for x in args.seeds.split(",") if x.strip()]
    return [int(args.seed)]


async def _build_round_one_prompt(
    settings: Settings,
    *,
    scenario_id: str,
    agents: int,
    rounds: int,
    seed: int,
) -> tuple[str, str]:
    scenario = _resolve_baseline_scenario(scenario_id, cli_dry_run=True)
    personas = list(scenario.personas[: max(1, agents)])
    while len(personas) < agents:
        personas.append(scenario.personas[len(personas) % len(scenario.personas)])

    with tempfile.TemporaryDirectory(prefix="senna-baseline-dry-") as tmp:
        sqlite_path = str(Path(tmp) / "dry_run.db")
        await schema_mod.init_db(sqlite_path)
        simulation_id = await create_simulation_run(
            sqlite_path,
            name="baseline-dry-run",
            scenario_id=scenario.scenario_id,
            status="queued",
            total_rounds=rounds,
            random_seed=seed,
            prompt_version=settings.prompt_version,
            model_used="dry-run",
        )
        agents_list = _build_agent_instances(scenario, personas)
        agent_ids = [a.agent_id for a in agents_list]
        activity_windows, _ = resolve_activity_windows(agent_ids, personas, rounds)
        roster_windowing = windowing_active(activity_windows, rounds)
        interaction_policy = build_interaction_policy(
            turn_order_policy=getattr(scenario, "turn_order_policy", "round_robin") or "round_robin",
            visibility_policy=getattr(scenario, "visibility_policy", "broadcast") or "broadcast",
            interaction_overlay=getattr(scenario, "interaction_overlay", "none") or "none",
        )
        effective_visibility = interaction_policy.visibility_policy
        network_neighbors = None

        round_number = 1
        roster_pool = agents_list
        if roster_windowing:
            from senna_backend.simulation.roster_windows import is_active

            roster_pool = [a for a in agents_list if is_active(activity_windows[a.agent_id], round_number)]
        round_agents = _agents_for_round(
            roster_pool,
            round_number=round_number,
            simulation_mode="full_round_robin",
            speakers_per_round=len(roster_pool),
            random_seed=seed,
        )
        round_agents = apply_turn_order(round_agents, interaction_policy)
        spoke_ids = frozenset(a.agent_id for a in round_agents)

        ctx_union = await build_round_context_union(
            sqlite_path=sqlite_path,
            simulation_id=simulation_id,
            round_number=round_number,
            round_agents=round_agents,
            full_roster_len=len(agents_list),
            sim_mode="full_round_robin",
            working_memory_last_k=settings.working_memory_last_k,
            peer_context_max_chars=settings.peer_context_max_chars,
            interaction_policy=interaction_policy,
            effective_visibility=effective_visibility,
            network_neighbors=network_neighbors,
            spoke_ids=spoke_ids,
            round_summary_enabled=settings.round_summary_enabled,
            activity_windows=activity_windows,
            roster_windowing=roster_windowing,
        )

        policy_event = _policy_event_for_round(scenario, round_number)
        policy_schedule = "\n".join(
            f"Round {r}: {_policy_event_for_round(scenario, r)}" for r in range(1, rounds + 1)
        )
        if roster_windowing:
            aw_lines = []
            for agent in agents_list:
                w = activity_windows[agent.agent_id]
                aw_lines.append(
                    f"{agent.name} ({agent.agent_id}): rounds "
                    f"{w.active_from_round}–{w.active_until_round}"
                )
            activity_windows_text = "\n".join(aw_lines)
        else:
            activity_windows_text = "All agents are active every round."

        slots: list[SingleAuthorSlot] = []
        default_state = {
            "support_level": 0.5,
            "resistance_level": 0.5,
            "workload_stress": 0.5,
            "belief_posture": "neutral",
        }
        for turn_index, agent in enumerate(round_agents, start=1):
            plan = _build_interaction_plan(round_agents, round_number, turn_index, policy=interaction_policy)
            slice_ = ctx_union.per_agent[agent.agent_id]
            slot_system = build_system_prompt(
                scenario_id=scenario.scenario_id,
                role=agent.role,
                name=agent.name,
                style_cues=agent.persona.style_cues,
                beliefs=agent.persona.beliefs,
                demographics=agent.context.to_prompt_demographics(),
                state=default_state,
                prompt_version=settings.prompt_version,
                psychological_profile=agent.persona.psychological_profile,
                implementation_profile=agent.persona.implementation_profile,
                group_affiliations=_group_labels_for_persona(scenario, agent.persona),
                identity=agent.context.identity,
                attitudes=agent.context.attitudes,
                personal_history=agent.context.personal_history,
                organisational_context=scenario.context,
            )
            slots.append(
                SingleAuthorSlot(
                    turn_index=turn_index,
                    agent_id=agent.agent_id,
                    agent_name=agent.name,
                    system_prompt=slot_system,
                    interaction_type=plan.interaction_type,
                    target_scope=plan.target_scope,
                    target_agent_name=plan.target_agent_name,
                    intent_tag=plan.intent_tag,
                    handover_note=None,
                    known_turn_ids=tuple(sorted(slice_.own_turn_ids | slice_.peer_turn_ids)),
                    known_summary_rounds=tuple(slice_.summary_rounds),
                )
            )

        sys_prompt = build_single_author_system_prompt(
            scenario_title=scenario.name,
            programme_type=str((scenario.context or {}).get("programme_type") or "professional_learning"),
        )
        user_prompt = build_single_author_user_prompt(
            round_number=round_number,
            policy_event=policy_event,
            policy_schedule_text=policy_schedule,
            activity_windows_text=activity_windows_text,
            absence_notice=None,
            summary_lines=list(ctx_union.summary_lines),
            union_turn_lines=list(ctx_union.union_turn_lines),
            slots=slots,
        )
        return sys_prompt, user_prompt


def _simulation_run_request(args: argparse.Namespace, *, seed: int) -> SimulationRunRequest:
    settings = get_settings()
    llm_provider = resolve_run_llm_provider(
        request_llm_provider=None,
        model_profile_id=args.model_profile_id,
        settings=settings,
    )
    return SimulationRunRequest(
        scenario_id=args.scenario,
        total_rounds=args.rounds,
        agent_limit=args.agents,
        random_seed=seed,
        model_profile_id=args.model_profile_id,
        run_arm="single_author_baseline",
        llm_provider=llm_provider,
        study_label=args.study_label,
        spend_cap_sgd=args.spend_cap_sgd,
    )


async def _preflight_for_cli(settings: Settings, req: SimulationRunRequest, args: argparse.Namespace):
    if req.scenario_id == SYNTHETIC_BASELINE_DRY_RUN_ID:
        scenario = synthetic_baseline_dry_run_scenario()
        personas = list(scenario.personas[: max(1, args.agents)])
        while len(personas) < args.agents:
            personas.append(scenario.personas[len(personas) % len(scenario.personas)])
        profile_resolution = resolve_run_profiles(
            model_profile_id=req.model_profile_id,
            llm_provider=req.llm_provider,
            settings=settings,
        )
        from senna_backend.llm.anthropic_request import SONNET_55_MAX_TOKENS_SINGLE_AUTHOR_ROUND

        est = estimate_run_preflight(
            total_rounds=req.total_rounds,
            agent_count=len(personas),
            simulation_mode=req.simulation_mode,
            speakers_per_round=req.speakers_per_round,
            fidelity_tiers=[1] * len(personas),
            llm_provider=req.llm_provider,
            profile_resolution=profile_resolution,
            llm_max_tokens=settings.llm_max_tokens,
            round_summary_enabled=settings.round_summary_enabled,
            peer_context_max_chars=settings.peer_context_max_chars,
            working_memory_last_k=settings.working_memory_last_k,
            run_arm="single_author_baseline",
            single_author_max_tokens=SONNET_55_MAX_TOKENS_SINGLE_AUTHOR_ROUND,
        )
        return est.to_snapshot()
    preflight = await build_preflight_response(settings, req)
    return preflight.preflight


async def _main_async(args: argparse.Namespace) -> int:
    _resolve_baseline_scenario(args.scenario, cli_dry_run=args.dry_run)
    settings = get_settings()
    if args.dry_run and args.scenario != SYNTHETIC_BASELINE_DRY_RUN_ID:
        await schema_mod.init_db(settings.sqlite_path)

    if args.dry_run:
        req = _simulation_run_request(args, seed=_seed_list(args)[0])
        pf = await _preflight_for_cli(settings, req, args)
        llm_provider = resolve_run_llm_provider(
            request_llm_provider=req.llm_provider,
            model_profile_id=req.model_profile_id,
            settings=settings,
        )
        profile_resolution = resolve_run_profiles(
            model_profile_id=req.model_profile_id,
            llm_provider=llm_provider,
            settings=settings,
        )
        paid = is_run_paid(
            profile_resolution=profile_resolution,
            llm_provider=llm_provider,
            settings=settings,
            openai_compatible_api_key=run_openai_compatible_api_key(profile_resolution),
        )
        pricing_keys = collect_pricing_keys_for_run(profile_resolution, llm_provider)
        label = resolve_study_label(req.study_label)
        pf = {
            **pf,
            "spend_guard": spend_guard_preflight_block(
                settings=settings,
                paid=paid,
                study_label=label,
                preflight_estimate_usd=float(pf.get("estimated_cost_usd") or 0.0),
                pricing_keys=pricing_keys,
                spend_cap_sgd=req.spend_cap_sgd,
                spend_override_reason=None,
            ),
        }
        print("=== preflight ===", flush=True)
        import json

        print(json.dumps({"warnings": [], "preflight": pf}, indent=2), flush=True)
        sys_prompt, user_prompt = await _build_round_one_prompt(
            settings,
            scenario_id=args.scenario,
            agents=args.agents,
            rounds=args.rounds,
            seed=_seed_list(args)[0],
        )
        print("\n=== round 1 prompt (head) ===", flush=True)
        print(f"[SYSTEM]\n{sys_prompt[:400]}...\n", flush=True)
        print(f"[USER]\n{user_prompt[:1200]}...\n", flush=True)
        return 0

    await schema_mod.init_db(settings.sqlite_path)
    resolved_provider = resolve_run_llm_provider(
        request_llm_provider=None,
        model_profile_id=args.model_profile_id,
        settings=settings,
    )
    profile_resolution = resolve_run_profiles(
        model_profile_id=args.model_profile_id,
        llm_provider=resolved_provider,
        settings=settings,
    )
    primary = profile_resolution.primary_profile
    is_free_local = primary.api_key_env is None and (primary.pricing_key or "") == "lmstudio"
    if not args.yes_spend and not is_free_local:
        paid_label = primary.pricing_key or primary.provider_type
        print(
            f"Refusing paid provider run ({paid_label}) without --yes-spend",
            file=sys.stderr,
        )
        return 2

    import json
    import uuid as _uuid

    seeds = _seed_list(args)
    study_label = resolve_study_label(args.study_label)
    batch_specs: list[dict] = []
    pre_ids = [_uuid.uuid4().hex for _ in seeds]
    child_snaps: dict[str, dict] = {}
    for seed, sim_id in zip(seeds, pre_ids):
        req = _simulation_run_request(args, seed=seed)
        pf = await _preflight_for_cli(settings, req, args)
        est = float(pf.get("estimated_cost_usd") or 0.0)
        batch_specs.append(
            {
                "paid": not is_free_local,
                "study_label": study_label,
                "preflight_estimate_usd": est,
                "pricing_keys": collect_pricing_keys_for_run(profile_resolution, resolved_provider),
                "spend_cap_sgd": args.spend_cap_sgd,
                "run_arm": req.run_arm,
                "experiment_id": None,
                "simulation_id": sim_id,
                "_req": req,
                "_pf": pf,
            }
        )

    if not is_free_local and len(seeds) > 1:
        try:
            batch_verdict, _ = gate_batch_or_refuse(
                run_specs=[{k: v for k, v in s.items() if not k.startswith("_")} for s in batch_specs],
                spend_override_reason=None,
                settings=settings,
            )
            reserve_ids = batch_verdict.get("reserve_event_ids") or {}
            batch_fx = batch_verdict.get("fx_sgd_per_usd")
            for spec in batch_specs:
                sid = str(spec["simulation_id"])
                _pre, _bypass, run_payload = evaluate_spend_guard(
                    paid=True,
                    study_label=study_label,
                    preflight_estimate_usd=float(spec["preflight_estimate_usd"]),
                    pricing_keys=list(spec["pricing_keys"]),
                    spend_cap_sgd=spec.get("spend_cap_sgd"),
                    spend_override_reason=None,
                    run_arm=str(spec.get("run_arm") or "single_author_baseline"),
                    experiment_id=None,
                    settings=settings,
                )
                child_snaps[sid] = {
                    "study_label": study_label,
                    "preflight_estimate_usd": spec["preflight_estimate_usd"],
                    "run_overrun_margin": run_payload.get("run_overrun_margin"),
                    "reserved_usd": run_payload.get("reserved_usd"),
                    "hard_stop_usd": run_payload.get("hard_stop_usd"),
                    "price_keys": list(spec["pricing_keys"]),
                    "price_map_date": run_payload.get("price_map_date"),
                    "fx_sgd_per_usd": batch_fx,
                    "ledger_event_ids": {"reserve": reserve_ids.get(sid, "")},
                }
        except SpendGuardRefused as exc:
            detail = {
                "code": exc.code,
                "reasons": [{"code": r.code, "message": r.message} for r in exc.reasons],
                "verdict": exc.verdict,
            }
            print(json.dumps(detail, indent=2), file=sys.stderr)
            return 3

    exit_code = 0
    for spec in batch_specs:
        req = spec["_req"]
        pf = spec["_pf"]
        sim_id = str(spec["simulation_id"])
        print("=== preflight ===", flush=True)
        print(json.dumps({"warnings": [], "preflight": pf}, indent=2), flush=True)
        try:
            resp = await queue_simulation_run(
                settings,
                req,
                preassigned_simulation_id=sim_id,
                spend_snapshot=child_snaps.get(sim_id),
                skip_spend_gate=(not is_free_local and len(seeds) > 1),
            )
        except Exception as exc:
            from fastapi import HTTPException

            if isinstance(exc, HTTPException) and exc.status_code == 409:
                print(json.dumps(exc.detail, indent=2), file=sys.stderr)
                return 3
            raise
        print(f"queued simulation_id={resp.id}", flush=True)
        await wait_for_simulation_terminal(
            sqlite_path=settings.sqlite_path,
            simulation_id=resp.id,
            timeout_seconds=3600,
        )
    return exit_code


def main() -> None:
    raise SystemExit(asyncio.run(_main_async(_parse_args())))


if __name__ == "__main__":
    main()