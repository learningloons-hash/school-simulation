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

from senna_backend.api.simulations import SimulationRunRequest, build_preflight_response
from senna_backend.config import Settings, get_settings
from senna_backend.db import schema as schema_mod
from senna_backend.db.repo import create_simulation_run
from senna_backend.llm.single_author_prompt import (
    SingleAuthorSlot,
    build_single_author_system_prompt,
    build_single_author_user_prompt,
)
from senna_backend.llm.prompt_templates import build_system_prompt
from senna_backend.scenarios.registry import scenario_from_mapping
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

_SYNTHETIC_SCENARIO = {
    "scenario_id": "synthetic_baseline_dry_run",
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


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run single-author baseline arm (M-BASELINE)")
    p.add_argument(
        "--scenario",
        default="synthetic_baseline_dry_run",
        help="Scenario id (default: built-in synthetic mapping for dry-run)",
    )
    p.add_argument("--rounds", type=int, default=4)
    p.add_argument("--agents", type=int, default=3)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--model-profile-id", default="local_lmstudio_default")
    p.add_argument("--dry-run", action="store_true", help="Print preflight and sample prompt; no network")
    p.add_argument("--yes-spend", action="store_true", help="Required for non-local paid providers")
    return p.parse_args()


async def _build_round_one_prompt(settings: Settings, *, agents: int, rounds: int, seed: int) -> tuple[str, str]:
    scenario = scenario_from_mapping(_SYNTHETIC_SCENARIO)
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


async def _main_async(args: argparse.Namespace) -> int:
    if args.dry_run:
        settings = get_settings()
        req = SimulationRunRequest(
            scenario_id="sq_reading_culture",
            total_rounds=args.rounds,
            agent_limit=args.agents,
            random_seed=args.seed,
            model_profile_id=args.model_profile_id,
            run_arm="single_author_baseline",
            llm_provider="lmstudio",
        )
        with tempfile.TemporaryDirectory(prefix="senna-preflight-") as tmp:
            sqlite_path = str(Path(tmp) / "preflight.db")
            await schema_mod.init_db(sqlite_path)
            settings = Settings(**{**settings.model_dump(), "sqlite_path": sqlite_path})
            preflight = await build_preflight_response(settings, req)
        print("=== preflight ===", flush=True)
        print(preflight.model_dump_json(indent=2), flush=True)
        sys_prompt, user_prompt = await _build_round_one_prompt(
            settings,
            agents=args.agents,
            rounds=args.rounds,
            seed=args.seed,
        )
        print("\n=== round 1 prompt (head) ===", flush=True)
        print(f"[SYSTEM]\n{sys_prompt[:400]}...\n", flush=True)
        print(f"[USER]\n{user_prompt[:1200]}...\n", flush=True)
        return 0

    settings = get_settings()
    await schema_mod.init_db(settings.sqlite_path)
    req = SimulationRunRequest(
        scenario_id=args.scenario,
        total_rounds=args.rounds,
        agent_limit=args.agents,
        random_seed=args.seed,
        model_profile_id=args.model_profile_id,
        run_arm="single_author_baseline",
        llm_provider="lmstudio",
    )
    preflight = await build_preflight_response(settings, req)
    print("=== preflight ===", flush=True)
    print(preflight.model_dump_json(indent=2), flush=True)
    profile = (req.model_profile_id or "").lower()
    if not args.yes_spend and "local" not in profile and "lmstudio" not in profile:
        print("Refusing paid provider run without --yes-spend", file=sys.stderr)
        return 2
    from senna_backend.api.simulations import queue_simulation_run

    resp = await queue_simulation_run(settings, req)
    print(f"queued simulation_id={resp.id}", flush=True)
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(_main_async(_parse_args())))


if __name__ == "__main__":
    main()