"""Isolate tests from backend/.env and provider env vars (M5 test handoff §5).

Settings() must not read ``backend/.env`` (on Roach it selects the Anthropic provider and a
real key). Provider / spend env vars are removed for every test; tests that need one set it
themselves with ``monkeypatch.setenv`` (which runs after this autouse fixture). The spend
ledger path points at a per-test temp file, so no test touches a real ledger.
"""

import pytest

from senna_backend.config import Settings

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


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch, tmp_path):
    monkeypatch.setitem(Settings.model_config, "env_file", None)  # Settings() will not read backend/.env
    for k in _ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SENNA_SPEND_LEDGER_PATH", str(tmp_path / "spend_ledger.sqlite"))
