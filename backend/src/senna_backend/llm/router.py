import logging
import os
from dataclasses import dataclass
from typing import Any, Literal

from senna_backend.config import Settings, get_settings
from senna_backend.llm.anthropic_request import (
    resolve_wire_anthropic_thinking_effort,
    sonnet_55_effective_max_tokens,
)
from senna_backend.llm import claude_client
from senna_backend.llm.llm_request_log import resolve_llm_request_logger
from senna_backend.llm import openai_compatible_client as oai_client
from senna_backend.llm.routing_policies import (
    resolve_effective_provider as _resolve_effective_provider_for_policy,
    routing_policy_from_mode,
)

logger = logging.getLogger(__name__)

LLMProvider = Literal["lmstudio", "anthropic"]

_BASELINE_STOP_REASON_CALL_SITES = frozenset({"single_author_round"})


@dataclass(frozen=True)
class LLMCompletion:
    """Chat completion text plus optional token usage (Iteration 29)."""

    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    stop_reason: str | None = None
    wire_max_tokens: int | None = None


async def chat_completion_openai_compatible(
    **kwargs: Any,
) -> tuple[str, int | None, int | None] | tuple[str, int | None, int | None, str | None]:
    """Re-exported on ``router`` so tests can patch LM Studio completions (live: 4-tuple with stop)."""
    return await oai_client.chat_completion_openai_compatible_with_stop_reason(**kwargs)


def resolve_effective_provider(
    *,
    routing_mode: str = "",
    routing_policy: str | None = None,
    round_number: int,
    turn_index: int,
) -> LLMProvider:
    """
    Map routing mode or explicit policy to the provider for this turn.

    Prefer ``routing_policy`` when set; otherwise derive from legacy ``routing_mode``
    (``lmstudio`` | ``anthropic`` | ``hybrid``).
    """
    policy = routing_policy if routing_policy is not None else routing_policy_from_mode(routing_mode)
    return _resolve_effective_provider_for_policy(
        routing_policy=policy,
        round_number=round_number,
        turn_index=turn_index,
    )


def effective_model_id(
    *,
    provider: LLMProvider,
    lmstudio_model: str,
    anthropic_model: str,
) -> str:
    """Model string used for the given provider (thesis / export traceability)."""
    if provider == "anthropic":
        m = (anthropic_model or "").strip()
        return m if m else "anthropic"
    m = (lmstudio_model or "").strip()
    return m if m else "lmstudio"


def _paid_call(
    *,
    provider: LLMProvider,
    anthropic_api_key: str,
    openai_compatible_api_key: str,
) -> bool:
    if provider == "anthropic" and anthropic_api_key.strip():
        return True
    return bool(openai_compatible_api_key.strip())


def _resolve_pricing_key(
    provider: LLMProvider,
    *,
    anthropic_model: str,
    paid: bool,
    lmstudio_base_url: str = "",
    openai_compatible_api_key: str = "",
) -> str:
    if not paid:
        return "lmstudio"
    if provider == "anthropic":
        from senna_backend.llm.model_profiles import resolve_anthropic_pricing_key

        return resolve_anthropic_pricing_key(anthropic_model)
    base = (lmstudio_base_url or "").lower()
    if "openrouter" in base:
        return "openrouter"
    if openai_compatible_api_key.strip():
        return "openai"
    return "openai"


async def llm_complete(
    *,
    provider: LLMProvider,
    messages: list[dict[str, Any]],
    temperature: float,
    max_tokens: int,
    lmstudio_base_url: str,
    lmstudio_model: str,
    anthropic_api_key: str,
    anthropic_model: str,
    openai_compatible_api_key: str = "",
    anthropic_thinking: dict[str, Any] | None = None,
    anthropic_effort: str | None = None,
    anthropic_random_seed: int | None = None,
    llm_request_logger: Any | None = None,
    llm_request_context: dict[str, Any] | None = None,
    settings: Settings | None = None,
    llm_call_site: str = "llm_complete",
) -> LLMCompletion:
    """
    Dispatch chat completion by provider. Expects OpenAI-style messages with
    roles `system` and `user` (single pair).

    Anthropic Sonnet 5.5: thinking and effort are resolved here (or in
    ``claude_client``) so ad-hoc call sites cannot omit them.
    """
    settings = settings or get_settings()
    request_logger = resolve_llm_request_logger(run_logger=llm_request_logger, settings=settings)

    system_text = ""
    user_text = ""
    for m in messages:
        role = m.get("role")
        content = m.get("content")
        if not isinstance(content, str):
            content = str(content)
        if role == "system":
            system_text = content
        elif role == "user":
            user_text = content

    ctx = dict(llm_request_context or {})
    ctx.setdefault("call_site", llm_call_site)

    wire_max = max_tokens
    wire_thinking: dict[str, Any] | None = None
    wire_effort: str | None = None
    wire_seed: int | None = None
    if provider == "anthropic":
        if not anthropic_api_key.strip():
            raise ValueError("anthropic_api_key is empty; set ANTHROPIC_API_KEY or choose llm_provider=lmstudio")
        wire_thinking, wire_effort, wire_seed = resolve_wire_anthropic_thinking_effort(
            model_id=anthropic_model,
            settings=settings,
            anthropic_thinking=anthropic_thinking,
            anthropic_effort=anthropic_effort,
            random_seed=anthropic_random_seed,
        )
        wire_max = sonnet_55_effective_max_tokens(anthropic_model, max_tokens, llm_call_site)

    paid = _paid_call(
        provider=provider,
        anthropic_api_key=anthropic_api_key,
        openai_compatible_api_key=openai_compatible_api_key,
    )
    from senna_backend.spend.errors import SpendGuardRefused, SpendReason
    from senna_backend.spend.ledger import SpendLedger, default_ledger_path
    from senna_backend.spend.meter import (
        AdhocSpendMeter,
        adhoc_paid_allowed,
        current_run_spend_meter,
        refuse_adhoc_paid_call,
    )

    meter = current_run_spend_meter()
    adhoc_meter: AdhocSpendMeter | None = None
    if paid and meter is None:
        ledger = SpendLedger(default_ledger_path(settings))
        guard_enforced = ledger.file_exists_initialized() or bool(
            os.environ.get("SENNA_SPEND_LEDGER_PATH", "").strip()
        )
        adhoc_label = adhoc_paid_allowed()
        if guard_enforced and not adhoc_label:
            refuse_adhoc_paid_call()
        if not guard_enforced:
            adhoc_label = None
        if adhoc_label:
            adhoc_reasons: list[SpendReason] = []
            if not ledger.file_exists_initialized():
                adhoc_reasons.append(
                    SpendReason("ledger_unavailable", "Spend ledger is missing or not initialised.")
                )
            elif not ledger.label_registered(adhoc_label):
                adhoc_reasons.append(
                    SpendReason(
                        "study_label_unregistered",
                        f"Study label {adhoc_label!r} is not registered on the ledger.",
                    )
                )
            else:
                budget = ledger.latest_budget()
                if budget is None or budget.fx_sgd_per_usd is None:
                    adhoc_reasons.append(
                        SpendReason("fx_not_pinned", "FX rate is not pinned on the spend ledger.")
                    )
            if adhoc_reasons:
                raise SpendGuardRefused.from_verdict({"allowed": False}, adhoc_reasons)
            budget = ledger.latest_budget()
            assert budget is not None and budget.fx_sgd_per_usd is not None
            adhoc_meter = AdhocSpendMeter(
                ledger=ledger,
                study_label=adhoc_label,
                fx_sgd_per_usd=float(budget.fx_sgd_per_usd),
            )

    pricing_key = _resolve_pricing_key(
        provider,
        anthropic_model=anthropic_model,
        paid=paid,
        lmstudio_base_url=lmstudio_base_url,
        openai_compatible_api_key=openai_compatible_api_key,
    )
    model_id = anthropic_model if provider == "anthropic" else lmstudio_model
    from senna_backend.spend.meter import RunSpendMeter

    active_meter = meter if meter is not None else adhoc_meter
    worst_micro = 0
    if paid and meter is not None:
        worst_micro = meter._worst_case_micro(
            system_text=system_text,
            user_text=user_text,
            wire_max_tokens=wire_max,
            pricing_key=pricing_key,
        )
        await meter.before_call(
            system_text=system_text,
            user_text=user_text,
            wire_max_tokens=wire_max,
            pricing_key=pricing_key,
        )
    elif paid and adhoc_meter is not None:
        probe = RunSpendMeter(
            ledger=adhoc_meter.ledger,
            simulation_id="__adhoc__",
            study_label=adhoc_meter.study_label,
            experiment_id=None,
            run_arm="adhoc",
            hard_stop_usd_micro=1,
            fx_sgd_per_usd=adhoc_meter.fx_sgd_per_usd,
        )
        worst_micro = probe._worst_case_micro(
            system_text=system_text,
            user_text=user_text,
            wire_max_tokens=wire_max,
            pricing_key=pricing_key,
        )
        await adhoc_meter.before_call(
            system_text=system_text,
            user_text=user_text,
            wire_max_tokens=wire_max,
            pricing_key=pricing_key,
        )

    if provider == "anthropic":
        if llm_call_site in _BASELINE_STOP_REASON_CALL_SITES:
            t, inp, out, stop_reason = await claude_client.chat_completion_anthropic_with_stop_reason(
                api_key=anthropic_api_key,
                model=anthropic_model,
                system_prompt=system_text,
                user_prompt=user_text,
                temperature=temperature,
                max_tokens=wire_max,
                thinking=wire_thinking,
                effort=wire_effort,
                random_seed=wire_seed,
                llm_request_logger=request_logger,
                llm_request_context=ctx,
                settings=settings,
            )
        else:
            t, inp, out = await claude_client.chat_completion_anthropic(
                api_key=anthropic_api_key,
                model=anthropic_model,
                system_prompt=system_text,
                user_prompt=user_text,
                temperature=temperature,
                max_tokens=wire_max,
                thinking=wire_thinking,
                effort=wire_effort,
                random_seed=wire_seed,
                llm_request_logger=request_logger,
                llm_request_context=ctx,
                settings=settings,
            )
            stop_reason = None
    else:
        request_logger.append(
            provider=provider,
            model_id=lmstudio_model,
            thinking=None,
            effort=None,
            max_tokens=max_tokens,
            temperature=temperature,
            seed=None,
            extra=ctx,
        )
        raw = await chat_completion_openai_compatible(
            base_url=lmstudio_base_url,
            model=lmstudio_model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            api_key=openai_compatible_api_key or None,
        )
        if isinstance(raw, tuple) and len(raw) == 4:
            t, inp, out, stop_reason = raw
        else:
            t, inp, out = raw  # type: ignore[misc]
            stop_reason = None
            if llm_call_site in _BASELINE_STOP_REASON_CALL_SITES:
                stop_reason = "unknown"
                logger.warning(
                    "OpenAI-compatible chat completion returned 3-tuple without stop_reason "
                    "(call_site=%s); treating stop_reason as 'unknown' for baseline truncation checks",
                    llm_call_site,
                )

    completion = LLMCompletion(
        text=t,
        input_tokens=inp,
        output_tokens=out,
        stop_reason=stop_reason,
        wire_max_tokens=wire_max,
    )

    if paid and active_meter is not None:
        await active_meter.after_call(
            system_text=system_text,
            user_text=user_text,
            wire_max_tokens=wire_max,
            pricing_key=pricing_key,
            model_id=model_id,
            provider=provider,
            call_site=llm_call_site,
            input_tokens=inp,
            output_tokens=out,
            worst_micro=worst_micro,
        )

    return completion