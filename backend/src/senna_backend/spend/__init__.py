"""M5 spend guard: study labels, ledger, gates, per-run meter."""

from senna_backend.spend.errors import SpendGuardHalt, SpendGuardRefused, SpendReason
from senna_backend.spend.guard import (
    evaluate_spend_guard,
    gate_batch_or_refuse,
    gate_single_run_or_refuse,
    is_run_paid,
    resolve_study_label,
    spend_guard_dry_run_verdict,
    validate_study_label_pattern,
)
from senna_backend.spend.ledger import SpendLedger, default_ledger_path, micro_to_usd, usd_to_micro
from senna_backend.spend.meter import RunSpendMeter, current_run_spend_meter, set_run_spend_meter

__all__ = [
    "SpendGuardHalt",
    "SpendGuardRefused",
    "SpendReason",
    "SpendLedger",
    "RunSpendMeter",
    "current_run_spend_meter",
    "set_run_spend_meter",
    "default_ledger_path",
    "micro_to_usd",
    "usd_to_micro",
    "evaluate_spend_guard",
    "gate_batch_or_refuse",
    "gate_single_run_or_refuse",
    "is_run_paid",
    "resolve_study_label",
    "spend_guard_dry_run_verdict",
    "validate_study_label_pattern",
]