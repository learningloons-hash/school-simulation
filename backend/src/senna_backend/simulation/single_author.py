"""Single-author baseline simulation runner (M-BASELINE)."""

from __future__ import annotations

import hashlib
import json
import logging
import random
import time
import uuid
from typing import Any

from senna_backend.config import get_settings
from senna_backend.db.repo import (
    delete_agent_context_inclusion_for_round,
    delete_agent_turns_for_round,
    insert_agent_context_inclusion_batch,
    insert_agent_state_snapshot,
    insert_agent_turn,
    insert_global_state_snapshot,
    insert_round_outcome,
    insert_single_author_round_call,
    merge_simulation_config_snapshot,
    set_simulation_status,
    update_simulation_token_totals,
    upsert_round_summary,
    get_turns_for_round,
)
from senna_backend.llm.anthropic_request import (
    RunLLMExtras,
    resolve_anthropic_request_config,
    sonnet_55_effective_max_tokens,
)
from senna_backend.llm.llm_request_log import LLMRequestLogger
from senna_backend.llm.model_profiles import ANTHROPIC_DEFAULT_ID, LOCAL_LMSTUDIO_DEFAULT_ID
from senna_backend.llm.prompt_templates import build_system_prompt, simplified_persona_prompt
from senna_backend.llm.round_summary import build_round_summary
from senna_backend.llm.router import LLMCompletion, effective_model_id, llm_complete
from senna_backend.spend.errors import SpendGuardHalt
from senna_backend.llm.routing_policies import (
    llm_provider_to_routing_policy,
    resolve_effective_profile_id,
)
from senna_backend.llm.single_author_prompt import (
    DEFAULT_FORBIDDEN_PROMPT_SUBSTRINGS,
    SingleAuthorSlot,
    build_single_author_system_prompt,
    build_single_author_user_prompt,
    parse_single_author_round,
    validate_frozen_single_author_material,
)
from senna_backend.roster.csv_roster import personas_for_run as build_personas_for_agent_limit
from senna_backend.scenarios.registry import PersonaTemplate, ScenarioConfig, get_scenario
from senna_backend.simulation.agent_context import attribute_sections_for_snapshot
from senna_backend.simulation.context_union import build_round_context_union
from senna_backend.simulation.memory_context import build_single_author_union_inclusion_records
from senna_backend.simulation.interaction_policy import (
    VisibilityPolicy,
    apply_turn_order,
    build_interaction_policy,
)
from senna_backend.simulation.orchestrator import (
    AgentInstance,
    _agents_for_round,
    _apply_state_from_response,
    _build_agent_instances,
    _build_interaction_plan,
    _clamp,
    _group_labels_for_persona,
    _initial_state_from_persona,
    _policy_event_for_round,
    _population_convergence_delta,
)
from senna_backend.simulation.roster_windows import (
    absence_notice_for_round,
    active_agent_ids_for_round,
    agents_active_both_rounds,
    is_active,
    join_round as roster_join_round,
    render_handover_note,
    resolve_activity_windows,
    roster_windows_config_snapshot,
    windowing_active,
)
from senna_backend.simulation.transcript_writer import (
    append_round_to_transcript,
    close_transcript,
    open_transcript,
)

logger = logging.getLogger("senna_backend.simulation.single_author")


def _programme_type_from_scenario(scenario: ScenarioConfig) -> str:
    ctx = scenario.context or {}
    for key in ("programme_type", "programme", "initiative_type"):
        raw = ctx.get(key)
        if raw is not None and str(raw).strip():
            return str(raw).strip()
    return scenario.name or "unspecified"


def _format_policy_schedule_text(scenario: ScenarioConfig, total_rounds: int) -> str:
    lines: list[str] = []
    for r in range(1, max(1, int(total_rounds)) + 1):
        lines.append(f"Round {r}: {_policy_event_for_round(scenario, r)}")
    return "\n".join(lines)


def _format_activity_windows_text(
    agents: list[AgentInstance],
    windows: dict[str, Any],
    *,
    roster_windowing: bool,
) -> str:
    if not roster_windowing:
        return "All agents are active every round."
    lines: list[str] = []
    for agent in agents:
        w = windows[agent.agent_id]
        suffix = f" — {w.absence_reason}" if getattr(w, "absence_reason", "") else ""
        lines.append(
            f"{agent.name} ({agent.agent_id}): rounds "
            f"{w.active_from_round}–{w.active_until_round}{suffix}"
        )
    return "\n".join(lines)


def _prompt_sha256(system_prompt: str, user_prompt: str) -> str:
    blob = f"[SYSTEM]\n{system_prompt}\n\n[USER]\n{user_prompt}"
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _round_attempt_failed(
    *,
    completion: LLMCompletion | None,
    parse_ok: bool,
    llm_error: bool,
) -> bool:
    if llm_error:
        return True
    if completion is not None and (completion.stop_reason or "").strip().lower() == "max_tokens":
        return True
    if not parse_ok:
        return True
    return False


async def run_single_author_task(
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
    personas_for_run: list[PersonaTemplate] | None = None,
    slot_overrides: list[dict[str, Any]] | None = None,
    scenario_config: ScenarioConfig | None = None,
    simulation_mode: str = "full_round_robin",
    speakers_per_round: int = 2,
    turn_order_policy: str = "round_robin",
    visibility_policy: str = "full",
    interaction_overlay: str = "none",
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
    anthropic_thinking: dict[str, str] | None = None,
    anthropic_effort: str | None = None,
    llm_request_log_path: str | None = None,
    single_author_max_tokens: int,
    fidelity_tiers: list[int] | None = None,
) -> None:
    mode = (llm_provider or "lmstudio").strip().lower()
    if mode == "hybrid":
        raise ValueError("single_author_baseline does not support llm_provider='hybrid'")
    if mode not in ("lmstudio", "anthropic"):
        raise ValueError(f"Unknown llm_provider {llm_provider!r}; expected 'lmstudio' or 'anthropic'")

    effective_provider: str = "anthropic" if mode == "anthropic" else "lmstudio"
    policy = routing_policy or llm_provider_to_routing_policy(mode)
    local_profile_id = routing_profile_local_id or LOCAL_LMSTUDIO_DEFAULT_ID
    frontier_profile_id = routing_profile_frontier_id or ANTHROPIC_DEFAULT_ID

    run_settings = get_settings()
    anthropic_req_cfg = resolve_anthropic_request_config(
        model_id=anthropic_model,
        settings=run_settings,
        request_thinking_type=(anthropic_thinking or {}).get("type") if anthropic_thinking else None,
        request_effort=anthropic_effort,
        random_seed=random_seed,
    )
    req_logger = (
        LLMRequestLogger(path=llm_request_log_path, simulation_id=simulation_id)
        if llm_request_log_path
        else None
    )
    run_llm_extras = RunLLMExtras(anthropic_config=anthropic_req_cfg, request_logger=req_logger)

    random.seed(random_seed)
    scenario = scenario_config if scenario_config is not None else get_scenario(scenario_id)
    if scenario.scenario_id != scenario_id:
        raise ValueError(
            f"scenario_config.scenario_id {scenario.scenario_id!r} does not match request {scenario_id!r}"
        )
    personas = (
        personas_for_run
        if personas_for_run is not None
        else build_personas_for_agent_limit(scenario, agent_limit, None)
    )
    if len(personas) != agent_limit:
        raise ValueError(f"personas_for_run length {len(personas)} != agent_limit {agent_limit}")

    agents = _build_agent_instances(
        scenario, personas, slot_overrides=slot_overrides, fidelity_tiers=fidelity_tiers
    )
    agent_states = {agent.agent_id: _initial_state_from_persona(agent.persona) for agent in agents}
    agent_ids_ordered = [a.agent_id for a in agents]
    activity_windows, _window_resolve_warnings = resolve_activity_windows(
        agent_ids_ordered,
        personas,
        total_rounds,
    )
    roster_windowing = windowing_active(activity_windows, total_rounds)
    roster_windows_cfg = scenario.roster_windows
    handover_notes_by_agent: dict[str, str] = {}
    absence_scope = (
        roster_windows_cfg.absence_notice_scope if roster_windows_cfg is not None else "all_inactive"
    )
    agents_by_id = {a.agent_id: (a.name, a.role) for a in agents}
    previous_readiness = 0.0
    sim_mode = (simulation_mode or "full_round_robin").strip().lower()
    effective_overlay = interaction_overlay or getattr(scenario, "interaction_overlay", "none") or "none"
    interaction_policy = build_interaction_policy(
        turn_order_policy=turn_order_policy,
        visibility_policy=visibility_policy,
        interaction_overlay=effective_overlay,
    )
    ve_raw = (visibility_effective or "").strip().lower()
    if ve_raw == "full":
        ve_raw = "broadcast"
    if ve_raw:
        effective_visibility = VisibilityPolicy(ve_raw)
    else:
        effective_visibility = interaction_policy.visibility_policy

    await set_simulation_status(sqlite_path, simulation_id=simulation_id, status="running", current_round=0)

    conv_streak = 0
    prev_agent_triples: dict[str, tuple[float, float, float]] | None = None
    patience = max(1, int(convergence_patience)) if convergence_threshold is not None else 0
    run_in_acc = 0
    run_out_acc = 0
    rounds_retried = 0
    truncated_attempts = 0
    discarded_outside_text_chars = 0
    forbidden_dialogue_hits = 0
    state_update_source_counts: dict[str, int] = {
        "model_parsed": 0,
        "repaired": 0,
        "keyword_fallback": 0,
    }
    extra_forbidden = tuple(scenario.forbidden_prompt_substrings or ())

    policy_schedule_text = _format_policy_schedule_text(scenario, total_rounds)
    activity_windows_text = _format_activity_windows_text(
        agents,
        activity_windows,
        roster_windowing=roster_windowing,
    )
    programme_type = _programme_type_from_scenario(scenario)
    system_prompt_round = build_single_author_system_prompt(
        scenario_title=scenario.name,
        programme_type=programme_type,
    )

    if round_summary_enabled:
        agent_roster = [(a.name, a.role) for a in agents]
        active_roster = None
        if roster_windowing:
            active_roster = [
                (
                    a.name,
                    a.role,
                    f"{activity_windows[a.agent_id].active_from_round}–{activity_windows[a.agent_id].active_until_round}",
                )
                for a in agents
            ]
        await open_transcript(
            transcript_dir,
            simulation_id=simulation_id,
            scenario_id=scenario_id,
            agent_names=agent_roster,
            total_rounds=total_rounds,
            model_used=model_used,
            agent_active_rounds=active_roster,
            run_arm="single_author_baseline",
        )

    def _audit_payload() -> dict[str, Any]:
        return {
            "rounds_retried": rounds_retried,
            "truncated_attempts": truncated_attempts,
            "discarded_outside_text_chars": discarded_outside_text_chars,
            "forbidden_dialogue_hits": forbidden_dialogue_hits,
            "state_update_source": dict(state_update_source_counts),
        }

    async def _fail_run(*, round_number: int, reason: str) -> None:
        await delete_agent_context_inclusion_for_round(
            sqlite_path,
            simulation_id=simulation_id,
            round_number=round_number,
        )
        await delete_agent_turns_for_round(
            sqlite_path,
            simulation_id=simulation_id,
            round_number=round_number,
        )
        await set_simulation_status(
            sqlite_path,
            simulation_id=simulation_id,
            status="failed",
            current_round=round_number,
            failure_reason=reason[:2000],
        )
        if round_summary_enabled:
            await close_transcript(
                transcript_dir,
                simulation_id=simulation_id,
                completed_rounds=max(0, round_number - 1),
                status="failed",
            )

    for round_number in range(1, total_rounds + 1):
        policy_event = _policy_event_for_round(scenario, round_number)
        roster_pool = agents
        if roster_windowing:
            roster_pool = [a for a in agents if is_active(activity_windows[a.agent_id], round_number)]
        round_agents = _agents_for_round(
            roster_pool,
            round_number=round_number,
            simulation_mode=sim_mode,
            speakers_per_round=speakers_per_round,
            random_seed=random_seed,
        )
        round_agents = apply_turn_order(round_agents, interaction_policy)
        spoke_ids = frozenset(a.agent_id for a in round_agents)

        ctx_union = await build_round_context_union(
            sqlite_path=sqlite_path,
            simulation_id=simulation_id,
            round_number=round_number,
            round_agents=round_agents,
            full_roster_len=len(agents),
            sim_mode=sim_mode,
            working_memory_last_k=working_memory_last_k,
            peer_context_max_chars=peer_context_max_chars,
            interaction_policy=interaction_policy,
            effective_visibility=effective_visibility,
            network_neighbors=network_neighbors,
            spoke_ids=spoke_ids,
            round_summary_enabled=round_summary_enabled,
            activity_windows=activity_windows,
            roster_windowing=roster_windowing,
        )

        candidate_rows: dict[str, dict[str, Any]] = {}
        for slice_ in ctx_union.per_agent.values():
            for row in slice_.own_clipped_rows + slice_.peer_rows:
                tid = str(row.get("id") or "")
                if tid:
                    candidate_rows[tid] = dict(row)
        for line in list(ctx_union.union_turn_lines) + list(ctx_union.summary_lines):
            lowered = line.lower()
            for token in DEFAULT_FORBIDDEN_PROMPT_SUBSTRINGS:
                if token in lowered:
                    forbidden_dialogue_hits += 1
            for token in extra_forbidden:
                if token in lowered:
                    forbidden_dialogue_hits += 1

        slots: list[SingleAuthorSlot] = []
        expected_slots: list[tuple[int, str]] = []
        for turn_index, agent in enumerate(round_agents, start=1):
            interaction_plan = _build_interaction_plan(
                round_agents,
                round_number,
                turn_index,
                policy=interaction_policy,
            )
            slice_ = ctx_union.per_agent[agent.agent_id]
            known_ids = tuple(sorted(slice_.own_turn_ids | slice_.peer_turn_ids))
            known_sums = tuple(slice_.summary_rounds)

            handover_kw: str | None = None
            if roster_windowing and roster_windows_cfg and roster_windows_cfg.handover_template:
                w = activity_windows[agent.agent_id]
                jr = roster_join_round(w)
                if jr is not None and round_number == jr:
                    rendered = render_handover_note(
                        roster_windows_cfg.handover_template,
                        name=agent.name,
                        role=agent.role,
                        join_round=jr,
                        total_rounds=total_rounds,
                        join_policy_event=_policy_event_for_round(scenario, jr),
                    )
                    handover_notes_by_agent[agent.agent_id] = rendered
                    handover_kw = rendered

            state = agent_states[agent.agent_id]
            state_dict = {
                "support_level": state.support_level,
                "resistance_level": state.resistance_level,
                "workload_stress": state.workload_stress,
                "belief_posture": state.belief_posture,
            }
            tier = int(agent.fidelity_tier or 1)
            if tier == 2:
                slot_system = simplified_persona_prompt(
                    scenario_id=scenario_id,
                    role=agent.role,
                    name=agent.name,
                    style_cues=agent.persona.style_cues,
                    beliefs=agent.persona.beliefs,
                    state=state_dict,
                    prompt_version=prompt_version,
                    organisational_context=scenario.context,
                )
            else:
                slot_system = build_system_prompt(
                    scenario_id=scenario_id,
                    role=agent.role,
                    name=agent.name,
                    style_cues=agent.persona.style_cues,
                    beliefs=agent.persona.beliefs,
                    demographics=agent.context.to_prompt_demographics(),
                    state=state_dict,
                    prompt_version=prompt_version,
                    psychological_profile=agent.persona.psychological_profile,
                    implementation_profile=agent.persona.implementation_profile,
                    group_affiliations=_group_labels_for_persona(scenario, agent.persona),
                    identity=agent.context.identity,
                    attitudes=agent.context.attitudes,
                    personal_history=agent.context.personal_history,
                    organisational_context=scenario.context,
                )
            slots.append(
                SingleAuthorSlot(
                    turn_index=turn_index,
                    agent_id=agent.agent_id,
                    agent_name=agent.name,
                    system_prompt=slot_system,
                    interaction_type=interaction_plan.interaction_type,
                    target_scope=interaction_plan.target_scope,
                    target_agent_name=interaction_plan.target_agent_name,
                    intent_tag=interaction_plan.intent_tag,
                    handover_note=handover_kw,
                    known_turn_ids=known_ids,
                    known_summary_rounds=known_sums,
                )
            )
            expected_slots.append((turn_index, agent.agent_id))

        absence_kw: str | None = None
        if roster_windowing:
            absence_kw = absence_notice_for_round(
                activity_windows,
                agents_by_id,
                agent_ids_ordered,
                round_number,
                absence_scope,
            )

        try:
            validate_frozen_single_author_material(
                scenario_title=scenario.name,
                programme_type=programme_type,
                policy_schedule_text=policy_schedule_text,
                activity_windows_text=activity_windows_text,
                slot_persona_blocks=[s.system_prompt for s in slots],
                handover_notes=[s.handover_note or "" for s in slots],
                extra_forbidden=extra_forbidden,
            )
        except ValueError as forbidden_err:
            await set_simulation_status(
                sqlite_path,
                simulation_id=simulation_id,
                status="failed",
                current_round=0,
                failure_reason=str(forbidden_err)[:2000],
            )
            await merge_simulation_config_snapshot(
                sqlite_path,
                simulation_id=simulation_id,
                updates={"single_author_audit": _audit_payload()},
            )
            return

        user_prompt = build_single_author_user_prompt(
            round_number=round_number,
            policy_event=policy_event,
            policy_schedule_text=policy_schedule_text,
            activity_windows_text=activity_windows_text,
            absence_notice=absence_kw,
            summary_lines=list(ctx_union.summary_lines),
            union_turn_lines=list(ctx_union.union_turn_lines),
            slots=slots,
        )
        raw_prompt = f"[SYSTEM]\n{system_prompt_round}\n\n[USER]\n{user_prompt}"
        wire_max_tokens = single_author_max_tokens
        if effective_provider == "anthropic":
            wire_max_tokens = sonnet_55_effective_max_tokens(
                anthropic_model, single_author_max_tokens, "single_author_round"
            )
        prompt_sha = _prompt_sha256(system_prompt_round, user_prompt)
        effective_profile_id = resolve_effective_profile_id(
            routing_policy=policy,
            turn_index=1,
            local_profile_id=local_profile_id,
            frontier_profile_id=frontier_profile_id,
        )
        eff_model = effective_model_id(
            provider=effective_provider,  # type: ignore[arg-type]
            lmstudio_model=lmstudio_model,
            anthropic_model=anthropic_model,
        )
        thinking_json = (
            json.dumps(anthropic_req_cfg.payload_thinking())
            if anthropic_req_cfg.payload_thinking()
            else None
        )
        effort_str = anthropic_req_cfg.payload_effort()

        round_start = time.perf_counter()
        round_succeeded = False
        parsed = None
        completion: LLMCompletion | None = None
        round_in_tok: int | None = None
        round_out_tok: int | None = None
        successful_round_call_id: str | None = None

        for attempt in (1, 2):
            round_call_id = uuid.uuid4().hex
            llm_error = False
            response_text: str | None = None
            in_tok: int | None = None
            out_tok: int | None = None
            stop_reason: str | None = None
            try:
                llm_kw = run_llm_extras.llm_complete_kwargs()
                llm_kw["llm_request_context"] = {
                    "call_site": "single_author_round",
                    "round_number": round_number,
                    "attempt": attempt,
                }
                completion = await llm_complete(
                    provider=effective_provider,  # type: ignore[arg-type]
                    messages=[
                        {"role": "system", "content": system_prompt_round},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=llm_temperature,
                    max_tokens=single_author_max_tokens,
                    lmstudio_base_url=lmstudio_base_url,
                    lmstudio_model=lmstudio_model,
                    anthropic_api_key=anthropic_api_key,
                    anthropic_model=anthropic_model,
                    openai_compatible_api_key=openai_compatible_api_key,
                    settings=run_settings,
                    llm_call_site="single_author_round",
                    **llm_kw,
                )
                response_text = completion.text
                in_tok = completion.input_tokens
                out_tok = completion.output_tokens
                stop_reason = completion.stop_reason
            except SpendGuardHalt:
                raise
            except Exception as llm_err:
                llm_error = True
                logger.error(
                    "single_author_llm_error simulation_id=%s round=%s attempt=%s error=%s",
                    simulation_id[:12],
                    round_number,
                    attempt,
                    llm_err,
                )

            parse_ok = False
            parsed = None
            missing_json: str | None = None
            outside_chars: int | None = None
            if response_text is not None and not llm_error:
                parsed = parse_single_author_round(response_text, expected_slots)
                parse_ok = parsed.complete
                outside_chars = parsed.outside_text_chars
                if outside_chars:
                    discarded_outside_text_chars += int(outside_chars)
                if parsed.missing_slots:
                    missing_json = json.dumps(list(parsed.missing_slots))

            if (completion is not None and (stop_reason or "").strip().lower() == "max_tokens"):
                truncated_attempts += 1

            await insert_single_author_round_call(
                sqlite_path,
                call_id=round_call_id,
                simulation_id=simulation_id,
                round_number=round_number,
                attempt=attempt,
                prompt_sha256=prompt_sha,
                prompt_text=raw_prompt,
                response_text=response_text,
                stop_reason=stop_reason,
                input_tokens=in_tok,
                output_tokens=out_tok,
                effective_model=eff_model,
                thinking=thinking_json,
                effort=effort_str,
                max_tokens=(
                    completion.wire_max_tokens
                    if completion is not None and completion.wire_max_tokens is not None
                    else wire_max_tokens
                ),
                parse_ok=parse_ok,
                missing_slots_json=missing_json,
                outside_text_chars=outside_chars,
            )

            failed = _round_attempt_failed(
                completion=completion,
                parse_ok=parse_ok,
                llm_error=llm_error,
            )
            if not failed:
                round_succeeded = True
                successful_round_call_id = round_call_id
                round_in_tok = in_tok
                round_out_tok = out_tok
                if in_tok is not None:
                    run_in_acc += in_tok
                if out_tok is not None:
                    run_out_acc += out_tok
                break
            if attempt == 1:
                rounds_retried += 1
                logger.warning(
                    "single_author_round_retry simulation_id=%s round=%s",
                    simulation_id[:12],
                    round_number,
                )

        if not round_succeeded or parsed is None or not parsed.complete:
            reason = (
                f"single_author round {round_number} failed after retry "
                f"(truncation, parse, or provider error)"
            )
            await _fail_run(round_number=round_number, reason=reason)
            await merge_simulation_config_snapshot(
                sqlite_path,
                simulation_id=simulation_id,
                updates={"single_author_audit": _audit_payload()},
            )
            return

        inclusion_records = build_single_author_union_inclusion_records(
            round_number=round_number,
            union_turn_rows=ctx_union.union_turn_rows,
            candidate_turn_rows=list(candidate_rows.values()),
            turn_scope_by_id=ctx_union.turn_scope_by_id,
        )
        if inclusion_records:
            from dataclasses import asdict

            try:
                await insert_agent_context_inclusion_batch(
                    sqlite_path,
                    simulation_id=simulation_id,
                    records=[asdict(r) for r in inclusion_records],
                )
            except Exception:
                logger.exception(
                    "single_author memory context logging failed sim=%s round=%s",
                    simulation_id[:12],
                    round_number,
                )

        round_wall_ms = int((time.perf_counter() - round_start) * 1000)
        round_conflict_events = 0
        parse_by_key = {(p.turn_index, p.agent_id): p for p in parsed.turns}
        raw_prompt_ref = (
            f"sha256:{prompt_sha};single_author_round_call:{successful_round_call_id}"
            if successful_round_call_id
            else f"sha256:{prompt_sha}"
        )

        for turn_index, agent in enumerate(round_agents, start=1):
            parsed_turn = parse_by_key.get((turn_index, agent.agent_id))
            if parsed_turn is None:
                continue
            raw_response = parsed_turn.raw_response
            interaction_plan = _build_interaction_plan(
                round_agents,
                round_number,
                turn_index,
                policy=interaction_policy,
            )
            state = agent_states[agent.agent_id]
            updated_state, conflict_flag, state_update_source = _apply_state_from_response(
                state,
                raw_response,
            )
            agent_states[agent.agent_id] = updated_state
            round_conflict_events += int(conflict_flag)
            src_key = str(state_update_source or "model_parsed")
            if src_key in state_update_source_counts:
                state_update_source_counts[src_key] += 1

            await insert_agent_turn(
                sqlite_path,
                simulation_id=simulation_id,
                round_number=round_number,
                turn_index=turn_index,
                agent_id=agent.agent_id,
                agent_role=agent.role,
                agent_name=agent.name,
                interaction_type=interaction_plan.interaction_type,
                target_scope=interaction_plan.target_scope,
                target_agent_id=interaction_plan.target_agent_id,
                target_agent_name=interaction_plan.target_agent_name,
                intent_tag=interaction_plan.intent_tag,
                raw_prompt=raw_prompt_ref,
                raw_response=raw_response,
                latency_ms=round_wall_ms if turn_index == 1 else 0,
                group_ids=agent.persona.groups,
                effective_provider=effective_provider,
                effective_model=eff_model,
                effective_profile_id=effective_profile_id,
                fidelity_tier=int(agent.fidelity_tier or 1),
                input_tokens=None,
                output_tokens=None,
                state_update_source=state_update_source,
            )

        await update_simulation_token_totals(
            sqlite_path,
            simulation_id=simulation_id,
            total_input_tokens=run_in_acc,
            total_output_tokens=run_out_acc,
        )

        if roster_windowing:
            state_values = [
                agent_states[a.agent_id]
                for a in agents
                if is_active(activity_windows[a.agent_id], round_number)
            ]
        else:
            state_values = list(agent_states.values())
        if not state_values:
            state_values = list(agent_states.values())
        avg_support = sum(s.support_level for s in state_values) / len(state_values)
        avg_resistance = sum(s.resistance_level for s in state_values) / len(state_values)
        avg_workload = sum(s.workload_stress for s in state_values) / len(state_values)
        spread_support = max(s.support_level for s in state_values) - min(s.support_level for s in state_values)

        implementation_readiness = _clamp(avg_support - (0.5 * avg_resistance) + (0.3 * (1.0 - avg_workload)))
        alignment_index = _clamp(1.0 - spread_support)
        adoption_momentum: float | None
        if round_number == 1:
            adoption_momentum = None
        else:
            adoption_momentum = _clamp((implementation_readiness - previous_readiness) + 0.5)
        consistency_index = _clamp(alignment_index * (1.0 - (0.5 * avg_workload)))
        previous_readiness = implementation_readiness

        conv_delta: float | None = None
        if round_number > 1 and prev_agent_triples is not None:
            if roster_windowing:
                conv_agents = agents_active_both_rounds(agents, activity_windows, round_number)
                conv_delta = _population_convergence_delta(conv_agents, agent_states, prev_agent_triples)
            else:
                conv_delta = _population_convergence_delta(agents, agent_states, prev_agent_triples)

        await insert_global_state_snapshot(
            sqlite_path,
            simulation_id=simulation_id,
            round_number=round_number,
            implementation_readiness=implementation_readiness,
            alignment_index=alignment_index,
            convergence_delta=conv_delta,
        )
        await insert_round_outcome(
            sqlite_path,
            simulation_id=simulation_id,
            round_number=round_number,
            adoption_momentum=adoption_momentum,
            conflict_events=round_conflict_events,
            consistency_index=consistency_index,
        )

        snapshot_agents = agents
        if roster_windowing:
            snapshot_agents = [
                a for a in agents if is_active(activity_windows[a.agent_id], round_number)
            ]
        for agent in snapshot_agents:
            st = agent_states[agent.agent_id]
            sections = attribute_sections_for_snapshot(agent.context)
            await insert_agent_state_snapshot(
                sqlite_path,
                simulation_id=simulation_id,
                round_number=round_number,
                agent_id=agent.agent_id,
                agent_role=agent.role,
                agent_name=agent.name,
                age=agent.demographics.get("age"),
                sex=agent.demographics.get("sex"),
                ethnicity=agent.demographics.get("ethnicity"),
                ses=agent.demographics.get("ses"),
                support_level=st.support_level,
                resistance_level=st.resistance_level,
                workload_stress=st.workload_stress,
                belief_posture=st.belief_posture,
                group_ids=agent.persona.groups,
                spoke_this_round=agent.agent_id in spoke_ids,
                attribute_sections_json=json.dumps(sections, sort_keys=True),
            )

        if round_summary_enabled:
            round_turns = await get_turns_for_round(
                sqlite_path,
                simulation_id=simulation_id,
                round_number=round_number,
            )
            summary_text = build_round_summary(
                round_number=round_number,
                policy_event=policy_event,
                turns=round_turns,
            )
            await upsert_round_summary(
                sqlite_path,
                simulation_id=simulation_id,
                round_number=round_number,
                summary_text=summary_text,
            )
            membership_line: str | None = None
            if roster_windowing:
                active_ids = active_agent_ids_for_round(
                    activity_windows,
                    agent_ids_ordered,
                    round_number,
                )
                active_names = [agents_by_id[aid][0] for aid in active_ids]
                inactive_ids = [aid for aid in agent_ids_ordered if aid not in active_ids]
                inactive_names = [agents_by_id[aid][0] for aid in inactive_ids]
                if inactive_names:
                    membership_line = (
                        f"*Active: {', '.join(active_names)}. "
                        f"Not present: {', '.join(inactive_names)}.*"
                    )
                else:
                    membership_line = f"*Active: {', '.join(active_names)}.*"
            await append_round_to_transcript(
                transcript_dir,
                simulation_id=simulation_id,
                round_number=round_number,
                policy_event=policy_event,
                turns=round_turns,
                round_summary=summary_text,
                membership_line=membership_line,
            )

        prev_agent_triples = {
            ag.agent_id: (
                agent_states[ag.agent_id].support_level,
                agent_states[ag.agent_id].resistance_level,
                agent_states[ag.agent_id].workload_stress,
            )
            for ag in agents
        }

        logger.info(
            "single_author_round_complete simulation_id=%s round=%s turns=%d wall_ms=%d",
            simulation_id[:12],
            round_number,
            len(round_agents),
            round_wall_ms,
        )

        if convergence_threshold is not None and conv_delta is not None:
            thr = float(convergence_threshold)
            if conv_delta < thr:
                conv_streak += 1
            else:
                conv_streak = 0
            if conv_streak >= patience:
                await merge_simulation_config_snapshot(
                    sqlite_path,
                    simulation_id=simulation_id,
                    updates={
                        "converged_at_round": round_number,
                        "single_author_audit": _audit_payload(),
                    },
                )
                await set_simulation_status(
                    sqlite_path,
                    simulation_id=simulation_id,
                    status="completed",
                    current_round=round_number,
                    record_converged_at_round=True,
                    converged_at_round=round_number,
                )
                if round_summary_enabled:
                    await close_transcript(
                        transcript_dir,
                        simulation_id=simulation_id,
                        completed_rounds=round_number,
                        status="converged",
                    )
                await update_simulation_token_totals(
                    sqlite_path,
                    simulation_id=simulation_id,
                    total_input_tokens=run_in_acc,
                    total_output_tokens=run_out_acc,
                )
                return

        await set_simulation_status(
            sqlite_path,
            simulation_id=simulation_id,
            status="running",
            current_round=round_number,
        )

    if round_summary_enabled:
        await close_transcript(
            transcript_dir,
            simulation_id=simulation_id,
            completed_rounds=total_rounds,
            status="completed",
        )

    if roster_windowing:
        import aiosqlite

        turns_outside = 0
        likert_outside = 0
        spoke_by_round: dict[str, list[str]] = {}
        for rn in range(1, total_rounds + 1):
            active_set = set(
                active_agent_ids_for_round(activity_windows, agent_ids_ordered, rn)
            )
            round_turns_audit = await get_turns_for_round(
                sqlite_path, simulation_id=simulation_id, round_number=rn
            )
            spoke_by_round[str(rn)] = sorted(
                {str(t.get("agent_id")) for t in round_turns_audit if t.get("agent_id")}
            )
            for t in round_turns_audit:
                aid = str(t.get("agent_id") or "")
                if aid and aid not in active_set:
                    turns_outside += 1
        async with aiosqlite.connect(sqlite_path) as db:
            cur = await db.execute(
                "SELECT round_number, agent_id FROM agent_round_likert WHERE simulation_id = ?",
                (simulation_id,),
            )
            async for lr in cur:
                rn = int(lr[0])
                aid = str(lr[1])
                if aid not in set(
                    active_agent_ids_for_round(activity_windows, agent_ids_ordered, rn)
                ):
                    likert_outside += 1
        await merge_simulation_config_snapshot(
            sqlite_path,
            simulation_id=simulation_id,
            updates={
                "roster_windows": roster_windows_config_snapshot(
                    agents=agents,
                    windows=activity_windows,
                    roster_cfg=roster_windows_cfg,
                    handover_notes=handover_notes_by_agent,
                    total_rounds=total_rounds,
                ),
                "roster_window_audit": {
                    "turns_outside_window": turns_outside,
                    "likert_rows_outside_window": likert_outside,
                    "spoke_by_round": spoke_by_round,
                },
            },
        )

    await merge_simulation_config_snapshot(
        sqlite_path,
        simulation_id=simulation_id,
        updates={"single_author_audit": _audit_payload()},
    )
    await update_simulation_token_totals(
        sqlite_path,
        simulation_id=simulation_id,
        total_input_tokens=run_in_acc,
        total_output_tokens=run_out_acc,
    )
    await set_simulation_status(
        sqlite_path,
        simulation_id=simulation_id,
        status="completed",
        current_round=total_rounds,
    )