"""
Shared helpers for the M-BASELINE independent tests (no tests in this module).

Fake model only, synthetic data only. The ``isolate`` autouse fixture disables
``backend/.env``, removes API-key variables, points every output path at ``tmp_path``
and blocks real HTTP transports.
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import time
from typing import Any, Callable

import aiosqlite
import httpx
import pytest
from fastapi.testclient import TestClient

from senna_backend.config import Settings
from senna_backend.db.repo import create_simulation_run
from senna_backend.db.schema import init_db
from senna_backend.llm.router import LLMCompletion
from senna_backend.scenarios.registry import scenario_from_mapping
from senna_backend.simulation import importance_scoring, orchestrator, single_author

SCENARIO_ID = "mb_synth"
BASELINE = "single_author_baseline"

PEER_RE = re.compile(r"^- \[Round (\d+), turn (\d+)\] (.+?) \[", re.M)
SLOT_RE = re.compile(r"^--- Actor slot (\d+): (\S+) \((.+?)\) ---$", re.M)
UNION_RE = re.compile(
    r"^- \[Round (\d+), turn (\d+)\] (.+?) \[[^\]]*\] \[T-([^\]]+)\] \[seen by: ([^\]]*)\] -> ",
    re.M,
)
TOKEN_RE = re.compile(r"TOKEN<r(\d+)\|([^>]+)>")


@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "api.sqlite"))
    monkeypatch.setenv("TRANSCRIPT_DIR", str(tmp_path / "transcripts"))
    monkeypatch.setenv("LLM_REQUEST_LOG_DIR", str(tmp_path / "llm_requests"))
    monkeypatch.setenv("LLM_PROVIDER", "lmstudio")
    monkeypatch.setenv("ROUND_SUMMARY_ENABLED", "true")
    for key in (
        "RAG_ENABLED",
        "IMPORTANCE_SCORING_ENABLED",
        "WEIGHTED_RETRIEVAL_ENABLED",
        "REFLECTION_ENABLED",
        "ANTHROPIC_THINKING_TYPE",
        "ANTHROPIC_EFFORT",
        "ANTHROPIC_MODEL",
        "WORKING_MEMORY_LAST_K",
        "PEER_CONTEXT_MAX_CHARS",
        "LLM_MAX_TOKENS",
    ):
        monkeypatch.delenv(key, raising=False)

    async def _no_network(self, request):
        raise httpx.ConnectError(f"network blocked in tests: {request.url}", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _no_network)


# ---------------------------------------------------------------------------
# Synthetic scenarios
# ---------------------------------------------------------------------------

NAMES = [f"Teacher {c}" for c in "ABCDEFGHIJKL"]


def aid(index: int) -> str:
    return f"mb_p{index}_{index:03d}"


def make_mapping(
    n_agents: int = 4,
    rounds: int = 4,
    windows: dict[int, tuple[int, int]] | None = None,
    handover: bool = False,
    name: str = "Synthetic staffroom programme",
    likert: bool = False,
    role_levels: list[int] | None = None,
) -> dict[str, Any]:
    personas = []
    for i in range(n_agents):
        p: dict[str, Any] = {
            "persona_id": f"mb_p{i}",
            "role": "Teacher",
            "name": NAMES[i],
            "role_level": role_levels[i] if role_levels else 3,
            "style_cues": f"Synthetic voice {i}.",
            "beliefs": {"practice_change": 0.5},
        }
        if windows and i in windows:
            p["active_from_round"], p["active_until_round"] = windows[i]
        personas.append(p)
    mapping: dict[str, Any] = {
        "scenario_id": SCENARIO_ID,
        "name": name,
        "policy_events": {r: f"Synthetic bulletin number {r}." for r in range(1, rounds + 1)},
        "personas": personas,
    }
    if handover:
        mapping["roster_windows"] = {
            "absence_notice_scope": "all_inactive",
            "handover_template": "HANDOVERMARK {name} joins at round {join_round} of {total_rounds}.",
        }
    if likert:
        labels = ["l1", "l2", "l3", "l4", "l5", "l6"]
        mapping["likert_self_report_enabled"] = True
        mapping["likert_anchor_labels"] = {
            "support": labels,
            "resistance": labels,
            "workload_stress": labels,
        }
    return mapping


def make_scenario(**kw: Any):
    return scenario_from_mapping(make_mapping(**kw))


# ---------------------------------------------------------------------------
# Fake models
# ---------------------------------------------------------------------------


def state_block(support: float = 0.5, resistance: float = 0.4, posture: str = "mixed") -> str:
    return (
        "<state>\n"
        + json.dumps(
            {
                "support_level": support,
                "resistance_level": resistance,
                "workload_stress": 0.5,
                "belief_posture": posture,
                "perceived_conflict": False,
            }
        )
        + "\n</state>"
    )


def stub_text(round_number: int, name: str) -> str:
    return "Stub line."


def token_text(round_number: int, name: str) -> str:
    """Long line whose unique token sits at the END (survives tail clip, not 80-char summaries)."""
    return "filler " * 220 + f"TOKEN<r{round_number}|{name}>"


def full_reply(round_number: int, name: str, text_for: Callable[[int, str], str]) -> str:
    return f"{text_for(round_number, name)}\n\n{state_block()}"


def round_of(user: str) -> int:
    return int(re.search(r"^Round: (\d+)", user, re.M).group(1))


def slots_of(user: str) -> list[tuple[int, str, str]]:
    return [(int(t), a, n) for t, a, n in SLOT_RE.findall(user)]


def block(turn_index: int, agent_id: str, body: str) -> str:
    return f"=== TURN {turn_index} | {agent_id} ===\n{body}\n=== END TURN {turn_index} ==="


def author_reply(user: str, text_for: Callable[[int, str], str] = stub_text) -> str:
    r = round_of(user)
    return "\n".join(block(t, a, full_reply(r, n, text_for)) for t, a, n in slots_of(user))


class Fake:
    """Records every call; answers agent_turn, single_author_round, likert and importance."""

    def __init__(
        self,
        text_for: Callable[[int, str], str] = stub_text,
        author: Callable[[int, int, str], Any] | None = None,
        jitter_seed: int | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.text_for = text_for
        self.author = author
        self.rng = random.Random(jitter_seed) if jitter_seed is not None else None
        self._attempts: dict[int, int] = {}

    async def __call__(self, **kw: Any) -> LLMCompletion:
        site = kw.get("llm_call_site")
        ctx = kw.get("llm_request_context") or {}
        site = site if site and site != "llm_complete" else ctx.get("call_site", site)
        system, user = kw["messages"][0]["content"], kw["messages"][-1]["content"]
        self.calls.append({"site": site, "system": system, "user": user, "kw": kw, "ctx": ctx})
        if self.rng is not None:
            await asyncio.sleep(self.rng.random() * 0.02)
        if site == "single_author_round":
            r = round_of(user)
            self._attempts[r] = self._attempts.get(r, 0) + 1
            if self.author is not None:
                out = self.author(r, self._attempts[r], user)
                if out is not None:
                    return out
            return LLMCompletion(
                text=author_reply(user, self.text_for), input_tokens=100, output_tokens=40
            )
        if site and "likert" in site:
            return LLMCompletion(
                text='<likert>{"support": 3, "resistance": 3, "workload_stress": 3}</likert>',
                input_tokens=5,
                output_tokens=5,
            )
        if site and "importance" in site:
            score = 10 if "TOKEN<r1|" in user + system else 1
            return LLMCompletion(
                text=f'<importance_score>{{"score": {score}}}</importance_score>',
                input_tokens=5,
                output_tokens=5,
            )
        name = re.search(r"You are (.+?), acting as", system).group(1)
        return LLMCompletion(
            text=full_reply(round_of(user), name, self.text_for), input_tokens=10, output_tokens=5
        )

    def of(self, site: str) -> list[dict[str, Any]]:
        return [c for c in self.calls if c["site"] == site]

    def agent_prompts(self) -> dict[tuple[int, str], str]:
        out = {}
        for c in self.of("agent_turn"):
            name = re.search(r"You are (.+?), acting as", c["system"]).group(1)
            out[(round_of(c["user"]), name)] = c["user"]
        return out

    def author_prompts(self) -> dict[int, str]:
        """Round -> user prompt (first attempt)."""
        out: dict[int, str] = {}
        for c in self.of("single_author_round"):
            out.setdefault(round_of(c["user"]), c["user"])
        return out


def install(monkeypatch, fake: Any) -> Any:
    monkeypatch.setattr(orchestrator, "llm_complete", fake)
    monkeypatch.setattr(single_author, "llm_complete", fake)
    monkeypatch.setattr(importance_scoring, "llm_complete", fake)
    return fake


def peer_lines(user: str) -> list[tuple[int, int, str]]:
    if "what others have said" not in user:
        return []
    tail = user.split("what others have said", 1)[-1]
    return [(int(a), int(b), c) for a, b, c in PEER_RE.findall(tail)]


def peer_block_text(user: str) -> list[str]:
    """Raw peer lines including clipped bodies (everything from each peer header to the next)."""
    if "what others have said" not in user:
        return []
    tail = user.split("what others have said", 1)[-1]
    starts = [m.start() for m in PEER_RE.finditer(tail)]
    out = []
    for i, s in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else None
        chunk = tail[s:end]
        out.append(chunk.split("\n\n")[0].rstrip())
    return out


# ---------------------------------------------------------------------------
# Runners
# ---------------------------------------------------------------------------


async def _new_run(db: str, scenario_id: str, rounds: int, seed: int) -> str:
    await init_db(db)
    return await create_simulation_run(
        db,
        name="mb",
        scenario_id=scenario_id,
        status="pending",
        total_rounds=rounds,
        random_seed=seed,
        prompt_version="v1",
        model_used="fake",
    )


def _common(tmp_path, db, sid, scenario_id, rounds, agents, seed) -> dict[str, Any]:
    return dict(
        sqlite_path=db,
        simulation_id=sid,
        scenario_id=scenario_id,
        total_rounds=rounds,
        agent_limit=agents,
        random_seed=seed,
        prompt_version="v1",
        model_used="fake",
        lmstudio_model="fake",
        lmstudio_base_url="http://unused",
        llm_temperature=0.0,
        llm_max_tokens=256,
        working_memory_last_k=2,
        llm_provider="lmstudio",
        anthropic_api_key="",
        anthropic_model="unused",
        peer_context_max_chars=1200,
        transcript_dir=str(tmp_path / "transcripts"),
        round_summary_enabled=True,
    )


async def run_sim(
    tmp_path,
    *,
    scenario=None,
    scenario_id: str = SCENARIO_ID,
    rounds: int = 4,
    agents: int = 4,
    seed: int = 7,
    tag: str = "sim",
    **extra: Any,
) -> tuple[str, str]:
    db = str(tmp_path / f"{tag}.sqlite")
    sid = await _new_run(db, scenario_id, rounds, seed)
    kw = _common(tmp_path, db, sid, scenario_id, rounds, agents, seed)
    kw.update(
        rag_effective=False,
        embedding_model="unused",
        rag_top_k=4,
        rag_chunk_size=400,
        rag_chunk_overlap=80,
        rag_max_inject_chars=2400,
        llm_concurrency_cap=1,
    )
    if scenario is not None:
        kw["scenario_config"] = scenario
    kw.update(extra)
    await orchestrator.run_simulation_task(**kw)
    return db, sid


async def run_base(
    tmp_path,
    *,
    scenario=None,
    scenario_id: str = SCENARIO_ID,
    rounds: int = 4,
    agents: int = 4,
    seed: int = 7,
    tag: str = "base",
    **extra: Any,
) -> tuple[str, str]:
    db = str(tmp_path / f"{tag}.sqlite")
    sid = await _new_run(db, scenario_id, rounds, seed)
    kw = _common(tmp_path, db, sid, scenario_id, rounds, agents, seed)
    kw["single_author_max_tokens"] = 16384
    if scenario is not None:
        kw["scenario_config"] = scenario
    kw.update(extra)
    await single_author.run_single_author_task(**kw)
    return db, sid


async def rows(db: str, sql: str, *params: Any) -> list[dict[str, Any]]:
    async with aiosqlite.connect(db) as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(sql, params)
        return [dict(r) for r in await cur.fetchall()]


async def run_row(db: str, sid: str) -> dict[str, Any]:
    return (await rows(db, "SELECT * FROM simulation_runs WHERE id = ?", sid))[0]


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------


def api_client() -> TestClient:
    from senna_backend.main import create_app

    return TestClient(create_app())


def wait_done(client: TestClient, sid: str, timeout: float = 60.0) -> dict[str, Any]:
    end = time.time() + timeout
    while time.time() < end:
        body = client.get(f"/simulations/{sid}").json()
        if body["status"] in ("completed", "failed"):
            return body
        time.sleep(0.05)
    raise AssertionError(f"simulation {sid} did not finish")


def add_scenario(client: TestClient, mapping: dict[str, Any]) -> None:
    doc = json.loads(json.dumps(mapping))
    r = client.post("/scenarios", json={"document": doc})
    assert r.status_code in (200, 201), r.text
