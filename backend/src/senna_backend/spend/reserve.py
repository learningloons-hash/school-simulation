"""Reserve / hard-stop USD (M5 D3a + budget margin)."""

from __future__ import annotations

from senna_backend.llm.anthropic_request import (
    SONNET_55_MAX_TOKENS_SINGLE_AUTHOR_ROUND,
)
from senna_backend.simulation.economics import estimate_cost_usd
from senna_backend.spend.ledger import ceil_micro_usd, micro_to_usd

# Conservative input upper bound for gate-time worst-case call (M5 §7.2; preflight uses 2500/turn).
_RESERVE_INPUT_UPPER_TOKENS = 2500


def worst_case_single_call_usd(pricing_keys: list[str]) -> float:
    """One worst-case LLM call at the highest Sonnet wire max_tokens floor."""
    pk = "anthropic_sonnet_5_5"
    for k in pricing_keys:
        if k and k != "lmstudio":
            pk = k
            break
    wire_max = SONNET_55_MAX_TOKENS_SINGLE_AUTHOR_ROUND
    return estimate_cost_usd(
        input_tokens=_RESERVE_INPUT_UPPER_TOKENS,
        output_tokens=wire_max,
        provider_key=pk,
    )


def gate_reserve_usd_micro(*, preflight_estimate_usd: float, run_overrun_margin: float) -> int:
    """Ledger reservation at gate time: ceil(estimate × (1 + margin)) in micro-USD."""
    est = float(preflight_estimate_usd)
    return ceil_micro_usd(est * (1.0 + float(run_overrun_margin)))


def hard_stop_usd_micro(
    *,
    preflight_estimate_usd: float,
    run_overrun_margin: float,
    pricing_keys: list[str],
) -> int:
    """
    D3a mid-run hard stop: max(gate reserve, estimate + one worst-case call), rounded up.
    """
    est = float(preflight_estimate_usd)
    gate_usd = micro_to_usd(gate_reserve_usd_micro(preflight_estimate_usd=est, run_overrun_margin=run_overrun_margin))
    worst_part = est + worst_case_single_call_usd(pricing_keys)
    return ceil_micro_usd(max(gate_usd, worst_part))


def reserve_usd_micro(
    *,
    preflight_estimate_usd: float,
    run_overrun_margin: float,
    pricing_keys: list[str],
) -> int:
    """Alias for gate-time ledger reserve."""
    return gate_reserve_usd_micro(
        preflight_estimate_usd=preflight_estimate_usd,
        run_overrun_margin=run_overrun_margin,
    )


def reserve_usd(*args, **kwargs) -> float:
    return micro_to_usd(reserve_usd_micro(*args, **kwargs))