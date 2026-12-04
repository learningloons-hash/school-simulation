"""Per-run spend meter (ContextVar) hooked from llm_complete."""

from __future__ import annotations

import asyncio
import os
import threading
from contextvars import ContextVar
from typing import Any

from senna_backend.simulation.economics import estimate_cost_usd, price_map_date_for_key, resolve_billing_provider_key
from senna_backend.spend.errors import SpendGuardHalt, SpendGuardRefused, SpendReason
from senna_backend.spend.ledger import (
    SpendLedger,
    ceil_micro_usd,
    default_ledger_path,
    floor_micro_usd_from_sgd,
    micro_to_usd,
    usd_to_micro,
)

# Conservative bound: at most one token per two characters (documented assumption, M5 §7.2).
INPUT_CHARS_PER_TOKEN = 2

_run_spend_meter: ContextVar["RunSpendMeter | None"] = ContextVar("run_spend_meter", default=None)


def current_run_spend_meter() -> "RunSpendMeter | None":
    return _run_spend_meter.get()


def set_run_spend_meter(meter: "RunSpendMeter | None") -> Any:
    return _run_spend_meter.set(meter)


def reset_run_spend_meter(token: Any) -> None:
    _run_spend_meter.reset(token)


class RunSpendMeter:
    def __init__(
        self,
        *,
        ledger: SpendLedger,
        simulation_id: str,
        study_label: str | None,
        experiment_id: str | None,
        run_arm: str,
        hard_stop_usd_micro: int,
        fx_sgd_per_usd: float,
    ) -> None:
        self.ledger = ledger
        self.simulation_id = simulation_id
        self.study_label = study_label
        self.experiment_id = experiment_id
        self.run_arm = run_arm
        self.hard_stop_usd_micro = hard_stop_usd_micro
        self.fx_sgd_per_usd = fx_sgd_per_usd
        self._lock = threading.Lock()
        self._in_flight_worst_micro = 0
        self.actual_usd_micro = 0
        self.usage_missing_calls = 0
        self.hard_stopped = False

    def _worst_case_micro(
        self,
        *,
        system_text: str,
        user_text: str,
        wire_max_tokens: int,
        pricing_key: str,
    ) -> int:
        from senna_backend.simulation.economics import _per_mtok_rates

        chars = len(system_text or "") + len(user_text or "")
        import math

        input_tokens = max(1, math.ceil(chars / INPUT_CHARS_PER_TOKEN))
        din, dout = _per_mtok_rates(pricing_key)
        input_usd = (input_tokens / 1_000_000.0) * din
        output_usd = (wire_max_tokens / 1_000_000.0) * dout
        return ceil_micro_usd(input_usd + output_usd)

    async def before_call(
        self,
        *,
        system_text: str,
        user_text: str,
        wire_max_tokens: int,
        pricing_key: str,
    ) -> None:
        worst = self._worst_case_micro(
            system_text=system_text,
            user_text=user_text,
            wire_max_tokens=wire_max_tokens,
            pricing_key=pricing_key,
        )
        with self._lock:
            projected = self.actual_usd_micro + self._in_flight_worst_micro + worst
            self._in_flight_worst_micro += worst
            if projected > self.hard_stop_usd_micro:
                self.hard_stopped = True
                raise SpendGuardHalt(
                    "spend_guard_halt: projected_worst_case="
                    f"{micro_to_usd(projected):.6f} hard_stop={micro_to_usd(self.hard_stop_usd_micro):.6f}"
                )

    async def after_call(
        self,
        *,
        system_text: str,
        user_text: str,
        wire_max_tokens: int,
        pricing_key: str,
        model_id: str,
        provider: str,
        call_site: str,
        input_tokens: int | None,
        output_tokens: int | None,
        worst_micro: int,
    ) -> None:
        flags: str | None = None
        if input_tokens is None or output_tokens is None:
            cost_micro = worst_micro
            flags = "usage_missing"
            self.usage_missing_calls += 1
        else:
            cost_usd = estimate_cost_usd(
                input_tokens=int(input_tokens),
                output_tokens=int(output_tokens),
                provider_key=pricing_key,
            )
            cost_micro = usd_to_micro(cost_usd)

        with self._lock:
            self._in_flight_worst_micro = max(0, self._in_flight_worst_micro - worst_micro)
            self.actual_usd_micro += cost_micro

        import sqlite3

        conn = sqlite3.connect(self.ledger.path)
        try:
            self.ledger.append_event(
                conn,
                kind="actual",
                study_label=self.study_label,
                simulation_id=self.simulation_id,
                experiment_id=self.experiment_id,
                run_arm=self.run_arm,
                provider=provider,
                pricing_key=pricing_key,
                model_id=model_id,
                call_site=call_site,
                price_map_date=price_map_date_for_key(pricing_key),
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                usd_micro=cost_micro,
                fx_used=self.fx_sgd_per_usd,
                flags=flags,
            )
            conn.commit()
        finally:
            conn.close()


def adhoc_paid_allowed() -> str | None:
    return os.environ.get("SENNA_SPEND_ADHOC_LABEL", "").strip() or None


class AdhocSpendMeter:
    """Meter paid ad-hoc LLM calls under ``SENNA_SPEND_ADHOC_LABEL`` (no mid-call hard stop)."""

    def __init__(
        self,
        *,
        ledger: SpendLedger,
        study_label: str,
        fx_sgd_per_usd: float,
    ) -> None:
        self.ledger = ledger
        self.study_label = study_label
        self.fx_sgd_per_usd = fx_sgd_per_usd

    def _worst_case_micro(
        self,
        *,
        system_text: str,
        user_text: str,
        wire_max_tokens: int,
        pricing_key: str,
    ) -> int:
        from senna_backend.simulation.economics import _per_mtok_rates

        chars = len(system_text or "") + len(user_text or "")
        import math

        input_tokens = max(1, math.ceil(chars / INPUT_CHARS_PER_TOKEN))
        din, dout = _per_mtok_rates(pricing_key)
        input_usd = (input_tokens / 1_000_000.0) * din
        output_usd = (wire_max_tokens / 1_000_000.0) * dout
        return ceil_micro_usd(input_usd + output_usd)

    def _remaining_budget_micro(self) -> int:
        totals = self.ledger.derived_totals()
        if not totals.get("initialized"):
            return 0
        remaining = int(totals.get("remaining_usd_micro") or 0)
        label_cap = self.ledger.get_label_cap_sgd(self.study_label)
        if label_cap is None:
            return remaining
        lt = totals.get("label_totals", {}).get(
            self.study_label, {"spent_usd": 0.0, "open_usd": 0.0}
        )
        label_used = usd_to_micro(float(lt["spent_usd"])) + usd_to_micro(float(lt["open_usd"]))
        label_cap_micro = floor_micro_usd_from_sgd(label_cap, self.fx_sgd_per_usd)
        return min(remaining, max(0, label_cap_micro - label_used))

    async def before_call(
        self,
        *,
        system_text: str,
        user_text: str,
        wire_max_tokens: int,
        pricing_key: str,
        **_kwargs: Any,
    ) -> None:
        worst = self._worst_case_micro(
            system_text=system_text,
            user_text=user_text,
            wire_max_tokens=wire_max_tokens,
            pricing_key=pricing_key,
        )
        remaining = self._remaining_budget_micro()
        if worst > remaining:
            raise SpendGuardRefused.from_verdict(
                {"allowed": False},
                [
                    SpendReason(
                        "cap_exceeded",
                        f"Ad-hoc call worst-case {micro_to_usd(worst):.6f} USD exceeds "
                        f"remaining budget {micro_to_usd(remaining):.6f} USD.",
                    )
                ],
            )

    async def after_call(
        self,
        *,
        system_text: str,
        user_text: str,
        wire_max_tokens: int,
        pricing_key: str,
        model_id: str,
        provider: str,
        call_site: str,
        input_tokens: int | None,
        output_tokens: int | None,
        worst_micro: int,
    ) -> None:
        flags: str | None = None
        if input_tokens is None or output_tokens is None:
            cost_micro = worst_micro
            flags = "usage_missing"
        else:
            cost_usd = estimate_cost_usd(
                input_tokens=int(input_tokens),
                output_tokens=int(output_tokens),
                provider_key=pricing_key,
            )
            cost_micro = usd_to_micro(cost_usd)

        import sqlite3

        conn = sqlite3.connect(self.ledger.path)
        try:
            self.ledger.append_event(
                conn,
                kind="actual",
                study_label=self.study_label,
                provider=provider,
                pricing_key=pricing_key,
                model_id=model_id,
                call_site=call_site,
                price_map_date=price_map_date_for_key(pricing_key),
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                usd_micro=cost_micro,
                fx_used=self.fx_sgd_per_usd,
                flags=flags,
            )
            conn.commit()
        finally:
            conn.close()


def refuse_adhoc_paid_call() -> None:
    from senna_backend.spend.errors import SpendGuardRefused, SpendReason

    raise SpendGuardRefused.from_verdict(
        {"allowed": False},
        [
            SpendReason(
                "adhoc_paid_call_refused",
                "Paid LLM call outside a run requires SENNA_SPEND_ADHOC_LABEL.",
            )
        ],
    )


def finalize_run_spend_snapshot(
    meter: RunSpendMeter,
    *,
    economics_estimated_cost_usd: float,
    existing: dict[str, Any],
) -> dict[str, Any]:
    actual_usd = micro_to_usd(meter.actual_usd_micro)
    actual_sgd = round(actual_usd * meter.fx_sgd_per_usd, 6)
    out = dict(existing)
    out.update(
        {
            "actual_usd": actual_usd,
            "actual_sgd": actual_sgd,
            "economics_estimated_cost_usd": economics_estimated_cost_usd,
            "ledger_minus_economics_usd": round(actual_usd - economics_estimated_cost_usd, 6),
            "hard_stopped": meter.hard_stopped,
            "usage_missing_calls": meter.usage_missing_calls,
        }
    )
    return out