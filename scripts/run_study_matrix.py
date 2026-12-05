#!/usr/bin/env python3
"""Study matrix runner (M-SAMPLING): dry-run costing (default) or batch execute."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend" / "src"))

from senna_backend.api.simulations import SimulationRunRequest, build_preflight_response
from senna_backend.config import Settings, get_settings
from senna_backend.db.repo import upsert_user_scenario
from senna_backend.db.schema import init_db
from senna_backend.llm.model_profiles import resolve_run_llm_provider, resolve_run_profiles, run_openai_compatible_api_key
from senna_backend.scenarios.serialize import scenario_config_to_document
from senna_backend.simulation.inclusion_sampling import is_inclusion_sampling_strategy
from senna_backend.spend.errors import SpendGuardRefused
from senna_backend.spend.guard import (
    collect_pricing_keys_for_run,
    evaluate_spend_guard,
    is_run_paid,
    spend_guard_dry_run_verdict,
)
from senna_backend.spend.ledger import SpendLedger, default_ledger_path, micro_to_usd
from senna_backend.spend.reserve import gate_reserve_usd_micro
from senna_backend.study_matrix import (
    MatrixRunSpec,
    expand_matrix,
    inclusion_draws_for_matrix,
    load_matrix,
    matrix_canonical_sha256,
    scenario_config_for_run,
)


def _read_network(path: str | None) -> str | None:
    if not path:
        return None
    return Path(path).read_text(encoding="utf-8")


def _ledger_path_from_args(settings: Settings, ledger_arg: str | None) -> Path:
    if ledger_arg:
        p = Path(ledger_arg).expanduser().resolve()
        if p.suffix == ".sqlite":
            return p
        return p / "spend_ledger.sqlite"
    return Path(default_ledger_path(settings))


def _app_sqlite_read_path(settings: Settings) -> str | None:
    """Existing app DB for read-only scenario resolution (no creation)."""
    p = Path(settings.sqlite_path)
    if p.is_file():
        return str(p.resolve())
    env = os.environ.get("SQLITE_PATH", "").strip() or os.environ.get("SENNA_SQLITE_PATH", "").strip()
    if env:
        ep = Path(env).expanduser()
        if ep.is_file():
            return str(ep.resolve())
    return None


def _matrix_block(run: MatrixRunSpec) -> dict:
    return {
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
        "scenario_resolution_source": run.scenario_resolution_source,
        "remainder_count": run.remainder_count,
    }


def _build_request(
    run: MatrixRunSpec,
    *,
    provider: str | None,
    study_label: str | None,
) -> SimulationRunRequest:
    inv = run.invariants
    profile = "local_lmstudio_default" if provider == "lmstudio" else run.model_profile_id
    payload: dict = {
        "scenario_id": run.scenario_id,
        "total_rounds": run.total_rounds,
        "agent_limit": run.agent_limit,
        "random_seed": run.replicate_id,
        "sampling_strategy": run.sampling_strategy,
        "prompt_variant_id": run.prompt_variant_id,
        "run_arm": run.run_arm,
        "model_profile_id": profile,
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
        "network_csv": _read_network(run.network_csv_path),
        "matrix": _matrix_block(run),
    }
    if is_inclusion_sampling_strategy(run.sampling_strategy):
        payload["inclusion_size"] = run.inclusion_size
    if run.remainder_count > 0:
        payload["remainder_config"] = {"remainder_count": run.remainder_count}
    if study_label:
        payload["study_label"] = study_label
    return SimulationRunRequest.model_validate(payload)


async def _preflight_row(
    settings: Settings,
    run: MatrixRunSpec,
    *,
    provider: str | None,
    study_label: str | None,
    sqlite_path: str | None,
) -> dict:
    req = _build_request(run, provider=provider, study_label=study_label)
    scenario_cfg = scenario_config_for_run(run, repo_root=REPO_ROOT, sqlite_path=sqlite_path)
    pf = await build_preflight_response(settings, req, scenario_cfg_override=scenario_cfg)
    est_usd = float(pf.preflight.get("estimated_cost_usd") or 0.0)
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
    _reasons, _bypass, run_payload = evaluate_spend_guard(
        paid=paid,
        study_label=study_label if paid else None,
        preflight_estimate_usd=est_usd,
        pricing_keys=pricing_keys,
        spend_cap_sgd=None,
        spend_override_reason=None,
        run_arm=req.run_arm,
        experiment_id=None,
        settings=settings,
    )
    reserve_micro = int(run_payload.get("reserve_usd_micro") or 0)
    hard_micro = int(run_payload.get("hard_stop_usd_micro") or 0)
    return {
        "run": run,
        "est_usd": est_usd,
        "reserve_usd": micro_to_usd(reserve_micro),
        "hard_stop_usd": micro_to_usd(hard_micro),
        "pricing": run.pricing_status,
        "pricing_keys": pricing_keys,
        "paid": paid,
    }


async def _matrix_completed_pairs(sqlite_path: str, matrix_sha256: str) -> set[tuple[str, int]]:
    import aiosqlite

    out: set[tuple[str, int]] = set()
    if not Path(sqlite_path).is_file():
        return out
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            "SELECT config_snapshot, status FROM simulation_runs WHERE status = 'completed';"
        )
        rows = await cursor.fetchall()
    for raw_cfg, _status in rows:
        if not raw_cfg:
            continue
        try:
            cfg = json.loads(raw_cfg)
        except json.JSONDecodeError:
            continue
        block = cfg.get("matrix") if isinstance(cfg, dict) else None
        if not isinstance(block, dict):
            continue
        if str(block.get("matrix_sha256")) != matrix_sha256:
            continue
        cid = block.get("cell_id")
        rid = block.get("replicate_id")
        if cid is not None and rid is not None:
            out.add((str(cid), int(rid)))
    return out


async def _register_case_scenarios(doc: dict, *, sqlite_path: str) -> None:
    from senna_backend.study_matrix import load_scenario_document

    seen: set[str] = set()
    for case in (doc.get("cases") or {}).values():
        if not isinstance(case, dict):
            continue
        yaml_rel = case.get("scenario_yaml_path")
        sid = str(case.get("scenario_id") or "")
        if not yaml_rel or not sid or sid in seen:
            continue
        path = Path(str(yaml_rel))
        if not path.is_absolute():
            path = REPO_ROOT / path
        cfg = load_scenario_document(path)
        document_json = json.dumps(scenario_config_to_document(cfg), sort_keys=True)
        await upsert_user_scenario(
            sqlite_path,
            scenario_id=sid,
            display_name=cfg.name,
            document_json=document_json,
        )
        seen.add(sid)


async def _gather_preflight_rows(
    runs: list[MatrixRunSpec],
    *,
    settings: Settings,
    study_label: str | None,
    provider: str | None,
    sqlite_path: str | None,
) -> list[dict]:
    rows: list[dict] = []
    for run in runs:
        rows.append(
            await _preflight_row(
                settings,
                run,
                provider=provider,
                study_label=study_label,
                sqlite_path=sqlite_path,
            )
        )
    return rows


def _finalize_dry_run_matrix(
    rows: list[dict],
    *,
    settings: Settings,
    ledger_path: Path,
    study_label: str | None,
) -> tuple[list[dict], float, dict, list[str]]:
    total_usd = 0.0
    all_pricing_keys: list[str] = []
    any_paid = False
    for row in rows:
        total_usd += row["est_usd"]
        for pk in row["pricing_keys"]:
            if pk not in all_pricing_keys:
                all_pricing_keys.append(pk)
        any_paid = any_paid or row["paid"]

    event_count_before = 0
    if ledger_path.is_file():
        import sqlite3

        with sqlite3.connect(ledger_path) as db:
            event_count_before = db.execute("SELECT COUNT(*) FROM spend_events").fetchone()[0]

    if not all_pricing_keys:
        all_pricing_keys = ["lmstudio"]

    verdict = spend_guard_dry_run_verdict(
        paid=any_paid,
        study_label=study_label,
        preflight_estimate_usd=total_usd,
        pricing_keys=all_pricing_keys,
        spend_cap_sgd=None,
        spend_override_reason=None,
        settings=settings,
    )

    event_count_after = event_count_before
    if ledger_path.is_file():
        import sqlite3

        with sqlite3.connect(ledger_path) as db:
            event_count_after = db.execute("SELECT COUNT(*) FROM spend_events").fetchone()[0]
    if event_count_after != event_count_before:
        return rows, total_usd, verdict, ["dry-run wrote ledger events (forbidden)"]

    return rows, total_usd, verdict, []


def _dry_run_matrix_sync(
    runs: list[MatrixRunSpec],
    *,
    settings: Settings,
    ledger_path: Path,
    study_label: str | None,
    provider: str | None,
    sqlite_path: str | None,
) -> tuple[list[dict], float, dict, list[str]]:
    rows = asyncio.run(
        _gather_preflight_rows(
            runs,
            settings=settings,
            study_label=study_label,
            provider=provider,
            sqlite_path=sqlite_path,
        )
    )
    return _finalize_dry_run_matrix(
        rows, settings=settings, ledger_path=ledger_path, study_label=study_label
    )


async def _dry_run_matrix_async(
    runs: list[MatrixRunSpec],
    *,
    settings: Settings,
    ledger_path: Path,
    study_label: str | None,
    provider: str | None,
    sqlite_path: str | None,
) -> tuple[list[dict], float, dict, list[str]]:
    rows = await _gather_preflight_rows(
        runs,
        settings=settings,
        study_label=study_label,
        provider=provider,
        sqlite_path=sqlite_path,
    )
    return _finalize_dry_run_matrix(
        rows, settings=settings, ledger_path=ledger_path, study_label=study_label
    )


def _print_dry_run(
    doc: dict,
    rows: list[dict],
    total_usd: float,
    verdict: dict,
    *,
    fx: float,
) -> None:
    sha = matrix_canonical_sha256(doc)
    reserve_micro = gate_reserve_usd_micro(preflight_estimate_usd=total_usd, run_overrun_margin=1.0)
    reserve_usd = micro_to_usd(reserve_micro)
    sgd = lambda u: u * fx
    print(f"matrix_id={doc.get('matrix_id')} sha256={sha}")
    print(
        f"ledger remaining_usd_before={verdict.get('remaining_usd_before')} "
        f"remaining_usd_after={verdict.get('remaining_usd_after')}"
    )
    print(f"fx_usd_sgd={fx}")
    priced_n = sum(1 for row in rows if row["run"].pricing_status == "priced")
    unpriced_n = len(rows) - priced_n
    print(
        f"runs={priced_n} priced (Anthropic) + {unpriced_n} unpriced (OpenAI) = {len(rows)} rows "
        f"| total_usd={total_usd:.4f} total_sgd={sgd(total_usd):.4f}"
    )
    print(
        f"matrix_reserve_usd={reserve_usd:.4f} matrix_reserve_sgd={sgd(reserve_usd):.4f} "
        f"(margin 1.00 gate)"
    )
    for row in rows:
        run = row["run"]
        print(
            f"  {run.cell_id}\t{run.replicate_id}\t"
            f"est=${row['est_usd']:.4f}\treserve=${row['reserve_usd']:.4f}\t"
            f"hard_stop=${row['hard_stop_usd']:.4f}\t{row['pricing']}"
        )
    print(f"spend_guard_dry_run_verdict={verdict.get('verdict')}")
    if verdict.get("reasons"):
        for r in verdict["reasons"]:
            print(f"  reason: {r.get('code')}: {r.get('message')}")


def _dry_run(args: argparse.Namespace) -> int:
    path = Path(args.matrix)
    doc = load_matrix(path)
    study_label = None if args.provider == "lmstudio" else args.study_label
    settings = get_settings()
    sqlite_path = _app_sqlite_read_path(settings)
    runs, errors = expand_matrix(
        doc,
        repo_root=REPO_ROOT,
        study_label=study_label,
        sqlite_path=sqlite_path,
    )
    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    ledger_path = _ledger_path_from_args(settings, args.ledger)
    if args.ledger:
        os.environ["SENNA_SPEND_LEDGER_PATH"] = str(ledger_path)

    rows, total_usd, verdict, ledger_errors = _dry_run_matrix_sync(
        runs,
        settings=settings,
        ledger_path=ledger_path,
        study_label=study_label,
        provider=args.provider,
        sqlite_path=sqlite_path,
    )
    if ledger_errors:
        for e in ledger_errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    fx = verdict.get("fx_sgd_per_usd")
    if fx is None and args.fx:
        fx = float(args.fx)
    if fx is None:
        if ledger_path.is_file():
            ledger = SpendLedger(ledger_path)
            budget = ledger.latest_budget()
            if budget:
                fx = budget.fx_sgd_per_usd
    if fx is None:
        print("ERROR: FX not pinned on ledger; pass --fx for dry-run SGD display", file=sys.stderr)
        return 1

    _print_dry_run(doc, rows, total_usd, verdict, fx=float(fx))

    if args.draws:
        draws = inclusion_draws_for_matrix(
            doc=doc,
            repo_root=REPO_ROOT,
            sqlite_path=sqlite_path,
        )
        Path(args.draws).write_text(json.dumps(draws, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote inclusion draws to {args.draws}")

    if verdict.get("verdict") == "refused":
        return 2
    return 0


def _experiment_step(run: MatrixRunSpec, *, provider: str | None):
    from senna_backend.api.experiments import ExperimentRunStep
    from senna_backend.api.simulations import RemainderConfigParams

    remainder_cfg = (
        RemainderConfigParams(remainder_count=run.remainder_count)
        if run.remainder_count > 0
        else None
    )
    return ExperimentRunStep(
        sampling_strategy=run.sampling_strategy,
        agent_limit=run.agent_limit,
        remainder_config=remainder_cfg,
        network_csv=_read_network(run.network_csv_path),
        random_seed=run.replicate_id,
        model_profile_id="local_lmstudio_default" if provider == "lmstudio" else run.model_profile_id,
        run_arm=run.run_arm,
        inclusion_size=run.inclusion_size if is_inclusion_sampling_strategy(run.sampling_strategy) else None,
        prompt_variant_id=run.prompt_variant_id,
        matrix_cell_id=run.cell_id,
        matrix=_matrix_block(run),
        label=f"{run.cell_id}_{run.replicate_id}",
    )


async def _execute(args: argparse.Namespace) -> int:
    path = Path(args.matrix)
    doc = load_matrix(path)

    provider = args.provider
    if provider == "lmstudio":
        if args.study_label:
            print("ERROR: --provider lmstudio cannot be used with --study-label", file=sys.stderr)
            return 1
        study_label = None
    else:
        if not args.study_label:
            print("ERROR: --execute requires --study-label (unless --provider lmstudio)", file=sys.stderr)
            return 1
        study_label = args.study_label

    settings = get_settings()
    sqlite_path = _app_sqlite_read_path(settings)
    runs, errors = expand_matrix(
        doc,
        repo_root=REPO_ROOT,
        study_label=study_label,
        sqlite_path=sqlite_path,
    )
    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    sha = matrix_canonical_sha256(doc)
    if args.confirm_matrix_sha256 != sha:
        print("ERROR: --confirm-matrix-sha256 mismatch", file=sys.stderr)
        return 1

    if provider != "lmstudio":
        unpriced = [r for r in runs if r.pricing_status == "unpriced"]
        if unpriced:
            print("ERROR: matrix contains unpriced cells; refuse at execute", file=sys.stderr)
            return 1

    ledger_path = _ledger_path_from_args(settings, args.ledger)
    if args.ledger:
        os.environ["SENNA_SPEND_LEDGER_PATH"] = str(ledger_path)

    rows, total_usd, verdict, ledger_errors = await _dry_run_matrix_async(
        runs,
        settings=settings,
        ledger_path=ledger_path,
        study_label=study_label,
        provider=provider,
        sqlite_path=sqlite_path,
    )
    if ledger_errors:
        for e in ledger_errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    if verdict.get("verdict") == "refused":
        print("ERROR: whole-matrix dry-run verdict refused; not executing", file=sys.stderr)
        return 2

    await init_db(settings.sqlite_path)
    await _register_case_scenarios(doc, sqlite_path=settings.sqlite_path)

    if args.skip_completed:
        done = await _matrix_completed_pairs(settings.sqlite_path, sha)
        before = len(runs)
        runs = [r for r in runs if (r.cell_id, r.replicate_id) not in done]
        print(f"skip-completed: {before - len(runs)} runs already done")

    from senna_backend.api.experiments import ExperimentCreateRequest, create_experiment_endpoint

    by_case: dict[str, list[MatrixRunSpec]] = defaultdict(list)
    for run in runs:
        by_case[run.case_key].append(run)

    batch_size = 16
    for case_key, case_runs in sorted(by_case.items()):
        case = (doc.get("cases") or {}).get(case_key) or {}
        scenario_id = str(case.get("scenario_id"))
        chunks = [case_runs[i : i + batch_size] for i in range(0, len(case_runs), batch_size)]
        for bi, chunk in enumerate(chunks):
            first = chunk[0]
            inv = first.invariants
            exp_profile = None if provider == "lmstudio" else first.model_profile_id
            if provider == "lmstudio":
                exp_profile = "local_lmstudio_default"
            body = ExperimentCreateRequest(
                name=f"{doc.get('matrix_id')}:{case_key}:batch{bi + 1}",
                scenario_id=scenario_id,
                random_seed=first.replicate_id,
                total_rounds=first.total_rounds,
                agent_limit=first.agent_limit,
                simulation_mode=str(inv.get("simulation_mode", "full_round_robin")),
                turn_order_policy=str(inv.get("turn_order_policy", "hierarchical")),
                visibility_policy=str(inv.get("visibility_policy", "network_bounded")),
                interaction_overlay=str(inv.get("interaction_overlay", "none")),
                convergence_threshold=inv.get("convergence_threshold"),
                run_arm=first.run_arm,
                study_label=study_label,
                model_profile_id=exp_profile,
                llm_provider=provider or "anthropic",
                runs=[_experiment_step(r, provider=provider) for r in chunk],
            )
            try:
                resp = await create_experiment_endpoint(body)
            except Exception as exc:
                from fastapi import HTTPException

                if isinstance(exc, HTTPException):
                    print(f"ERROR: batch refused: {exc.detail}", file=sys.stderr)
                elif isinstance(exc, SpendGuardRefused):
                    print(f"ERROR: batch refused: {exc}", file=sys.stderr)
                else:
                    print(f"ERROR: batch failed: {exc}", file=sys.stderr)
                return 2
            print(
                f"submitted case={case_key} batch={bi + 1} experiment_id={resp.experiment_id} "
                f"runs={len(resp.simulation_ids)}"
            )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Senna study matrix runner")
    parser.add_argument("matrix", help="Matrix YAML/JSON path")
    parser.add_argument("--dry-run", action="store_true", help="Cost matrix (default when --execute omitted)")
    parser.add_argument("--execute", action="store_true", help="Execute through M5 batch gate")
    parser.add_argument("--study-label", default=None)
    parser.add_argument("--confirm-matrix-sha256", default=None)
    parser.add_argument(
        "--ledger",
        default=None,
        help="Spend ledger sqlite file (never used as app DB)",
    )
    parser.add_argument("--fx", type=float, default=None, help="Pinned FX for dry-run if ledger unset")
    parser.add_argument("--draws", default=None, help="Write inclusion draw audit JSON")
    parser.add_argument("--provider", choices=["lmstudio"], default=None)
    parser.add_argument("--skip-completed", action="store_true")
    args = parser.parse_args()
    if args.execute:
        return asyncio.run(_execute(args))
    return _dry_run(args)


if __name__ == "__main__":
    raise SystemExit(main())