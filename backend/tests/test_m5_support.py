"""
Shared helpers for the M5 spend-guard independent tests (no tests in this module).

Fake HTTP only (``httpx.AsyncHTTPTransport.handle_async_request`` is replaced, so the real
``llm_complete`` and the real Anthropic / OpenAI-compatible clients run and the meter is
exercised). Synthetic data only. Never reads ``backend/.env``; the root ``conftest.py``
removes provider env vars and points ``SENNA_SPEND_LEDGER_PATH`` at ``tmp_path``.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import io
import json
import os
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from sonnet55_test_support import ANTHROPIC_CANNED_TEXT
from test_m_baseline_support import SLOT_RE, author_reply, make_mapping

REPO_ROOT = Path(__file__).resolve().parents[2]
SPEND_CLI = REPO_ROOT / "scripts" / "spend_ledger.py"
BASELINE_CLI = REPO_ROOT / "scripts" / "run_single_author_baseline.py"

SENTINEL_KEY = "sk-test-sentinel-DO-NOT-USE"
LABEL = "m5-test-rehearsal"
SONNET_PROFILE = "anthropic_sonnet_5_5"
SCENARIO_ID = "mb_synth"


# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------


@pytest.fixture
def m5_env(monkeypatch, tmp_path):
    """Per-test DB / transcript paths; free defaults; ledger path from conftest."""
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "api.sqlite"))
    monkeypatch.setenv("TRANSCRIPT_DIR", str(tmp_path / "transcripts"))
    monkeypatch.setenv("LLM_REQUEST_LOG_DIR", str(tmp_path / "llm_requests"))
    monkeypatch.setenv("LLM_PROVIDER", "lmstudio")
    for key in (
        "RAG_ENABLED",
        "IMPORTANCE_SCORING_ENABLED",
        "WEIGHTED_RETRIEVAL_ENABLED",
        "REFLECTION_ENABLED",
        "LLM_MAX_TOKENS",
        "LLM_CONCURRENCY_CAP",
    ):
        monkeypatch.delenv(key, raising=False)
    return tmp_path


def ledger_path() -> str:
    return os.environ["SENNA_SPEND_LEDGER_PATH"]


def paid_env(monkeypatch) -> None:
    """Sentinel key + Sonnet 5.5 as server model (experiments have no model_profile_id, D11)."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", SENTINEL_KEY)
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")


# ---------------------------------------------------------------------------
# Ledger CLI (in process, via the script's main(); subprocess variant for L6/X2)
# ---------------------------------------------------------------------------

_cli_mod = None


def _load_cli():
    global _cli_mod
    if _cli_mod is None:
        spec = importlib.util.spec_from_file_location("m5_spend_ledger_cli", SPEND_CLI)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        _cli_mod = mod
    return _cli_mod


@dataclass
class CliResult:
    code: int
    out: str
    err: str


def cli(*args: str) -> CliResult:
    mod = _load_cli()
    out, err = io.StringIO(), io.StringIO()
    old = sys.argv
    sys.argv = ["spend_ledger.py", *args]
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = int(mod.main())
            except SystemExit as e:  # argparse errors
                code = int(e.code or 0)
    finally:
        sys.argv = old
    return CliResult(code, out.getvalue(), err.getvalue())


def cli_ok(*args: str) -> CliResult:
    r = cli(*args)
    assert r.code == 0, (args, r.out, r.err)
    return r


def setup_ledger(
    *,
    fx: float | None = 1.28,
    labels: tuple[str, ...] = (LABEL,),
    label_caps: dict[str, float] | None = None,
    working: float | None = None,
    margin: float | None = None,
) -> str:
    cli_ok("init")
    if fx is not None:
        cli_ok("set-fx", "--rate", str(fx), "--note", "test pin")
    if working is not None or margin is not None:
        a: list[str] = ["set-budget"]
        if working is not None:
            a += ["--working-sgd", str(working)]
        if margin is not None:
            a += ["--margin", str(margin)]
        cli_ok(*a)
    for lbl in labels:
        a = ["register-label", "--label", lbl, "--kind", "rehearsal", "--purpose", "m5 test"]
        cap = (label_caps or {}).get(lbl)
        if cap is not None:
            a += ["--cap-sgd", str(cap)]
        cli_ok(*a)
    return ledger_path()


def events(kind: str | None = None, path: str | None = None) -> list[dict[str, Any]]:
    p = path or ledger_path()
    if not Path(p).is_file():
        return []
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    try:
        if kind is None:
            rows = conn.execute("SELECT * FROM spend_events ORDER BY rowid").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM spend_events WHERE kind = ? ORDER BY rowid", (kind,)
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def baseline_cli(argv: list[str]) -> tuple[int, str, str]:
    """Run scripts/run_single_author_baseline.py in process. Uncaught exceptions -> code -1."""
    import traceback

    spec = importlib.util.spec_from_file_location("m5_baseline_cli", BASELINE_CLI)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    out, err = io.StringIO(), io.StringIO()
    old = sys.argv
    sys.argv = ["run_single_author_baseline.py", *argv]
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                mod.main()
                code = 0
            except SystemExit as e:
                code = int(e.code or 0)
            except Exception:  # crash is a finding, not a test error
                traceback.print_exc()
                code = -1
    finally:
        sys.argv = old
    return code, out.getvalue(), err.getvalue()


def ledger_snapshot(path: str | None = None) -> tuple[int, int]:
    """(budget_config rows, spend_events rows) — 'nothing written' checks."""
    p = path or ledger_path()
    if not Path(p).is_file():
        return (0, 0)
    conn = sqlite3.connect(p)
    try:
        b = conn.execute("SELECT COUNT(*) FROM budget_config").fetchone()[0]
        e = conn.execute("SELECT COUNT(*) FROM spend_events").fetchone()[0]
        return (int(b), int(e))
    finally:
        conn.close()


def actual_usd(simulation_id: str) -> float:
    return sum(e["usd_micro"] for e in events("actual") if e["simulation_id"] == simulation_id) / 1e6


# ---------------------------------------------------------------------------
# Fake HTTP transport
# ---------------------------------------------------------------------------


def _reply_text(user: str) -> str:
    if SLOT_RE.search(user):
        return author_reply(user)
    return ANTHROPIC_CANNED_TEXT


@dataclass
class FakeHTTP:
    """Replaces the httpx transport. Captures every payload; answers Anthropic and OpenAI-compatible."""

    usage: Callable[[dict[str, Any]], tuple[int, int] | None] = lambda p: (50, 20)
    delay: float = 0.0
    reply: Callable[[dict[str, Any], str], str | None] | None = None  # (payload, user) -> text override
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def handle(self, _transport, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content or b"{}")
        url = str(request.url)
        self.calls.append(
            {"url": url, "payload": payload, "t": time.monotonic(), "headers": dict(request.headers)}
        )
        if self.delay:
            await asyncio.sleep(self.delay)
        msgs = payload.get("messages") or []
        user = str(msgs[-1]["content"]) if msgs else ""
        if isinstance(msgs[-1]["content"] if msgs else "", list):
            user = json.dumps(msgs[-1]["content"])
        text = _reply_text(user)
        if self.reply is not None:
            override = self.reply(payload, user)
            if override is not None:
                text = override
        u = self.usage(payload)
        if url.endswith("/messages"):
            body: dict[str, Any] = {
                "content": [{"type": "text", "text": text}],
                "stop_reason": "end_turn",
            }
            if u is not None:
                body["usage"] = {"input_tokens": u[0], "output_tokens": u[1]}
        else:
            body = {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
            if u is not None:
                body["usage"] = {"prompt_tokens": u[0], "completion_tokens": u[1]}
        return httpx.Response(200, json=body, request=request)

    def sites(self) -> list[str]:
        out = []
        for c in self.calls:
            u = json.dumps(c["payload"].get("messages", []))
            out.append("single_author_round" if "Actor slot" in u else "other")
        return out


def install_http(monkeypatch, fake: FakeHTTP | None = None) -> FakeHTTP:
    fake = fake or FakeHTTP()

    async def _handle(self, request):
        return await fake.handle(self, request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _handle)
    return fake


def worst_case_usage(payload: dict[str, Any]) -> tuple[int, int]:
    """Largest physically possible usage: every output token allowed, input = chars/4."""
    chars = len(json.dumps(payload.get("messages", []))) + len(str(payload.get("system", "")))
    return (max(1, chars // 4), int(payload.get("max_tokens") or 0))


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def api_client() -> TestClient:
    """Server exceptions become HTTP 500 responses, so a crash is an assertion failure, not an error."""
    from senna_backend.main import create_app

    return TestClient(create_app(), raise_server_exceptions=False)


def experiment_body(*, n_runs: int = 1, paid: bool = True, **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": "m5 synthetic batch",
        "scenario_id": SCENARIO_ID,
        "random_seed": 5,
        "total_rounds": 2,
        "agent_limit": 3,
        "llm_provider": "anthropic" if paid else "lmstudio",
        "runs": [{"label": f"r{i}", "sampling_strategy": "full_census"} for i in range(n_runs)],
    }
    body.update(extra)
    return body


def wait_experiment(client: TestClient, resp: httpx.Response, timeout: float = 90.0) -> list[dict[str, Any]]:
    assert resp.status_code == 200, resp.text
    out = []
    for sid in resp.json()["simulation_ids"]:
        out.append(wait_done(client, sid, timeout))
    return out


def gate(
    *,
    estimate: float = 3.1426,
    label: str | None = LABEL,
    paid: bool = True,
    cap_sgd: float | None = None,
    override: str | None = None,
    keys: tuple[str, ...] = ("anthropic_sonnet_5_5",),
    arm: str = "simulation",
) -> tuple[bool, list[str], dict[str, Any]]:
    """Single-run gate through the public ``spend.gate_single_run_or_refuse`` entry point.

    Used where ``POST /simulations/run`` cannot reach the gate (see the X1 / A2 findings).
    Returns (allowed, reason codes, spend block or verdict).
    """
    import uuid

    from senna_backend.spend import SpendGuardRefused, gate_single_run_or_refuse

    try:
        block, _sid = gate_single_run_or_refuse(
            paid=paid,
            study_label=label,
            preflight_estimate_usd=estimate,
            pricing_keys=list(keys),
            spend_cap_sgd=cap_sgd,
            spend_override_reason=override,
            run_arm=arm,
            experiment_id=None,
            simulation_id=uuid.uuid4().hex,
        )
        return True, [], block
    except SpendGuardRefused as e:
        return False, [r.code for r in e.reasons], dict(e.verdict or {})


def status_json() -> dict[str, Any]:
    return json.loads(cli_ok("status").out)


def add_synth_scenario(client: TestClient, **kw: Any) -> str:
    mapping = make_mapping(**kw)
    r = client.post("/scenarios", json={"document": json.loads(json.dumps(mapping))})
    assert r.status_code in (200, 201), r.text
    return mapping["scenario_id"]


def run_body(*, paid: bool = True, arm: str = "simulation", **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "scenario_id": SCENARIO_ID,
        "total_rounds": 2,
        "agent_limit": 3,
        "random_seed": 11,
        "run_arm": arm,
    }
    if paid:
        body["model_profile_id"] = SONNET_PROFILE
        body["llm_provider"] = "anthropic"
    else:
        body["llm_provider"] = "lmstudio"
    body.update(extra)
    return body


def wait_done(client: TestClient, sid: str, timeout: float = 60.0) -> dict[str, Any]:
    end = time.time() + timeout
    while time.time() < end:
        body = client.get(f"/simulations/{sid}").json()
        if body.get("status") in ("completed", "failed"):
            # let the finally-block spend finalisation land
            time.sleep(0.2)
            return client.get(f"/simulations/{sid}").json()
        time.sleep(0.05)
    raise AssertionError(f"simulation {sid} did not finish")


def reason_codes(resp: httpx.Response) -> list[str]:
    detail = resp.json().get("detail") or {}
    if not isinstance(detail, dict):
        return []
    return [r["code"] for r in detail.get("reasons") or []]


def db_count(table: str, path: str | None = None) -> int:
    p = path or os.environ["SQLITE_PATH"]
    if not Path(p).is_file():
        return 0
    conn = sqlite3.connect(p)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        conn.close()


def db_rows(sql: str, *params: Any, path: str | None = None) -> list[dict[str, Any]]:
    conn = sqlite3.connect(path or os.environ["SQLITE_PATH"])
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def scan_db_text(needles: tuple[str, ...], *, skip_tables: tuple[str, ...] = (), path: str | None = None) -> list[tuple[str, str]]:
    """Every (table, column) whose TEXT contains any needle."""
    p = path or os.environ["SQLITE_PATH"]
    conn = sqlite3.connect(p)
    hits: list[tuple[str, str]] = []
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for t in tables:
            if t in skip_tables or t.startswith("sqlite_"):
                continue
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]
            for col in cols:
                for n in needles:
                    q = f'SELECT 1 FROM "{t}" WHERE CAST("{col}" AS TEXT) LIKE ? LIMIT 1'
                    if conn.execute(q, (f"%{n}%",)).fetchone():
                        hits.append((t, col))
    finally:
        conn.close()
    return hits


def paid_experiment_run(client: TestClient, *, label: str = LABEL, **extra: Any) -> dict[str, Any]:
    """Queue one labelled paid child through POST /experiments and wait for it."""
    r = client.post("/experiments", json=experiment_body(study_label=label, **extra))
    return wait_experiment(client, r)[0]


def snapshot_of(client: TestClient, sid: str) -> dict[str, Any]:
    return client.get(f"/simulations/{sid}").json().get("config_snapshot") or {}
