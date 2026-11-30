#!/usr/bin/env python3
"""Queue or dry-run a single-author baseline simulation (M-BASELINE)."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from senna_backend.api.simulations import SimulationRunRequest, build_preflight_response
from senna_backend.config import get_settings
from senna_backend.db import schema as schema_mod
from senna_backend.llm.single_author_prompt import (
    build_single_author_system_prompt,
    build_single_author_user_prompt,
)


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run single-author baseline arm (M-BASELINE)")
    p.add_argument("--scenario", default="psle_reform_mvp")
    p.add_argument("--rounds", type=int, default=4)
    p.add_argument("--agents", type=int, default=3)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--model-profile-id", default="local_lmstudio_default")
    p.add_argument("--dry-run", action="store_true", help="Print preflight and sample prompt; no network")
    p.add_argument("--yes-spend", action="store_true", help="Required for non-local paid providers")
    return p.parse_args()


async def _main_async(args: argparse.Namespace) -> int:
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
    if args.dry_run:
        sys_prompt = build_single_author_system_prompt(
            scenario_title="Synthetic programme",
            programme_type="professional_learning",
        )
        user_prompt = build_single_author_user_prompt(
            round_number=1,
            policy_event="Synthetic round-1 policy bulletin",
            policy_schedule_text="Round 1: Synthetic round-1 policy bulletin",
            activity_windows_text="(all agents active all rounds)",
            absence_notice=None,
            summary_lines=[],
            union_turn_lines=[],
            slots=[],
        )
        print("\n=== round 1 prompt (head) ===", flush=True)
        print(f"[SYSTEM]\n{sys_prompt[:400]}...\n", flush=True)
        print(f"[USER]\n{user_prompt[:1200]}...\n", flush=True)
        return 0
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