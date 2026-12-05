"""Senna backend settings.

**Model defaults & API keys (one place):** see ``backend/.env.example``.
Profiles in ``llm/model_profiles.py`` read these fields; they do not hard-code model ids.
"""

from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_ENV_FILE = _BACKEND_DIR / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE) if _ENV_FILE.is_file() else None,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Network
    host: str = "127.0.0.1"
    port: int = 8100
    cors_origins: list[str] = ["*"]

    # ── Model defaults (override via env; documented in backend/.env.example) ──
    # | Profile (UI)              | Model id (default)              | API key env        |
    # |---------------------------|---------------------------------|--------------------|
    # | local_lmstudio_default    | google/gemma-4-26b-a4b          | (none — LM Studio) |
    # | anthropic_default (Claude)| claude-haiku-5-5                  | ANTHROPIC_API_KEY  |
    # | openai_default            | gpt-4o-mini                     | OPENAI_API_KEY     |
    # | openrouter_default        | openai/gpt-4o-mini              | OPENROUTER_API_KEY |
    # Hybrid runs: frontier = anthropic row, other LLM turns = lmstudio row.

    lmstudio_base_url: str = "http://127.0.0.1:1234/v1"
    lmstudio_model: str = "google/gemma-4-26b-a4b"
    llm_temperature: float = 0.0
    llm_max_tokens: int = 1024
    llm_provider: str = "lmstudio"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-haiku-5-5"
    # Sonnet 5.5 study pin (used when model id or anthropic_sonnet_5_5 profile is selected).
    anthropic_thinking_type: str = ""
    anthropic_effort: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    openai_api_key_env: str = "OPENAI_API_KEY"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "openai/gpt-4o-mini"
    openrouter_api_key_env: str = "OPENROUTER_API_KEY"

    # DB (resolved in get_settings when SQLITE_PATH is unset — see legacy fallback there)
    sqlite_path: str = "./data/senna.sqlite"

    # Simulation defaults
    working_memory_last_k: int = 2
    prompt_version: str = "v1"
    # Per peer snippet when building cross-agent prompts (reasoning models can emit huge raw_response).
    peer_context_max_chars: int = 1200

    # RAG scaffold (Iteration 5): embeddings via LM Studio /v1/embeddings; effective if server or scenario enables.
    rag_enabled: bool = False
    # If empty, falls back to lmstudio_model for embedding calls.
    embedding_model: str = ""
    rag_top_k: int = 4
    rag_chunk_size: int = 400
    rag_chunk_overlap: int = 80
    rag_max_inject_chars: int = 2400

    # Iteration 6: reserved flag for future second-pass state audit (no LLM behavior when False).
    state_audit_enabled: bool = False

    # Iteration 19: max concurrent LLM calls within a single round (1 = sequential, default 4).
    llm_concurrency_cap: int = 4

    # Senna iter-49: memory importance scoring (default off; no retrieval use until iter-50).
    importance_scoring_enabled: bool = False
    importance_prompt_version: str = "v1"
    importance_scoring_mode: str = "per_turn"

    # Senna iter-50: weighted memory retrieval (default off).
    weighted_retrieval_enabled: bool = False
    retrieval_weight_recency: float = 0.5
    retrieval_weight_importance: float = 0.25
    retrieval_weight_relevance: float = 0.25

    # Senna iter-51: reflection synthesis from accumulated importance (default off).
    reflection_enabled: bool = False
    reflection_trigger_threshold: int = 150
    reflection_prompt_version: str = "v1"

    # Senna Arc 6: per-round LLM context bounding + optional transcript (iter-28+)
    round_summary_enabled: bool = True
    transcript_dir: str = "./data/transcripts"
    # Non-simulation LLM calls (analyze, agent plan, scenario tools, rubric judge).
    llm_request_log_dir: str = "./data/llm_requests"
    # M-SAMPLING / M5: experiment child wait timeout (seconds).
    senna_experiment_child_timeout_seconds: float = 900.0

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _normalize_llm_provider(cls, v: object) -> str:
        if v is None:
            return "lmstudio"
        s = str(v).strip().lower()
        if s not in ("lmstudio", "anthropic", "hybrid"):
            return "lmstudio"
        return s


def get_settings() -> Settings:
    import logging
    import os

    s = Settings()
    if not os.getenv("SQLITE_PATH", "").strip():
        legacy = Path("./data/mirofish.sqlite")
        new_default = Path("./data/senna.sqlite")
        # Legacy: keep using existing Roach/Mac DB filename when present (do not move or copy).
        if legacy.is_file() and not new_default.is_file():
            logging.getLogger("senna_backend").info(
                "Legacy SQLite database detected at %s; continuing to use it",
                legacy,
            )
            s = s.model_copy(update={"sqlite_path": str(legacy)})
    if not os.getenv("LLM_PROVIDER", "").strip() and s.anthropic_api_key.strip() and s.llm_provider == "lmstudio":
        return s.model_copy(update={"llm_provider": "anthropic"})
    return s

