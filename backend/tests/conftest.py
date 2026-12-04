"""Test-suite isolation and legacy spend-guard harness.

1. ``_isolate_env`` (all tests, M5 test handoff §5): Settings() must not read ``backend/.env``
   (on Roach it selects the Anthropic provider and a real key). Provider / spend env vars are
   removed for every test; tests that need one set it themselves with ``monkeypatch.setenv``
   (which runs after this autouse fixture). The spend ledger path points at a per-test temp
   file, so no test touches a real ledger.

2. ``_legacy_spend_guard`` (only tests whose module name does NOT start with ``test_m5_``,
   M5 test handoff 2 §2): the spend guard fails closed for paid providers with no ledger or
   study label. Pre-M5 tests drive paid-provider paths through fakes (no network) and predate
   the guard; their intent is the paid-path behaviour, not spend gating. For them we set up a
   realistic, satisfied guard through the public surfaces only:
     - ``SpendLedger.init_schema()`` on the per-test temp ledger (default budget rows);
     - FX pinned and a test study label registered via the ledger CLI's own ``main()``
       (``scripts/spend_ledger.py set-fx`` / ``register-label``), as an operator would;
     - ``SENNA_SPEND_ADHOC_LABEL`` (ad-hoc paid calls outside a run, e.g. interviews, direct
       ``llm_complete``) and ``SENNA_STUDY_LABEL`` (server-side default study label for paid
       runs whose request carries no ``study_label``) both set to that label.
   No product code is patched. ``test_m5_*`` modules never get this fixture, so every M5
   test still sees the bare fail-closed state and builds its own ledger.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
from pathlib import Path

import pytest

from senna_backend.config import Settings
from senna_backend.spend.ledger import SpendLedger

_ENV = (
    "LLM_PROVIDER",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_THINKING_TYPE",
    "ANTHROPIC_EFFORT",
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
    "ANTHROPIC_INPUT_PRICE_PER_MTOK",
    "ANTHROPIC_OUTPUT_PRICE_PER_MTOK",
    "SENNA_STUDY_LABEL",
    "SENNA_SPEND_ADHOC_LABEL",
    "SENNA_SPEND_OVERRIDE_ENABLED",
)

LEGACY_TEST_LABEL = "legacy-tests.fake-paid"
LEGACY_TEST_FX = "1.28"

_SPEND_CLI = Path(__file__).resolve().parents[2] / "scripts" / "spend_ledger.py"
_cli_main = None


def _spend_cli(*args: str) -> None:
    """Run ``scripts/spend_ledger.py`` main() in process; fail the test setup on non-zero."""
    global _cli_main
    if _cli_main is None:
        spec = importlib.util.spec_from_file_location("conftest_spend_ledger_cli", _SPEND_CLI)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        _cli_main = mod.main
    out, err = io.StringIO(), io.StringIO()
    old = sys.argv
    sys.argv = ["spend_ledger.py", *args]
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = int(_cli_main())
    finally:
        sys.argv = old
    assert code == 0, (args, out.getvalue(), err.getvalue())


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch, tmp_path):
    monkeypatch.setitem(Settings.model_config, "env_file", None)  # Settings() will not read backend/.env
    for k in _ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SENNA_SPEND_LEDGER_PATH", str(tmp_path / "spend_ledger.sqlite"))


@pytest.fixture(autouse=True)
def _legacy_spend_guard(request, _isolate_env, monkeypatch, tmp_path):
    module = getattr(request, "module", None)
    name = (getattr(module, "__name__", "") or "").rsplit(".", 1)[-1]
    if name.startswith("test_m5_"):
        yield
        return
    ledger_path = str(tmp_path / "spend_ledger.sqlite")
    SpendLedger(ledger_path).init_schema(changed_by="conftest", reason="legacy test harness")
    _spend_cli("--ledger", ledger_path, "set-fx", "--rate", LEGACY_TEST_FX, "--note", "legacy test pin")
    _spend_cli(
        "--ledger",
        ledger_path,
        "register-label",
        "--label",
        LEGACY_TEST_LABEL,
        "--kind",
        "rehearsal",
        "--purpose",
        "pre-M5 tests driving paid paths through fakes",
    )
    monkeypatch.setenv("SENNA_SPEND_ADHOC_LABEL", LEGACY_TEST_LABEL)
    monkeypatch.setenv("SENNA_STUDY_LABEL", LEGACY_TEST_LABEL)
    # Only ``anthropic_sonnet_5_5`` carries ``verified: True`` in PROVIDER_PRICE_MAP, but legacy
    # tests drive Haiku / generic-anthropic / openai fakes. Treat every price row as verified for
    # gate Q (price_unverified) only; the price values, exports and API payloads are untouched.
    monkeypatch.setattr("senna_backend.spend.guard.is_price_verified", lambda _pk: True)
    yield
