"""Spend gates Q0–Q6 and orchestration helpers."""

from __future__ import annotations

import os
import re
from typing import Any

from senna_backend.config import Settings, get_settings
from senna_backend.simulation.economics import (
    PROVIDER_PRICE_MAP,
    price_map_date_for_key,
)
from senna_backend.spend.errors import SpendGuardRefused, SpendReason
from senna_backend.spend.ledger import (
    SpendLedger,
    default_ledger_path,
    floor_micro_usd_from_sgd,
    micro_to_usd,
)
from senna_backend.spend.reserve import gate_reserve_usd_micro, hard_stop_usd_micro

STUDY_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")


def validate_study_label_pattern(label: str) -> None:
    if not STUDY_LABEL_RE.match(label):
        raise ValueError(
            "study_label must match ^[a-z0-9][a-z0-9._-]{2,63}$"
        )


def resolve_study_label(request_label: str | None) -> str | None:
    if request_label and str(request_label).strip():
        return str(request_label).strip()
    env = os.environ.get("SENNA_STUDY_LABEL", "").strip()
    return env or None


def is_price_verified(pricing_key: str) -> bool:
    row = PROVIDER_PRICE_MAP.get(pricing_key) or {}
    return bool(row.get("verified"))


def is_run_paid(
    *,
    profile_resolution: Any,
    llm_provider: str,
    settings: Settings | None = None,
    openai_compatible_api_key: str = "",
) -> bool:
    """Paid if anthropic/openai-compatible with key or non-lmstudio pricing_key.

    ``llm_provider`` must be the resolved value (explicit request wins over profile;
    see ``resolve_run_llm_provider``). For ``lmstudio``, paid only when the
    resolved local OpenAI-compatible leg supplies an API key.
    """
    settings = settings or get_settings()
    provider = (llm_provider or "").strip().lower()
    if provider == "lmstudio":
        return bool(openai_compatible_api_key.strip())
    primary = profile_resolution.primary_profile
    pricing = (primary.pricing_key or "").strip().lower()
    if primary.api_key_env:
        return True
    if pricing and pricing != "lmstudio":
        return True
    if openai_compatible_api_key.strip():
        return True
    if provider in ("anthropic", "hybrid"):
        if provider == "anthropic":
            return bool(settings.anthropic_api_key.strip())
        frontier = profile_resolution.frontier_profile
        if frontier and frontier.api_key_env:
            return True
        if frontier and (frontier.pricing_key or "") != "lmstudio":
            return True
    return False


def collect_pricing_keys_for_run(profile_resolution: Any, llm_provider: str) -> list[str]:
    keys: list[str] = []
    primary = profile_resolution.primary_profile
    if primary.pricing_key:
        keys.append(str(primary.pricing_key))
    provider = (llm_provider or "").strip().lower()
    if provider == "hybrid" and profile_resolution.frontier_profile:
        fp = profile_resolution.frontier_profile
        if fp.pricing_key:
            keys.append(str(fp.pricing_key))
    # dedupe preserve order
    seen: set[str] = set()
    out: list[str] = []
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out or ["lmstudio"]


def _ledger(settings: Settings | None = None) -> SpendLedger:
    settings = settings or get_settings()
    return SpendLedger(default_ledger_path(settings))


def evaluate_spend_guard(
    *,
    paid: bool,
    study_label: str | None,
    preflight_estimate_usd: float,
    pricing_keys: list[str],
    spend_cap_sgd: float | None,
    spend_override_reason: str | None,
    run_arm: str,
    experiment_id: str | None,
    settings: Settings | None = None,
    ledger: SpendLedger | None = None,
) -> tuple[list[SpendReason], frozenset[str], dict[str, Any]]:
    """Return reasons, bypass codes for Q5/Q6/margin, and per-run reserve payload fields."""
    settings = settings or get_settings()
    ledger = ledger or _ledger(settings)
    reasons: list[SpendReason] = []
    bypass: set[str] = set()

    override_enabled = os.environ.get("SENNA_SPEND_OVERRIDE_ENABLED", "").strip() in (
        "1",
        "true",
        "yes",
    )
    if spend_override_reason and override_enabled:
        if spend_cap_sgd is not None:
            bypass.add("batch_cap_exceeded")
        bypass.add("label_cap_exceeded")
        bypass.add("margin_stop")
    elif spend_override_reason:
        pass  # ignored without env

    if not paid:
        return reasons, frozenset(bypass), {}

    ledger_ok = ledger.file_exists_initialized() and ledger.latest_budget() is not None
    budget = ledger.latest_budget() if ledger_ok else None
    if not ledger_ok:
        reasons.append(
            SpendReason("ledger_unavailable", "Spend ledger is missing or not initialised.")
        )
    elif budget is not None and budget.fx_sgd_per_usd is None:
        reasons.append(SpendReason("fx_not_pinned", "FX rate is not pinned on the spend ledger."))

    margin = float(budget.run_overrun_margin) if budget is not None else 1.0
    if "margin_stop" in bypass:
        margin = 0.0

    label = study_label
    if not label:
        reasons.append(
            SpendReason(
                "study_label_required",
                "Paid runs require study_label (or SENNA_STUDY_LABEL).",
            )
        )
    else:
        try:
            validate_study_label_pattern(label)
        except ValueError as e:
            raise ValueError(str(e)) from e
        if not ledger.label_registered(label):
            reasons.append(
                SpendReason(
                    "study_label_unregistered",
                    f"Study label {label!r} is not registered on the ledger.",
                )
            )

    for pk in pricing_keys:
        if pk == "lmstudio":
            continue
        if not is_price_verified(pk):
            reasons.append(
                SpendReason(
                    "price_unverified",
                    f"Pricing key {pk!r} is not verified for study-labelled runs.",
                )
            )

    if preflight_estimate_usd <= 0:
        reasons.append(
            SpendReason("estimate_missing", "Preflight estimated cost must be positive for paid runs.")
        )

    reserve_micro = gate_reserve_usd_micro(
        preflight_estimate_usd=preflight_estimate_usd,
        run_overrun_margin=margin,
    )
    hard_stop_micro = hard_stop_usd_micro(
        preflight_estimate_usd=preflight_estimate_usd,
        run_overrun_margin=margin,
        pricing_keys=pricing_keys,
    )
    fx = budget.fx_sgd_per_usd if budget is not None else None
    hard_stop_caps: list[int] = [hard_stop_micro]
    if spend_cap_sgd is not None and fx is not None and float(fx) > 0:
        hard_stop_caps.append(floor_micro_usd_from_sgd(float(spend_cap_sgd), float(fx)))
    if ledger_ok and fx is not None and float(fx) > 0:
        totals = ledger.derived_totals()
        if totals.get("initialized"):
            hard_stop_caps.append(int(totals["cap_usd_micro"]))
            hard_stop_caps.append(int(totals["abs_cap_usd_micro"]))
    hard_stop_micro = min(hard_stop_caps)
    if (
        spend_cap_sgd is not None
        and fx is not None
        and fx > 0
        and "batch_cap_exceeded" not in bypass
        and reserve_micro > floor_micro_usd_from_sgd(float(spend_cap_sgd), float(fx))
    ):
        reasons.append(
            SpendReason(
                "batch_cap_exceeded",
                f"Per-request cap S${float(spend_cap_sgd):.2f} is below "
                f"reserve {micro_to_usd(reserve_micro):.6f} USD.",
            )
        )

    hard_stop_usd = micro_to_usd(hard_stop_micro)
    reserved_usd = micro_to_usd(reserve_micro)
    run_payload = {
        "study_label": label,
        "run_arm": run_arm,
        "experiment_id": experiment_id,
        "reserve_usd_micro": reserve_micro,
        "hard_stop_usd_micro": hard_stop_micro,
        "preflight_estimate_usd": preflight_estimate_usd,
        "spend_cap_sgd": spend_cap_sgd,
        "price_keys": pricing_keys,
        "price_map_date": price_map_date_for_key(pricing_keys[0] if pricing_keys else "lmstudio"),
        "run_overrun_margin": margin,
        "hard_stop_usd": hard_stop_usd,
        "reserved_usd": reserved_usd,
    }
    return reasons, frozenset(bypass), run_payload


def spend_guard_dry_run_verdict(
    *,
    paid: bool,
    study_label: str | None,
    preflight_estimate_usd: float,
    pricing_keys: list[str],
    spend_cap_sgd: float | None,
    spend_override_reason: str | None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """No ledger writes."""
    settings = settings or get_settings()
    ledger = _ledger(settings)
    pre_reasons, bypass, run_payload = evaluate_spend_guard(
        paid=paid,
        study_label=study_label,
        preflight_estimate_usd=preflight_estimate_usd,
        pricing_keys=pricing_keys,
        spend_cap_sgd=spend_cap_sgd,
        spend_override_reason=spend_override_reason,
        run_arm="simulation",
        experiment_id=None,
        settings=settings,
        ledger=ledger,
    )
    reasons = list(pre_reasons)
    totals = ledger.derived_totals() if ledger.file_exists_initialized() else {"remaining_usd_micro": 0}
    reserve_micro = int(run_payload.get("reserve_usd_micro") or 0)
    remaining_before = int(totals.get("remaining_usd_micro") or 0)
    if not paid:
        return {
            "verdict": "allowed",
            "reasons": [],
            "request_reserve_usd": 0.0,
            "remaining_usd_before": micro_to_usd(remaining_before),
            "remaining_usd_after": micro_to_usd(remaining_before),
        }
    allowed = len(reasons) == 0
    # Cap checks without reserving
    if allowed and ledger.file_exists_initialized():
        budget = ledger.latest_budget()
        fx = budget.fx_sgd_per_usd if budget else None
        if fx and reserve_micro > 0:
            spent = int(totals.get("spent_usd_micro") or 0)
            open_m = int(totals.get("open_usd_micro") or 0)
            cap_m = int(totals.get("cap_usd_micro") or 0)
            abs_m = int(totals.get("abs_cap_usd_micro") or 0)
            if spent + open_m + reserve_micro > cap_m:
                reasons.append(SpendReason("cap_exceeded", "Effective cap would be exceeded."))
            if spent + open_m + reserve_micro > abs_m:
                reasons.append(
                    SpendReason("absolute_ceiling_exceeded", "Absolute ceiling would be exceeded.")
                )
            if spend_cap_sgd is not None and "batch_cap_exceeded" not in bypass:
                cap_micro = int((float(spend_cap_sgd) / fx) * 1_000_000 // 1)
                if reserve_micro > cap_micro:
                    reasons.append(SpendReason("batch_cap_exceeded", "Per-request cap exceeded."))
        allowed = len(reasons) == 0
    budget_obj = totals.get("budget")
    return {
        "verdict": "allowed" if allowed else "refused",
        "reasons": [{"code": r.code, "message": r.message} for r in reasons],
        "request_reserve_usd": micro_to_usd(reserve_micro),
        "remaining_usd_before": micro_to_usd(remaining_before),
        "remaining_usd_after": micro_to_usd(remaining_before - reserve_micro),
        "fx_sgd_per_usd": budget_obj.fx_sgd_per_usd if budget_obj else None,
        "cap_sgd_effective": totals.get("cap_sgd_effective"),
    }


def _refused_http_detail(refused: SpendGuardRefused) -> dict[str, Any]:
    return {
        "detail": {
            "code": refused.code,
            "reasons": [{"code": r.code, "message": r.message} for r in refused.reasons],
            "verdict": refused.verdict,
        }
    }


def gate_single_run_or_refuse(
    *,
    paid: bool,
    study_label: str | None,
    preflight_estimate_usd: float,
    pricing_keys: list[str],
    spend_cap_sgd: float | None,
    spend_override_reason: str | None,
    run_arm: str,
    experiment_id: str | None,
    simulation_id: str | None = None,
    settings: Settings | None = None,
) -> tuple[dict[str, Any], str | None]:
    """
    Gate one run. Free runs log exempt_free. Paid runs reserve atomically.
    Returns (spend_snapshot_partial, simulation_id for run).
    """
    settings = settings or get_settings()
    ledger = _ledger(settings)

    if not paid:
        ledger.init_schema() if not ledger.file_exists_initialized() else None
        if ledger.file_exists_initialized():
            conn_path = ledger.path
            import sqlite3

            conn = sqlite3.connect(conn_path)
            try:
                ledger.append_event(conn, kind="exempt_free", run_arm=run_arm, usd_micro=0)
                conn.commit()
            finally:
                conn.close()
        return {}, simulation_id

    pre_reasons, bypass, run_payload = evaluate_spend_guard(
        paid=True,
        study_label=study_label,
        preflight_estimate_usd=preflight_estimate_usd,
        pricing_keys=pricing_keys,
        spend_cap_sgd=spend_cap_sgd,
        spend_override_reason=spend_override_reason,
        run_arm=run_arm,
        experiment_id=experiment_id,
        settings=settings,
        ledger=ledger,
    )
    run_payload["simulation_id"] = simulation_id
    run_payload["_precheck_reasons"] = [
        {"code": r.code, "message": r.message} for r in pre_reasons
    ]

    ok, verdict, reasons = ledger.try_reserve_batch(runs=[run_payload], bypass_codes=bypass)
    if not ok:
        raise SpendGuardRefused.from_verdict(
            verdict,
            [SpendReason(r["code"], r["message"]) for r in reasons],
        )

    override_enabled = os.environ.get("SENNA_SPEND_OVERRIDE_ENABLED", "").strip() in (
        "1",
        "true",
        "yes",
    )
    if spend_override_reason and override_enabled and bypass:
        import sqlite3

        conn = sqlite3.connect(ledger.path)
        try:
            note = (
                f"{spend_override_reason[:300]} bypassed="
                f"{','.join(sorted(bypass))}"
            )[:500]
            ledger.append_event(
                conn,
                kind="override",
                study_label=study_label,
                note=note,
            )
            conn.commit()
        finally:
            conn.close()

    assigned = simulation_id
    for sid in verdict.get("reserve_event_ids", {}):
        assigned = sid
        break

    fx = verdict.get("fx_sgd_per_usd")
    spend_block = {
        "study_label": study_label,
        "preflight_estimate_usd": preflight_estimate_usd,
        "run_overrun_margin": run_payload.get("run_overrun_margin"),
        "reserved_usd": run_payload.get("reserved_usd"),
        "hard_stop_usd": run_payload.get("hard_stop_usd"),
        "price_keys": pricing_keys,
        "price_map_date": run_payload.get("price_map_date"),
        "fx_sgd_per_usd": fx,
        "batch_id": experiment_id,
        "override": (
            {"reason": spend_override_reason, "bypassed": sorted(bypass)}
            if spend_override_reason and override_enabled and bypass
            else None
        ),
        "ledger_event_ids": {
            "reserve": verdict["reserve_event_ids"].get(assigned or "", ""),
        },
    }
    return spend_block, assigned


def gate_batch_or_refuse(
    *,
    run_specs: list[dict[str, Any]],
    spend_override_reason: str | None,
    settings: Settings | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Batch gate before create_experiment. Each spec has same fields as single run."""
    settings = settings or get_settings()
    ledger = _ledger(settings)
    payloads: list[dict[str, Any]] = []
    all_pre: list[SpendReason] = []
    batch_bypass: set[str] = set()
    any_paid = False
    batch_label: str | None = None
    for spec in run_specs:
        paid = bool(spec["paid"])
        if paid:
            any_paid = True
        pre, bypass, run_payload = evaluate_spend_guard(
            paid=paid,
            study_label=spec.get("study_label"),
            preflight_estimate_usd=float(spec["preflight_estimate_usd"]),
            pricing_keys=list(spec["pricing_keys"]),
            spend_cap_sgd=spec.get("spend_cap_sgd"),
            spend_override_reason=spend_override_reason,
            run_arm=str(spec.get("run_arm") or "simulation"),
            experiment_id=spec.get("experiment_id"),
            settings=settings,
            ledger=ledger,
        )
        all_pre.extend(pre)
        batch_bypass |= set(bypass)
        if not paid:
            continue
        batch_label = batch_label or run_payload.get("study_label") or spec.get("study_label")
        run_payload["simulation_id"] = spec.get("simulation_id")
        run_payload["_precheck_reasons"] = [{"code": r.code, "message": r.message} for r in pre]
        payloads.append(run_payload)
    bypass = frozenset(batch_bypass)

    if not any_paid:
        for spec in run_specs:
            if not spec["paid"]:
                gate_single_run_or_refuse(
                    paid=False,
                    study_label=spec.get("study_label"),
                    preflight_estimate_usd=0.0,
                    pricing_keys=["lmstudio"],
                    spend_cap_sgd=None,
                    spend_override_reason=None,
                    run_arm=str(spec.get("run_arm") or "simulation"),
                    experiment_id=spec.get("experiment_id"),
                    settings=settings,
                )
        return {}, []

    ok, verdict, reasons = ledger.try_reserve_batch(runs=payloads, bypass_codes=bypass)
    if not ok:
        raise SpendGuardRefused.from_verdict(
            verdict,
            [SpendReason(r["code"], r["message"]) for r in reasons],
        )
    override_enabled = os.environ.get("SENNA_SPEND_OVERRIDE_ENABLED", "").strip() in (
        "1",
        "true",
        "yes",
    )
    if spend_override_reason and override_enabled and bypass:
        import sqlite3

        conn = sqlite3.connect(ledger.path)
        try:
            note = (
                f"{spend_override_reason[:300]} bypassed="
                f"{','.join(sorted(bypass))}"
            )[:500]
            ledger.append_event(
                conn,
                kind="override",
                study_label=batch_label,
                note=note,
            )
            conn.commit()
        finally:
            conn.close()
    sim_ids = list(verdict.get("reserve_event_ids", {}).keys())
    return verdict, sim_ids