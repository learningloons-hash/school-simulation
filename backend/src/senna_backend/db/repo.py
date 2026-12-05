import aiosqlite
from typing import Any
import json
import uuid

from senna_backend.simulation.economics import build_run_economics_payload


def _parse_group_ids_column(raw: str | None) -> list[str]:
    if raw is None or raw == "":
        return []
    try:
        v = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if isinstance(v, list):
        return [str(x) for x in v]
    return []


async def create_simulation_run(
    sqlite_path: str,
    *,
    name: str,
    scenario_id: str,
    status: str,
    total_rounds: int,
    random_seed: int,
    prompt_version: str,
    model_used: str,
    config_snapshot: dict[str, Any] | None = None,
    experiment_id: str | None = None,
    study_label: str | None = None,
    simulation_id: str | None = None,
) -> str:
    sim_id = (simulation_id or "").strip() or uuid.uuid4().hex
    current_round = 0
    config_snapshot_json = json.dumps(config_snapshot, sort_keys=True) if config_snapshot is not None else None

    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO simulation_runs (
              id, name, scenario_id, status, total_rounds, current_round,
              random_seed, prompt_version, model_used, config_snapshot, experiment_id, study_label
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                sim_id,
                name,
                scenario_id,
                status,
                total_rounds,
                current_round,
                random_seed,
                prompt_version,
                model_used,
                config_snapshot_json,
                experiment_id,
                study_label,
            ),
        )
        await db.commit()
    return sim_id


async def set_simulation_status(
    sqlite_path: str,
    *,
    simulation_id: str,
    status: str,
    current_round: int,
    failure_reason: str | None = None,
    converged_at_round: int | None = None,
    record_converged_at_round: bool = False,
) -> None:
    async with aiosqlite.connect(sqlite_path) as db:
        if status == "completed":
            if record_converged_at_round:
                await db.execute(
                    """
                    UPDATE simulation_runs
                    SET status = ?, current_round = ?, completed_at = CURRENT_TIMESTAMP, failure_reason = NULL,
                        converged_at_round = ?
                    WHERE id = ?;
                    """,
                    (status, current_round, converged_at_round, simulation_id),
                )
            else:
                await db.execute(
                    """
                    UPDATE simulation_runs
                    SET status = ?, current_round = ?, completed_at = CURRENT_TIMESTAMP, failure_reason = NULL
                    WHERE id = ?;
                    """,
                    (status, current_round, simulation_id),
                )
        elif status == "failed":
            await db.execute(
                """
                UPDATE simulation_runs
                SET status = ?, current_round = ?, completed_at = CURRENT_TIMESTAMP, failure_reason = ?
                WHERE id = ?;
                """,
                (status, current_round, failure_reason, simulation_id),
            )
        else:
            await db.execute(
                """
                UPDATE simulation_runs
                SET status = ?, current_round = ?, failure_reason = NULL
                WHERE id = ?;
                """,
                (status, current_round, simulation_id),
            )
        await db.commit()


async def fail_orphaned_running_simulations(
    sqlite_path: str,
    *,
    failure_reason: str,
) -> int:
    """Mark runs left ``running`` after a process crash/reload as failed."""
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            UPDATE simulation_runs
            SET status = 'failed',
                completed_at = CURRENT_TIMESTAMP,
                failure_reason = ?
            WHERE status = 'running';
            """,
            (failure_reason,),
        )
        await db.commit()
        return cursor.rowcount or 0


async def update_simulation_token_totals(
    sqlite_path: str,
    *,
    simulation_id: str,
    total_input_tokens: int,
    total_output_tokens: int,
) -> None:
    """Cumulative token counts for a run (Iteration 29); updated after each round."""
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            UPDATE simulation_runs
            SET total_input_tokens = ?, total_output_tokens = ?
            WHERE id = ?;
            """,
            (total_input_tokens, total_output_tokens, simulation_id),
        )
        await db.commit()


async def merge_simulation_config_snapshot(
    sqlite_path: str,
    *,
    simulation_id: str,
    updates: dict[str, Any],
) -> None:
    """Shallow-merge ``updates`` into the run's stored ``config_snapshot`` JSON (Iteration 28)."""
    async with aiosqlite.connect(sqlite_path) as db:
        cur = await db.execute(
            "SELECT config_snapshot FROM simulation_runs WHERE id = ?;",
            (simulation_id,),
        )
        row = await cur.fetchone()
        if row is None:
            return
        raw = row[0]
        cfg: dict[str, Any] = json.loads(raw) if raw else {}
        cfg.update(updates)
        await db.execute(
            """
            UPDATE simulation_runs SET config_snapshot = ? WHERE id = ?;
            """,
            (json.dumps(cfg, sort_keys=True), simulation_id),
        )
        await db.commit()


async def insert_agent_turn(
    sqlite_path: str,
    *,
    simulation_id: str,
    round_number: int,
    turn_index: int,
    agent_id: str,
    agent_role: str,
    agent_name: str,
    interaction_type: str,
    target_scope: str,
    target_agent_id: str | None,
    target_agent_name: str | None,
    intent_tag: str | None,
    raw_prompt: str,
    raw_response: str,
    latency_ms: int | None = None,
    group_ids: tuple[str, ...] | list[str] | None = None,
    effective_provider: str | None = None,
    effective_model: str | None = None,
    effective_profile_id: str | None = None,
    fidelity_tier: int = 1,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    state_update_source: str | None = None,
) -> str:
    turn_id = uuid.uuid4().hex
    gid = list(group_ids) if group_ids else []
    group_ids_json = json.dumps(gid)
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO agent_turns (
              id, simulation_id, round_number, turn_index,
              agent_id, agent_role, agent_name,
              interaction_type, target_scope, target_agent_id, target_agent_name, intent_tag,
              raw_prompt, raw_response, latency_ms, group_ids,
              effective_provider, effective_model, effective_profile_id, fidelity_tier,
              input_tokens, output_tokens, state_update_source
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                turn_id,
                simulation_id,
                round_number,
                turn_index,
                agent_id,
                agent_role,
                agent_name,
                interaction_type,
                target_scope,
                target_agent_id,
                target_agent_name,
                intent_tag,
                raw_prompt,
                raw_response,
                latency_ms,
                group_ids_json,
                effective_provider,
                effective_model,
                effective_profile_id,
                fidelity_tier,
                input_tokens,
                output_tokens,
                state_update_source,
            ),
        )
        await db.commit()
    return turn_id


async def update_agent_turn_importance(
    sqlite_path: str,
    *,
    turn_id: str,
    importance_score: int,
    importance_source: str,
) -> None:
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            UPDATE agent_turns
            SET importance_score = ?, importance_source = ?
            WHERE id = ?;
            """,
            (importance_score, importance_source, turn_id),
        )
        await db.commit()


async def insert_agent_reflection(
    sqlite_path: str,
    *,
    simulation_id: str,
    agent_id: str,
    round_number: int,
    reflection_text: str,
    source_turn_ids: list[str],
    accumulated_importance: int,
    parse_source: str,
    reflection_prompt_version: str,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> str:
    row_id = uuid.uuid4().hex
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO agent_reflections (
              id, simulation_id, agent_id, round_number, reflection_text,
              source_turn_ids, accumulated_importance, parse_source,
              reflection_prompt_version, input_tokens, output_tokens
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                row_id,
                simulation_id,
                agent_id,
                int(round_number),
                reflection_text,
                json.dumps(list(source_turn_ids)),
                int(accumulated_importance),
                parse_source,
                reflection_prompt_version,
                input_tokens,
                output_tokens,
            ),
        )
        await db.commit()
    return row_id


async def get_agent_reflections_for_agent(
    sqlite_path: str,
    *,
    simulation_id: str,
    agent_id: str,
) -> list[dict[str, Any]]:
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            SELECT
              id, agent_id, round_number, reflection_text, source_turn_ids,
              accumulated_importance, parse_source, reflection_prompt_version,
              input_tokens, output_tokens, created_at
            FROM agent_reflections
            WHERE simulation_id = ? AND agent_id = ?
            ORDER BY round_number ASC, created_at ASC;
            """,
            (simulation_id, agent_id),
        )
        rows = await cursor.fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        sources_raw = row[4]
        try:
            sources = json.loads(sources_raw) if sources_raw else []
            if not isinstance(sources, list):
                sources = []
        except json.JSONDecodeError:
            sources = []
        out.append(
            {
                "id": str(row[0]),
                "agent_id": str(row[1]),
                "round_number": int(row[2]),
                "reflection_text": row[3],
                "source_turn_ids": [str(x) for x in sources],
                "accumulated_importance": int(row[5]),
                "parse_source": row[6],
                "reflection_prompt_version": row[7],
                "input_tokens": int(row[8]) if row[8] is not None else None,
                "output_tokens": int(row[9]) if row[9] is not None else None,
                "created_at": row[10],
            }
        )
    return out


async def _load_agent_reflections(
    db: aiosqlite.Connection,
    *,
    simulation_id: str,
) -> list[dict[str, Any]]:
    cursor = await db.execute(
        """
        SELECT
          id, agent_id, round_number, reflection_text, source_turn_ids,
          accumulated_importance, parse_source, reflection_prompt_version,
          input_tokens, output_tokens, created_at
        FROM agent_reflections
        WHERE simulation_id = ?
        ORDER BY round_number ASC, agent_id ASC, created_at ASC;
        """,
        (simulation_id,),
    )
    out: list[dict[str, Any]] = []
    async for row in cursor:
        try:
            sources = json.loads(row[4]) if row[4] else []
            if not isinstance(sources, list):
                sources = []
        except json.JSONDecodeError:
            sources = []
        out.append(
            {
                "id": str(row[0]),
                "agent_id": str(row[1]),
                "round_number": int(row[2]),
                "reflection_text": row[3],
                "source_turn_ids": [str(x) for x in sources],
                "accumulated_importance": int(row[5]),
                "parse_source": row[6],
                "reflection_prompt_version": row[7],
                "input_tokens": int(row[8]) if row[8] is not None else None,
                "output_tokens": int(row[9]) if row[9] is not None else None,
                "created_at": row[10],
            }
        )
    return out


async def insert_agent_round_likert(
    sqlite_path: str,
    *,
    simulation_id: str,
    round_number: int,
    agent_id: str,
    indicator: str,
    anchor_label: str,
    ordinal_value: int,
    mapped_float: float,
    source: str,
    float_value: float | None = None,
    divergence: float | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    effective_provider: str | None = None,
    effective_model: str | None = None,
    effective_profile_id: str | None = None,
) -> str:
    row_id = uuid.uuid4().hex
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO agent_round_likert (
              id, simulation_id, round_number, agent_id, indicator,
              anchor_label, ordinal_value, mapped_float, source,
              float_value, divergence, input_tokens, output_tokens,
              effective_provider, effective_model, effective_profile_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                row_id,
                simulation_id,
                round_number,
                agent_id,
                indicator,
                anchor_label,
                ordinal_value,
                mapped_float,
                source,
                float_value,
                divergence,
                input_tokens,
                output_tokens,
                effective_provider,
                effective_model,
                effective_profile_id,
            ),
        )
        await db.commit()
    return row_id


async def delete_agent_context_inclusion_for_round(
    sqlite_path: str,
    *,
    simulation_id: str,
    round_number: int,
) -> None:
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            DELETE FROM agent_context_inclusion
            WHERE simulation_id = ? AND round_number = ?;
            """,
            (simulation_id, round_number),
        )
        await db.commit()


async def insert_agent_context_inclusion_batch(
    sqlite_path: str,
    *,
    simulation_id: str,
    records: list[dict[str, Any]],
) -> int:
    if not records:
        return 0
    async with aiosqlite.connect(sqlite_path) as db:
        await db.executemany(
            """
            INSERT INTO agent_context_inclusion (
              id, simulation_id, round_number, observer_agent_id, candidate_turn_id,
              included, exclusion_reason, target_scope, char_truncated, retrieval_signals
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            [
                (
                    uuid.uuid4().hex,
                    simulation_id,
                    int(r["round_number"]),
                    str(r["observer_agent_id"]),
                    str(r["candidate_turn_id"]),
                    1 if r.get("included") else 0,
                    r.get("exclusion_reason"),
                    str(r.get("target_scope") or "agent"),
                    1 if r.get("char_truncated") else 0,
                    json.dumps(r["retrieval_signals"]) if r.get("retrieval_signals") else None,
                )
                for r in records
            ],
        )
        await db.commit()
    return len(records)


async def insert_architectural_interview_response(
    sqlite_path: str,
    *,
    simulation_id: str,
    agent_id: str,
    agent_role: str,
    agent_name: str,
    category: str,
    question_text: str,
    response_text: str,
    interview_provider: str | None = None,
    interview_model: str | None = None,
    interview_profile_id: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> str:
    row_id = uuid.uuid4().hex
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO architectural_interview_responses (
              id, simulation_id, agent_id, agent_role, agent_name, category,
              question_text, response_text, interview_provider, interview_model,
              interview_profile_id, input_tokens, output_tokens
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                row_id,
                simulation_id,
                agent_id,
                agent_role,
                agent_name,
                category,
                question_text,
                response_text,
                interview_provider,
                interview_model,
                interview_profile_id,
                input_tokens,
                output_tokens,
            ),
        )
        await db.commit()
    return row_id


async def insert_architectural_interview_score(
    sqlite_path: str,
    *,
    simulation_id: str,
    response_id: str,
    agent_id: str,
    category: str,
    score: int,
    score_label: str,
    rationale: str | None,
    judge_raw_response: str,
    judge_provider: str | None = None,
    judge_model: str | None = None,
    judge_profile_id: str | None = None,
    parse_source: str,
    rubric_version: str,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> str:
    row_id = uuid.uuid4().hex
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO architectural_interview_scores (
              id, simulation_id, response_id, agent_id, category, score, score_label,
              rationale, judge_raw_response, judge_provider, judge_model,
              judge_profile_id, parse_source, rubric_version, input_tokens, output_tokens
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                row_id,
                simulation_id,
                response_id,
                agent_id,
                category,
                score,
                score_label,
                rationale,
                judge_raw_response,
                judge_provider,
                judge_model,
                judge_profile_id,
                parse_source,
                rubric_version,
                input_tokens,
                output_tokens,
            ),
        )
        await db.commit()
    return row_id


async def count_architectural_interview_responses(
    sqlite_path: str,
    *,
    simulation_id: str,
) -> int:
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            SELECT COUNT(*) FROM architectural_interview_responses
            WHERE simulation_id = ?;
            """,
            (simulation_id,),
        )
        row = await cursor.fetchone()
        return int(row[0] or 0)


async def delete_architectural_interview_for_simulation(
    sqlite_path: str,
    *,
    simulation_id: str,
) -> tuple[int, int]:
    async with aiosqlite.connect(sqlite_path) as db:
        sc = await db.execute(
            "SELECT COUNT(*) FROM architectural_interview_scores WHERE simulation_id = ?;",
            (simulation_id,),
        )
        score_count = int((await sc.fetchone())[0] or 0)
        rc = await db.execute(
            "SELECT COUNT(*) FROM architectural_interview_responses WHERE simulation_id = ?;",
            (simulation_id,),
        )
        response_count = int((await rc.fetchone())[0] or 0)
        await db.execute(
            "DELETE FROM architectural_interview_scores WHERE simulation_id = ?;",
            (simulation_id,),
        )
        await db.execute(
            "DELETE FROM architectural_interview_responses WHERE simulation_id = ?;",
            (simulation_id,),
        )
        await db.commit()
    return response_count, score_count


async def get_group_addressed_turn_summary(
    sqlite_path: str,
    *,
    simulation_id: str,
) -> dict[str, Any]:
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            SELECT
              COUNT(*) AS total_turns,
              SUM(CASE WHEN target_scope = 'all' THEN 1 ELSE 0 END) AS group_addressed_turns
            FROM agent_turns
            WHERE simulation_id = ?;
            """,
            (simulation_id,),
        )
        row = await cursor.fetchone()
    total = int(row[0] or 0)
    group = int(row[1] or 0)
    proportion = round(group / total, 6) if total else 0.0
    return {
        "total_turns": total,
        "group_addressed_turns": group,
        "group_addressed_proportion": proportion,
    }


async def _load_memory_context_log(
    db: aiosqlite.Connection,
    *,
    simulation_id: str,
) -> list[dict[str, Any]]:
    cursor = await db.execute(
        """
        SELECT round_number, observer_agent_id, candidate_turn_id, included,
               exclusion_reason, target_scope, char_truncated, retrieval_signals, created_at
        FROM agent_context_inclusion
        WHERE simulation_id = ?
        ORDER BY round_number ASC, observer_agent_id ASC, candidate_turn_id ASC;
        """,
        (simulation_id,),
    )
    out: list[dict[str, Any]] = []
    async for row in cursor:
        signals_raw = row[7]
        signals: dict[str, float] | None = None
        if signals_raw:
            try:
                parsed = json.loads(signals_raw)
                if isinstance(parsed, dict):
                    signals = parsed
            except json.JSONDecodeError:
                signals = None
        out.append(
            {
                "round_number": int(row[0]),
                "observer_agent_id": row[1],
                "candidate_turn_id": row[2],
                "included": bool(int(row[3])),
                "exclusion_reason": row[4],
                "target_scope": row[5],
                "char_truncated": bool(int(row[6])),
                "retrieval_signals": signals,
                "created_at": row[8],
            }
        )
    return out


async def _load_likert_responses(
    db: aiosqlite.Connection,
    *,
    simulation_id: str,
) -> list[dict[str, Any]]:
    likert_cursor = await db.execute(
        """
        SELECT round_number, agent_id, indicator, anchor_label, ordinal_value,
               mapped_float, source, float_value, divergence, created_at,
               input_tokens, output_tokens, effective_provider, effective_model,
               effective_profile_id
        FROM agent_round_likert
        WHERE simulation_id = ?
        ORDER BY round_number ASC, agent_id ASC, indicator ASC;
        """,
        (simulation_id,),
    )
    likert_responses: list[dict[str, Any]] = []
    async for lr in likert_cursor:
        likert_responses.append(
            {
                "round_number": int(lr[0]),
                "agent_id": lr[1],
                "indicator": lr[2],
                "anchor_label": lr[3],
                "ordinal_value": int(lr[4]),
                "mapped_float": float(lr[5]),
                "source": lr[6],
                "float_value": float(lr[7]) if lr[7] is not None else None,
                "divergence": float(lr[8]) if lr[8] is not None else None,
                "created_at": lr[9],
                "input_tokens": int(lr[10]) if lr[10] is not None else None,
                "output_tokens": int(lr[11]) if lr[11] is not None else None,
                "effective_provider": lr[12],
                "effective_model": lr[13],
                "effective_profile_id": lr[14],
            }
        )
    return likert_responses


async def _load_architectural_interview_responses(
    db: aiosqlite.Connection,
    *,
    simulation_id: str,
) -> list[dict[str, Any]]:
    cursor = await db.execute(
        """
        SELECT id, agent_id, agent_role, agent_name, category, question_text, response_text,
               interview_provider, interview_model, interview_profile_id,
               input_tokens, output_tokens, created_at
        FROM architectural_interview_responses
        WHERE simulation_id = ?
        ORDER BY agent_id ASC, category ASC;
        """,
        (simulation_id,),
    )
    out: list[dict[str, Any]] = []
    async for row in cursor:
        out.append(
            {
                "id": row[0],
                "agent_id": row[1],
                "agent_role": row[2],
                "agent_name": row[3],
                "category": row[4],
                "question_text": row[5],
                "response_text": row[6],
                "interview_provider": row[7],
                "interview_model": row[8],
                "interview_profile_id": row[9],
                "input_tokens": row[10],
                "output_tokens": row[11],
                "created_at": row[12],
            }
        )
    return out


async def _load_architectural_interview_scores(
    db: aiosqlite.Connection,
    *,
    simulation_id: str,
) -> list[dict[str, Any]]:
    cursor = await db.execute(
        """
        SELECT id, response_id, agent_id, category, score, score_label, rationale,
               judge_raw_response, judge_provider, judge_model, judge_profile_id,
               parse_source, rubric_version, input_tokens, output_tokens, created_at
        FROM architectural_interview_scores
        WHERE simulation_id = ?
        ORDER BY agent_id ASC, category ASC;
        """,
        (simulation_id,),
    )
    out: list[dict[str, Any]] = []
    async for row in cursor:
        out.append(
            {
                "id": row[0],
                "response_id": row[1],
                "agent_id": row[2],
                "category": row[3],
                "score": int(row[4]),
                "score_label": row[5],
                "rationale": row[6],
                "judge_raw_response": row[7],
                "judge_provider": row[8],
                "judge_model": row[9],
                "judge_profile_id": row[10],
                "parse_source": row[11],
                "rubric_version": row[12],
                "input_tokens": row[13],
                "output_tokens": row[14],
                "created_at": row[15],
            }
        )
    return out


async def get_simulation_status_with_transcript(
    sqlite_path: str,
    *,
    simulation_id: str,
) -> dict[str, Any] | None:
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            SELECT
              id, status, current_round, total_rounds, config_snapshot, failure_reason, converged_at_round,
              total_input_tokens, total_output_tokens
            FROM simulation_runs
            WHERE id = ?;
            """,
            (simulation_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None

        (
            sim_id,
            status,
            current_round,
            total_rounds,
            config_snapshot_json,
            failure_reason,
            converged_at_round_raw,
            total_input_tokens_raw,
            total_output_tokens_raw,
        ) = row
        cfg_parsed = json.loads(config_snapshot_json) if config_snapshot_json else None
        llm_pv = str((cfg_parsed or {}).get("llm_provider") or "lmstudio")
        turns_cursor = await db.execute(
            """
            SELECT
              id, round_number, turn_index,
              agent_id, agent_role, agent_name,
              interaction_type, target_scope, target_agent_id, target_agent_name, intent_tag,
              raw_response, latency_ms, group_ids,
              effective_provider, effective_model, effective_profile_id, fidelity_tier,
              input_tokens, output_tokens, state_update_source,
              importance_score, importance_source
            FROM agent_turns
            WHERE simulation_id = ?
            ORDER BY round_number ASC, turn_index ASC;
            """,
            (simulation_id,),
        )
        turns = []
        async for t in turns_cursor:
            (
                turn_id,
                round_number,
                turn_index,
                agent_id,
                agent_role,
                agent_name,
                interaction_type,
                target_scope,
                target_agent_id,
                target_agent_name,
                intent_tag,
                raw_response,
                latency_ms,
                group_ids_raw,
                eff_prov,
                eff_model,
                eff_profile,
                fid_tier,
                in_tok,
                out_tok,
                state_src,
                imp_score,
                imp_source,
            ) = t
            turns.append(
                {
                    "id": turn_id,
                    "round_number": round_number,
                    "turn_index": turn_index,
                    "agent_id": agent_id,
                    "agent_role": agent_role,
                    "agent_name": agent_name,
                    "interaction_type": interaction_type,
                    "target_scope": target_scope,
                    "target_agent_id": target_agent_id,
                    "target_agent_name": target_agent_name,
                    "intent_tag": intent_tag,
                    "raw_response": raw_response,
                    "latency_ms": latency_ms,
                    "group_ids": _parse_group_ids_column(group_ids_raw),
                    "effective_provider": eff_prov,
                    "effective_model": eff_model,
                    "effective_profile_id": eff_profile,
                    "fidelity_tier": int(fid_tier) if fid_tier is not None else 1,
                    "input_tokens": int(in_tok) if in_tok is not None else None,
                    "output_tokens": int(out_tok) if out_tok is not None else None,
                    "state_update_source": state_src,
                    "importance_score": int(imp_score) if imp_score is not None else None,
                    "importance_source": imp_source,
                }
            )

        tin = int(total_input_tokens_raw) if total_input_tokens_raw is not None else None
        tout = int(total_output_tokens_raw) if total_output_tokens_raw is not None else None
        likert_responses = await _load_likert_responses(db, simulation_id=simulation_id)
        sa_calls = await list_single_author_round_calls(sqlite_path, simulation_id=simulation_id)
        economics = build_run_economics_payload(
            turns,
            total_input_tokens=tin,
            total_output_tokens=tout,
            llm_provider=llm_pv,
            likert_responses=likert_responses,
            single_author_round_calls=sa_calls if sa_calls else None,
        )

        return {
            "id": sim_id,
            "status": status,
            "current_round": current_round,
            "total_rounds": total_rounds,
            "config_snapshot": cfg_parsed,
            "failure_reason": failure_reason,
            "converged_at_round": int(converged_at_round_raw) if converged_at_round_raw is not None else None,
            "transcript": turns,
            "state_timeline": await _get_state_timeline(db, simulation_id=simulation_id),
            "outcome_indicators": await _get_outcome_indicators(db, simulation_id=simulation_id),
            "validity_notes": await _get_validity_notes(db, simulation_id=simulation_id),
            "economics": economics,
        }


async def get_simulation_status_and_config_snapshot(
    sqlite_path: str,
    *,
    simulation_id: str,
) -> dict[str, Any] | None:
    """Light row for sampling report: status + parsed ``config_snapshot`` only."""
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            SELECT status, config_snapshot
            FROM simulation_runs
            WHERE id = ?;
            """,
            (simulation_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        status, raw = row[0], row[1]
        return {
            "status": str(status or ""),
            "config_snapshot": json.loads(raw) if raw else None,
        }


async def get_simulation_run_status_only(
    sqlite_path: str,
    *,
    simulation_id: str,
) -> dict[str, Any] | None:
    """Lightweight poll row for orchestration wait loops (no transcript)."""
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            SELECT id, status, current_round, total_rounds, failure_reason, converged_at_round,
              total_input_tokens, total_output_tokens
            FROM simulation_runs
            WHERE id = ?;
            """,
            (simulation_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return {
            "id": row[0],
            "status": row[1],
            "current_round": row[2],
            "total_rounds": row[3],
            "failure_reason": row[4],
            "converged_at_round": int(row[5]) if row[5] is not None else None,
            "total_input_tokens": int(row[6]) if row[6] is not None else None,
            "total_output_tokens": int(row[7]) if row[7] is not None else None,
        }


async def get_last_agent_responses(
    sqlite_path: str,
    *,
    simulation_id: str,
    agent_id: str,
    last_k: int,
) -> list[str]:
    rows = await get_last_agent_turn_rows(
        sqlite_path,
        simulation_id=simulation_id,
        agent_id=agent_id,
        last_k=last_k,
    )
    return [str(r.get("raw_response") or "") for r in rows]


async def get_last_agent_turn_rows(
    sqlite_path: str,
    *,
    simulation_id: str,
    agent_id: str,
    last_k: int,
) -> list[dict[str, Any]]:
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            SELECT
              id,
              round_number,
              turn_index,
              agent_id,
              agent_name,
              interaction_type,
              target_scope,
              target_agent_name,
              raw_response,
              importance_score
            FROM agent_turns
            WHERE simulation_id = ? AND agent_id = ?
            ORDER BY round_number DESC, turn_index DESC
            LIMIT ?;
            """,
            (simulation_id, agent_id, last_k),
        )
        rows = await cursor.fetchall()

    ordered = rows[::-1]
    return [
        {
            "id": str(row[0]),
            "round_number": int(row[1]),
            "turn_index": int(row[2]),
            "agent_id": str(row[3]),
            "agent_name": row[4],
            "interaction_type": row[5],
            "target_scope": row[6],
            "target_agent_name": row[7] or "all",
            "raw_response": row[8],
            "importance_score": int(row[9]) if row[9] is not None else None,
        }
        for row in ordered
    ]


async def get_recent_interactions(
    sqlite_path: str,
    *,
    simulation_id: str,
    last_k: int,
    before_round: int | None = None,
    exclude_agent_id: str | None = None,
    include_tier3: bool = False,
) -> list[dict[str, Any]]:
    clauses = ["simulation_id = ?"]
    params: list[Any] = [simulation_id]
    if before_round is not None:
        clauses.append("round_number < ?")
        params.append(before_round)
    if exclude_agent_id is not None:
        clauses.append("agent_id != ?")
        params.append(exclude_agent_id)
    if not include_tier3:
        clauses.append("(fidelity_tier IS NULL OR fidelity_tier != 3)")
    where_sql = " AND ".join(clauses)
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            f"""
            SELECT
              id,
              round_number,
              turn_index,
              agent_id,
              agent_name,
              interaction_type,
              target_scope,
              target_agent_name,
              raw_response,
              importance_score
            FROM agent_turns
            WHERE {where_sql}
            ORDER BY round_number DESC, turn_index DESC
            LIMIT ?;
            """,
            (*params, last_k),
        )
        rows = await cursor.fetchall()

    # rows are newest->oldest; reverse to oldest->newest for readability.
    ordered = rows[::-1]
    return [
        {
            "id": str(row[0]),
            "round_number": int(row[1]),
            "turn_index": int(row[2]),
            "agent_id": str(row[3]),
            "agent_name": row[4],
            "interaction_type": row[5],
            "target_scope": row[6],
            "target_agent_name": row[7] or "all",
            "raw_response": row[8],
            "importance_score": int(row[9]) if row[9] is not None else None,
        }
        for row in ordered
    ]


async def insert_agent_state_snapshot(
    sqlite_path: str,
    *,
    simulation_id: str,
    round_number: int,
    agent_id: str,
    agent_role: str,
    agent_name: str,
    age: int | None,
    sex: str | None,
    ethnicity: str | None,
    ses: str | None,
    support_level: float,
    resistance_level: float,
    workload_stress: float,
    belief_posture: str,
    group_ids: tuple[str, ...] | list[str] | None = None,
    spoke_this_round: bool = True,
    attribute_sections_json: str | None = None,
) -> str:
    snapshot_id = uuid.uuid4().hex
    gid = list(group_ids) if group_ids else []
    group_ids_json = json.dumps(gid)
    spoke_int = 1 if spoke_this_round else 0
    asj = attribute_sections_json if attribute_sections_json is not None else "{}"
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO agent_state_snapshots (
              id, simulation_id, round_number, agent_id, agent_role, agent_name,
              age, sex, ethnicity, ses,
              support_level, resistance_level, workload_stress, belief_posture, group_ids,
              spoke_this_round, attribute_sections_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                snapshot_id,
                simulation_id,
                round_number,
                agent_id,
                agent_role,
                agent_name,
                age,
                sex,
                ethnicity,
                ses,
                support_level,
                resistance_level,
                workload_stress,
                belief_posture,
                group_ids_json,
                spoke_int,
                asj,
            ),
        )
        await db.commit()
    return snapshot_id


async def insert_global_state_snapshot(
    sqlite_path: str,
    *,
    simulation_id: str,
    round_number: int,
    implementation_readiness: float,
    alignment_index: float,
    convergence_delta: float | None = None,
) -> str:
    snapshot_id = uuid.uuid4().hex
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO global_state_snapshots (
              id, simulation_id, round_number, implementation_readiness, alignment_index, convergence_delta
            )
            VALUES (?, ?, ?, ?, ?, ?);
            """,
            (snapshot_id, simulation_id, round_number, implementation_readiness, alignment_index, convergence_delta),
        )
        await db.commit()
    return snapshot_id


async def insert_round_outcome(
    sqlite_path: str,
    *,
    simulation_id: str,
    round_number: int,
    adoption_momentum: float | None,
    conflict_events: int,
    consistency_index: float,
) -> str:
    outcome_id = uuid.uuid4().hex
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO round_outcomes (
              id, simulation_id, round_number, adoption_momentum, conflict_events, consistency_index
            )
            VALUES (?, ?, ?, ?, ?, ?);
            """,
            (outcome_id, simulation_id, round_number, adoption_momentum, conflict_events, consistency_index),
        )
        await db.commit()
    return outcome_id


async def _get_state_timeline(
    db: aiosqlite.Connection,
    *,
    simulation_id: str,
) -> list[dict[str, Any]]:
    global_cursor = await db.execute(
        """
        SELECT round_number, implementation_readiness, alignment_index, convergence_delta
        FROM global_state_snapshots
        WHERE simulation_id = ?
        ORDER BY round_number ASC;
        """,
        (simulation_id,),
    )
    global_rows = await global_cursor.fetchall()

    by_round: dict[int, dict[str, Any]] = {}
    for row in global_rows:
        round_number = int(row[0])
        gs: dict[str, Any] = {
            "implementation_readiness": float(row[1]),
            "alignment_index": float(row[2]),
        }
        if row[3] is not None:
            gs["convergence_delta"] = float(row[3])
        by_round[round_number] = {
            "round_number": round_number,
            "global_state": gs,
            "agents": [],
        }

    agent_cursor = await db.execute(
        """
        SELECT
          round_number, agent_id, agent_role, agent_name, age, sex, ethnicity, ses,
          support_level, resistance_level, workload_stress, belief_posture, group_ids,
          spoke_this_round, attribute_sections_json
        FROM agent_state_snapshots
        WHERE simulation_id = ?
        ORDER BY round_number ASC, agent_name ASC;
        """,
        (simulation_id,),
    )
    agent_rows = await agent_cursor.fetchall()
    for row in agent_rows:
        round_number = int(row[0])
        if round_number not in by_round:
            by_round[round_number] = {
                "round_number": round_number,
                "global_state": {},
                "agents": [],
            }
        raw_spoke = row[13]
        spoke_val: bool | None
        if raw_spoke is None:
            spoke_val = None
        else:
            spoke_val = bool(int(raw_spoke))
        attr_sections: dict[str, Any] = {}
        raw_attr = row[14]
        if raw_attr:
            try:
                parsed = json.loads(raw_attr)
                if isinstance(parsed, dict):
                    attr_sections = parsed
            except json.JSONDecodeError:
                pass
        agent_entry: dict[str, Any] = {
            "agent_id": row[1],
            "agent_role": row[2],
            "agent_name": row[3],
            "demographics": {
                "age": row[4],
                "sex": row[5],
                "ethnicity": row[6],
                "ses": row[7],
            },
            "support_level": float(row[8]),
            "resistance_level": float(row[9]),
            "workload_stress": float(row[10]),
            "belief_posture": row[11],
            "group_ids": _parse_group_ids_column(row[12]),
            "spoke_this_round": spoke_val,
        }
        if attr_sections:
            agent_entry["attribute_sections"] = attr_sections
        by_round[round_number]["agents"].append(agent_entry)

    return [by_round[k] for k in sorted(by_round.keys())]


async def _get_outcome_indicators(
    db: aiosqlite.Connection,
    *,
    simulation_id: str,
) -> list[dict[str, Any]]:
    cursor = await db.execute(
        """
        SELECT round_number, adoption_momentum, conflict_events, consistency_index
        FROM round_outcomes
        WHERE simulation_id = ?
        ORDER BY round_number ASC;
        """,
        (simulation_id,),
    )
    rows = await cursor.fetchall()
    return [
        {
            "round_number": int(r[0]),
            "adoption_momentum": float(r[1]) if r[1] is not None else None,
            "conflict_events": int(r[2]),
            "consistency_index": float(r[3]),
        }
        for r in rows
    ]


async def _get_validity_notes(db: aiosqlite.Connection, *, simulation_id: str) -> list[dict[str, Any]]:
    cursor = await db.execute(
        """
        SELECT
          id, simulation_id, round_number, rater_id,
          face_score, face_rubric, construct_score, construct_rubric,
          predictive_score, predictive_rubric, notes, created_at
        FROM validity_notes
        WHERE simulation_id = ?
        ORDER BY datetime(created_at) ASC, id ASC;
        """,
        (simulation_id,),
    )
    rows = await cursor.fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "id": r[0],
                "simulation_id": r[1],
                "round_number": r[2],
                "rater_id": r[3],
                "face_score": float(r[4]) if r[4] is not None else None,
                "face_rubric": r[5],
                "construct_score": float(r[6]) if r[6] is not None else None,
                "construct_rubric": r[7],
                "predictive_score": float(r[8]) if r[8] is not None else None,
                "predictive_rubric": r[9],
                "notes": r[10],
                "created_at": r[11],
            }
        )
    return out


async def simulation_exists(sqlite_path: str, simulation_id: str) -> bool:
    async with aiosqlite.connect(sqlite_path) as db:
        cur = await db.execute("SELECT 1 FROM simulation_runs WHERE id = ? LIMIT 1;", (simulation_id,))
        row = await cur.fetchone()
    return row is not None


async def get_simulation_total_rounds(sqlite_path: str, simulation_id: str) -> int | None:
    async with aiosqlite.connect(sqlite_path) as db:
        cur = await db.execute("SELECT total_rounds FROM simulation_runs WHERE id = ?;", (simulation_id,))
        row = await cur.fetchone()
    if row is None:
        return None
    return int(row[0])


async def insert_validity_note(
    sqlite_path: str,
    *,
    simulation_id: str,
    round_number: int | None,
    rater_id: str | None,
    face_score: float | None,
    face_rubric: str | None,
    construct_score: float | None,
    construct_rubric: str | None,
    predictive_score: float | None,
    predictive_rubric: str | None,
    notes: str | None,
) -> str:
    note_id = uuid.uuid4().hex
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO validity_notes (
              id, simulation_id, round_number, rater_id,
              face_score, face_rubric, construct_score, construct_rubric,
              predictive_score, predictive_rubric, notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                note_id,
                simulation_id,
                round_number,
                rater_id,
                face_score,
                face_rubric,
                construct_score,
                construct_rubric,
                predictive_score,
                predictive_rubric,
                notes,
            ),
        )
        await db.commit()
    return note_id


async def list_simulation_runs(sqlite_path: str, *, limit: int = 50) -> list[dict[str, Any]]:
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            SELECT id, name, scenario_id, status, current_round, total_rounds, created_at, completed_at, experiment_id
            FROM simulation_runs
            ORDER BY datetime(created_at) DESC
            LIMIT ?;
            """,
            (limit,),
        )
        rows = await cursor.fetchall()
    return [
        {
            "id": r[0],
            "name": r[1],
            "scenario_id": r[2],
            "status": r[3],
            "current_round": r[4],
            "total_rounds": r[5],
            "created_at": r[6],
            "completed_at": r[7],
            "experiment_id": r[8],
        }
        for r in rows
    ]


async def get_simulation_export_bundle(sqlite_path: str, *, simulation_id: str) -> dict[str, Any] | None:
    """
    Full export payload: run row, flat tables, plus derived state_timeline / outcome_indicators for JSON consumers.
    """
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            SELECT
              id, name, scenario_id, status, total_rounds, current_round, random_seed,
              prompt_version, model_used, config_snapshot, failure_reason, created_at, completed_at, experiment_id,
              converged_at_round, total_input_tokens, total_output_tokens
            FROM simulation_runs
            WHERE id = ?;
            """,
            (simulation_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None

        (
            sim_id,
            name,
            scenario_id,
            status,
            total_rounds,
            current_round,
            random_seed,
            prompt_version,
            model_used,
            config_snapshot_json,
            failure_reason,
            created_at,
            completed_at,
            experiment_id,
            converged_at_round_raw,
            total_input_tokens_raw,
            total_output_tokens_raw,
        ) = row

        cfg_run = json.loads(config_snapshot_json) if config_snapshot_json else None
        llm_pv = str((cfg_run or {}).get("llm_provider") or "lmstudio")
        tin_run = int(total_input_tokens_raw) if total_input_tokens_raw is not None else None
        tout_run = int(total_output_tokens_raw) if total_output_tokens_raw is not None else None

        run: dict[str, Any] = {
            "id": sim_id,
            "name": name,
            "scenario_id": scenario_id,
            "status": status,
            "total_rounds": total_rounds,
            "current_round": current_round,
            "random_seed": random_seed,
            "prompt_version": prompt_version,
            "model_used": model_used,
            "config_snapshot": cfg_run,
            "failure_reason": failure_reason,
            "created_at": created_at,
            "completed_at": completed_at,
            "experiment_id": experiment_id,
            "converged_at_round": int(converged_at_round_raw) if converged_at_round_raw is not None else None,
            "total_input_tokens": tin_run,
            "total_output_tokens": tout_run,
        }

        turns_cursor = await db.execute(
            """
            SELECT
              id, simulation_id, round_number, turn_index,
              agent_id, agent_role, agent_name,
              interaction_type, target_scope, target_agent_id, target_agent_name, intent_tag,
              raw_prompt, raw_response, latency_ms, group_ids,
              effective_provider, effective_model, effective_profile_id, fidelity_tier, created_at,
              input_tokens, output_tokens, state_update_source,
              importance_score, importance_source
            FROM agent_turns
            WHERE simulation_id = ?
            ORDER BY round_number ASC, turn_index ASC;
            """,
            (simulation_id,),
        )
        transcript: list[dict[str, Any]] = []
        async for t in turns_cursor:
            transcript.append(
                {
                    "id": t[0],
                    "simulation_id": t[1],
                    "round_number": t[2],
                    "turn_index": t[3],
                    "agent_id": t[4],
                    "agent_role": t[5],
                    "agent_name": t[6],
                    "interaction_type": t[7],
                    "target_scope": t[8],
                    "target_agent_id": t[9],
                    "target_agent_name": t[10],
                    "intent_tag": t[11],
                    "raw_prompt": t[12],
                    "raw_response": t[13],
                    "latency_ms": t[14],
                    "group_ids": _parse_group_ids_column(t[15]),
                    "effective_provider": t[16],
                    "effective_model": t[17],
                    "effective_profile_id": t[18],
                    "fidelity_tier": int(t[19]) if t[19] is not None else 1,
                    "created_at": t[20],
                    "input_tokens": int(t[21]) if t[21] is not None else None,
                    "output_tokens": int(t[22]) if t[22] is not None else None,
                    "state_update_source": t[23],
                    "importance_score": int(t[24]) if t[24] is not None else None,
                    "importance_source": t[25],
                }
            )

        likert_responses = await _load_likert_responses(db, simulation_id=simulation_id)
        sa_calls = await list_single_author_round_calls(sqlite_path, simulation_id=simulation_id)
        run_arm = str((cfg_run or {}).get("run_arm") or "simulation")
        run["run_arm"] = run_arm
        if (cfg_run or {}).get("study_label") is not None:
            run["study_label"] = (cfg_run or {}).get("study_label")
        if (cfg_run or {}).get("spend") is not None:
            run["spend"] = (cfg_run or {}).get("spend")

        run["economics"] = build_run_economics_payload(
            transcript,
            total_input_tokens=tin_run,
            total_output_tokens=tout_run,
            llm_provider=llm_pv,
            likert_responses=likert_responses,
            single_author_round_calls=sa_calls,
        )

        snap_cursor = await db.execute(
            """
            SELECT
              id, simulation_id, round_number, agent_id, agent_role, agent_name,
              age, sex, ethnicity, ses,
              support_level, resistance_level, workload_stress, belief_posture, group_ids,
              spoke_this_round, attribute_sections_json, created_at
            FROM agent_state_snapshots
            WHERE simulation_id = ?
            ORDER BY round_number ASC, agent_name ASC;
            """,
            (simulation_id,),
        )
        agent_state_snapshots: list[dict[str, Any]] = []
        async for s in snap_cursor:
            raw_spoke = s[15]
            spoke_out: bool | None
            if raw_spoke is None:
                spoke_out = None
            else:
                spoke_out = bool(int(raw_spoke))
            attr_snap: dict[str, Any] | None = None
            raw_asj = s[16]
            if raw_asj:
                try:
                    p = json.loads(raw_asj)
                    if isinstance(p, dict) and p:
                        attr_snap = p
                except json.JSONDecodeError:
                    pass
            row_dict: dict[str, Any] = {
                "id": s[0],
                "simulation_id": s[1],
                "round_number": s[2],
                "agent_id": s[3],
                "agent_role": s[4],
                "agent_name": s[5],
                "age": s[6],
                "sex": s[7],
                "ethnicity": s[8],
                "ses": s[9],
                "support_level": float(s[10]),
                "resistance_level": float(s[11]),
                "workload_stress": float(s[12]),
                "belief_posture": s[13],
                "group_ids": _parse_group_ids_column(s[14]),
                "spoke_this_round": spoke_out,
                "created_at": s[17],
            }
            if attr_snap is not None:
                row_dict["attribute_sections"] = attr_snap
            agent_state_snapshots.append(row_dict)

        g_cursor = await db.execute(
            """
            SELECT id, simulation_id, round_number, implementation_readiness, alignment_index, convergence_delta, created_at
            FROM global_state_snapshots
            WHERE simulation_id = ?
            ORDER BY round_number ASC;
            """,
            (simulation_id,),
        )
        global_state_snapshots: list[dict[str, Any]] = []
        async for g in g_cursor:
            gdict: dict[str, Any] = {
                "id": g[0],
                "simulation_id": g[1],
                "round_number": g[2],
                "implementation_readiness": float(g[3]),
                "alignment_index": float(g[4]),
                "created_at": g[6],
            }
            if g[5] is not None:
                gdict["convergence_delta"] = float(g[5])
            global_state_snapshots.append(gdict)

        o_cursor = await db.execute(
            """
            SELECT id, simulation_id, round_number, adoption_momentum, conflict_events, consistency_index, created_at
            FROM round_outcomes
            WHERE simulation_id = ?
            ORDER BY round_number ASC;
            """,
            (simulation_id,),
        )
        round_outcomes: list[dict[str, Any]] = []
        async for o in o_cursor:
            round_outcomes.append(
                {
                    "id": o[0],
                    "simulation_id": o[1],
                    "round_number": o[2],
                    "adoption_momentum": float(o[3]) if o[3] is not None else None,
                    "conflict_events": int(o[4]),
                    "consistency_index": float(o[5]),
                    "created_at": o[6],
                }
            )

        state_timeline = await _get_state_timeline(db, simulation_id=simulation_id)
        outcome_indicators = await _get_outcome_indicators(db, simulation_id=simulation_id)
        validity_notes = await _get_validity_notes(db, simulation_id=simulation_id)
        memory_context_log = await _load_memory_context_log(db, simulation_id=simulation_id)
        architectural_interview_responses = await _load_architectural_interview_responses(
            db, simulation_id=simulation_id
        )
        architectural_interview_scores = await _load_architectural_interview_scores(
            db, simulation_id=simulation_id
        )
        agent_reflections = await _load_agent_reflections(db, simulation_id=simulation_id)
        ga_cursor = await db.execute(
            """
            SELECT COUNT(*), SUM(CASE WHEN target_scope = 'all' THEN 1 ELSE 0 END)
            FROM agent_turns WHERE simulation_id = ?;
            """,
            (simulation_id,),
        )
        ga_row = await ga_cursor.fetchone()
        total_turns = int(ga_row[0] or 0)
        group_turns = int(ga_row[1] or 0)
        from senna_backend.simulation.memory_context import (
            merge_group_addressed_summary,
            summarize_memory_context_log,
        )

        memory_context_summary = merge_group_addressed_summary(
            summarize_memory_context_log(memory_context_log),
            {
                "total_turns": total_turns,
                "group_addressed_turns": group_turns,
                "group_addressed_proportion": round(group_turns / total_turns, 6) if total_turns else 0.0,
            },
        )

    active_agents_per_round: list[dict[str, Any]] = []
    rw_block = (cfg_run or {}).get("roster_windows") if cfg_run else None
    if isinstance(rw_block, dict) and rw_block:
        from senna_backend.simulation.roster_windows import ActivityWindow, active_agents_per_round_rows

        windows_raw = rw_block.get("windows") or []
        if windows_raw:
            agent_ids_ordered = [str(w.get("agent_id")) for w in windows_raw if w.get("agent_id")]
            windows = {
                str(w["agent_id"]): ActivityWindow(
                    agent_id=str(w["agent_id"]),
                    active_from_round=int(w["active_from_round"]),
                    active_until_round=int(w["active_until_round"]),
                    absence_reason=str(w.get("absence_reason") or ""),
                    window_basis=str(w.get("window_basis") or ""),
                )
                for w in windows_raw
                if w.get("agent_id")
            }
            tr = int(total_rounds) if total_rounds else 1
            active_agents_per_round = active_agents_per_round_rows(windows, agent_ids_ordered, tr)

    export_out: dict[str, Any] = {
        "run": run,
        "transcript": transcript,
        "agent_state_snapshots": agent_state_snapshots,
        "global_state_snapshots": global_state_snapshots,
        "round_outcomes": round_outcomes,
        "state_timeline": state_timeline,
        "outcome_indicators": outcome_indicators,
        "validity_notes": validity_notes,
        "likert_responses": likert_responses,
        "memory_context_log": memory_context_log,
        "memory_context_summary": memory_context_summary,
        "architectural_interview_responses": architectural_interview_responses,
        "architectural_interview_scores": architectural_interview_scores,
        "agent_reflections": agent_reflections,
    }
    if active_agents_per_round:
        export_out["active_agents_per_round"] = active_agents_per_round
    if sa_calls:
        export_out["single_author_round_calls"] = sa_calls
    return export_out


async def upsert_user_scenario(
    sqlite_path: str,
    *,
    scenario_id: str,
    display_name: str,
    document_json: str,
    scenario_doc_version: str = "1",
    source_repo: str | None = None,
    source_commit: str | None = None,
) -> None:
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO user_scenarios (
              scenario_id, display_name, document_json, scenario_doc_version,
              source_repo, source_commit, seeded_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            ON CONFLICT(scenario_id) DO UPDATE SET
              display_name = excluded.display_name,
              document_json = excluded.document_json,
              scenario_doc_version = excluded.scenario_doc_version,
              source_repo = COALESCE(excluded.source_repo, user_scenarios.source_repo),
              source_commit = COALESCE(excluded.source_commit, user_scenarios.source_commit),
              seeded_at = CASE
                WHEN excluded.source_repo IS NOT NULL THEN CURRENT_TIMESTAMP
                ELSE user_scenarios.seeded_at
              END,
              updated_at = CURRENT_TIMESTAMP;
            """,
            (scenario_id, display_name, document_json, scenario_doc_version, source_repo, source_commit),
        )
        await db.commit()


async def get_user_scenario_json(sqlite_path: str, *, scenario_id: str) -> str | None:
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            "SELECT document_json FROM user_scenarios WHERE scenario_id = ?;",
            (scenario_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return str(row[0])


async def get_user_scenario_row(sqlite_path: str, *, scenario_id: str) -> dict[str, Any] | None:
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            SELECT scenario_id, display_name, document_json, scenario_doc_version,
                   updated_at, source_repo, source_commit, seeded_at
            FROM user_scenarios WHERE scenario_id = ?;
            """,
            (scenario_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return {
            "scenario_id": row[0],
            "display_name": row[1],
            "document_json": row[2],
            "scenario_doc_version": row[3],
            "updated_at": row[4],
            "source_repo": row[5],
            "source_commit": row[6],
            "seeded_at": row[7],
        }


async def list_user_scenario_rows(sqlite_path: str) -> list[dict[str, Any]]:
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            SELECT scenario_id, display_name, document_json, scenario_doc_version,
                   updated_at, source_repo, source_commit, seeded_at
            FROM user_scenarios ORDER BY scenario_id ASC;
            """,
        )
        rows = await cursor.fetchall()
    return [
        {
            "scenario_id": r[0],
            "display_name": r[1],
            "document_json": r[2],
            "scenario_doc_version": r[3],
            "updated_at": r[4],
            "source_repo": r[5],
            "source_commit": r[6],
            "seeded_at": r[7],
        }
        for r in rows
    ]


async def user_scenario_exists(sqlite_path: str, *, scenario_id: str) -> bool:
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            "SELECT 1 FROM user_scenarios WHERE scenario_id = ? LIMIT 1;",
            (scenario_id,),
        )
        row = await cursor.fetchone()
        return row is not None


# --- Experiments (Iteration 27) ---


async def create_experiment(
    sqlite_path: str,
    *,
    name: str,
    scenario_id: str,
    base_random_seed: int,
    base_total_rounds: int,
    status: str = "pending",
    study_label: str | None = None,
) -> str:
    exp_id = uuid.uuid4().hex
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO experiments (id, name, scenario_id, base_random_seed, base_total_rounds, status, study_label)
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (exp_id, name, scenario_id, base_random_seed, base_total_rounds, status, study_label),
        )
        await db.commit()
    return exp_id


async def set_experiment_status(
    sqlite_path: str,
    *,
    experiment_id: str,
    status: str,
) -> None:
    async with aiosqlite.connect(sqlite_path) as db:
        if status in ("completed", "failed"):
            await db.execute(
                """
                UPDATE experiments SET status = ?, completed_at = CURRENT_TIMESTAMP WHERE id = ?;
                """,
                (status, experiment_id),
            )
        else:
            await db.execute(
                "UPDATE experiments SET status = ? WHERE id = ?;",
                (status, experiment_id),
            )
        await db.commit()


async def get_experiment_row(sqlite_path: str, *, experiment_id: str) -> dict[str, Any] | None:
    async with aiosqlite.connect(sqlite_path) as db:
        cur = await db.execute(
            """
            SELECT id, name, scenario_id, base_random_seed, base_total_rounds, status, created_at, completed_at,
                   study_label
            FROM experiments WHERE id = ?;
            """,
            (experiment_id,),
        )
        row = await cur.fetchone()
    if row is None:
        return None
    return {
        "id": row[0],
        "name": row[1],
        "scenario_id": row[2],
        "base_random_seed": int(row[3]),
        "base_total_rounds": int(row[4]),
        "status": row[5],
        "created_at": row[6],
        "completed_at": row[7],
        "study_label": row[8],
    }


async def list_experiments(sqlite_path: str, *, limit: int = 50) -> list[dict[str, Any]]:
    async with aiosqlite.connect(sqlite_path) as db:
        cur = await db.execute(
            """
            SELECT
              e.id, e.name, e.scenario_id, e.base_random_seed, e.base_total_rounds,
              e.status, e.created_at, e.completed_at,
              (SELECT COUNT(*) FROM experiment_runs er WHERE er.experiment_id = e.id) AS run_count
            FROM experiments e
            ORDER BY datetime(e.created_at) DESC
            LIMIT ?;
            """,
            (limit,),
        )
        rows = await cur.fetchall()
    return [
        {
            "id": r[0],
            "name": r[1],
            "scenario_id": r[2],
            "base_random_seed": int(r[3]),
            "base_total_rounds": int(r[4]),
            "status": r[5],
            "created_at": r[6],
            "completed_at": r[7],
            "run_count": int(r[8] or 0),
        }
        for r in rows
    ]


async def insert_experiment_run_link(
    sqlite_path: str,
    *,
    experiment_id: str,
    step_index: int,
    simulation_id: str,
    run_label: str | None,
) -> None:
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO experiment_runs (experiment_id, step_index, simulation_id, run_label)
            VALUES (?, ?, ?, ?);
            """,
            (experiment_id, step_index, simulation_id, run_label),
        )
        await db.commit()


async def list_experiment_run_links(
    sqlite_path: str,
    *,
    experiment_id: str,
) -> list[dict[str, Any]]:
    async with aiosqlite.connect(sqlite_path) as db:
        cur = await db.execute(
            """
            SELECT step_index, simulation_id, run_label
            FROM experiment_runs
            WHERE experiment_id = ?
            ORDER BY step_index ASC;
            """,
            (experiment_id,),
        )
        rows = await cur.fetchall()
    return [
        {"step_index": int(r[0]), "simulation_id": r[1], "run_label": r[2]} for r in rows
    ]


async def get_simulation_economics_summary(
    sqlite_path: str,
    *,
    simulation_id: str,
) -> dict[str, Any] | None:
    """Token totals + tier/cost breakdown without loading full transcript bodies (Iteration 29)."""
    async with aiosqlite.connect(sqlite_path) as db:
        cur = await db.execute(
            """
            SELECT config_snapshot, total_input_tokens, total_output_tokens
            FROM simulation_runs WHERE id = ?;
            """,
            (simulation_id,),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        cfg_raw, tin, tout = row[0], row[1], row[2]
        cfg_parsed = json.loads(cfg_raw) if cfg_raw else {}
        llm_pv = str((cfg_parsed or {}).get("llm_provider") or "lmstudio")
        tin_i = int(tin) if tin is not None else None
        tout_i = int(tout) if tout is not None else None
        tcur = await db.execute(
            """
            SELECT
              fidelity_tier, effective_provider, effective_model,
              effective_profile_id, input_tokens, output_tokens
            FROM agent_turns
            WHERE simulation_id = ?
            ORDER BY round_number ASC, turn_index ASC;
            """,
            (simulation_id,),
        )
        rows = await tcur.fetchall()
        likert_responses = await _load_likert_responses(db, simulation_id=simulation_id)
        sa_calls = await list_single_author_round_calls(sqlite_path, simulation_id=simulation_id)
    transcript_minimal: list[dict[str, Any]] = []
    for r in rows:
        fid = r[0]
        try:
            ft = int(fid) if fid is not None else 1
        except (TypeError, ValueError):
            ft = 1
        transcript_minimal.append(
            {
                "fidelity_tier": ft,
                "effective_provider": r[1],
                "effective_model": r[2],
                "effective_profile_id": r[3],
                "input_tokens": int(r[4]) if r[4] is not None else None,
                "output_tokens": int(r[5]) if r[5] is not None else None,
            }
        )
    return build_run_economics_payload(
        transcript_minimal,
        total_input_tokens=tin_i,
        total_output_tokens=tout_i,
        llm_provider=llm_pv,
        likert_responses=likert_responses,
        single_author_round_calls=sa_calls if sa_calls else None,
    )


async def get_merged_round_metrics(
    sqlite_path: str,
    *,
    simulation_id: str,
) -> dict[int, dict[str, Any]]:
    """Per-round global + outcome metrics for experiment comparison tables."""
    async with aiosqlite.connect(sqlite_path) as db:
        gcur = await db.execute(
            """
            SELECT round_number, implementation_readiness, alignment_index, convergence_delta
            FROM global_state_snapshots
            WHERE simulation_id = ?
            ORDER BY round_number ASC;
            """,
            (simulation_id,),
        )
        grows = await gcur.fetchall()
        ocur = await db.execute(
            """
            SELECT round_number, adoption_momentum, conflict_events, consistency_index
            FROM round_outcomes
            WHERE simulation_id = ?
            ORDER BY round_number ASC;
            """,
            (simulation_id,),
        )
        orows = await ocur.fetchall()

    by_round: dict[int, dict[str, Any]] = {}
    for row in grows:
        rn = int(row[0])
        gbucket: dict[str, Any] = {
            "implementation_readiness": float(row[1]),
            "alignment_index": float(row[2]),
        }
        if row[3] is not None:
            gbucket["convergence_delta"] = float(row[3])
        by_round[rn] = gbucket
    for row in orows:
        rn = int(row[0])
        bucket = by_round.setdefault(rn, {})
        bucket["adoption_momentum"] = float(row[1]) if row[1] is not None else None
        bucket["conflict_events"] = int(row[2])
        bucket["consistency_index"] = float(row[3])
    return by_round


async def upsert_round_summary(
    sqlite_path: str,
    *,
    simulation_id: str,
    round_number: int,
    summary_text: str,
) -> None:
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO round_summaries (simulation_id, round_number, summary_text)
            VALUES (?, ?, ?)
            ON CONFLICT (simulation_id, round_number) DO UPDATE SET summary_text = excluded.summary_text;
            """,
            (simulation_id, round_number, summary_text),
        )
        await db.commit()


async def get_round_summaries(
    sqlite_path: str,
    *,
    simulation_id: str,
    up_to_round: int | None = None,
) -> list[dict[str, Any]]:
    """Return summaries oldest-first, optionally capped at up_to_round (exclusive)."""
    async with aiosqlite.connect(sqlite_path) as db:
        if up_to_round is not None:
            cursor = await db.execute(
                """
                SELECT round_number, summary_text
                FROM round_summaries
                WHERE simulation_id = ? AND round_number < ?
                ORDER BY round_number ASC;
                """,
                (simulation_id, up_to_round),
            )
        else:
            cursor = await db.execute(
                """
                SELECT round_number, summary_text
                FROM round_summaries
                WHERE simulation_id = ?
                ORDER BY round_number ASC;
                """,
                (simulation_id,),
            )
        rows = await cursor.fetchall()
    return [{"round_number": int(r[0]), "summary_text": str(r[1])} for r in rows]


async def get_turns_for_round(
    sqlite_path: str,
    *,
    simulation_id: str,
    round_number: int,
    include_tier3: bool = True,
) -> list[dict[str, Any]]:
    """Return all agent turns for a specific round, ordered by turn_index ascending."""
    tier_clause = ""
    if not include_tier3:
        tier_clause = " AND (fidelity_tier IS NULL OR fidelity_tier != 3)"
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            f"""
            SELECT turn_index, agent_id, agent_name, agent_role,
                   interaction_type, target_agent_name, raw_response
            FROM agent_turns
            WHERE simulation_id = ? AND round_number = ?{tier_clause}
            ORDER BY turn_index ASC;
            """,
            (simulation_id, round_number),
        )
        rows = await cursor.fetchall()
    return [
        {
            "turn_index": int(r[0]),
            "agent_id": str(r[1]),
            "agent_name": str(r[2]),
            "agent_role": str(r[3]),
            "interaction_type": str(r[4]),
            "target_agent_name": r[5] or "all",
            "raw_response": str(r[6]),
        }
        for r in rows
    ]


async def get_agent_turns_for_rater(
    sqlite_path: str,
    *,
    simulation_id: str,
    include_tier3: bool = False,
) -> list[dict[str, Any]]:
    tier_clause = ""
    if not include_tier3:
        tier_clause = " AND (fidelity_tier IS NULL OR fidelity_tier != 3)"
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            f"""
            SELECT round_number, turn_index, agent_id, agent_name, agent_role, raw_response
            FROM agent_turns
            WHERE simulation_id = ?{tier_clause}
            ORDER BY round_number ASC, turn_index ASC;
            """,
            (simulation_id,),
        )
        rows = await cursor.fetchall()
    return [
        {
            "round_number": int(r[0]),
            "turn_index": int(r[1]),
            "agent_id": str(r[2]),
            "agent_name": str(r[3]),
            "agent_role": str(r[4]),
            "raw_response": str(r[5]),
        }
        for r in rows
    ]


async def insert_single_author_round_call(
    sqlite_path: str,
    *,
    call_id: str,
    simulation_id: str,
    round_number: int,
    attempt: int,
    prompt_sha256: str,
    prompt_text: str,
    response_text: str | None,
    stop_reason: str | None,
    input_tokens: int | None,
    output_tokens: int | None,
    effective_model: str | None,
    thinking: str | None,
    effort: str | None,
    max_tokens: int | None,
    parse_ok: bool,
    missing_slots_json: str | None,
    outside_text_chars: int | None,
) -> None:
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            """
            INSERT INTO single_author_round_calls (
              id, simulation_id, round_number, attempt,
              prompt_sha256, prompt_text, response_text, stop_reason,
              input_tokens, output_tokens, effective_model, thinking, effort, max_tokens,
              parse_ok, missing_slots_json, outside_text_chars
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                call_id,
                simulation_id,
                round_number,
                attempt,
                prompt_sha256,
                prompt_text,
                response_text,
                stop_reason,
                input_tokens,
                output_tokens,
                effective_model,
                thinking,
                effort,
                max_tokens,
                1 if parse_ok else 0,
                missing_slots_json,
                outside_text_chars,
            ),
        )
        await db.commit()


async def list_single_author_round_calls(
    sqlite_path: str,
    *,
    simulation_id: str,
) -> list[dict[str, Any]]:
    async with aiosqlite.connect(sqlite_path) as db:
        cursor = await db.execute(
            """
            SELECT
              id, simulation_id, round_number, attempt,
              prompt_sha256, prompt_text, response_text, stop_reason,
              input_tokens, output_tokens, effective_model, thinking, effort, max_tokens,
              parse_ok, missing_slots_json, outside_text_chars, created_at
            FROM single_author_round_calls
            WHERE simulation_id = ?
            ORDER BY round_number ASC, attempt ASC;
            """,
            (simulation_id,),
        )
        rows = await cursor.fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "id": r[0],
                "simulation_id": r[1],
                "round_number": int(r[2]),
                "attempt": int(r[3]),
                "prompt_sha256": r[4],
                "prompt_text": r[5],
                "response_text": r[6],
                "stop_reason": r[7],
                "input_tokens": int(r[8]) if r[8] is not None else None,
                "output_tokens": int(r[9]) if r[9] is not None else None,
                "effective_model": r[10],
                "thinking": r[11],
                "effort": r[12],
                "max_tokens": int(r[13]) if r[13] is not None else None,
                "parse_ok": bool(int(r[14])) if r[14] is not None else False,
                "missing_slots_json": r[15],
                "outside_text_chars": int(r[16]) if r[16] is not None else None,
                "created_at": r[17],
            }
        )
    return out


async def delete_agent_turns_for_round(
    sqlite_path: str,
    *,
    simulation_id: str,
    round_number: int,
) -> None:
    async with aiosqlite.connect(sqlite_path) as db:
        await db.execute(
            "DELETE FROM agent_turns WHERE simulation_id = ? AND round_number = ?;",
            (simulation_id, round_number),
        )
        await db.commit()

