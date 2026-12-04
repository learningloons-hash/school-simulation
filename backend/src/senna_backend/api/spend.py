"""Read-only spend ledger HTTP routes (M5)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from senna_backend.config import get_settings
from senna_backend.spend.ledger import SpendLedger, default_ledger_path, micro_to_usd

router = APIRouter(prefix="/spend", tags=["spend"])


def _ledger() -> SpendLedger:
    settings = get_settings()
    return SpendLedger(default_ledger_path(settings))


@router.get("/status")
async def spend_status() -> dict[str, Any]:
    ledger = _ledger()
    if not ledger.file_exists_initialized():
        raise HTTPException(status_code=503, detail="Spend ledger unavailable")
    totals = ledger.derived_totals()
    budget = totals.get("budget")
    fx = budget.fx_sgd_per_usd if budget else None

    def sgd(usd: float | None) -> float | None:
        if usd is None or fx is None:
            return None
        return round(float(usd) * float(fx), 6)

    return {
        "fx_sgd_per_usd": fx,
        "cap_usd_effective": totals.get("cap_usd"),
        "cap_sgd_effective": totals.get("cap_sgd_effective"),
        "abs_cap_usd": totals.get("abs_cap_usd"),
        "abs_cap_sgd": 2100.0,
        "spent_usd": totals.get("spent_usd"),
        "spent_sgd": sgd(totals.get("spent_usd")),
        "open_usd": totals.get("open_usd"),
        "open_sgd": sgd(totals.get("open_usd")),
        "remaining_usd": totals.get("remaining_usd"),
        "remaining_sgd": sgd(totals.get("remaining_usd")),
        "labels": totals.get("label_totals") or {},
        "run_overrun_margin": budget.run_overrun_margin if budget else None,
    }


@router.get("/ledger")
async def spend_ledger_summary(study_label: str = Query(..., min_length=3, max_length=64)) -> dict[str, Any]:
    ledger = _ledger()
    if not ledger.file_exists_initialized():
        raise HTTPException(status_code=503, detail="Spend ledger unavailable")
    if not ledger.label_registered(study_label):
        raise HTTPException(status_code=404, detail="Unknown study_label")
    totals = ledger.derived_totals()
    label_row = (totals.get("label_totals") or {}).get(study_label, {})
    return {
        "study_label": study_label,
        "event_count": ledger.event_count_for_label(study_label),
        "spent_usd": label_row.get("spent_usd", 0.0),
        "open_usd": label_row.get("open_usd", 0.0),
    }