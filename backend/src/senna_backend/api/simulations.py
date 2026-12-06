import asyncio
import json
import logging
import re
import time
from typing import Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from senna_backend.config import Settings, get_settings
from senna_backend.population.csv_population import (
    POPULATION_SCHEMA_VERSION,
    build_personas_and_slot_overrides,
    parse_population_csv,
    select_population_draw,
)
from senna_backend.roster.csv_roster import (
    merge_persona_for_slot,
    parse_roster_csv,
    personas_for_run as build_personas_from_roster,
)
from senna_backend.scenarios.loader import load_scenario_for_run
from senna_backend.scenarios.registry import ScenarioConfig
from senna_backend.db.repo import (
    create_simulation_run,
    get_simulation_export_bundle,
    get_simulation_run_status_only,
    get_simulation_status_and_config_snapshot,
    get_simulation_status_with_transcript,
    get_simulation_total_rounds,
    get_user_scenario_row,
    insert_validity_note,
    list_simulation_runs,
    set_simulation_status,
    simulation_exists,
)
from senna_backend.export_bundle import (
    EXPORT_VERSION,
    build_export_zip,
    compute_cohort_summary,
)
from senna_backend.llm.anthropic_request import (
    SONNET_55_MAX_TOKENS_SINGLE_AUTHOR_ROUND,
    anthropic_request_config_snapshot,
    is_claude_sonnet_5_5,
    resolve_anthropic_request_config,
    run_manifest_from_anthropic_config,
    sonnet_55_max_tokens_manifest,
)
from senna_backend.llm.single_author_prompt import SINGLE_AUTHOR_PROMPT_VERSION
from senna_backend.llm.llm_request_log import llm_request_log_path
from senna_backend.llm.model_profiles import (
    SELECTABLE_PROFILE_IDS,
    model_profile_config_snapshot,
    resolve_run_llm_provider,
    resolve_run_profiles,
    routing_policy_config_snapshot,
    run_llm_credentials,
    run_openai_compatible_api_key,
)
from senna_backend.llm.routing_policies import llm_provider_to_routing_policy
from senna_backend.llm.router import llm_complete
from senna_backend.roster.csv_roster import personas_for_run as build_personas_for_agent_limit
from senna_backend.simulation.interaction_policy import VisibilityPolicy
from senna_backend.simulation.preflight import PreflightEstimate, estimate_run_preflight
from senna_backend.simulation.network import (
    degree_centrality,
    parse_network_csv,
    undirected_neighbor_map,
)
from senna_backend.simulation.orchestrator import run_simulation_task
from senna_backend.simulation.rater_transcript import render_rater_transcript
from senna_backend.simulation.single_author import run_single_author_task
from senna_backend.simulation.likert import (
    LikertAnchorMissingError,
    compute_likert_eligible_per_round,
    likert_config_snapshot_fields,
    resolve_likert_enabled,
    resolve_likert_indicators,
    validate_likert_anchors,
)
from senna_backend.simulation.importance_scoring import (
    importance_config_snapshot_fields,
    resolve_importance_prompt_version,
    resolve_importance_scoring_enabled,
    resolve_importance_scoring_mode,
)
from senna_backend.simulation.reflection import (
    reflection_config_snapshot_fields,
    resolve_reflection_enabled,
    resolve_reflection_prompt_version,
    resolve_reflection_trigger_threshold,
)
from senna_backend.simulation.weighted_retrieval import (
    resolve_memory_embedding_model,
    resolve_retrieval_weights,
    resolve_weighted_retrieval_enabled,
    weighted_retrieval_config_snapshot_fields,
)
from senna_backend.simulation.remainder import build_synthetic_remainder_personas
from senna_backend.simulation.sampling_report import build_sampling_report_json
from senna_backend.simulation.architectural_interview_report import build_architectural_interview_report_json
from senna_backend.simulation.memory_context_report import build_memory_context_report_json
from senna_backend.simulation.inclusion_sampling import is_inclusion_sampling_strategy
from senna_backend.simulation.run_roster import PreparedRunRoster, prepare_run_roster
from senna_backend.simulation.sampling_strategy import (
    SAMPLING_STRATEGY_VALUES,
    build_sampling_audit_extended,
    compute_fidelity_tiers,
)
from senna_backend.spend.errors import SpendGuardHalt
from senna_backend.spend.guard import (
    collect_pricing_keys_for_run,
    is_run_paid,
    resolve_study_label,
)
from senna_backend.spend.meter import reset_run_spend_meter, set_run_spend_meter
from senna_backend.spend.run_hooks import (
    after_background_run_spend,
    apply_queue_spend_gate,
    build_run_meter,
    spend_guard_preflight_block,
)

logger = logging.getLogger("senna_backend.api.simulations")

VISIBILITY_POLICY_VALUES: frozenset[str] = frozenset(v.value for v in VisibilityPolicy)

router = APIRouter()

# POST /simulations/{id}/analyze — two-stage shrink for LLM context. Keep these constants together.
# Stage 1: `_clip_transcript_for_analysis` (max turns + per-turn raw_response cap).
# Stage 2: if json.dumps(payload) still exceeds budget, reclips transcript (40+40) or shortens each response.
ANALYZE_LLM_JSON_CHAR_BUDGET = 180_000
ANALYZE_TRANSCRIPT_MAX_TURNS_FIRST_PASS = 100
ANALYZE_RAW_RESPONSE_MAX_CHARS_FIRST_PASS = 3000
ANALYZE_TRANSCRIPT_COUNT_FOR_SECOND_RECLIP = 80
ANALYZE_TRANSCRIPT_KEEP_HEAD_TAIL = 40
ANALYZE_RAW_RESPONSE_MAX_CHARS_SECOND_PASS = 1200

# Single source for run API validation and GET /capabilities (Iteration 16).
SIMULATION_MODE_VALUES: frozenset[str] = frozenset({"full_round_robin", "sample_k_per_round"})
POPULATION_SAMPLE_MODE_VALUES: frozenset[str] = frozenset({"weighted", "stratified"})
LLM_PROVIDER_VALUES: frozenset[str] = frozenset({"lmstudio", "anthropic", "hybrid"})


def speakers_per_round_for_config_snapshot(simulation_mode: str, speakers_per_round: int) -> int | None:
    """Persist null for full_round_robin so analysts are not misled by an unused K default."""
    m = (simulation_mode or "full_round_robin").strip().lower()
    return None if m == "full_round_robin" else speakers_per_round

ROSTER_CSV_TEMPLATE = (
    "slot,persona_id,role,name,role_level,style_cues,beliefs_json,groups,fidelity_tier,implementation_posture,"
    "identity_json,attitudes_json,personal_history_json,"
    "active_from_round,active_until_round,absence_reason,window_basis\n"
    "1,,,,,,,,,,,,,,,\n"
    "# fidelity_tier: optional 1|2|3 overrides sampling_strategy tier for that slot (Iter 22)\n"
    "# implementation_posture: optional opaque label for posture_maxvar sampling (Iter 26).\n"
    "#   Empty or whitespace-only cell does NOT clear YAML posture — only a non-empty cell overrides.\n"
    "# identity_json/attitudes_json/personal_history_json accept JSON objects; merged shallowly over scenario persona (Iter 14)\n"
    "# active_from_round / active_until_round: optional inclusive activity window (M-ROSTER); empty inherits scenario YAML.\n"
    "# absence_reason: optional text for absence notices when inactive; empty omits reason in prompts.\n"
    "# window_basis: provenance label for exports/audit only; never shown in prompts.\n"
)

POPULATION_CSV_TEMPLATE = (
    "# population_schema_version 2 (optional JSON columns backward-compatible with v1-only rows).\n"
    "# Merge: identity_json / attitudes_json / personal_history_json are JSON *objects* shallow-merged\n"
    "# over scenario YAML for that persona; overlapping keys are replaced by the CSV value (other YAML keys kept).\n"
    "persona_id,sampling_weight,stratum,age,sex,ethnicity,ses,name,groups,implementation_posture,"
    "identity_json,attitudes_json,personal_history_json\n"
    "principal_001,1.0,senior_leadership,52,female,Chinese,high,,,,,,\n"
    "teacher_001,1.5,instructional,34,male,Indian,middle,,,,,,\n"
    "teacher_001,1.0,instructional,,female,Malay,,Teacher B,,,,,\n"
)


class GaussianDistParams(BaseModel):
    """Normal draw for synthetic remainder initial numeric state (clamped to [0,1] after draw)."""

    model_config = ConfigDict(extra="forbid")
    mean: float = Field(default=0.52, ge=-2.0, le=2.0)
    std: float = Field(default=0.1, ge=0.0, le=1.0)


class RemainderConfigParams(BaseModel):
    """Optional synthetic remainder cohort + Tier-3 heuristic tuning (Iteration 24)."""

    model_config = ConfigDict(extra="forbid")
    remainder_count: int = Field(default=0, ge=0, le=299)
    tier_3_dampening: float = Field(default=0.6, ge=0.0, le=2.0)
    tier_3_noise_std: float = Field(default=0.02, ge=0.0, le=0.5)
    initial_support_distribution: GaussianDistParams = Field(default_factory=GaussianDistParams)
    initial_resistance_distribution: GaussianDistParams = Field(
        default_factory=lambda: GaussianDistParams(mean=0.35, std=0.1)
    )
    initial_workload_stress_distribution: GaussianDistParams = Field(
        default_factory=lambda: GaussianDistParams(mean=0.6, std=0.08)
    )


@router.get("/simulations/roster-csv-template", response_class=PlainTextResponse)
async def get_roster_csv_template() -> PlainTextResponse:
    return PlainTextResponse(ROSTER_CSV_TEMPLATE, media_type="text/plain; charset=utf-8")


@router.get("/simulations/population-csv-template", response_class=PlainTextResponse)
async def get_population_csv_template() -> PlainTextResponse:
    return PlainTextResponse(POPULATION_CSV_TEMPLATE, media_type="text/plain; charset=utf-8")


async def run_simulation_task_guarded(
    *,
    sqlite_path: str,
    simulation_id: str,
    scenario_id: str,
    total_rounds: int,
    agent_limit: int,
    random_seed: int,
    prompt_version: str,
    model_used: str,
    lmstudio_model: str,
    lmstudio_base_url: str,
    llm_temperature: float,
    llm_max_tokens: int,
    working_memory_last_k: int,
    llm_provider: str,
    anthropic_api_key: str,
    anthropic_model: str,
    peer_context_max_chars: int,
    rag_effective: bool,
    embedding_model: str,
    rag_top_k: int,
    rag_chunk_size: int,
    rag_chunk_overlap: int,
    rag_max_inject_chars: int,
    personas_for_run: list | None = None,
    slot_overrides: list[dict[str, Any]] | None = None,
    roster_slot_indices: list[int] | None = None,
    system_framing_override: str | None = None,
    allow_empty_active_rounds: bool = False,
    scenario_config: Any | None = None,
    simulation_mode: str = "full_round_robin",
    speakers_per_round: int = 2,
    turn_order_policy: str = "round_robin",
    visibility_policy: str = "full",
    interaction_overlay: str = "none",
    llm_concurrency_cap: int = 4,
    fidelity_tiers: list[int] | None = None,
    tier_3_dampening: float = 0.6,
    tier_3_noise_std: float = 0.02,
    network_neighbors: dict[str, frozenset[str]] | None = None,
    visibility_effective: str | None = None,
    convergence_threshold: float | None = None,
    convergence_patience: int = 2,
    round_summary_enabled: bool = True,
    transcript_dir: str = "./data/transcripts",
    routing_policy: str | None = None,
    routing_profile_local_id: str | None = None,
    routing_profile_frontier_id: str | None = None,
    openai_compatible_api_key: str = "",
    likert_self_report_enabled: bool = False,
    likert_indicators: tuple[str, ...] | None = None,
    importance_scoring_enabled: bool = False,
    importance_prompt_version: str = "v1",
    importance_scoring_mode: str = "per_turn",
    weighted_retrieval_enabled: bool = False,
    retrieval_weight_recency: float = 0.5,
    retrieval_weight_importance: float = 0.25,
    retrieval_weight_relevance: float = 0.25,
    reflection_enabled: bool = False,
    reflection_trigger_threshold: int = 150,
    reflection_prompt_version: str = "v1",
    anthropic_thinking: dict[str, str] | None = None,
    anthropic_effort: str | None = None,
    llm_request_log_path: str | None = None,
    spend_meter: Any | None = None,
    spend_block: dict[str, Any] | None = None,
) -> None:
    """Run simulation and mark run failed with reason on uncaught errors (used by API and tests)."""
    meter_token = set_run_spend_meter(spend_meter) if spend_meter is not None else None
    failure_reason: str | None = None
    try:
        await run_simulation_task(
            sqlite_path=sqlite_path,
            simulation_id=simulation_id,
            scenario_id=scenario_id,
            total_rounds=total_rounds,
            agent_limit=agent_limit,
            random_seed=random_seed,
            prompt_version=prompt_version,
            model_used=model_used,
            lmstudio_model=lmstudio_model,
            lmstudio_base_url=lmstudio_base_url,
            llm_temperature=llm_temperature,
            llm_max_tokens=llm_max_tokens,
            working_memory_last_k=working_memory_last_k,
            llm_provider=llm_provider,
            anthropic_api_key=anthropic_api_key,
            anthropic_model=anthropic_model,
            peer_context_max_chars=peer_context_max_chars,
            rag_effective=rag_effective,
            embedding_model=embedding_model,
            rag_top_k=rag_top_k,
            rag_chunk_size=rag_chunk_size,
            rag_chunk_overlap=rag_chunk_overlap,
            rag_max_inject_chars=rag_max_inject_chars,
            personas_for_run=personas_for_run,
            slot_overrides=slot_overrides,
            roster_slot_indices=roster_slot_indices,
            system_framing_override=system_framing_override,
            allow_empty_active_rounds=allow_empty_active_rounds,
            scenario_config=scenario_config,
            simulation_mode=simulation_mode,
            speakers_per_round=speakers_per_round,
            turn_order_policy=turn_order_policy,
            visibility_policy=visibility_policy,
            interaction_overlay=interaction_overlay,
            llm_concurrency_cap=llm_concurrency_cap,
            fidelity_tiers=fidelity_tiers,
            tier_3_dampening=tier_3_dampening,
            tier_3_noise_std=tier_3_noise_std,
            network_neighbors=network_neighbors,
            visibility_effective=visibility_effective,
            convergence_threshold=convergence_threshold,
            convergence_patience=convergence_patience,
            round_summary_enabled=round_summary_enabled,
            transcript_dir=transcript_dir,
            routing_policy=routing_policy,
            routing_profile_local_id=routing_profile_local_id,
            routing_profile_frontier_id=routing_profile_frontier_id,
            openai_compatible_api_key=openai_compatible_api_key,
            likert_self_report_enabled=likert_self_report_enabled,
            likert_indicators=likert_indicators,
            importance_scoring_enabled=importance_scoring_enabled,
            importance_prompt_version=importance_prompt_version,
            importance_scoring_mode=importance_scoring_mode,
            weighted_retrieval_enabled=weighted_retrieval_enabled,
            retrieval_weight_recency=retrieval_weight_recency,
            retrieval_weight_importance=retrieval_weight_importance,
            retrieval_weight_relevance=retrieval_weight_relevance,
            reflection_enabled=reflection_enabled,
            reflection_trigger_threshold=reflection_trigger_threshold,
            reflection_prompt_version=reflection_prompt_version,
            anthropic_thinking=anthropic_thinking,
            anthropic_effort=anthropic_effort,
            llm_request_log_path=llm_request_log_path,
        )
    except SpendGuardHalt as halt:
        failure_reason = halt.message
        logger.warning("Spend guard halt for %s: %s", simulation_id, failure_reason)
        await set_simulation_status(
            sqlite_path,
            simulation_id=simulation_id,
            status="failed",
            current_round=0,
            failure_reason=failure_reason,
        )
    except LikertAnchorMissingError as e:
        failure_reason = str(e)[:2000]
        logger.warning("Likert anchor validation failed for %s: %s", simulation_id, failure_reason)
        await set_simulation_status(
            sqlite_path,
            simulation_id=simulation_id,
            status="failed",
            current_round=0,
            failure_reason=failure_reason,
        )
    except Exception as e:
        logger.exception("Simulation task failed for %s", simulation_id)
        failure_reason = f"{type(e).__name__}: {e}"
        await set_simulation_status(
            sqlite_path,
            simulation_id=simulation_id,
            status="failed",
            current_round=0,
            failure_reason=failure_reason,
        )
    finally:
        if meter_token is not None:
            reset_run_spend_meter(meter_token)
        await after_background_run_spend(
            sqlite_path=sqlite_path,
            simulation_id=simulation_id,
            meter=spend_meter,
            spend_block=spend_block,
            failure_reason=failure_reason,
        )


class SimulationRunRequest(BaseModel):
    scenario_id: str = Field(default="psle_reform_mvp")
    total_rounds: int = Field(default=4, ge=1, le=25)
    agent_limit: int = Field(default=3, ge=1, le=300)
    roster_csv: str | None = Field(
        default=None,
        max_length=500_000,
        description="Optional CSV roster; 1-based slot column merges onto scenario personas.",
    )
    population_csv: str | None = Field(
        default=None,
        max_length=500_000,
        description="Optional population pool CSV (Iteration 11). Draws rows without replacement (core slots only "
        "when remainder_config.remainder_count > 0: agent_limit - remainder_count); see GET /simulations/population-csv-template.",
    )
    population_sample_mode: str = Field(
        default="weighted",
        description="weighted | stratified — used only when population_csv is non-empty.",
    )
    random_seed: int = Field(default=42)
    max_tokens: int | None = Field(default=None, ge=64, le=8192)
    llm_temperature: float | None = Field(
        default=None,
        ge=0.0,
        le=2.0,
        description="Optional per-run sampling temperature (LM Studio / OpenAI paths). Ignored for Anthropic API calls.",
    )
    llm_provider: str | None = Field(
        default=None,
        description="lmstudio | anthropic | hybrid; defaults from server settings",
    )
    model_profile_id: str | None = Field(
        default=None,
        description="Optional built-in model profile (e.g. local_lmstudio_default, anthropic_default). "
        "Omit to resolve from llm_provider.",
    )
    anthropic_thinking_type: str | None = Field(
        default=None,
        description='Claude Sonnet 5.5 thinking.type (e.g. "between_tools"). Validated before queue.',
    )
    anthropic_effort: str | None = Field(
        default=None,
        description="Claude Sonnet 5.5 output_config.effort: low | medium | high (not xhigh/max with between_tools).",
    )
    rag_enabled: bool | None = Field(
        default=None,
        description="If set, forces RAG on (True) or off (False); omit to use server flag OR scenario rag_enabled",
    )
    simulation_mode: str = Field(
        default="full_round_robin",
        description="full_round_robin | sample_k_per_round (Iteration 10)",
    )
    speakers_per_round: int = Field(
        default=2,
        ge=1,
        le=300,
        description="Used when simulation_mode=sample_k_per_round; ignored for full_round_robin. "
        "config_snapshot stores null for speakers_per_round in full_round_robin.",
    )
    turn_order_policy: str = Field(
        default="round_robin",
        description="round_robin | hierarchical (Iteration 15). "
        "hierarchical sorts agents by role_level each round (principal first). "
        "school_trinidad overlay automatically upgrades to hierarchical.",
    )
    visibility_policy: str = Field(
        default="full",
        description="full | broadcast | group_bounded | round_participants_only | network_bounded (Iter 15 + ADR-002). "
        "network_bounded needs network_csv or falls back to broadcast with a warning.",
    )
    interaction_overlay: str = Field(
        default="none",
        description="none | school_trinidad (Iteration 15). "
        "school_trinidad activates Trinidad's school sociology channel defaults.",
    )
    llm_concurrency_cap: int | None = Field(
        default=None,
        ge=1,
        le=16,
        description="Max concurrent LLM calls per round (Iteration 19). "
        "Defaults to server LLM_CONCURRENCY_CAP (default 4). Use 1 for sequential execution.",
    )
    aggregation_threshold: int = Field(
        default=20,
        ge=1,
        le=300,
        description="Agent count at or above which cohort_summary is included in exports (Iteration 20). "
        "aggregation_mode in config_snapshot is true when agent_limit >= aggregation_threshold.",
    )
    sampling_strategy: str = Field(
        default="full_census",
        description="full_census | role_stratified | hybrid_core_remainder | posture_maxvar | network_centrality "
        "| role_stratified_inclusion | network_priority | random_inclusion (M-SAMPLING).",
    )
    inclusion_size: int = Field(
        default=10,
        ge=1,
        le=300,
        description="Included subset size for M2 inclusion strategies (default 10).",
    )
    prompt_variant_id: str = Field(
        default="primary",
        max_length=64,
        description="Frozen prompt variant id (primary = default framing; M-SAMPLING paraphrase cells).",
    )
    matrix: dict[str, Any] | None = Field(
        default=None,
        description="Optional study-matrix metadata copied into config_snapshot.matrix.",
    )
    remainder_config: RemainderConfigParams | None = Field(
        default=None,
        description="Synthetic remainder agents (Tier 3) + Tier-3 heuristic tuning (Iteration 24).",
    )
    network_csv: str | None = Field(
        default=None,
        max_length=500_000,
        description="Optional influence network CSV: source_agent_id,target_agent_id,influence_weight (0–1). "
        "Agent ids use the format persona_id_NNN (e.g. principal_001_000); check sampling_audit.per_agent[].agent_id "
        "for exact run ids. Required for sampling_strategy=network_centrality.",
    )
    convergence_threshold: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="If set, stop when population mean abs attitude change (support/resistance/workload) stays "
        "below this for convergence_patience consecutive rounds (Iteration 28). Omit to run full total_rounds.",
    )
    convergence_patience: int = Field(
        default=2,
        ge=1,
        le=25,
        description="Consecutive sub-threshold rounds required; only used when convergence_threshold is set.",
    )
    likert_self_report_enabled: bool | None = Field(
        default=None,
        description="Round-end Likert self-report (senna-iter-40). Omit to use scenario default; explicit false disables.",
    )
    importance_scoring_enabled: bool | None = Field(
        default=None,
        description="Score each turn 1–10 at write time (senna-iter-49). Omit for server default (off).",
    )
    importance_prompt_version: str | None = Field(
        default=None,
        description="Version tag for importance scorer prompt (default v1).",
    )
    importance_scoring_mode: str | None = Field(
        default=None,
        description="per_turn | per_round_batch — batching for importance scorer LLM calls.",
    )
    weighted_retrieval_enabled: bool | None = Field(
        default=None,
        description="Weighted recency+importance+relevance retrieval (senna-iter-50). Omit for server default (off).",
    )
    retrieval_weight_recency: float | None = Field(
        default=None,
        ge=0.0,
        description="Weight for recency component when weighted retrieval is on.",
    )
    retrieval_weight_importance: float | None = Field(
        default=None,
        ge=0.0,
        description="Weight for importance component when weighted retrieval is on.",
    )
    retrieval_weight_relevance: float | None = Field(
        default=None,
        ge=0.0,
        description="Weight for relevance component when weighted retrieval is on.",
    )
    reflection_enabled: bool | None = Field(
        default=None,
        description="Synthesise reflections from accumulated importance (senna-iter-51). Omit for server default (off).",
    )
    reflection_trigger_threshold: int | None = Field(
        default=None,
        ge=1,
        description="Accumulated importance sum that triggers one reflection (tunable; default 150).",
    )
    reflection_prompt_version: str | None = Field(
        default=None,
        description="Version tag for reflection synthesis prompt (default v1).",
    )
    run_arm: Literal["simulation", "single_author_baseline"] = Field(
        default="simulation",
        description="simulation (default) or single_author_baseline (one LLM call per round, M-BASELINE).",
    )
    single_author_max_tokens: int | None = Field(
        default=None,
        ge=256,
        le=65536,
        description="Output cap per single-author round call (baseline arm only; default 16384).",
    )
    study_label: str | None = Field(
        default=None,
        max_length=64,
        description="Registered M5 study label (required for paid providers).",
    )
    spend_cap_sgd: float | None = Field(
        default=None,
        gt=0.0,
        description="Optional per-request spend cap in SGD (M5).",
    )
    spend_override_reason: str | None = Field(
        default=None,
        max_length=512,
        description="Override Q5/Q6/margin stop when SENNA_SPEND_OVERRIDE_ENABLED=1.",
    )

    @field_validator("study_label")
    @classmethod
    def _normalize_study_label(cls, v: str | None) -> str | None:
        if v is None or not str(v).strip():
            return None
        from senna_backend.spend.guard import validate_study_label_pattern

        s = str(v).strip()
        validate_study_label_pattern(s)
        return s

    @field_validator("importance_scoring_mode")
    @classmethod
    def _validate_importance_mode(cls, v: str | None) -> str | None:
        if v is None:
            return None
        mode = str(v).strip().lower()
        if mode not in ("per_turn", "per_round_batch"):
            raise ValueError("importance_scoring_mode must be per_turn or per_round_batch")
        return mode

    @model_validator(mode="after")
    def _remainder_fits_agent_limit(self) -> "SimulationRunRequest":
        rc = self.remainder_config
        if rc is not None and rc.remainder_count > 0:
            if rc.remainder_count >= self.agent_limit:
                raise ValueError("remainder_config.remainder_count must be less than agent_limit")
            if self.sampling_strategy != "hybrid_core_remainder":
                raise ValueError(
                    "remainder_config.remainder_count > 0 requires sampling_strategy hybrid_core_remainder"
                )
        if self.sampling_strategy == "network_centrality":
            if not self.network_csv or not str(self.network_csv).strip():
                raise ValueError("network_centrality requires non-empty network_csv")
        if self.sampling_strategy == "network_priority":
            if not self.network_csv or not str(self.network_csv).strip():
                raise ValueError("network_priority requires non-empty network_csv")
        if is_inclusion_sampling_strategy(self.sampling_strategy) and self.run_arm == "single_author_baseline":
            raise ValueError("inclusion sampling strategies are not valid with run_arm=single_author_baseline")
        pv = (self.prompt_variant_id or "primary").strip()
        if pv != "primary" and self.run_arm == "single_author_baseline":
            raise ValueError("non-primary prompt_variant_id is not valid with run_arm=single_author_baseline")
        return self

    @field_validator("llm_provider")
    @classmethod
    def _normalize_provider(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip().lower()
        if s not in LLM_PROVIDER_VALUES:
            raise ValueError("llm_provider must be 'lmstudio', 'anthropic', or 'hybrid'")
        return s

    @field_validator("model_profile_id")
    @classmethod
    def _normalize_model_profile_id(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            return None
        if s not in SELECTABLE_PROFILE_IDS:
            raise ValueError(
                f"model_profile_id must be one of: {sorted(SELECTABLE_PROFILE_IDS)}; got {s!r}"
            )
        return s

    @field_validator("anthropic_effort")
    @classmethod
    def _normalize_anthropic_effort(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip().lower()
        return s if s else None

    @field_validator("anthropic_thinking_type")
    @classmethod
    def _normalize_anthropic_thinking_type(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip().lower()
        return s if s else None

    @field_validator("simulation_mode")
    @classmethod
    def _normalize_simulation_mode(cls, v: str) -> str:
        s = (v or "full_round_robin").strip().lower().replace("-", "_")
        if s not in SIMULATION_MODE_VALUES:
            raise ValueError("simulation_mode must be 'full_round_robin' or 'sample_k_per_round'")
        return s

    @field_validator("population_sample_mode")
    @classmethod
    def _normalize_population_sample_mode(cls, v: str) -> str:
        s = (v or "weighted").strip().lower().replace("-", "_")
        if s not in POPULATION_SAMPLE_MODE_VALUES:
            raise ValueError("population_sample_mode must be 'weighted' or 'stratified'")
        return s

    @field_validator("sampling_strategy")
    @classmethod
    def _normalize_sampling_strategy(cls, v: str) -> str:
        s = (v or "full_census").strip().lower().replace("-", "_")
        if s not in SAMPLING_STRATEGY_VALUES:
            raise ValueError(f"sampling_strategy must be one of: {sorted(SAMPLING_STRATEGY_VALUES)}")
        return s

    @field_validator("prompt_variant_id")
    @classmethod
    def _normalize_prompt_variant_id(cls, v: str) -> str:
        s = (v or "primary").strip()
        return s if s else "primary"

    @field_validator("visibility_policy")
    @classmethod
    def _normalize_visibility_policy(cls, v: str) -> str:
        s = (v or "full").strip().lower()
        if s not in VISIBILITY_POLICY_VALUES:
            raise ValueError(
                f"visibility_policy must be one of: {', '.join(sorted(VISIBILITY_POLICY_VALUES))}"
            )
        return s


class SimulationRunResponse(BaseModel):
    """Returned when a run is queued; `warnings` surfaces analyst-visible issues without reading config_snapshot."""

    id: str
    warnings: list[str] = Field(default_factory=list)


def _validate_single_author_baseline(
    req: SimulationRunRequest,
    *,
    llm_provider: str,
    remainder_count: int,
    tier_list: list[int],
    rag_effective: bool,
    likert_effective: bool,
    importance_effective: bool,
    weighted_effective: bool,
    reflection_effective: bool,
) -> None:
    if (req.run_arm or "simulation") != "single_author_baseline":
        return
    if llm_provider == "hybrid":
        raise HTTPException(status_code=422, detail="single_author_baseline does not support llm_provider=hybrid")
    if remainder_count > 0:
        raise HTTPException(status_code=422, detail="single_author_baseline requires remainder_count=0")
    if req.convergence_threshold is not None:
        raise HTTPException(status_code=422, detail="single_author_baseline does not support convergence_threshold")
    if rag_effective:
        raise HTTPException(status_code=422, detail="single_author_baseline does not support rag_enabled")
    if likert_effective:
        raise HTTPException(status_code=422, detail="single_author_baseline does not support likert_self_report_enabled")
    if importance_effective:
        raise HTTPException(status_code=422, detail="single_author_baseline does not support importance_scoring_enabled")
    if weighted_effective:
        raise HTTPException(status_code=422, detail="single_author_baseline does not support weighted_retrieval_enabled")
    if reflection_effective:
        raise HTTPException(status_code=422, detail="single_author_baseline does not support reflection_enabled")
    if 3 in tier_list:
        raise HTTPException(status_code=422, detail="single_author_baseline does not support Tier-3 (remainder) actors")
    if is_inclusion_sampling_strategy(req.sampling_strategy):
        raise HTTPException(
            status_code=422,
            detail="single_author_baseline does not support inclusion sampling strategies",
        )
    if (req.prompt_variant_id or "primary").strip() != "primary":
        raise HTTPException(
            status_code=422,
            detail="single_author_baseline does not support non-primary prompt_variant_id",
        )


async def run_single_author_task_guarded(**kwargs: Any) -> None:
    sqlite_path = str(kwargs["sqlite_path"])
    simulation_id = str(kwargs["simulation_id"])
    spend_meter = kwargs.pop("spend_meter", None)
    spend_block = kwargs.pop("spend_block", None)
    meter_token = set_run_spend_meter(spend_meter) if spend_meter is not None else None
    failure_reason: str | None = None
    try:
        await run_single_author_task(**kwargs)
    except SpendGuardHalt as halt:
        failure_reason = halt.message
        logger.warning("Spend guard halt for %s: %s", simulation_id, failure_reason)
        await set_simulation_status(
            sqlite_path,
            simulation_id=simulation_id,
            status="failed",
            current_round=0,
            failure_reason=failure_reason,
        )
    except Exception as e:
        logger.exception("Single-author baseline task failed for %s", simulation_id)
        failure_reason = f"{type(e).__name__}: {e}"
        await set_simulation_status(
            sqlite_path,
            simulation_id=simulation_id,
            status="failed",
            current_round=0,
            failure_reason=failure_reason,
        )
    finally:
        if meter_token is not None:
            reset_run_spend_meter(meter_token)
        await after_background_run_spend(
            sqlite_path=sqlite_path,
            simulation_id=simulation_id,
            meter=spend_meter,
            spend_block=spend_block,
            failure_reason=failure_reason,
        )


class PreflightResponse(BaseModel):
    """Pre-run estimates without queuing a simulation (Senna iter-38)."""

    warnings: list[str] = Field(default_factory=list)
    preflight: dict[str, Any] = Field(default_factory=dict)


def _activity_counts_for_personas(
    personas: list[Any],
    total_rounds: int,
    *,
    roster_slot_indices: list[int] | None = None,
    allow_empty_active_rounds: bool = False,
) -> tuple[list[int] | None, list[str]]:
    from senna_backend.simulation.roster_windows import (
        active_agents_per_round_rows,
        resolve_activity_windows,
        windowing_active,
    )

    if not personas:
        return None, []
    if roster_slot_indices is not None and len(roster_slot_indices) == len(personas):
        agent_ids = [f"{personas[i].persona_id}_{roster_slot_indices[i]:03d}" for i in range(len(personas))]
    else:
        agent_ids = [f"{p.persona_id}_{i:03d}" for i, p in enumerate(personas)]
    windows, warnings = resolve_activity_windows(
        agent_ids,
        personas,
        total_rounds,
        allow_empty_active_rounds=allow_empty_active_rounds,
    )
    if not windowing_active(windows, total_rounds):
        return None, []
    rows = active_agents_per_round_rows(windows, agent_ids, total_rounds)
    return [int(r["active_count"]) for r in rows], list(warnings)


def _resolve_prompt_variant_for_run(
    scenario_cfg: Any,
    prompt_variant_id: str,
) -> tuple[str, str | None, str | None]:
    import hashlib

    pv = (prompt_variant_id or "primary").strip() or "primary"
    if pv == "primary":
        return "primary", None, None
    variants = getattr(scenario_cfg, "prompt_variants", None) or {}
    if pv not in variants:
        raise ValueError(f"Unknown prompt_variant_id {pv!r} for scenario {scenario_cfg.scenario_id!r}")
    text = str(variants[pv])
    return pv, text, hashlib.sha256(text.encode("utf-8")).hexdigest()


def _prepare_roster_from_core(
    *,
    req: SimulationRunRequest,
    scenario_cfg: Any,
    personas_core: list[Any],
    slot_overrides_core: list[dict[str, Any]] | None,
    roster_by_slot: dict | None,
    network_edges: list[tuple[str, str, float]] | None,
    degree_by_agent: dict[str, float] | None,
) -> PreparedRunRoster:
    remainder_count = int(req.remainder_config.remainder_count) if req.remainder_config else 0
    rem_personas: list[Any] = []
    rem_slots: list[dict[str, Any]] | None = None
    if remainder_count > 0 and req.remainder_config is not None:
        rem_personas = build_synthetic_remainder_personas(
            scenario_cfg,
            remainder_count,
            random_seed=req.random_seed,
            support_mean=req.remainder_config.initial_support_distribution.mean,
            support_std=req.remainder_config.initial_support_distribution.std,
            resistance_mean=req.remainder_config.initial_resistance_distribution.mean,
            resistance_std=req.remainder_config.initial_resistance_distribution.std,
            workload_mean=req.remainder_config.initial_workload_stress_distribution.mean,
            workload_std=req.remainder_config.initial_workload_stress_distribution.std,
        )
        rem_slots = [{}] * remainder_count
    return prepare_run_roster(
        sampling_strategy=req.sampling_strategy,
        scenario=scenario_cfg,
        personas_core=personas_core,
        slot_overrides_core=slot_overrides_core,
        remainder_personas=rem_personas,
        remainder_slot_overrides=rem_slots,
        inclusion_size=req.inclusion_size,
        replicate_id=req.random_seed,
        roster_by_slot=roster_by_slot,
        network_edges=network_edges,
        network_centrality_by_agent=degree_by_agent,
    )


def _compute_preflight_estimate(
    settings: Settings,
    req: SimulationRunRequest,
    *,
    llm_provider: str,
    profile_resolution: Any,
    agent_count: int,
    fidelity_tiers: list[int],
    likert_self_report_enabled: bool = False,
    importance_scoring_enabled: bool = False,
    importance_scoring_mode: str = "per_turn",
    weighted_retrieval_enabled: bool = False,
    memory_embedding_model: str = "",
    reflection_enabled: bool = False,
    active_counts_per_round: list[int] | None = None,
    likert_eligible_per_round: list[int] | None = None,
) -> PreflightEstimate:
    llm_max_tokens = req.max_tokens if req.max_tokens is not None else settings.llm_max_tokens
    sa_max = req.single_author_max_tokens if req.single_author_max_tokens is not None else SONNET_55_MAX_TOKENS_SINGLE_AUTHOR_ROUND
    return estimate_run_preflight(
        total_rounds=req.total_rounds,
        agent_count=agent_count,
        simulation_mode=req.simulation_mode,
        speakers_per_round=req.speakers_per_round,
        fidelity_tiers=fidelity_tiers,
        llm_provider=llm_provider,
        profile_resolution=profile_resolution,
        llm_max_tokens=llm_max_tokens,
        round_summary_enabled=settings.round_summary_enabled,
        peer_context_max_chars=settings.peer_context_max_chars,
        working_memory_last_k=settings.working_memory_last_k,
        run_arm=req.run_arm,
        single_author_max_tokens=sa_max,
        likert_self_report_enabled=likert_self_report_enabled,
        importance_scoring_enabled=importance_scoring_enabled,
        importance_scoring_mode=importance_scoring_mode,
        weighted_retrieval_enabled=weighted_retrieval_enabled,
        memory_embedding_model=memory_embedding_model,
        reflection_enabled=reflection_enabled,
        active_counts_per_round=active_counts_per_round,
        likert_eligible_per_round=likert_eligible_per_round,
    )


async def build_preflight_response(
    settings: Settings,
    req: SimulationRunRequest,
    *,
    scenario_cfg_override: ScenarioConfig | None = None,
) -> PreflightResponse:
    """Shared preflight path for POST /simulations/preflight (no DB write)."""
    llm_provider = resolve_run_llm_provider(
        request_llm_provider=req.llm_provider,
        model_profile_id=req.model_profile_id,
        settings=settings,
    )
    try:
        profile_resolution = resolve_run_profiles(
            model_profile_id=req.model_profile_id,
            llm_provider=llm_provider,
            settings=settings,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    _, _, anthropic_model_preflight = run_llm_credentials(profile_resolution, settings)
    try:
        resolve_anthropic_request_config(
            model_id=anthropic_model_preflight,
            settings=settings,
            request_thinking_type=req.anthropic_thinking_type,
            request_effort=req.anthropic_effort,
            random_seed=req.random_seed,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    if scenario_cfg_override is not None:
        scenario_cfg = scenario_cfg_override
    else:
        try:
            scenario_cfg, _ = await load_scenario_for_run(settings.sqlite_path, req.scenario_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Unknown scenario_id: {req.scenario_id}") from None

    remainder_count = int(req.remainder_config.remainder_count) if req.remainder_config else 0
    core_limit = req.agent_limit - remainder_count if remainder_count > 0 else req.agent_limit
    roster_by_slot = None
    if req.roster_csv and req.roster_csv.strip():
        try:
            roster_parse_pf = parse_roster_csv(
                req.roster_csv.strip(),
                agent_limit=req.agent_limit,
                scenario=scenario_cfg,
            )
            roster_by_slot = roster_parse_pf.by_slot
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    personas_core = build_personas_for_agent_limit(scenario_cfg, core_limit, roster_by_slot)
    network_edges_pf: list[tuple[str, str, float]] | None = None
    degree_by_agent_pf: dict[str, float] | None = None
    if req.network_csv and str(req.network_csv).strip():
        prov_ids = [
            f"{personas_core[i].persona_id}_{i:03d}" for i in range(len(personas_core))
        ]
        try:
            net_pf = parse_network_csv(req.network_csv.strip(), known_agent_ids=frozenset(prov_ids))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        network_edges_pf = list(net_pf.edges)
        degree_by_agent_pf = degree_centrality(prov_ids, net_pf.edges)
    try:
        _resolve_prompt_variant_for_run(scenario_cfg, req.prompt_variant_id)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    pf_inclusion = is_inclusion_sampling_strategy(req.sampling_strategy)
    if pf_inclusion:
        try:
            prepared_pf = _prepare_roster_from_core(
                req=req,
                scenario_cfg=scenario_cfg,
                personas_core=personas_core,
                slot_overrides_core=None,
                roster_by_slot=roster_by_slot,
                network_edges=network_edges_pf,
                degree_by_agent=degree_by_agent_pf,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        personas = prepared_pf.personas
        tier_list = prepared_pf.tier_list
        pf_slot_indices = prepared_pf.roster_slot_indices
        pf_allow_empty = True
    else:
        personas = list(personas_core)
        remainder_count_pf = int(req.remainder_config.remainder_count) if req.remainder_config else 0
        if remainder_count_pf > 0 and req.remainder_config is not None:
            personas = personas + list(
                build_synthetic_remainder_personas(
                    scenario_cfg,
                    remainder_count_pf,
                    random_seed=req.random_seed,
                    support_mean=req.remainder_config.initial_support_distribution.mean,
                    support_std=req.remainder_config.initial_support_distribution.std,
                    resistance_mean=req.remainder_config.initial_resistance_distribution.mean,
                    resistance_std=req.remainder_config.initial_resistance_distribution.std,
                    workload_mean=req.remainder_config.initial_workload_stress_distribution.mean,
                    workload_std=req.remainder_config.initial_workload_stress_distribution.std,
                )
            )
        agent_ids_pf = [f"{personas[i].persona_id}_{i:03d}" for i in range(len(personas))]
        degree_by_agent_pf = {a: 0.0 for a in agent_ids_pf}
        if req.network_csv and str(req.network_csv).strip():
            degree_by_agent_pf = degree_centrality(agent_ids_pf, network_edges_pf or [])
        try:
            tier_list, _ = compute_fidelity_tiers(
                sampling_strategy=req.sampling_strategy,
                scenario=scenario_cfg,
                personas_for_run=personas,
                roster_by_slot=roster_by_slot,
                agent_ids_in_order=agent_ids_pf if req.sampling_strategy == "network_centrality" else None,
                network_centrality_by_agent=degree_by_agent_pf
                if req.sampling_strategy == "network_centrality"
                else None,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        pf_slot_indices = None
        pf_allow_empty = False

    try:
        active_counts_pf, window_warnings_pf = _activity_counts_for_personas(
            personas,
            req.total_rounds,
            roster_slot_indices=pf_slot_indices,
            allow_empty_active_rounds=pf_allow_empty,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    likert_preflight = resolve_likert_enabled(
        request_flag=req.likert_self_report_enabled,
        scenario=scenario_cfg,
    )
    if likert_preflight:
        try:
            from senna_backend.simulation.roster_windows import resolve_activity_windows, windowing_active

            pf_agent_ids = (
                [f"{personas[i].persona_id}_{pf_slot_indices[i]:03d}" for i in range(len(personas))]
                if pf_slot_indices is not None and len(pf_slot_indices) == len(personas)
                else None
            )
            windows_pf, _w_warn = resolve_activity_windows(
                pf_agent_ids
                or [f"{p.persona_id}_{i:03d}" for i, p in enumerate(personas)],
                personas,
                req.total_rounds,
                allow_empty_active_rounds=pf_allow_empty,
            )
            roster_windowing_pf = windowing_active(windows_pf, req.total_rounds)
            validate_likert_anchors(
                scenario_cfg,
                personas,
                tier_list,
                total_rounds=req.total_rounds,
                agent_ids=pf_agent_ids,
                activity_windows=windows_pf if roster_windowing_pf else None,
                roster_windowing=roster_windowing_pf,
            )
        except LikertAnchorMissingError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    likert_eligible_pf = None
    if likert_preflight:
        likert_eligible_pf = compute_likert_eligible_per_round(
            personas,
            tier_list,
            req.total_rounds,
            roster_slot_indices=pf_slot_indices,
            allow_empty_active_rounds=pf_allow_empty,
        )
    importance_preflight = resolve_importance_scoring_enabled(
        request_flag=req.importance_scoring_enabled,
        settings=settings,
    )
    importance_mode_preflight = resolve_importance_scoring_mode(
        request_mode=req.importance_scoring_mode,
        settings=settings,
    )
    weighted_preflight = resolve_weighted_retrieval_enabled(
        request_flag=req.weighted_retrieval_enabled,
        settings=settings,
    )
    reflection_preflight = resolve_reflection_enabled(
        request_flag=req.reflection_enabled,
        settings=settings,
    )
    lmstudio_model_preflight, _, _ = run_llm_credentials(profile_resolution, settings)
    mem_embed_preflight = resolve_memory_embedding_model(
        embedding_model=settings.embedding_model,
        lmstudio_model=lmstudio_model_preflight,
    )
    est = _compute_preflight_estimate(
        settings,
        req,
        llm_provider=llm_provider,
        profile_resolution=profile_resolution,
        agent_count=len(personas),
        fidelity_tiers=tier_list,
        likert_self_report_enabled=likert_preflight,
        importance_scoring_enabled=importance_preflight,
        importance_scoring_mode=importance_mode_preflight,
        weighted_retrieval_enabled=weighted_preflight,
        memory_embedding_model=mem_embed_preflight,
        reflection_enabled=reflection_preflight,
        active_counts_per_round=active_counts_pf,
        likert_eligible_per_round=likert_eligible_pf,
    )
    pf_warnings = list(est.warnings) + window_warnings_pf
    snap = est.to_snapshot()
    paid = is_run_paid(
        profile_resolution=profile_resolution,
        llm_provider=llm_provider,
        settings=settings,
        openai_compatible_api_key=run_openai_compatible_api_key(profile_resolution),
    )
    pricing_keys = collect_pricing_keys_for_run(profile_resolution, llm_provider)
    label = resolve_study_label(req.study_label)
    snap["spend_guard"] = spend_guard_preflight_block(
        settings=settings,
        paid=paid,
        study_label=label,
        preflight_estimate_usd=float(snap.get("estimated_cost_usd") or 0.0),
        pricing_keys=pricing_keys,
        spend_cap_sgd=req.spend_cap_sgd,
        spend_override_reason=req.spend_override_reason,
    )
    return PreflightResponse(warnings=pf_warnings, preflight=snap)


class SimulationListItem(BaseModel):
    id: str
    name: str
    scenario_id: str
    status: str
    current_round: int
    total_rounds: int
    created_at: str | None = None
    completed_at: str | None = None
    experiment_id: str | None = None

    model_config = {"extra": "ignore"}


class SimulationStatusResponse(BaseModel):
    id: str
    status: str
    current_round: int
    total_rounds: int
    failure_reason: str | None = None
    converged_at_round: int | None = None
    config_snapshot: dict[str, Any] | None = None
    transcript: list[dict[str, Any]] = Field(default_factory=list)
    state_timeline: list[dict[str, Any]] = Field(default_factory=list)
    outcome_indicators: list[dict[str, Any]] = Field(default_factory=list)
    validity_notes: list[dict[str, Any]] = Field(default_factory=list)
    economics: dict[str, Any] | None = None


class ValidityNoteCreate(BaseModel):
    """Manual validity coding: face / construct / predictive. Omit round_number for a run-level note."""

    round_number: int | None = Field(default=None, ge=1, le=25)
    rater_id: str | None = Field(default=None, max_length=256)
    face_score: float | None = None
    face_rubric: str | None = Field(default=None, max_length=8000)
    construct_score: float | None = None
    construct_rubric: str | None = Field(default=None, max_length=8000)
    predictive_score: float | None = None
    predictive_rubric: str | None = Field(default=None, max_length=8000)
    notes: str | None = Field(default=None, max_length=16000)

    @model_validator(mode="after")
    def _at_least_one_field(self) -> "ValidityNoteCreate":
        text_any = any(
            (x or "").strip()
            for x in (self.face_rubric, self.construct_rubric, self.predictive_rubric, self.notes)
        )
        score_any = any(
            s is not None for s in (self.face_score, self.construct_score, self.predictive_score)
        )
        if not text_any and not score_any:
            raise ValueError("Provide at least one score, rubric text, or notes field")
        return self


@router.get("/simulations", response_model=list[SimulationListItem])
async def list_simulations(limit: int = Query(default=50, ge=1, le=200)) -> list[SimulationListItem]:
    settings = get_settings()
    rows = await list_simulation_runs(settings.sqlite_path, limit=limit)
    return [SimulationListItem(**r) for r in rows]


async def queue_simulation_run(
    settings: Settings,
    _req: SimulationRunRequest,
    *,
    experiment_id: str | None = None,
    experiment_step_index: int | None = None,
    experiment_run_label: str | None = None,
    run_display_name: str | None = None,
    preassigned_simulation_id: str | None = None,
    spend_snapshot: dict[str, Any] | None = None,
    skip_spend_gate: bool = False,
) -> SimulationRunResponse:
    prompt_version = settings.prompt_version
    name = run_display_name if run_display_name else _req.scenario_id
    llm_max_tokens = _req.max_tokens if _req.max_tokens is not None else settings.llm_max_tokens
    llm_provider = resolve_run_llm_provider(
        request_llm_provider=_req.llm_provider,
        model_profile_id=_req.model_profile_id,
        settings=settings,
    )
    llm_concurrency_cap = (
        _req.llm_concurrency_cap if _req.llm_concurrency_cap is not None else settings.llm_concurrency_cap
    )

    try:
        profile_resolution = resolve_run_profiles(
            model_profile_id=_req.model_profile_id,
            llm_provider=llm_provider,
            settings=settings,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    lmstudio_model_run, lmstudio_base_url_run, anthropic_model_run = run_llm_credentials(
        profile_resolution,
        settings,
    )
    openai_api_key_run = run_openai_compatible_api_key(profile_resolution)

    try:
        anthropic_req_cfg = resolve_anthropic_request_config(
            model_id=anthropic_model_run,
            settings=settings,
            request_thinking_type=_req.anthropic_thinking_type,
            request_effort=_req.anthropic_effort,
            random_seed=_req.random_seed,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    if llm_provider == "anthropic":
        model_used = anthropic_model_run
    elif llm_provider == "hybrid":
        model_used = f"hybrid:{lmstudio_model_run}|{anthropic_model_run}"
    else:
        model_used = lmstudio_model_run
    try:
        scenario_cfg, scenario_source = await load_scenario_for_run(settings.sqlite_path, _req.scenario_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown scenario_id: {_req.scenario_id}") from None

    remainder_cfg = _req.remainder_config
    remainder_count = int(remainder_cfg.remainder_count) if remainder_cfg else 0
    core_limit = _req.agent_limit - remainder_count if remainder_count > 0 else _req.agent_limit
    tier_3_dampening = float(remainder_cfg.tier_3_dampening) if remainder_cfg else 0.6
    tier_3_noise_std = float(remainder_cfg.tier_3_noise_std) if remainder_cfg else 0.02

    roster_parse = None
    personas_override = None
    slot_overrides: list[dict[str, Any]] | None = None
    population_parse_result = None
    population_draw_trace = None

    if _req.population_csv and _req.population_csv.strip():
        try:
            population_parse_result = parse_population_csv(
                _req.population_csv.strip(),
                scenario=scenario_cfg,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        rows = population_parse_result.rows
        if not rows:
            raise HTTPException(status_code=422, detail="population_csv: pool is empty")
        try:
            draw_idxs, population_draw_trace = select_population_draw(
                rows,
                agent_limit=core_limit,
                mode=cast(Literal["weighted", "stratified"], _req.population_sample_mode),
                random_seed=_req.random_seed,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        personas_override, slot_overrides = build_personas_and_slot_overrides(
            scenario_cfg,
            rows,
            draw_idxs,
        )

    if _req.roster_csv and _req.roster_csv.strip():
        try:
            roster_parse = parse_roster_csv(
                _req.roster_csv.strip(),
                agent_limit=_req.agent_limit,
                scenario=scenario_cfg,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        if personas_override is not None:
            personas_override = [
                merge_persona_for_slot(personas_override[i], roster_parse.by_slot.get(i + 1))
                for i in range(len(personas_override))
            ]
        else:
            personas_override = build_personas_from_roster(
                scenario_cfg,
                core_limit,
                roster_parse.by_slot,
            )

    base_rag = settings.rag_enabled or scenario_cfg.rag_enabled
    if _req.rag_enabled is True:
        rag_effective = True
    elif _req.rag_enabled is False:
        rag_effective = False
    else:
        rag_effective = base_rag
    embedding_model_used = settings.embedding_model.strip() or lmstudio_model_run
    scenario_doc_version: str | None = None
    if scenario_source == "user":
        ur = await get_user_scenario_row(settings.sqlite_path, scenario_id=_req.scenario_id)
        if ur:
            scenario_doc_version = str(ur["scenario_doc_version"])

    run_warnings: list[str] = []
    if roster_parse and roster_parse.unknown_group_ids:
        u = ", ".join(sorted(roster_parse.unknown_group_ids))
        run_warnings.append(f"roster_csv references group_ids not defined on this scenario: {u}")
    if population_parse_result and population_parse_result.unknown_group_ids:
        u = ", ".join(sorted(population_parse_result.unknown_group_ids))
        run_warnings.append(f"population_csv references group_ids not defined on this scenario: {u}")

    personas_core: list = (
        list(personas_override)
        if personas_override is not None
        else build_personas_from_roster(
            scenario_cfg,
            core_limit,
            roster_parse.by_slot if roster_parse else None,
        )
    )
    core_prov_ids = [f"{personas_core[i].persona_id}_{i:03d}" for i in range(len(personas_core))]
    network_edges_q: list[tuple[str, str, float]] | None = None
    degree_core: dict[str, float] | None = None
    net_pre = None
    if _req.network_csv and _req.network_csv.strip():
        try:
            net_pre = parse_network_csv(_req.network_csv.strip(), known_agent_ids=frozenset(core_prov_ids))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        run_warnings.extend(list(net_pre.warnings))
        network_edges_q = list(net_pre.edges)
        degree_core = degree_centrality(core_prov_ids, net_pre.edges)
    try:
        prompt_variant_id, prompt_framing_override, prompt_variant_sha256 = _resolve_prompt_variant_for_run(
            scenario_cfg,
            _req.prompt_variant_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    inclusion_mode = is_inclusion_sampling_strategy(_req.sampling_strategy)
    inclusion_draw_snap: dict[str, Any] | None = None
    inclusion_network_edges_dropped = 0
    roster_slot_indices_for_task: list[int] | None = None
    edges_for_neighbors: list[tuple[str, str, float]] | None = network_edges_q

    if inclusion_mode:
        try:
            prepared_q = _prepare_roster_from_core(
                req=_req,
                scenario_cfg=scenario_cfg,
                personas_core=personas_core,
                slot_overrides_core=slot_overrides,
                roster_by_slot=roster_parse.by_slot if roster_parse else None,
                network_edges=network_edges_q,
                degree_by_agent=degree_core,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        personas_final = prepared_q.personas
        slot_overrides = prepared_q.slot_overrides
        roster_slot_indices_for_task = prepared_q.roster_slot_indices
        inclusion_draw_snap = prepared_q.inclusion_draw
        inclusion_network_edges_dropped = prepared_q.network_edges_dropped
        personas_for_task = personas_final
        slot_for_task = slot_overrides
        agent_ids_for_audit = prepared_q.agent_ids
        tier_list = prepared_q.tier_list
        tier_rationales = prepared_q.tier_rationales
        sampling_audit = prepared_q.sampling_audit
        edges_for_neighbors = (
            prepared_q.filtered_edges if prepared_q.filtered_edges is not None else network_edges_q
        )
        try:
            active_counts_q, window_warnings_q = _activity_counts_for_personas(
                personas_final,
                _req.total_rounds,
                roster_slot_indices=roster_slot_indices_for_task,
                allow_empty_active_rounds=True,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    else:
        personas_final = list(personas_core)
        if remainder_count > 0:
            assert remainder_cfg is not None
            synth = build_synthetic_remainder_personas(
                scenario_cfg,
                remainder_count,
                random_seed=_req.random_seed,
                support_mean=remainder_cfg.initial_support_distribution.mean,
                support_std=remainder_cfg.initial_support_distribution.std,
                resistance_mean=remainder_cfg.initial_resistance_distribution.mean,
                resistance_std=remainder_cfg.initial_resistance_distribution.std,
                workload_mean=remainder_cfg.initial_workload_stress_distribution.mean,
                workload_std=remainder_cfg.initial_workload_stress_distribution.std,
            )
            personas_final = list(personas_final) + synth
            if slot_overrides is not None:
                slot_overrides = list(slot_overrides) + [{}] * remainder_count
        try:
            active_counts_q, window_warnings_q = _activity_counts_for_personas(
                personas_final,
                _req.total_rounds,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        personas_for_task = None
        slot_for_task = None
        if remainder_count > 0 or personas_override is not None:
            personas_for_task = personas_final
            slot_for_task = slot_overrides
        agent_ids_for_audit = [f"{personas_final[i].persona_id}_{i:03d}" for i in range(len(personas_final))]

    run_warnings.extend(window_warnings_q)

    known_agent_ids = frozenset(agent_ids_for_audit)
    net_parse = None
    neighbors_map: dict[str, frozenset[str]] | None = None
    degree_by_agent: dict[str, float] = {a: 0.0 for a in agent_ids_for_audit}
    if _req.network_csv and _req.network_csv.strip():
        try:
            if inclusion_mode and edges_for_neighbors is not None:
                net_parse = net_pre
                degree_by_agent = degree_centrality(agent_ids_for_audit, edges_for_neighbors)
                neighbors_map = undirected_neighbor_map(known_agent_ids, edges_for_neighbors)
            else:
                net_parse = parse_network_csv(_req.network_csv.strip(), known_agent_ids=known_agent_ids)
                run_warnings.extend(list(net_parse.warnings))
                degree_by_agent = degree_centrality(agent_ids_for_audit, net_parse.edges)
                neighbors_map = undirected_neighbor_map(known_agent_ids, net_parse.edges)
                edges_for_neighbors = list(net_parse.edges)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    requested_vis = _req.visibility_policy.strip().lower()
    network_visibility_fallback = False
    visibility_effective_str = requested_vis
    try:
        req_vis_enum = VisibilityPolicy(requested_vis)
    except ValueError:
        req_vis_enum = VisibilityPolicy.BROADCAST
    if req_vis_enum == VisibilityPolicy.NETWORK_BOUNDED and not (
        _req.network_csv and _req.network_csv.strip()
    ):
        visibility_effective_str = "broadcast"
        network_visibility_fallback = True
        run_warnings.append(
            "visibility_policy network_bounded requires network_csv; fell back to broadcast (ADR-002)."
        )

    if not inclusion_mode:
        try:
            tier_list, tier_rationales = compute_fidelity_tiers(
                sampling_strategy=_req.sampling_strategy,
                scenario=scenario_cfg,
                personas_for_run=personas_final,
                roster_by_slot=roster_parse.by_slot if roster_parse else None,
                agent_ids_in_order=agent_ids_for_audit
                if _req.sampling_strategy == "network_centrality"
                else None,
                network_centrality_by_agent=degree_by_agent
                if _req.sampling_strategy == "network_centrality"
                else None,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        sampling_audit = build_sampling_audit_extended(
            sampling_strategy=_req.sampling_strategy,
            tiers=tier_list,
            rationales=tier_rationales,
            agent_ids=agent_ids_for_audit,
            scenario=scenario_cfg,
            personas_for_run=personas_final,
        )

    for row in sampling_audit.get("per_agent", []):
        if isinstance(row, dict):
            aid = row.get("agent_id")
            if aid:
                row["degree_centrality"] = round(float(degree_by_agent.get(str(aid), 0.0)), 6)

    likert_effective = resolve_likert_enabled(
        request_flag=_req.likert_self_report_enabled,
        scenario=scenario_cfg,
    )
    likert_indicators = resolve_likert_indicators(scenario_cfg.likert_anchor_labels)
    if likert_effective:
        try:
            from senna_backend.simulation.roster_windows import resolve_activity_windows, windowing_active

            windows_q, _ = resolve_activity_windows(
                agent_ids_for_audit,
                personas_final,
                _req.total_rounds,
                allow_empty_active_rounds=inclusion_mode,
            )
            rw_q = windowing_active(windows_q, _req.total_rounds)
            validate_likert_anchors(
                scenario_cfg,
                personas_final,
                tier_list,
                total_rounds=_req.total_rounds,
                agent_ids=agent_ids_for_audit,
                activity_windows=windows_q if rw_q else None,
                roster_windowing=rw_q,
            )
        except LikertAnchorMissingError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    importance_effective = resolve_importance_scoring_enabled(
        request_flag=_req.importance_scoring_enabled,
        settings=settings,
    )
    importance_mode = resolve_importance_scoring_mode(
        request_mode=_req.importance_scoring_mode,
        settings=settings,
    )
    importance_prompt_ver = resolve_importance_prompt_version(
        request_version=_req.importance_prompt_version,
        settings=settings,
    )
    weighted_effective = resolve_weighted_retrieval_enabled(
        request_flag=_req.weighted_retrieval_enabled,
        settings=settings,
    )
    retrieval_weights = resolve_retrieval_weights(
        settings=settings,
        request_recency=_req.retrieval_weight_recency,
        request_importance=_req.retrieval_weight_importance,
        request_relevance=_req.retrieval_weight_relevance,
    )
    memory_embedding_model = resolve_memory_embedding_model(
        embedding_model=embedding_model_used,
        lmstudio_model=lmstudio_model_run,
    )
    if weighted_effective and not memory_embedding_model:
        raise HTTPException(
            status_code=422,
            detail=(
                "weighted_retrieval_enabled requires embedding_model or lmstudio_model "
                "for memory embeddings (/v1/embeddings)"
            ),
        )
    reflection_effective = resolve_reflection_enabled(
        request_flag=_req.reflection_enabled,
        settings=settings,
    )
    reflection_threshold = resolve_reflection_trigger_threshold(
        request_threshold=_req.reflection_trigger_threshold,
        settings=settings,
    )
    reflection_prompt_ver = resolve_reflection_prompt_version(
        request_version=_req.reflection_prompt_version,
        settings=settings,
    )
    _validate_single_author_baseline(
        _req,
        llm_provider=llm_provider,
        remainder_count=remainder_count,
        tier_list=tier_list,
        rag_effective=rag_effective,
        likert_effective=likert_effective,
        importance_effective=importance_effective,
        weighted_effective=weighted_effective,
        reflection_effective=reflection_effective,
    )

    likert_eligible_q = None
    if likert_effective:
        likert_eligible_q = compute_likert_eligible_per_round(
            personas_final,
            tier_list,
            _req.total_rounds,
            roster_slot_indices=roster_slot_indices_for_task,
            allow_empty_active_rounds=inclusion_mode,
        )

    preflight_est = _compute_preflight_estimate(
        settings,
        _req,
        llm_provider=llm_provider,
        profile_resolution=profile_resolution,
        agent_count=len(personas_final),
        fidelity_tiers=tier_list,
        likert_self_report_enabled=likert_effective,
        importance_scoring_enabled=importance_effective,
        importance_scoring_mode=importance_mode,
        weighted_retrieval_enabled=weighted_effective,
        memory_embedding_model=memory_embedding_model,
        reflection_enabled=reflection_effective,
        active_counts_per_round=active_counts_q,
        likert_eligible_per_round=likert_eligible_q,
    )
    run_warnings.extend(preflight_est.warnings)

    run_llm_temperature = (
        float(_req.llm_temperature) if _req.llm_temperature is not None else settings.llm_temperature
    )

    config_snapshot = {
        "scenario_id": _req.scenario_id,
        "scenario_source": scenario_source,
        "scenario_doc_version": scenario_doc_version,
        "total_rounds": _req.total_rounds,
        "agent_limit": _req.agent_limit,
        "random_seed": _req.random_seed,
        "prompt_version": prompt_version,
        "llm_provider": llm_provider,
        "model_used": model_used,
        **model_profile_config_snapshot(profile_resolution),
        **routing_policy_config_snapshot(profile_resolution),
        "lmstudio_model": lmstudio_model_run,
        "anthropic_model": anthropic_model_run,
        "lmstudio_base_url": lmstudio_base_url_run,
        "llm_temperature": None if llm_provider == "anthropic" else run_llm_temperature,
        "anthropic_temperature_omitted": llm_provider == "anthropic",
        "llm_max_tokens": llm_max_tokens,
        "working_memory_last_k": settings.working_memory_last_k,
        "peer_context_max_chars": settings.peer_context_max_chars,
        "rag_effective": rag_effective,
        "rag_request_override": _req.rag_enabled,
        "server_rag_enabled": settings.rag_enabled,
        "scenario_rag_enabled": scenario_cfg.rag_enabled,
        "embedding_model_id": embedding_model_used,
        "rag_top_k": settings.rag_top_k,
        "rag_chunk_size": settings.rag_chunk_size,
        "rag_chunk_overlap": settings.rag_chunk_overlap,
        "rag_max_inject_chars": settings.rag_max_inject_chars,
        "rag_corpus_paths": list(scenario_cfg.rag_corpus_paths),
        "state_audit_enabled": settings.state_audit_enabled,
        "scenario_groups": [
            {"group_id": g.group_id, "name": g.name, "description": g.description} for g in scenario_cfg.groups
        ],
        "scenario_context": dict(scenario_cfg.context),
        "scale_warning": _req.agent_limit > 20,
        "roster_csv_applied": roster_parse is not None,
        "roster_csv_row_count": len(roster_parse.by_slot) if roster_parse else 0,
        "roster_unknown_group_ids": list(roster_parse.unknown_group_ids) if roster_parse else [],
        "agent_context_version": "2",
        "simulation_mode": _req.simulation_mode,
        "speakers_per_round": speakers_per_round_for_config_snapshot(
            _req.simulation_mode,
            _req.speakers_per_round,
        ),
        "population_schema_version": POPULATION_SCHEMA_VERSION if population_parse_result else None,
        "population_csv_applied": population_parse_result is not None,
        "population_pool_row_count": len(population_parse_result.rows) if population_parse_result else 0,
        "population_sample_mode": _req.population_sample_mode if population_parse_result else None,
        "population_unknown_group_ids": (
            list(population_parse_result.unknown_group_ids) if population_parse_result else []
        ),
        "population_draw": (
            [
                {
                    "slot_index": e.slot_index,
                    "source_file_line": e.source_file_line,
                    "csv_row_index": e.csv_row_index,
                    "persona_id": e.persona_id,
                    "stratum": e.stratum,
                    "sampling_weight": e.sampling_weight,
                }
                for e in population_draw_trace
            ]
            if population_draw_trace
            else []
        ),
        "population_merge_order": (
            "population_draw_then_roster_overlay"
            if population_parse_result and roster_parse
            else ("population_draw_only" if population_parse_result else None)
        ),
        "population_data_provenance": (
            "user_uploaded_pool_v1" if population_parse_result else None
        ),
        "population_thesis_note": (
            "Pool is user-uploaded; representativeness and any site-specific overlay (e.g. Trinidad school context) "
            "are analyst claims, not engine guarantees. IAD-neutral core fields align to AgentContextV1."
            if population_parse_result
            else None
        ),
        # Iteration 15 + ADR-002: IAD interaction policy snapshot
        "interaction_policy": {
            "turn_order_policy": _req.turn_order_policy,
            "visibility_policy": requested_vis,
            "interaction_overlay": _req.interaction_overlay,
            "policy_version": "1",
            "interaction_visibility": requested_vis,
            "visibility_effective": visibility_effective_str,
            "network_visibility_fallback": network_visibility_fallback,
        },
        "network_csv_applied": net_parse is not None,
        "network_edge_count": len(edges_for_neighbors) if edges_for_neighbors is not None else 0,
        "network_node_count": (
            len({s for s, _, _ in edges_for_neighbors} | {t for _, t, _ in edges_for_neighbors})
            if edges_for_neighbors
            else 0
        ),
        # Iteration 19: parallel LLM concurrency
        "preflight": preflight_est.to_snapshot(),
        "llm_concurrency_cap": llm_concurrency_cap,
        # Iteration 20: population scale and cohort aggregation
        "aggregation_threshold": _req.aggregation_threshold,
        "aggregation_mode": _req.agent_limit >= _req.aggregation_threshold,
        # Iteration 22: sampling strategy metadata (tiers do not change LLM behavior until Iter 23)
        "sampling_strategy": _req.sampling_strategy,
        "sampling_audit": sampling_audit,
        # Iteration 24: synthetic remainder + Tier-3 heuristic parameters
        "remainder_config": remainder_cfg.model_dump() if remainder_cfg else None,
        "synthetic_remainder_count": remainder_count,
        "core_agent_limit": core_limit,
        "tier_3_heuristic": {
            "dampening": tier_3_dampening,
            "noise_std": tier_3_noise_std,
        },
        **likert_config_snapshot_fields(
            enabled=likert_effective,
            anchor_labels=scenario_cfg.likert_anchor_labels,
            indicators=likert_indicators,
        ),
        **importance_config_snapshot_fields(
            enabled=importance_effective,
            prompt_version=importance_prompt_ver,
            scoring_mode=importance_mode,
        ),
        **weighted_retrieval_config_snapshot_fields(
            enabled=weighted_effective,
            weights=retrieval_weights,
        ),
        **reflection_config_snapshot_fields(
            enabled=reflection_effective,
            trigger_threshold=reflection_threshold,
            prompt_version=reflection_prompt_ver,
        ),
        **anthropic_request_config_snapshot(anthropic_req_cfg),
        "run_manifest": {
            **run_manifest_from_anthropic_config(anthropic_req_cfg, llm_request_log_basename=None),
            "llm_request_log_file_pattern": "{simulation_id}_llm_requests.jsonl",
            **(
                {"sonnet_55_max_tokens_floors": sonnet_55_max_tokens_manifest()}
                if is_claude_sonnet_5_5(anthropic_model_run)
                else {}
            ),
        },
    }
    if inclusion_mode and inclusion_draw_snap:
        config_snapshot["inclusion_draw"] = inclusion_draw_snap
        config_snapshot["inclusion_size"] = _req.inclusion_size
        if inclusion_network_edges_dropped:
            config_snapshot["network_edges_dropped_inclusion"] = inclusion_network_edges_dropped
    if prompt_variant_id != "primary":
        config_snapshot["prompt_variant_id"] = prompt_variant_id
        if prompt_variant_sha256:
            config_snapshot["prompt_variant_sha256"] = prompt_variant_sha256
    if _req.matrix:
        config_snapshot["matrix"] = dict(_req.matrix)

    if _req.convergence_threshold is not None:
        config_snapshot["convergence_threshold"] = _req.convergence_threshold
        config_snapshot["convergence_patience"] = _req.convergence_patience
        config_snapshot["converged_at_round"] = None

    single_author_max_tokens_run = (
        _req.single_author_max_tokens
        if _req.single_author_max_tokens is not None
        else SONNET_55_MAX_TOKENS_SINGLE_AUTHOR_ROUND
    )
    if (_req.run_arm or "simulation") == "single_author_baseline":
        config_snapshot.update(
            {
                "run_arm": "single_author_baseline",
                "single_author_max_tokens": single_author_max_tokens_run,
                "single_author_prompt_version": SINGLE_AUTHOR_PROMPT_VERSION,
                "context_union_rule": "collective_v1",
                "scope_tags": True,
                "same_round_instruction": True,
                "forbidden_prompt_substrings": list(scenario_cfg.forbidden_prompt_substrings),
                "rater_dialogue_allowlist": list(scenario_cfg.rater_dialogue_allowlist),
            }
        )

    if experiment_id is not None:
        config_snapshot["experiment"] = {
            "experiment_id": experiment_id,
            "step_index": experiment_step_index,
            "run_label": experiment_run_label,
        }

    study_label_resolved = resolve_study_label(_req.study_label)
    run_paid = is_run_paid(
        profile_resolution=profile_resolution,
        llm_provider=llm_provider,
        settings=settings,
        openai_compatible_api_key=openai_api_key_run,
    )
    pricing_keys_run = collect_pricing_keys_for_run(profile_resolution, llm_provider)
    spend_block: dict[str, Any] = dict(spend_snapshot or {})
    sim_id = preassigned_simulation_id
    if not skip_spend_gate:
        spend_block, sim_id, study_label_resolved = apply_queue_spend_gate(
            settings=settings,
            paid=run_paid,
            study_label=study_label_resolved,
            preflight_estimate_usd=float(preflight_est.estimated_cost_usd),
            pricing_keys=pricing_keys_run,
            spend_cap_sgd=_req.spend_cap_sgd,
            spend_override_reason=_req.spend_override_reason,
            run_arm=_req.run_arm,
            experiment_id=experiment_id,
            preassigned_simulation_id=preassigned_simulation_id,
        )
    elif sim_id is None:
        import uuid as _uuid

        sim_id = _uuid.uuid4().hex

    if study_label_resolved and (run_paid or study_label_resolved):
        config_snapshot["study_label"] = study_label_resolved
    if spend_block:
        config_snapshot["spend"] = spend_block
        if study_label_resolved:
            config_snapshot["study_label"] = study_label_resolved

    spend_meter = build_run_meter(
        settings=settings,
        simulation_id=sim_id,
        spend_block=spend_block,
        study_label=study_label_resolved,
        experiment_id=experiment_id,
        run_arm=_req.run_arm,
    )

    try:
        await create_simulation_run(
            settings.sqlite_path,
            name=name,
            scenario_id=_req.scenario_id,
            status="pending",
            total_rounds=_req.total_rounds,
            random_seed=_req.random_seed,
            prompt_version=prompt_version,
            model_used=model_used,
            config_snapshot=config_snapshot,
            experiment_id=experiment_id,
            study_label=study_label_resolved,
            simulation_id=sim_id,
        )
    except Exception:
        if spend_meter is not None:
            spend_meter.ledger.release_reservation(sim_id, note="create_run_failed")
        raise

    llm_log_path = llm_request_log_path(settings.transcript_dir, sim_id)

    if (_req.run_arm or "simulation") == "single_author_baseline":
        asyncio.create_task(
            run_single_author_task_guarded(
                sqlite_path=settings.sqlite_path,
                simulation_id=sim_id,
                spend_meter=spend_meter,
                spend_block=spend_block or None,
                scenario_id=_req.scenario_id,
                total_rounds=_req.total_rounds,
                agent_limit=_req.agent_limit,
                random_seed=_req.random_seed,
                prompt_version=prompt_version,
                model_used=model_used,
                lmstudio_model=lmstudio_model_run,
                lmstudio_base_url=lmstudio_base_url_run,
                llm_temperature=run_llm_temperature,
                llm_max_tokens=llm_max_tokens,
                working_memory_last_k=settings.working_memory_last_k,
                llm_provider=llm_provider,
                anthropic_api_key=settings.anthropic_api_key,
                anthropic_model=anthropic_model_run,
                peer_context_max_chars=settings.peer_context_max_chars,
                personas_for_run=personas_for_task,
                slot_overrides=slot_for_task,
                scenario_config=scenario_cfg,
                simulation_mode=_req.simulation_mode,
                speakers_per_round=_req.speakers_per_round,
                turn_order_policy=_req.turn_order_policy,
                visibility_policy=_req.visibility_policy,
                interaction_overlay=_req.interaction_overlay,
                network_neighbors=neighbors_map,
                visibility_effective=visibility_effective_str,
                convergence_threshold=_req.convergence_threshold,
                convergence_patience=_req.convergence_patience,
                round_summary_enabled=settings.round_summary_enabled,
                transcript_dir=settings.transcript_dir,
                routing_policy=llm_provider_to_routing_policy(llm_provider),
                routing_profile_local_id=profile_resolution.local_profile.profile_id,
                routing_profile_frontier_id=profile_resolution.frontier_profile.profile_id,
                openai_compatible_api_key=openai_api_key_run,
                anthropic_thinking=anthropic_req_cfg.thinking,
                anthropic_effort=anthropic_req_cfg.effort,
                llm_request_log_path=llm_log_path,
                single_author_max_tokens=single_author_max_tokens_run,
                fidelity_tiers=tier_list,
            )
        )
    else:
        asyncio.create_task(
            run_simulation_task_guarded(
            sqlite_path=settings.sqlite_path,
            simulation_id=sim_id,
            spend_meter=spend_meter,
            spend_block=spend_block or None,
            scenario_id=_req.scenario_id,
            total_rounds=_req.total_rounds,
            agent_limit=_req.agent_limit,
            random_seed=_req.random_seed,
            prompt_version=prompt_version,
            model_used=model_used,
            lmstudio_model=lmstudio_model_run,
            lmstudio_base_url=lmstudio_base_url_run,
            llm_temperature=run_llm_temperature,
            llm_max_tokens=llm_max_tokens,
            working_memory_last_k=settings.working_memory_last_k,
            llm_provider=llm_provider,
            anthropic_api_key=settings.anthropic_api_key,
            anthropic_model=anthropic_model_run,
            peer_context_max_chars=settings.peer_context_max_chars,
            rag_effective=rag_effective,
            embedding_model=embedding_model_used,
            rag_top_k=settings.rag_top_k,
            rag_chunk_size=settings.rag_chunk_size,
            rag_chunk_overlap=settings.rag_chunk_overlap,
            rag_max_inject_chars=settings.rag_max_inject_chars,
            personas_for_run=personas_for_task,
            slot_overrides=slot_for_task,
            roster_slot_indices=roster_slot_indices_for_task,
            system_framing_override=prompt_framing_override,
            allow_empty_active_rounds=inclusion_mode,
            scenario_config=scenario_cfg,
            simulation_mode=_req.simulation_mode,
            speakers_per_round=_req.speakers_per_round,
            turn_order_policy=_req.turn_order_policy,
            visibility_policy=_req.visibility_policy,
            interaction_overlay=_req.interaction_overlay,
            llm_concurrency_cap=llm_concurrency_cap,
            fidelity_tiers=tier_list,
            tier_3_dampening=tier_3_dampening,
            tier_3_noise_std=tier_3_noise_std,
            network_neighbors=neighbors_map,
            visibility_effective=visibility_effective_str,
            convergence_threshold=_req.convergence_threshold,
            convergence_patience=_req.convergence_patience,
            round_summary_enabled=settings.round_summary_enabled,
            transcript_dir=settings.transcript_dir,
            routing_policy=llm_provider_to_routing_policy(llm_provider),
            routing_profile_local_id=profile_resolution.local_profile.profile_id,
            routing_profile_frontier_id=profile_resolution.frontier_profile.profile_id,
            openai_compatible_api_key=openai_api_key_run,
            likert_self_report_enabled=likert_effective,
            likert_indicators=likert_indicators,
            importance_scoring_enabled=importance_effective,
            importance_prompt_version=importance_prompt_ver,
            importance_scoring_mode=importance_mode,
            weighted_retrieval_enabled=weighted_effective,
            retrieval_weight_recency=retrieval_weights.recency,
            retrieval_weight_importance=retrieval_weights.importance,
            retrieval_weight_relevance=retrieval_weights.relevance,
            reflection_enabled=reflection_effective,
            reflection_trigger_threshold=reflection_threshold,
            reflection_prompt_version=reflection_prompt_ver,
            anthropic_thinking=anthropic_req_cfg.thinking,
            anthropic_effort=anthropic_req_cfg.effort,
            llm_request_log_path=llm_log_path,
        )
    )

    return SimulationRunResponse(id=sim_id, warnings=run_warnings)


async def wait_for_simulation_terminal(
    *,
    sqlite_path: str,
    simulation_id: str,
    poll_interval: float = 0.4,
    timeout_seconds: float = 900.0,
) -> dict[str, Any]:
    """Poll until status is completed or failed, or raise TimeoutError."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        row = await get_simulation_run_status_only(sqlite_path, simulation_id=simulation_id)
        if row is None:
            raise RuntimeError(f"simulation {simulation_id} not found")
        st = str(row.get("status") or "")
        if st in ("completed", "failed"):
            return row
        await asyncio.sleep(poll_interval)
    raise TimeoutError(f"simulation {simulation_id} did not finish within {timeout_seconds}s")


@router.post("/simulations/preflight", response_model=PreflightResponse)
async def preflight_simulation(_req: SimulationRunRequest) -> PreflightResponse:
    """Estimate turns, cost envelope, and context pressure before queuing a run."""
    settings = get_settings()
    return await build_preflight_response(settings, _req)


@router.post("/simulations/run", response_model=SimulationRunResponse)
async def run_simulation(_req: SimulationRunRequest) -> SimulationRunResponse:
    settings = get_settings()
    return await queue_simulation_run(settings, _req)


@router.get("/simulations/{simulation_id}/sampling-report")
async def get_simulation_sampling_report(simulation_id: str) -> dict[str, Any]:
    """Researcher-readable view of ``config_snapshot.sampling_audit`` (Iteration 26)."""
    settings = get_settings()
    row = await get_simulation_status_and_config_snapshot(
        settings.sqlite_path, simulation_id=simulation_id
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Simulation not found")
    st = row["status"]
    if st in ("pending", "running"):
        raise HTTPException(
            status_code=409,
            detail="Simulation not finished; sampling-report is available after the run completes or fails.",
        )
    try:
        return build_sampling_report_json(row.get("config_snapshot"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/simulations/{simulation_id}/rater-transcript", response_class=PlainTextResponse)
async def get_simulation_rater_transcript(simulation_id: str) -> PlainTextResponse:
    """Arm-neutral transcript text for rater packets (M-BASELINE)."""
    settings = get_settings()
    row = await get_simulation_run_status_only(settings.sqlite_path, simulation_id=simulation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Simulation not found")
    st = str(row.get("status") or "")
    if st in ("pending", "running"):
        raise HTTPException(
            status_code=409,
            detail="Simulation not finished; rater-transcript is available after the run completes or fails.",
        )
    body = await render_rater_transcript(settings.sqlite_path, simulation_id=simulation_id)
    return PlainTextResponse(body, media_type="text/markdown; charset=utf-8")


@router.get("/simulations/{simulation_id}/memory-context-report")
async def get_simulation_memory_context_report(simulation_id: str) -> dict[str, Any]:
    """JSON summary of per-turn memory inclusion/exclusion (senna-iter-45)."""
    settings = get_settings()
    row = await get_simulation_run_status_only(settings.sqlite_path, simulation_id=simulation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Simulation not found")
    st = row["status"]
    if st in ("pending", "running"):
        raise HTTPException(
            status_code=409,
            detail="Simulation not finished; memory-context-report is available after the run completes or fails.",
        )
    bundle = await get_simulation_export_bundle(settings.sqlite_path, simulation_id=simulation_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="Simulation not found")
    try:
        return build_memory_context_report_json(bundle)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/simulations/{simulation_id}/architectural-interview-report")
async def get_simulation_architectural_interview_report(simulation_id: str) -> dict[str, Any]:
    """JSON summary of post-run architectural diagnostic interview (senna-iter-47)."""
    settings = get_settings()
    row = await get_simulation_run_status_only(settings.sqlite_path, simulation_id=simulation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Simulation not found")
    st = row["status"]
    if st in ("pending", "running"):
        raise HTTPException(
            status_code=409,
            detail=(
                "Simulation not finished; architectural-interview-report is available "
                "after the run completes or fails."
            ),
        )
    bundle = await get_simulation_export_bundle(settings.sqlite_path, simulation_id=simulation_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="Simulation not found")
    try:
        return build_architectural_interview_report_json(bundle)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/simulations/{simulation_id}/export.json")
async def export_simulation_json(simulation_id: str) -> JSONResponse:
    settings = get_settings()
    bundle = await get_simulation_export_bundle(settings.sqlite_path, simulation_id=simulation_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="Simulation not found")
    payload = {
        "export_version": EXPORT_VERSION,
        **bundle,
        "cohort_summary": compute_cohort_summary(bundle.get("agent_state_snapshots") or []),
    }
    return JSONResponse(content=payload)


@router.get("/simulations/{simulation_id}/export.zip")
async def export_simulation_zip(simulation_id: str) -> Response:
    settings = get_settings()
    bundle = await get_simulation_export_bundle(settings.sqlite_path, simulation_id=simulation_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="Simulation not found")
    zip_bytes = build_export_zip(bundle)
    filename = f"senna_run_{simulation_id}.zip"
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/simulations/{simulation_id}", response_model=SimulationStatusResponse)
async def get_simulation(simulation_id: str) -> SimulationStatusResponse:
    settings = get_settings()
    res = await get_simulation_status_with_transcript(
        settings.sqlite_path,
        simulation_id=simulation_id,
    )
    if res is None:
        raise HTTPException(status_code=404, detail="Simulation not found")
    return SimulationStatusResponse(
        id=res["id"],
        status=res["status"],
        current_round=res["current_round"],
        total_rounds=res["total_rounds"],
        failure_reason=res.get("failure_reason"),
        converged_at_round=res.get("converged_at_round"),
        config_snapshot=res.get("config_snapshot"),
        transcript=res["transcript"],
        state_timeline=res.get("state_timeline", []),
        outcome_indicators=res.get("outcome_indicators", []),
        validity_notes=res.get("validity_notes", []),
        economics=res.get("economics"),
    )


@router.post("/simulations/{simulation_id}/validity-notes", response_model=dict[str, str])
async def create_validity_note(simulation_id: str, body: ValidityNoteCreate) -> dict[str, str]:
    settings = get_settings()
    if not await simulation_exists(settings.sqlite_path, simulation_id):
        raise HTTPException(status_code=404, detail="Simulation not found")
    total = await get_simulation_total_rounds(settings.sqlite_path, simulation_id)
    if body.round_number is not None and total is not None:
        if body.round_number < 1 or body.round_number > total:
            raise HTTPException(
                status_code=400,
                detail=f"round_number must be between 1 and {total} for this run",
            )
    note_id = await insert_validity_note(
        settings.sqlite_path,
        simulation_id=simulation_id,
        round_number=body.round_number,
        rater_id=body.rater_id,
        face_score=body.face_score,
        face_rubric=body.face_rubric,
        construct_score=body.construct_score,
        construct_rubric=body.construct_rubric,
        predictive_score=body.predictive_score,
        predictive_rubric=body.predictive_rubric,
        notes=body.notes,
    )
    return {"id": note_id}


def _clip_transcript_for_analysis(
    transcript: list[dict[str, Any]],
    *,
    max_turns: int = ANALYZE_TRANSCRIPT_MAX_TURNS_FIRST_PASS,
    max_response_chars: int = ANALYZE_RAW_RESPONSE_MAX_CHARS_FIRST_PASS,
) -> tuple[list[dict[str, Any]], str | None]:
    note = None
    t = transcript
    if len(t) > max_turns:
        head = max_turns // 2
        tail = max_turns - head
        t = t[:head] + t[-tail:]
        note = f"transcript_clipped: first {head} + last {tail} of {len(transcript)} turns"
    out: list[dict[str, Any]] = []
    for row in t:
        rr = str(row.get("raw_response") or "")
        if len(rr) > max_response_chars:
            rr = rr[:max_response_chars] + "…[truncated]"
        out.append(
            {
                "round_number": row.get("round_number"),
                "turn_index": row.get("turn_index"),
                "agent_id": row.get("agent_id"),
                "agent_role": row.get("agent_role"),
                "agent_name": row.get("agent_name"),
                "interaction_type": row.get("interaction_type"),
                "target_scope": row.get("target_scope"),
                "intent_tag": row.get("intent_tag"),
                "raw_response": rr,
            }
        )
    return out, note


def _bundle_slice_for_analysis(bundle: dict[str, Any]) -> dict[str, Any]:
    run = bundle.get("run") or {}
    transcript, clip_note = _clip_transcript_for_analysis(bundle.get("transcript") or [])
    slim_run = {
        k: run[k]
        for k in (
            "id",
            "name",
            "scenario_id",
            "status",
            "total_rounds",
            "current_round",
            "random_seed",
            "prompt_version",
            "model_used",
            "created_at",
            "completed_at",
        )
        if k in run
    }
    slim_run["config_snapshot"] = run.get("config_snapshot")
    out: dict[str, Any] = {
        "run": slim_run,
        "transcript": transcript,
        "outcome_indicators": (bundle.get("outcome_indicators") or [])[-30:],
        "state_timeline": (bundle.get("state_timeline") or [])[-20:],
        "validity_notes": bundle.get("validity_notes") or [],
    }
    if clip_note:
        out["_bundle_notes"] = [clip_note]
    return out


class SimulationAnalyzeRequest(BaseModel):
    research_question: str = Field(..., min_length=4, max_length=8000)
    max_tokens: int | None = Field(default=None, ge=256, le=8192)


class SimulationAnalyzeResponse(BaseModel):
    key_findings: list[str] = Field(default_factory=list)
    per_agent_summary: dict[str, str] = Field(default_factory=dict)
    trajectory_narrative: str = ""
    suggested_follow_ups: list[str] = Field(default_factory=list)
    raw_llm_text: str = ""


_ANALYZE_SYSTEM = """You are a qualitative research assistant for policy simulation transcripts.
You receive a JSON export bundle (run metadata, clipped transcript, outcomes, timeline).
Answer the user's research question with structured insights.

Return ONLY valid JSON (no markdown fences) with this shape:
{
  "key_findings": ["string", ...],
  "per_agent_summary": {"agent_id_or_name": "short summary", ...},
  "trajectory_narrative": "single cohesive narrative string",
  "suggested_follow_ups": ["string", ...]
}
Use agent_id from the transcript when possible for per_agent_summary keys.
"""


@router.post("/simulations/{simulation_id}/analyze", response_model=SimulationAnalyzeResponse)
async def analyze_simulation_export(
    simulation_id: str,
    body: SimulationAnalyzeRequest,
) -> SimulationAnalyzeResponse:
    """
    Stateless LLM analysis over the export bundle + research_question (Iteration 16).
    Does not write to the database.

    When server ``llm_provider`` is ``hybrid``, this endpoint uses LM Studio (same as bulk
    simulation turns). Use ``anthropic`` in settings for frontier-only analysis.
    """
    settings = get_settings()
    bundle = await get_simulation_export_bundle(settings.sqlite_path, simulation_id=simulation_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="Simulation not found")
    run = bundle.get("run") or {}
    if str(run.get("status") or "") != "completed":
        raise HTTPException(
            status_code=409,
            detail="Analysis requires a completed simulation run",
        )

    payload = _bundle_slice_for_analysis(bundle)
    blob = json.dumps(payload, ensure_ascii=False)
    if len(blob) > ANALYZE_LLM_JSON_CHAR_BUDGET:
        tr = payload["transcript"]
        if len(tr) > ANALYZE_TRANSCRIPT_COUNT_FOR_SECOND_RECLIP:
            n = ANALYZE_TRANSCRIPT_KEEP_HEAD_TAIL
            payload["transcript"] = tr[:n] + tr[-n:]
            payload.setdefault("_bundle_notes", []).append("transcript_reclipped: hard char budget")
        else:
            cap2 = ANALYZE_RAW_RESPONSE_MAX_CHARS_SECOND_PASS
            for row in payload["transcript"]:
                rr = str(row.get("raw_response") or "")
                if len(rr) > cap2:
                    row["raw_response"] = rr[:cap2] + "…[truncated]"
            payload.setdefault("_bundle_notes", []).append("raw_response_shortened: hard char budget")
        blob = json.dumps(payload, ensure_ascii=False)

    user_prompt = (
        f"Research question:\n{body.research_question}\n\n"
        f"Export bundle (JSON):\n{blob}"
    )

    max_tok = body.max_tokens if body.max_tokens is not None else min(4096, settings.llm_max_tokens)
    provider = settings.llm_provider
    try:
        raw = (
            await llm_complete(
                provider=provider if provider in ("lmstudio", "anthropic") else "lmstudio",
                messages=[
                    {"role": "system", "content": _ANALYZE_SYSTEM},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.4,
                max_tokens=max_tok,
                lmstudio_base_url=settings.lmstudio_base_url,
                lmstudio_model=settings.lmstudio_model,
                anthropic_api_key=settings.anthropic_api_key,
                anthropic_model=settings.anthropic_model,
                settings=settings,
                llm_call_site="analyze_simulation",
            )
        ).text
    except Exception as e:
        logger.warning("analyze_simulation LLM failed for %s: %s", simulation_id, e)
        raise HTTPException(status_code=502, detail=f"LLM call failed: {e}") from e

    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        lines = [ln for ln in lines if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                parsed = json.loads(m.group(0))
            except json.JSONDecodeError:
                parsed = {}
        else:
            parsed = {}

    if not isinstance(parsed, dict):
        parsed = {}

    def _str_list(key: str) -> list[str]:
        v = parsed.get(key, [])
        if not isinstance(v, list):
            return []
        return [str(x) for x in v if str(x).strip()]

    def _agent_map(key: str) -> dict[str, str]:
        v = parsed.get(key, {})
        if not isinstance(v, dict):
            return {}
        return {str(k): str(val) for k, val in v.items() if str(val).strip()}

    return SimulationAnalyzeResponse(
        key_findings=_str_list("key_findings"),
        per_agent_summary=_agent_map("per_agent_summary"),
        trajectory_narrative=str(parsed.get("trajectory_narrative") or "")[:32000],
        suggested_follow_ups=_str_list("suggested_follow_ups"),
        raw_llm_text=raw[:4000],
    )

