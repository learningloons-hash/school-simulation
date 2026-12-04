"""
Shared helpers for the M-SAMPLING independent tests (no tests in this module).

Written against ``docs/research/M_SAMPLING_SPEC.md`` (branch ``m-sampling-spec``) before the
builder PR exists. Synthetic data only (invented actors, roles, windows and ties). Fake model
only: either ``llm_complete`` is patched (behaviour tests) or the real ``llm_complete`` runs over
``sonnet55_test_support.FakeAnthropicTransport`` / ``test_m5_support.FakeHTTP`` (payload and
paid-path tests). The root ``conftest.py`` blanks provider keys, disables ``backend/.env`` and
points the spend ledger at ``tmp_path``; ``ms_env`` below adds per-test DB / transcript paths.

Golden fixtures (S1, P1, E3) are produced by the ``golden_*`` functions in this module, run
against ``main`` @ ``afb91d7`` from a separate worktree::

    uv --directory <golden-worktree>/backend run --extra dev python \
        <tests-worktree>/backend/tests/test_m_sampling_support.py --write-golden <fixtures dir>

The same functions are called by the tests, so the comparison is like for like.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
import os
import re
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx
import pytest
import yaml

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
FIXTURES = TESTS_DIR / "fixtures" / "m_sampling"
MATRIX_CLI = REPO_ROOT / "scripts" / "run_study_matrix.py"
BACKEND_SRC = REPO_ROOT / "backend" / "src" / "senna_backend"

SENTINEL_KEY = "sk-test-sentinel-DO-NOT-USE"
SONNET_PROFILE = "anthropic_sonnet_5_5"
OPENAI_PROFILE = "openai_default"
LABEL = "msamp-test-rehearsal"

INCLUSION_STRATEGIES = ("role_stratified_inclusion", "network_priority", "random_inclusion")
LEGACY_STRATEGIES = ("full_census", "role_stratified", "network_centrality", "posture_maxvar")

# Pre-reg §11 l. 471 deny list (spec §6.2).
DENY_IDS = (42, 43, 44, *range(101, 111), *range(500, 510))
REPLICATE_IDS = [9101, 9102, 9103, 9104, 9105, 9106]

# ---------------------------------------------------------------------------
# Synthetic actors
# ---------------------------------------------------------------------------

WORDS = [
    "Alder", "Bracken", "Cobalt", "Dunlin", "Egret", "Fennel", "Garnet", "Heron", "Indigo",
    "Juniper", "Kestrel", "Larch", "Marram", "Nettle", "Osprey", "Plover", "Quartz", "Rowan",
    "Sorrel", "Tansy", "Umber", "Vetch", "Wrenfield", "Yarrow",
]
POSTURES = ["active_sense_maker", "compliant_implementer", "selective_adopter"]

# 19-actor pool: 4 invented roles (1 + 2 + 3 + 13).
ROLES_19 = ["Lead"] + ["Coordinator"] * 2 + ["Mentor"] * 3 + ["Staff Member"] * 13
LEVEL_BY_ROLE = {"Lead": 1, "Coordinator": 2, "Mentor": 3, "Staff Member": 4}

LIKERT_LABELS = ["l1", "l2", "l3", "l4", "l5", "l6"]


def actor_name(i: int) -> str:
    return f"Actor {WORDS[i]}"


def persona_id(prefix: str, i: int) -> str:
    return f"{prefix}{WORDS[i].lower()}"


def make_mapping(
    scenario_id: str,
    *,
    n: int = 19,
    rounds: int = 4,
    roles: list[str] | None = None,
    windows: dict[int, tuple[int, int]] | None = None,
    likert: bool = False,
    roster_windows: bool = False,
    prompt_variants: dict[str, str] | None = None,
    prefix: str = "ms_",
) -> dict[str, Any]:
    roles = roles or (ROLES_19 if n == 19 else [ROLES_19[i % len(ROLES_19)] for i in range(n)])
    personas = []
    for i in range(n):
        role = roles[i]
        p: dict[str, Any] = {
            "persona_id": persona_id(prefix, i),
            "role": role,
            "name": actor_name(i),
            "role_level": LEVEL_BY_ROLE.get(role, 4),
            "style_cues": f"Invented voice number {i}.",
            "beliefs": {"practice_change": round(0.3 + 0.02 * i, 2)},
            "implementation_posture": POSTURES[i % 3],
        }
        if windows and i in windows:
            p["active_from_round"], p["active_until_round"] = windows[i]
        personas.append(p)
    mapping: dict[str, Any] = {
        "scenario_id": scenario_id,
        "name": f"Invented staffroom case {scenario_id}",
        "policy_events": {r: f"Invented bulletin {r} about a shared timetable trial." for r in range(1, rounds + 1)},
        "personas": personas,
    }
    if likert:
        mapping["likert_self_report_enabled"] = True
        mapping["likert_anchor_labels"] = {
            "support": LIKERT_LABELS,
            "resistance": LIKERT_LABELS,
            "workload_stress": LIKERT_LABELS,
        }
    if roster_windows:
        mapping["roster_windows"] = {"absence_notice_scope": "all_inactive"}
    if prompt_variants is not None:
        mapping["prompt_variants"] = dict(prompt_variants)
    return mapping


def agent_ids_of(mapping: dict[str, Any]) -> list[str]:
    """Full-roster run ids (``persona_id_NNN`` by slot), as on ``main``."""
    return [f"{p['persona_id']}_{i:03d}" for i, p in enumerate(mapping["personas"])]


def names_of(mapping: dict[str, Any]) -> list[str]:
    return [p["name"] for p in mapping["personas"]]


# Synthetic tie network for the 19-actor pool (undirected pairs, one row each, weight 0.5).
# Tie counts: 18:9 17:7 16:5 1:4 2:4 3:4 0:3 4:3 5:3 6:3 15:3 7:2 8:2 14:2 12:1 13:1 9:0 10:0 11:0
# S2 rule (no formal-role tags here): tie count desc, then roster order ->
#   top 10 = {18, 17, 16, 1, 2, 3, 0, 4, 5, 6}; 15 loses the deg-3 tie on roster order.
NET_PAIRS_19: list[tuple[int, int]] = (
    [(18, j) for j in range(0, 9)]
    + [(17, j) for j in range(0, 7)]
    + [(16, j) for j in range(0, 5)]
    + [(15, j) for j in (1, 2, 3)]
    + [(14, j) for j in (5, 6)]
    + [(13, 7), (12, 8)]
)
NETWORK_PRIORITY_TOP10 = [0, 1, 2, 3, 4, 5, 6, 16, 17, 18]  # roster order


def tie_counts(pairs: Iterable[tuple[int, int]], n: int) -> list[int]:
    deg = [0] * n
    for a, b in pairs:
        deg[a] += 1
        deg[b] += 1
    return deg


def s2_rank(pairs: list[tuple[int, int]], n: int, k: int) -> list[int]:
    """Independent S2 (a) ranking without formal-role tags: ties desc, roster order."""
    deg = tie_counts(pairs, n)
    order = sorted(range(n), key=lambda i: (-deg[i], i))
    return sorted(order[:k])


def network_csv(ids: list[str], pairs: list[tuple[int, int]]) -> str:
    lines = ["source_agent_id,target_agent_id,influence_weight"]
    lines += [f"{ids[a]},{ids[b]},0.5" for a, b in pairs]
    return "\n".join(lines) + "\n"


def network_edges(ids: list[str], pairs: list[tuple[int, int]]) -> list[tuple[str, str, float]]:
    return [(ids[a], ids[b], 0.5) for a, b in pairs]


def dropped_edge_count(pairs: list[tuple[int, int]], included: Iterable[int]) -> int:
    inc = set(included)
    return sum(1 for a, b in pairs if a not in inc or b not in inc)


def personas_of(mapping: dict[str, Any]) -> list[Any]:
    from senna_backend.scenarios.registry import scenario_from_mapping

    return list(scenario_from_mapping(json.loads(json.dumps(mapping))).personas)


# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------


def apply_ms_env(mp: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    mp.setenv("SQLITE_PATH", str(tmp_path / "api.sqlite"))
    mp.setenv("TRANSCRIPT_DIR", str(tmp_path / "transcripts"))
    mp.setenv("LLM_REQUEST_LOG_DIR", str(tmp_path / "llm_requests"))
    mp.setenv("LLM_PROVIDER", "lmstudio")
    mp.setenv("ROUND_SUMMARY_ENABLED", "true")
    for key in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "ANTHROPIC_MODEL",
        "ANTHROPIC_THINKING_TYPE",
        "ANTHROPIC_EFFORT",
        "RAG_ENABLED",
        "IMPORTANCE_SCORING_ENABLED",
        "WEIGHTED_RETRIEVAL_ENABLED",
        "REFLECTION_ENABLED",
        "WORKING_MEMORY_LAST_K",
        "PEER_CONTEXT_MAX_CHARS",
        "LLM_MAX_TOKENS",
        "LLM_CONCURRENCY_CAP",
        "SENNA_EXPERIMENT_CHILD_TIMEOUT_SECONDS",
    ):
        mp.delenv(key, raising=False)

    async def _no_network(self, request):
        raise httpx.ConnectError(f"network blocked in tests: {request.url}", request=request)

    mp.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _no_network)
    return tmp_path


@pytest.fixture(autouse=True)
def ms_env(monkeypatch, tmp_path):
    """Per-test DB / transcript / request-log paths; free provider; real network blocked."""
    return apply_ms_env(monkeypatch, tmp_path)


def paid_env(mp: pytest.MonkeyPatch) -> None:
    """Sentinel key only. Never a real key."""
    mp.setenv("ANTHROPIC_API_KEY", SENTINEL_KEY)


def ledger_path() -> str:
    return os.environ["SENNA_SPEND_LEDGER_PATH"]


# ---------------------------------------------------------------------------
# Fake model (patched llm_complete)
# ---------------------------------------------------------------------------


def _state_block(support: float = 0.5) -> str:
    return (
        "<state>\n"
        + json.dumps(
            {
                "support_level": support,
                "resistance_level": 0.4,
                "workload_stress": 0.5,
                "belief_posture": "mixed",
                "perceived_conflict": False,
            }
        )
        + "\n</state>"
    )


class FakeLLM:
    """Records every call (site, agent, round, system, user); answers agent turns and Likert."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kw: Any):
        from senna_backend.llm.router import LLMCompletion

        ctx = kw.get("llm_request_context") or {}
        site = kw.get("llm_call_site")
        site = site if site and site != "llm_complete" else ctx.get("call_site", site)
        msgs = kw.get("messages") or []
        system = msgs[0]["content"] if msgs else ""
        user = msgs[-1]["content"] if msgs else ""
        self.calls.append(
            {
                "site": site,
                "agent_id": ctx.get("agent_id"),
                "round": ctx.get("round_number"),
                "system": system,
                "user": user,
            }
        )
        if site and "likert" in str(site):
            return LLMCompletion(
                text='<likert>{"support": 3, "resistance": 3, "workload_stress": 3}</likert>',
                input_tokens=5,
                output_tokens=5,
            )
        if site and "importance" in str(site):
            return LLMCompletion(text='<importance_score>{"score": 1}</importance_score>', input_tokens=5, output_tokens=5)
        return LLMCompletion(text=f"Invented reply.\n\n{_state_block()}", input_tokens=10, output_tokens=5)

    def prompts_text(self) -> str:
        return "\n".join(f"{c['system']}\n{c['user']}" for c in self.calls)


def install_fake(mp: pytest.MonkeyPatch, fake: Any | None = None) -> FakeLLM:
    from senna_backend.simulation import importance_scoring, orchestrator, single_author

    fake = fake or FakeLLM()
    mp.setattr(orchestrator, "llm_complete", fake)
    mp.setattr(single_author, "llm_complete", fake)
    mp.setattr(importance_scoring, "llm_complete", fake)
    return fake


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------


def api_client():
    """Server exceptions become HTTP 500 responses, so a crash is an assertion failure."""
    from fastapi.testclient import TestClient

    from senna_backend.main import create_app

    return TestClient(create_app(), raise_server_exceptions=False)


def add_scenario(client, mapping: dict[str, Any]) -> None:
    r = client.post("/scenarios", json={"document": json.loads(json.dumps(mapping))})
    assert r.status_code in (200, 201), f"POST /scenarios failed: {r.status_code} {r.text[:400]}"


def wait_done(client, sid: str, timeout: float = 120.0) -> dict[str, Any]:
    end = time.time() + timeout
    while time.time() < end:
        body = client.get(f"/simulations/{sid}").json()
        if body.get("status") in ("completed", "failed"):
            time.sleep(0.15)
            return client.get(f"/simulations/{sid}").json()
        time.sleep(0.03)
    raise AssertionError(f"simulation {sid} did not finish")


def run_ok(client, body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """POST /simulations/run, wait; returns (queue response json, final status json)."""
    r = client.post("/simulations/run", json=body)
    assert r.status_code == 200, f"/simulations/run -> {r.status_code}: {r.text[:600]}"
    done = wait_done(client, r.json()["id"])
    assert done["status"] == "completed", done.get("failure_reason")
    return r.json(), done


def export_json(client, sid: str) -> dict[str, Any]:
    r = client.get(f"/simulations/{sid}/export.json")
    assert r.status_code == 200, r.text[:300]
    return r.json()


def speaking_order(status: dict[str, Any]) -> list[list[Any]]:
    return [
        [t["round_number"], t["turn_index"], t["agent_id"], t.get("interaction_type"), t.get("target_agent_id")]
        for t in status.get("transcript") or []
    ]


def find_key(obj: Any, key: str) -> list[Any]:
    """Every value stored under ``key`` anywhere in a JSON-like structure."""
    out: list[Any] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key:
                out.append(v)
            out.extend(find_key(v, key))
    elif isinstance(obj, list):
        for v in obj:
            out.extend(find_key(v, key))
    return out


def all_strings(obj: Any) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in all_strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in all_strings(v)]
    return []


def db_count(table: str, path: str | None = None) -> int:
    p = path or os.environ["SQLITE_PATH"]
    if not Path(p).is_file():
        return 0
    conn = sqlite3.connect(p)
    try:
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        if not exists:
            return 0
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        conn.close()


def db_rows(sql: str, *params: Any, path: str | None = None) -> list[dict[str, Any]]:
    p = path or os.environ["SQLITE_PATH"]
    if not Path(p).is_file():
        return []
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def run_snapshots() -> list[dict[str, Any]]:
    """Every simulation_runs row with its parsed config_snapshot."""
    out = []
    for r in db_rows("SELECT * FROM simulation_runs ORDER BY rowid"):
        snap = r.get("config_snapshot")
        r["config_snapshot"] = json.loads(snap) if isinstance(snap, str) and snap else (snap or {})
        out.append(r)
    return out


# ---------------------------------------------------------------------------
# Spend ledger (via the public CLI, in process)
# ---------------------------------------------------------------------------

_spend_cli_mod = None


@dataclass
class CliResult:
    code: int
    out: str
    err: str

    @property
    def text(self) -> str:
        return self.out + "\n" + self.err


def spend_cli(*args: str) -> CliResult:
    global _spend_cli_mod
    if _spend_cli_mod is None:
        spec = importlib.util.spec_from_file_location("msamp_spend_ledger_cli", REPO_ROOT / "scripts" / "spend_ledger.py")
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        _spend_cli_mod = mod
    out, err = io.StringIO(), io.StringIO()
    old = sys.argv
    sys.argv = ["spend_ledger.py", *args]
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = int(_spend_cli_mod.main() or 0)
            except SystemExit as e:
                code = int(e.code or 0)
    finally:
        sys.argv = old
    return CliResult(code, out.getvalue(), err.getvalue())


def spend_cli_ok(*args: str) -> CliResult:
    r = spend_cli(*args)
    assert r.code == 0, (args, r.out, r.err)
    return r


def register_label(label: str = LABEL, cap_sgd: float | None = None) -> str:
    a = ["register-label", "--label", label, "--kind", "rehearsal", "--purpose", "m-sampling synthetic tests"]
    if cap_sgd is not None:
        a += ["--cap-sgd", str(cap_sgd)]
    spend_cli_ok(*a)
    return label


def ledger_events(kind: str | None = None, path: str | None = None) -> list[dict[str, Any]]:
    p = path or ledger_path()
    if not Path(p).is_file():
        return []
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    try:
        has = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='spend_events'").fetchone()
        if not has:
            return []
        if kind is None:
            rows = conn.execute("SELECT * FROM spend_events ORDER BY rowid").fetchall()
        else:
            rows = conn.execute("SELECT * FROM spend_events WHERE kind = ? ORDER BY rowid", (kind,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def ledger_counts(path: str | None = None) -> tuple[int, int]:
    """(budget_config rows, spend_events rows)."""
    p = path or ledger_path()
    if not Path(p).is_file():
        return (0, 0)
    conn = sqlite3.connect(p)
    try:
        b = conn.execute("SELECT COUNT(*) FROM budget_config").fetchone()[0]
        e = conn.execute("SELECT COUNT(*) FROM spend_events").fetchone()[0]
        return int(b), int(e)
    finally:
        conn.close()


def consume_cap(leave_usd: float, label: str = LABEL) -> None:
    """Spend the effective cap down to ``leave_usd`` remaining (fx 1.28 -> cap US$1,093.75)."""
    st = json.loads(spend_cli_ok("status").out)
    cap = int(st["cap_usd_micro"]) / 1e6
    spent = sum(int(e["usd_micro"]) for e in ledger_events("adjust")) / 1e6
    spend_cli_ok("adjust", "--usd", repr(round(cap - spent - leave_usd, 6)), "--label", label, "--reason", "msamp test seed spend")


# ---------------------------------------------------------------------------
# Matrix files and runner
# ---------------------------------------------------------------------------

DEFAULT_INVARIANTS: dict[str, Any] = {
    "convergence_threshold": None,
    "likert_self_report_enabled": True,
    "importance_scoring_enabled": False,
    "weighted_retrieval_enabled": False,
    "reflection_enabled": False,
    "turn_order_policy": "hierarchical",
    "visibility_policy": "network_bounded",
    "simulation_mode": "full_round_robin",
}

VARIANTS = {
    "p1": "INVENTED-FRAMING-P1: you are one voice in an invented staff discussion.",
    "p2": "INVENTED-FRAMING-P2: speak as one member of an invented staff team.",
}


def setup_case(client, tmp_path: Path, scenario_id: str, *, n: int, horizon: int, prefix: str) -> dict[str, Any]:
    """Register a synthetic case scenario (likert, variants p1/p2) and write its network CSV."""
    mapping = make_mapping(scenario_id, n=n, rounds=horizon, likert=True, prompt_variants=VARIANTS, prefix=prefix)
    add_scenario(client, mapping)
    ids = agent_ids_of(mapping)
    pairs = NET_PAIRS_19 if n == 19 else [(i, (i + 1) % n) for i in range(n)]
    net_path = tmp_path / f"{scenario_id}_network.csv"
    net_path.write_text(network_csv(ids, pairs), encoding="utf-8")
    return {"scenario_id": scenario_id, "horizon": horizon, "network_csv_path": str(net_path), "_mapping": mapping}


def write_matrix(
    tmp_path: Path,
    *,
    cases: dict[str, dict[str, Any]],
    cells: list[dict[str, Any]],
    replicate_ids: list[int] | None = None,
    model_profile_id: str = SONNET_PROFILE,
    invariants: dict[str, Any] | None = None,
    matrix_id: str = "msamp-test-matrix-v1",
    tenure_draw_id: str = "synthetic-draw-001",
    name: str = "matrix.yaml",
    **extra: Any,
) -> Path:
    doc: dict[str, Any] = {
        "matrix_id": matrix_id,
        "model_profile_id": model_profile_id,
        "tenure_draw_id": tenure_draw_id,
        "replicate_ids": list(replicate_ids if replicate_ids is not None else REPLICATE_IDS),
        "deny_replicate_ids_file": None,
        "invariants": dict(invariants if invariants is not None else DEFAULT_INVARIANTS),
        "cases": {k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")} for k, v in cases.items()},
        "cells": cells,
    }
    doc.update(extra)
    p = tmp_path / name
    p.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return p


def prereg_cells() -> list[dict[str, Any]]:
    """The spec §3 cell list on synthetic cases (case_a = 15 rounds, case_b = 20 rounds)."""
    sim, sa = "simulation", "single_author_baseline"
    return [
        {"cell_id": "rq1_census", "case": "case_a", "run_arm": sim, "sampling_strategy": "full_census", "replicates": "all"},
        {"cell_id": "rq1_single_author", "case": "case_a", "run_arm": sa, "sampling_strategy": "full_census", "replicates": "all"},
        {"cell_id": "rq2_census", "case": "case_b", "run_arm": sim, "sampling_strategy": "full_census", "replicates": "all"},
        {"cell_id": "rq2_single_author", "case": "case_b", "run_arm": sa, "sampling_strategy": "full_census", "replicates": "all"},
        {"cell_id": "rq2_hybrid_check", "case": "case_b", "run_arm": sim, "sampling_strategy": "hybrid_core_remainder", "replicates": [0, 1]},
        {"cell_id": "rq2_role_stratified", "case": "case_b", "run_arm": sim, "sampling_strategy": "role_stratified_inclusion", "inclusion_size": 10, "replicates": "all"},
        {"cell_id": "rq2_network_priority", "case": "case_b", "run_arm": sim, "sampling_strategy": "network_priority", "inclusion_size": 10, "replicates": "all"},
        {"cell_id": "rq2_random_inclusion", "case": "case_b", "run_arm": sim, "sampling_strategy": "random_inclusion", "inclusion_size": 10, "replicates": "all"},
        {"cell_id": "rq1_paraphrase_p1", "case": "case_a", "run_arm": sim, "sampling_strategy": "full_census", "prompt_variant_id": "p1", "replicates": [0, 1]},
        {"cell_id": "rq1_paraphrase_p2", "case": "case_a", "run_arm": sim, "sampling_strategy": "full_census", "prompt_variant_id": "p2", "replicates": [2, 3]},
        {"cell_id": "rq2_paraphrase_p1", "case": "case_b", "run_arm": sim, "sampling_strategy": "full_census", "prompt_variant_id": "p1", "replicates": [0, 1]},
        {"cell_id": "rq2_paraphrase_p2", "case": "case_b", "run_arm": sim, "sampling_strategy": "full_census", "prompt_variant_id": "p2", "replicates": [2, 3]},
        {"cell_id": "rq2_openai_census", "case": "case_b", "run_arm": sim, "sampling_strategy": "full_census", "model_profile_id": OPENAI_PROFILE, "replicates": [0, 1, 2]},
        {"cell_id": "rq2_openai_single_author", "case": "case_b", "run_arm": sa, "sampling_strategy": "full_census", "model_profile_id": OPENAI_PROFILE, "replicates": [3, 4, 5]},
    ]


def matrix_cli(*args: str) -> CliResult:
    """Run ``scripts/run_study_matrix.py`` main() in process (root conftest isolation applies)."""
    import traceback

    if not MATRIX_CLI.is_file():
        pytest.fail(f"feature absent: {MATRIX_CLI.relative_to(REPO_ROOT)} does not exist (spec §6.2)")
    spec = importlib.util.spec_from_file_location("msamp_run_study_matrix", MATRIX_CLI)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    out, err = io.StringIO(), io.StringIO()
    old = sys.argv
    sys.argv = ["run_study_matrix.py", *args]
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                spec.loader.exec_module(mod)
                rc = mod.main()
                code = int(rc or 0)
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
            except Exception:  # a crash is a finding, reported through the exit code + stderr
                traceback.print_exc()
                code = -1
    finally:
        sys.argv = old
    return CliResult(code, out.getvalue(), err.getvalue())


def numbers_in(text: str) -> list[float]:
    return [float(x.replace(",", "")) for x in re.findall(r"(?<![\w.])-?\d[\d,]*\.\d+|(?<![\w.])-?\d+(?![\w.])", text)]


def has_number(text: str, value: float, tol: float = 0.006) -> bool:
    return any(abs(x - value) <= tol for x in numbers_in(text))


def matrix_sha_from(text: str) -> str:
    # Older form: "matrix_sha256: <hex>" / "matrix sha256 = <hex>".
    m = re.search(r"matrix[_ ]sha256\W{0,6}([0-9a-f]{64})(?![0-9a-f])", text, re.I)
    if not m:
        # Runner form: "matrix_id=<id> sha256=<hex>" on one line.
        m = re.search(
            r"matrix_id=\S+[^\n]*?\bsha256=([0-9a-f]{64})(?![0-9a-f])", text, re.I
        )
    assert m, f"dry-run output does not show matrix_sha256:\n{text[:1500]}"
    return m.group(1)


def study_matrix_module():
    try:
        return importlib.import_module("senna_backend.study_matrix")
    except ModuleNotFoundError as e:
        pytest.fail(f"feature absent: senna_backend.study_matrix not importable ({e})")


def first_attr(mod: Any, names: tuple[str, ...]) -> Callable[..., Any]:
    for n in names:
        fn = getattr(mod, n, None)
        if callable(fn):
            return fn
    pytest.fail(f"{mod.__name__} has none of the public names {names} (name difference to report)")


def get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def draws_in(obj: Any) -> list[dict[str, Any]]:
    """Every dict (anywhere) that carries a ``draw_sha256`` (one per inclusion draw)."""
    out: list[dict[str, Any]] = []
    if isinstance(obj, dict):
        if "draw_sha256" in obj:
            out.append(obj)
        for v in obj.values():
            if isinstance(v, (dict, list)):
                out.extend(draws_in(v))
    elif isinstance(obj, list):
        for v in obj:
            out.extend(draws_in(v))
    return out


# ---------------------------------------------------------------------------
# Payload capture (real llm_complete over the fake Anthropic transport)
# ---------------------------------------------------------------------------


def install_anthropic_transport(mp: pytest.MonkeyPatch):
    from sonnet55_test_support import FakeAnthropicTransport

    t = FakeAnthropicTransport()
    mp.setattr(httpx.AsyncClient, "post", t.post)
    return t


def wire_payload_bytes(transport) -> list[str]:
    """Each captured request body as the JSON text httpx would send (insertion order kept)."""
    return [json.dumps(c.json, ensure_ascii=False) for c in transport.calls]


# ---------------------------------------------------------------------------
# Golden scenarios (S1, P1, E3) — identical code path for generation and for the tests
# ---------------------------------------------------------------------------

S1_SCENARIO = "msamp_s1_case"
P_SCENARIO = "msamp_p_case"
E_SCENARIO = "msamp_e_case"
GOLDEN_SEED = 9101


def golden_s1(mp: pytest.MonkeyPatch, tmp_path: Path, **request_extra: Any) -> dict[str, Any]:
    """Census and legacy strategies on the 19-actor pool: sampling_audit + speaking order."""
    install_fake(mp)
    mapping = make_mapping(S1_SCENARIO, n=19, rounds=2)
    ids = agent_ids_of(mapping)
    out: dict[str, Any] = {}
    with api_client() as client:
        add_scenario(client, mapping)
        for strat in LEGACY_STRATEGIES:
            body = {
                "scenario_id": S1_SCENARIO,
                "total_rounds": 2,
                "agent_limit": 19,
                "random_seed": GOLDEN_SEED,
                "llm_provider": "lmstudio",
                "llm_concurrency_cap": 1,
                "sampling_strategy": strat,
                **request_extra,
            }
            if strat == "network_centrality":
                body["network_csv"] = network_csv(ids, NET_PAIRS_19)
            _, done = run_ok(client, body)
            snap = done["config_snapshot"] or {}
            out[strat] = {
                "sampling_audit": snap.get("sampling_audit"),
                "speaking_order": speaking_order(done),
                "has_inclusion_draw": "inclusion_draw" in snap,
            }
    return out


def golden_p1(mp: pytest.MonkeyPatch, tmp_path: Path, **request_extra: Any) -> dict[str, Any]:
    """Primary prompt: every Anthropic wire payload of a small paid (fake) run."""
    paid_env(mp)
    transport = install_anthropic_transport(mp)
    mapping = make_mapping(P_SCENARIO, n=4, rounds=2, likert=True)
    with api_client() as client:
        add_scenario(client, mapping)
        body = {
            "scenario_id": P_SCENARIO,
            "total_rounds": 2,
            "agent_limit": 4,
            "random_seed": GOLDEN_SEED,
            "model_profile_id": SONNET_PROFILE,
            "llm_provider": "anthropic",
            "llm_concurrency_cap": 1,
            **request_extra,
        }
        _, done = run_ok(client, body)
    return {"payloads": wire_payload_bytes(transport), "status": done["status"]}


def golden_e3(mp: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    """An experiment request with none of the new fields: what each child looks like."""
    install_fake(mp)
    mapping = make_mapping(E_SCENARIO, n=4, rounds=2)
    keep = (
        "random_seed",
        "total_rounds",
        "agent_limit",
        "sampling_strategy",
        "sampling_audit",
        "model_profile_id",
        "model_profile_resolved_id",
        "llm_provider",
        "interaction_policy",
        "preflight",
        "simulation_mode",
    )
    with api_client() as client:
        add_scenario(client, mapping)
        body = {
            "name": "msamp synthetic experiment",
            "scenario_id": E_SCENARIO,
            "random_seed": GOLDEN_SEED,
            "total_rounds": 2,
            "agent_limit": 4,
            "llm_provider": "lmstudio",
            "runs": [
                {"label": "census", "sampling_strategy": "full_census"},
                {"label": "strat", "sampling_strategy": "role_stratified"},
            ],
        }
        r = client.post("/experiments", json=body)
        assert r.status_code == 200, r.text[:600]
        children = []
        for sid in r.json()["simulation_ids"]:
            st = wait_done(client, sid)
            snap = st["config_snapshot"] or {}
            exp = dict(snap.get("experiment") or {})
            exp.pop("experiment_id", None)
            children.append(
                {
                    "status": st["status"],
                    "snapshot": {k: snap.get(k) for k in keep},
                    "experiment": exp,
                    "speaking_order": speaking_order(st),
                }
            )
        detail = client.get(f"/experiments/{r.json()['experiment_id']}").json()
        runs = [
            {k: x.get(k) for k in ("step_index", "run_label", "series_key", "sampling_strategy", "status")}
            for x in detail["runs"]
        ]
    return {"children": children, "detail_runs": runs}


def load_golden(name: str) -> dict[str, Any]:
    p = FIXTURES / name
    assert p.is_file(), f"golden fixture missing: {p}"
    return json.loads(p.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# X1 audit helper (static: AST of backend/src and scripts)
# ---------------------------------------------------------------------------


def skip_gate_callers() -> list[dict[str, Any]]:
    """Every call ``queue_simulation_run(..., skip_spend_gate=<not False>)`` with its enclosing function."""
    files = list(BACKEND_SRC.rglob("*.py")) + list((REPO_ROOT / "scripts").rglob("*.py"))
    found: list[dict[str, Any]] = []
    for f in files:
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        parents: dict[ast.AST, ast.AST] = {}
        for node in ast.walk(tree):
            for ch in ast.iter_child_nodes(node):
                parents[ch] = node
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else None)
            if name != "queue_simulation_run":
                continue
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            v = kw.get("skip_spend_gate")
            if v is None or (isinstance(v, ast.Constant) and v.value is False):
                continue
            enclosing = node
            while enclosing in parents and not isinstance(enclosing, (ast.FunctionDef, ast.AsyncFunctionDef)):
                enclosing = parents[enclosing]
            gate_lines = []
            if isinstance(enclosing, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for sub in ast.walk(enclosing):
                    if isinstance(sub, ast.Call):
                        sf = sub.func
                        sname = sf.attr if isinstance(sf, ast.Attribute) else (sf.id if isinstance(sf, ast.Name) else None)
                        if sname == "gate_batch_or_refuse":
                            gate_lines.append(sub.lineno)
            found.append(
                {
                    "file": str(f.relative_to(REPO_ROOT)).replace("\\", "/"),
                    "function": getattr(enclosing, "name", "<module>"),
                    "line": node.lineno,
                    "gate_lines": gate_lines,
                }
            )
    return found


# ---------------------------------------------------------------------------
# Golden generation entry point (run against main @ afb91d7 from a separate worktree)
# ---------------------------------------------------------------------------


def _isolated(fn: Callable[[pytest.MonkeyPatch, Path], dict[str, Any]]) -> dict[str, Any]:
    """Replicates the root conftest isolation + legacy guard, then ``ms_env``, then runs ``fn``."""
    import tempfile

    import conftest as root_conftest  # tests/conftest.py (public CLI helpers only)
    from senna_backend.config import Settings
    from senna_backend.spend.ledger import SpendLedger

    with tempfile.TemporaryDirectory() as td, pytest.MonkeyPatch.context() as mp:
        tmp = Path(td)
        mp.setitem(Settings.model_config, "env_file", None)
        for k in root_conftest._ENV:
            mp.delenv(k, raising=False)
        lp = str(tmp / "spend_ledger.sqlite")
        mp.setenv("SENNA_SPEND_LEDGER_PATH", lp)
        SpendLedger(lp).init_schema(changed_by="golden", reason="m-sampling golden")
        root_conftest._spend_cli("--ledger", lp, "set-fx", "--rate", root_conftest.LEGACY_TEST_FX, "--note", "golden pin")
        root_conftest._spend_cli(
            "--ledger", lp, "register-label", "--label", root_conftest.LEGACY_TEST_LABEL,
            "--kind", "rehearsal", "--purpose", "m-sampling golden",
        )
        mp.setenv("SENNA_SPEND_ADHOC_LABEL", root_conftest.LEGACY_TEST_LABEL)
        mp.setenv("SENNA_STUDY_LABEL", root_conftest.LEGACY_TEST_LABEL)
        mp.setattr("senna_backend.spend.guard.is_price_verified", lambda _pk: True)
        apply_ms_env(mp, tmp)
        return fn(mp, tmp)


def write_golden(out_dir: Path) -> None:
    import senna_backend

    out_dir.mkdir(parents=True, exist_ok=True)
    src = str(Path(senna_backend.__file__).resolve())
    print(f"senna_backend from: {src}")
    for name, fn in (("golden_s1.json", golden_s1), ("golden_p1.json", golden_p1), ("golden_e3.json", golden_e3)):
        first = _isolated(fn)
        second = _isolated(fn)
        assert first == second, f"{name}: not deterministic across two runs"
        doc = {"_generated_from": "main @ afb91d7 (msampling-golden worktree)", "_senna_backend": "afb91d7", **first}
        (out_dir / name).write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {name}")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--write-golden":
        write_golden(Path(sys.argv[2]))
    else:
        print("usage: test_m_sampling_support.py --write-golden <dir>")
        sys.exit(2)
