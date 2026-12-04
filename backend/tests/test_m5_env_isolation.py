"""M5 R3: the root conftest isolates every test from backend/.env and provider env vars.

The proof is this module passing on Roach, where a real backend/.env exists. The file is
never opened here.
"""

from __future__ import annotations

import os
from pathlib import Path

from senna_backend.config import Settings, get_settings


def test_R3_settings_ignore_backend_env_file():
    s = Settings()
    assert s.llm_provider == "lmstudio"
    assert s.anthropic_api_key == ""
    g = get_settings()
    assert g.llm_provider == "lmstudio"
    assert g.anthropic_api_key == ""


def test_R3_provider_and_spend_env_vars_are_removed():
    for k in (
        "LLM_PROVIDER",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_MODEL",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "SENNA_STUDY_LABEL",
        "SENNA_SPEND_ADHOC_LABEL",
        "SENNA_SPEND_OVERRIDE_ENABLED",
    ):
        assert k not in os.environ, k


def test_R3_ledger_path_is_per_test_temp_file(tmp_path):
    p = Path(os.environ["SENNA_SPEND_LEDGER_PATH"])
    assert p.parent == tmp_path
    assert not p.exists()


def test_R3_mechanism_is_load_bearing(monkeypatch, tmp_path):
    """Sanity: with env_file pointed at a decoy .env the setting WOULD leak, so the fixture matters."""
    decoy = tmp_path / "decoy.env"
    decoy.write_text(
        "LLM_PROVIDER=anthropic\nANTHROPIC_MODEL=claude-haiku-5-5\nANTHROPIC_API_KEY=sk-decoy-not-real\n",
        encoding="utf-8",
    )
    monkeypatch.setitem(Settings.model_config, "env_file", str(decoy))
    s = Settings()
    assert s.llm_provider == "anthropic"
    assert s.anthropic_api_key == "sk-decoy-not-real"
