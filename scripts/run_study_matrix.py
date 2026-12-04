#!/usr/bin/env python3
"""Study matrix runner (M-SAMPLING): dry-run costing (default) or batch execute."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend" / "src"))

from senna_backend.api.simulations import SimulationRunRequest, build_preflight_response
from senna_backend.config import Settings, get_settings
from senna_backend.llm.model_profiles import resolve_run_llm_provider, resolve_run_profiles
from senna_backend.simulation.inclusion_sampling import is_inclusion_sampling_strategy
from senna_backend.simulation.preflight import preflight_cost_for_estimate, PreflightEstimate
from senna_backend.spend.guard import (
    collect_pricing_keys_for_run,
    is_run_paid,
    spend_guard_dry_run_verdict,
)
from senna_backend.spend.ledger import SpendLedger, default_ledger_path, micro_to_usd
from senna_backend.spend.reserve import gate_reserve_usd_micro
from senna_backend.study_matrix import (
    HYBRID_STRATEGY,
    expand_matrix,
    inclusion_draws_for_matrix,
    load_matrix,
    matrix_canonical_sha256,
)


def _read_network(path: str | None) -> str | None:
    if not path:
        return None
    return Path(path).read_text(encoding="utf-8")


def _demo_personas_loader(scenario_id: str):
    from senna_backend.scenarios.registry import scenario_from_mapping
    import yaml

    p = REPO_ROOT / "docs" / "examples" / "m_sampling_demo_scenario.yaml"
    if not p.is_file():
        raise FileNotFoundError(f"demo scenario missing: {p}")
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    cfg = scenario_from_mapping(doc)
    if cfg.scenario_id != scenario_id:
        raise KeyError(scenario_id)
    return cfg.personas


def _build_request(run, *, provider: str | None, study_label: str | None) -> SimulationRunRequest:
    inv = run.invariants
    net = _read_network(run.network_csv_path)
    matrix = {
        "matrix_id": run.matrix_id,
        "matrix_sha256": run.matrix_sha256,
        "cell_id": run.cell_id,
        "replicate_id": run.replicate_id,
        "run_arm": run.run_arm,
        "sampling_strategy": run.sampling_strategy,
        "inclusion_size": run.inclusion_size,
        "prompt_variant_id": run.prompt_variant_id,
        "total_rounds": run.total_rounds,
        "horizon_rule": "fixed",
        "tenure_draw_id": run.tenure_draw_id,
        "activity_windows_sha256": run.activity_windows_sha256,
        "model_profile_id": run.model_profile_id,
    }
    payload: dict = {
        "scenario_id": run.scenario_id,
        "total_rounds": run.total_rounds,
        "agent_limit": run.agent_limit,
        "random_seed": run.replicate_id,
        "sampling_strategy": run.sampling_strategy,
        "inclusion_size": run.inclusion_size,
        "prompt_variant_id": run.prompt_variant_id,
        "run_arm": run.run_arm,
        "model_profile_id": run.model_profile_id,
        "llm_provider": provider or "anthropic",
        "simulation_mode": inv.get("simulation_mode", "full_round_robin"),
        "turn_order_policy": inv.get("turn_order_policy", "hierarchical"),
        "visibility_policy": inv.get("visibility_policy", "network_bounded"),
        "interaction_overlay": inv.get("interaction_overlay", "none"),
        "convergence_threshold": inv.get("convergence_threshold"),
        "likert_self_report_enabled": inv.get("likert_self_report_enabled"),
        "importance_scoring_enabled": inv.get("importance_scoring_enabled", False),
        "weighted_retrieval_enabled": inv.get("weighted_retrieval_enabled", False),
        "reflection_enabled": inv.get("reflection_enabled", False),
        "network_csv": net,
        "matrix": matrix,
    }
    if study_label:
        payload["study_label"] = study_label
    return SimulationRunRequest.model_validate(payload)


async def _dry_run(args: argparse.Namespace) -> int:
    from senna_backend.db.schema import init_db

    path = Path(args.matrix)
    doc = load_matrix(path)
    runs, errors = expand_matrix(doc, repo_root=REPO_ROOT)
    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    settings = get_settings()
    if args.ledger:
        settings = settings.model_copy(update={"sqlite_path": str(Path(args.ledger).resolve())})
    await init_db(settings.sqlite_path)
    ledger_path = Path(default_ledger_path(settings))

    event_count_before = 0
    if ledger_path.is_file():
        import sqlite3

        with sqlite3.connect(ledger_path) as db:
            event_count_before = db.execute("SELECT COUNT(*) FROM spend_events").fetchone()[0]

    total_usd = 0.0
    rows: list[dict] = []
    for run in runs:
        req = _build_request(
            run,
            provider="lmstudio" if args.provider == "lmstudio" else None,
            study_label=None if args.provider == "lmstudio" else args.study_label,
        )
        try:
            pf = await build_preflight_response(settings, req)
        except Exception as exc:
            print(f"ERROR preflight {run.cell_id}/{run.replicate_id}: {exc}", file=sys.stderr)
            return 1
        est_usd = float(pf.preflight.get("estimated_cost_usd") or 0.0)
        total_usd += est_usd
        rows.append({"cell_id": run.cell_id, "replicate_id": run.replicate_id, "usd": est_usd, "pricing": run.pricing_status})

    fx = None
    if ledger_path.is_file():
        ledger = SpendLedger(ledger_path)
        budget = ledger.latest_budget()
        if budget:
            fx = budget.fx_sgd_per_usd
    if fx is None and args.fx:
        fx = float(args.fx)
    if fx is None:
        print("ERROR: FX not pinned on ledger; pass --fx for dry-run SGD display", file=sys.stderr)
        return 1

    reserve_usd = micro_to_usd(gate_reserve_usd_micro(preflight_estimate_usd=total_usd, run_overrun_margin=1.0))
    sgd = lambda u: u * fx

    print(f"matrix_id={doc.get('matrix_id')} sha256={matrix_canonical_sha256(doc)[:16]}…")
    print(f"runs={len(runs)} total_usd={total_usd:.4f} total_sgd={sgd(total_usd):.4f}")
    print(f"matrix_reserve_usd={reserve_usd:.4f} matrix_reserve_sgd={sgd(reserve_usd):.4f}")
    for r in rows:
        print(f"  {r['cell_id']}\t{r['replicate_id']}\t${r['usd']:.4f}\t{r['pricing']}")

    if args.draws:
        draws = inclusion_draws_for_matrix(doc=doc, repo_root=REPO_ROOT, personas_loader=_demo_personas_loader)
        Path(args.draws).write_text(json.dumps(draws, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    event_count_after = event_count_before
    if ledger_path.is_file():
        import sqlite3

        with sqlite3.connect(ledger_path) as db:
            event_count_after = db.execute("SELECT COUNT(*) FROM spend_events").fetchone()[0]
    if event_count_after != event_count_before:
        print("ERROR: dry-run must not write ledger events", file=sys.stderr)
        return 1

    verdict = spend_guard_dry_run_verdict(
        paid=any(r.get("pricing") == "priced" for r in rows),
        study_label=args.study_label,
        preflight_estimate_usd=total_usd,
        pricing_keys=["anthropic_sonnet_5_5"],
        spend_cap_sgd=None,
        spend_override_reason=None,
        settings=settings,
    )
    print(f"spend_guard_dry_run_verdict={verdict.get('verdict')}")
    if args.study_label and verdict.get("verdict") == "allowed":
        return 0
    if not args.study_label and verdict.get("verdict") == "refused":
        return 2
    return 0


def _execute(args: argparse.Namespace) -> int:
    path = Path(args.matrix)
    doc = load_matrix(path)
    sha = matrix_canonical_sha256(doc)
    if args.confirm_matrix_sha256 != sha:
        print("ERROR: --confirm-matrix-sha256 mismatch", file=sys.stderr)
        return 1
    if not args.study_label:
        print("ERROR: --execute requires --study-label", file=sys.stderr)
        return 1
    for cell in doc.get("cells") or []:
        if str(cell.get("sampling_strategy")) == HYBRID_STRATEGY:
            print("ERROR: hybrid_requires_m4", file=sys.stderr)
            return 1
    print("execute path: submit via POST /experiments batches (not invoked in this smoke CLI build).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Senna study matrix runner")
    parser.add_argument("matrix", help="Matrix YAML/JSON path")
    parser.add_argument("--dry-run", action="store_true", help="Cost matrix (default when --execute omitted)")
    parser.add_argument("--execute", action="store_true", help="Execute through M5 batch gate")
    parser.add_argument("--study-label", default=None)
    parser.add_argument("--confirm-matrix-sha256", default=None)
    parser.add_argument("--ledger", default=None, help="Temp ledger sqlite parent / ledger path root")
    parser.add_argument("--fx", type=float, default=None, help="Pinned FX for dry-run if ledger unset")
    parser.add_argument("--draws", default=None, help="Write inclusion draw audit JSON")
    parser.add_argument("--provider", choices=["lmstudio"], default=None)
    parser.add_argument("--skip-completed", action="store_true")
    args = parser.parse_args()
    if args.execute:
        return _execute(args)
    return asyncio.run(_dry_run(args))


if __name__ == "__main__":
    raise SystemExit(main())