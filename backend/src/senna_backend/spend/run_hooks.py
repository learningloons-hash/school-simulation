"""Wire spend guard into queue_simulation_run and background tasks."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException

from senna_backend.config import Settings
from senna_backend.db.repo import get_simulation_economics_summary, merge_simulation_config_snapshot
from senna_backend.spend.errors import SpendGuardHalt, SpendGuardRefused
from senna_backend.spend.meter import reset_run_spend_meter, set_run_spend_meter
from senna_backend.spend.guard import gate_single_run_or_refuse, spend_guard_active, spend_guard_dry_run_verdict
from senna_backend.spend.ledger import SpendLedger, default_ledger_path, usd_to_micro
from senna_backend.spend.meter import RunSpendMeter, finalize_run_spend_snapshot


def http_exception_for_refusal(exc: SpendGuardRefused) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": exc.code,
            "reasons": [{"code": r.code, "message": r.message} for r in exc.reasons],
            "verdict": exc.verdict,
        },
    )


def spend_guard_preflight_block(
    *,
    settings: Settings,
    paid: bool,
    study_label: str | None,
    preflight_estimate_usd: float,
    pricing_keys: list[str],
    spend_cap_sgd: float | None,
    spend_override_reason: str | None,
) -> dict[str, Any]:
    if not spend_guard_active(settings):
        return {
            "verdict": "inactive",
            "reasons": [],
            "request_reserve_usd": 0.0,
            "remaining_usd_before": None,
            "remaining_usd_after": None,
            "note": "ledger not present; guard not enforced",
        }
    return spend_guard_dry_run_verdict(
        paid=paid,
        study_label=study_label,
        preflight_estimate_usd=preflight_estimate_usd,
        pricing_keys=pricing_keys,
        spend_cap_sgd=spend_cap_sgd,
        spend_override_reason=spend_override_reason,
        settings=settings,
    )


def apply_queue_spend_gate(
    *,
    settings: Settings,
    paid: bool,
    study_label: str | None,
    preflight_estimate_usd: float,
    pricing_keys: list[str],
    spend_cap_sgd: float | None,
    spend_override_reason: str | None,
    run_arm: str,
    experiment_id: str | None,
    preassigned_simulation_id: str | None = None,
) -> tuple[dict[str, Any], str, str | None]:
    """Returns (spend_snapshot_partial, simulation_id, resolved_study_label)."""
    if not spend_guard_active(settings):
        import uuid

        return {}, preassigned_simulation_id or uuid.uuid4().hex, study_label
    try:
        spend_block, sim_id = gate_single_run_or_refuse(
            paid=paid,
            study_label=study_label,
            preflight_estimate_usd=preflight_estimate_usd,
            pricing_keys=pricing_keys,
            spend_cap_sgd=spend_cap_sgd,
            spend_override_reason=spend_override_reason,
            run_arm=run_arm,
            experiment_id=experiment_id,
            simulation_id=preassigned_simulation_id or uuid.uuid4().hex,
            settings=settings,
        )
    except SpendGuardRefused as exc:
        raise http_exception_for_refusal(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return spend_block, sim_id or uuid.uuid4().hex, study_label


def build_run_meter(
    *,
    settings: Settings,
    simulation_id: str,
    spend_block: dict[str, Any],
    study_label: str | None,
    experiment_id: str | None,
    run_arm: str,
) -> RunSpendMeter | None:
    if not spend_block:
        return None
    fx = spend_block.get("fx_sgd_per_usd")
    if fx is None:
        return None
    hard = spend_block.get("hard_stop_usd") or spend_block.get("reserved_usd") or 0.0
    ledger = SpendLedger(default_ledger_path(settings))
    return RunSpendMeter(
        ledger=ledger,
        simulation_id=simulation_id,
        study_label=study_label,
        experiment_id=experiment_id,
        run_arm=run_arm,
        hard_stop_usd_micro=usd_to_micro(float(hard)),
        fx_sgd_per_usd=float(fx),
    )


async def finalize_simulation_spend(
    *,
    sqlite_path: str,
    simulation_id: str,
    meter: RunSpendMeter | None,
    spend_block: dict[str, Any],
    economics_estimated_cost_usd: float,
    failure_reason: str | None = None,
) -> None:
    if meter is None or not spend_block:
        return
    meter.ledger.release_reservation(simulation_id, note="run_finalize")
    merged = finalize_run_spend_snapshot(
        meter,
        economics_estimated_cost_usd=economics_estimated_cost_usd,
        existing=spend_block,
    )
    if failure_reason and failure_reason.startswith("spend_guard_halt:"):
        merged = {**merged, "hard_stopped": True}
    await merge_simulation_config_snapshot(sqlite_path, simulation_id=simulation_id, updates={"spend": merged})


async def after_background_run_spend(
    *,
    sqlite_path: str,
    simulation_id: str,
    meter: RunSpendMeter | None,
    spend_block: dict[str, Any] | None,
    failure_reason: str | None = None,
) -> None:
    if not meter or not spend_block:
        return
    econ = await get_simulation_economics_summary(sqlite_path, simulation_id=simulation_id)
    est = float((econ or {}).get("estimated_cost_usd") or 0.0)
    await finalize_simulation_spend(
        sqlite_path=sqlite_path,
        simulation_id=simulation_id,
        meter=meter,
        spend_block=spend_block,
        economics_estimated_cost_usd=est,
        failure_reason=failure_reason,
    )