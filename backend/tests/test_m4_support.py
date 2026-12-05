"""
Shared helpers for the M4 + hybrid-visibility ("M4+HV") independent tests (no tests here).

Written against ``docs/research/M4_SPEC.md`` (FINAL v2, branch ``m4-spec`` @ ``d37064c``) before
the builder PR exists. Synthetic data only (invented actors from ``test_m_sampling_support``;
``docs/examples/m_sampling_*`` synthetic demo files). Fake model only:

* behaviour tests patch ``llm_complete`` with ``KeyedFakeLLM`` (records system + user text per
  ``(round, agent_id, call_site)``);
* byte-identity / leak tests run the real ``llm_complete`` over
  ``sonnet55_test_support.FakeAnthropicTransport`` (sentinel key) and label each captured wire
  payload with the ``(round, agent_id, call_site)`` of the ``llm_complete`` call that produced it
  (``KeyedWire``). The comparison is over the real JSON request bodies.

Goldens (T12, T17, T23/T24 "before", T25, T29, T30, T33) are produced by the ``golden_*``
functions below, run in the ``m4-tests`` worktree while its product code is ``main`` @
``74824e2``::

    uv run --extra dev python tests/test_m4_support.py --write-golden tests/fixtures/m4

The tests call the same functions, so the comparison is like for like. Never regenerate.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import shutil
import socket
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

import pytest
import yaml

from test_m_sampling_support import (  # noqa: F401
    FIXTURES as MS_FIXTURES,
    GOLDEN_SEED,
    LABEL,
    LIKERT_LABELS,
    REPO_ROOT,
    SENTINEL_KEY,
    SONNET_PROFILE,
    TESTS_DIR,
    _isolated,
    add_scenario,
    agent_ids_of,
    api_client,
    db_count,
    db_rows,
    export_json,
    golden_s1,
    has_number,
    install_anthropic_transport,
    make_mapping,
    matrix_cli,
    network_csv,
    paid_env,
    run_ok,
    skip_gate_callers,
    speaking_order,
    wait_done,
)

FIXTURES_M4 = TESTS_DIR / "fixtures" / "m4"
EXAMPLES = REPO_ROOT / "docs" / "examples"
DEMO_SCENARIO_YAML = EXAMPLES / "m_sampling_demo_scenario.yaml"
PREREG_MATRIX_YAML = EXAMPLES / "m_sampling_matrix_prereg_shaped.yaml"

HYBRID = "hybrid_core_remainder"
MARKER_NEEDLES = ("Tier 3", "TIER 3", "heuristic state update")
REMAINDER_ID_PREFIX = "synthetic_remainder_"
LIKERT_SITE = "likert_round_end"
TURN_SITE = "agent_turn"

# Small hybrid fixture: 6 documented core actors (roles Lead / Coordinator x2 / Mentor x3 ->
# role_level 1 / 2 / 3, i.e. three levels), 3 rounds.
CORE_N = 6
ROUNDS = 3


# ---------------------------------------------------------------------------
# Fixtures (synthetic)
# ---------------------------------------------------------------------------


def hv_mapping(
    scenario_id: str,
    *,
    n: int = CORE_N,
    rounds: int = ROUNDS,
    likert: bool = True,
    windows: dict[int, tuple[int, int]] | None = None,
    roster_windows: bool = False,
    anchors: dict[str, list[str]] | None | str = "default",
    persona_anchors: dict[int, dict[str, list[str]]] | None = None,
    prefix: str = "hv_",
) -> dict[str, Any]:
    """Synthetic case. ``anchors='default'`` = support/resistance/workload_stress, six labels each;
    ``anchors=None`` = no ``likert_anchor_labels`` key at all; a dict replaces them."""
    m = make_mapping(
        scenario_id,
        n=n,
        rounds=rounds,
        windows=windows,
        likert=likert,
        roster_windows=roster_windows or bool(windows),
        prefix=prefix,
    )
    if anchors != "default":
        m.pop("likert_anchor_labels", None)
        if anchors is not None:
            m["likert_anchor_labels"] = anchors
    if likert:
        m["likert_self_report_enabled"] = True
    for idx, a in (persona_anchors or {}).items():
        m["personas"][idx]["likert_anchor_labels"] = a
    return m


def store_raw_scenario(mapping: dict[str, Any]) -> None:
    """Store a scenario document exactly as ``POST /scenarios`` persists it (``upsert_user_scenario``,
    JSON with sorted keys) but without the upload validator. Used only for fixtures the upload
    validator already refuses (e.g. a 5-label construct), i.e. a legacy / YAML-authored fixture that
    the run path still loads through ``scenario_from_mapping``. Call inside ``api_client()``."""
    from senna_backend.db.repo import upsert_user_scenario

    asyncio.run(
        upsert_user_scenario(
            os.environ["SQLITE_PATH"],
            scenario_id=str(mapping["scenario_id"]),
            display_name=str(mapping.get("name") or mapping["scenario_id"]),
            document_json=json.dumps(mapping, sort_keys=True),
        )
    )


def demo_mapping() -> dict[str, Any]:
    """The repo's synthetic 19-actor demo (4 role levels with 5/5/5/4 actors)."""
    doc = yaml.safe_load(DEMO_SCENARIO_YAML.read_text(encoding="utf-8"))
    assert isinstance(doc, dict)
    return doc


def body_for(
    scenario_id: str,
    *,
    n_core: int,
    remainder: int | None = None,
    rounds: int = ROUNDS,
    strategy: str = HYBRID,
    likert: bool | None = True,
    paid: bool = False,
    seed: int = GOLDEN_SEED,
    **extra: Any,
) -> dict[str, Any]:
    """Run / preflight request with explicit ``agent_limit`` (core + R) and ``total_rounds``."""
    r = int(remainder or 0)
    body: dict[str, Any] = {
        "scenario_id": scenario_id,
        "total_rounds": rounds,
        "agent_limit": n_core + r,
        "random_seed": seed,
        "llm_concurrency_cap": 1,
        "sampling_strategy": strategy,
    }
    if likert is not None:
        body["likert_self_report_enabled"] = likert
    if remainder is not None:
        body["remainder_config"] = {"remainder_count": r}
    if paid:
        body["model_profile_id"] = SONNET_PROFILE
        body["llm_provider"] = "anthropic"
    else:
        body["llm_provider"] = "lmstudio"
    body.update(extra)
    return body


def preflight_body(scenario_id: str, *, n_core: int, rounds: int, **kw: Any) -> dict[str, Any]:
    """Priced preflight request (Sonnet 5.5 profile; nothing is called)."""
    kw.setdefault("paid", True)
    return body_for(scenario_id, n_core=n_core, rounds=rounds, **kw)


# ---------------------------------------------------------------------------
# Fake model, keyed by (round, agent_id, call_site)
# ---------------------------------------------------------------------------


def _site_of(kw: dict[str, Any]) -> str | None:
    ctx = kw.get("llm_request_context") or {}
    site = kw.get("llm_call_site")
    return site if site and site != "llm_complete" else ctx.get("call_site", site)


def _key_of(kw: dict[str, Any]) -> tuple[Any, Any, Any]:
    ctx = kw.get("llm_request_context") or {}
    return (ctx.get("round_number"), ctx.get("agent_id"), _site_of(kw))


def _state_text() -> str:
    return (
        "Invented reply about the shared timetable.\n\n<state>\n"
        + json.dumps(
            {
                "support_level": 0.5,
                "resistance_level": 0.4,
                "workload_stress": 0.5,
                "belief_posture": "mixed",
                "perceived_conflict": False,
            }
        )
        + "\n</state>"
    )


class KeyedFakeLLM:
    """Patched ``llm_complete``: records system + user per call, answers turns and Likert."""

    def __init__(self, on_call: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.on_call = on_call

    async def __call__(self, **kw: Any):
        from senna_backend.llm.router import LLMCompletion

        rnd, aid, site = _key_of(kw)
        msgs = kw.get("messages") or []
        rec = {
            "round": rnd,
            "agent_id": aid,
            "site": site,
            "system": msgs[0]["content"] if msgs else "",
            "user": msgs[-1]["content"] if msgs else "",
        }
        self.calls.append(rec)
        if self.on_call is not None:
            self.on_call(rec)
        if site and "likert" in str(site):
            labels = {"support": "l3", "resistance": "l3", "workload_stress": "l3"}
            return LLMCompletion(text=f"<likert>{json.dumps(labels)}</likert>", input_tokens=5, output_tokens=5)
        if site and "importance" in str(site):
            return LLMCompletion(text='<importance_score>{"score": 1}</importance_score>', input_tokens=5, output_tokens=5)
        return LLMCompletion(text=_state_text(), input_tokens=10, output_tokens=5)

    def by_site(self, site: str) -> list[dict[str, Any]]:
        return [c for c in self.calls if c["site"] == site]

    def keyed(self, site: str | None = None) -> dict[tuple[Any, Any, Any], list[str]]:
        out: dict[tuple[Any, Any, Any], list[str]] = {}
        for c in self.calls:
            if site is None or c["site"] == site:
                out.setdefault((c["round"], c["agent_id"], c["site"]), []).append(c["system"] + "\n\x1e\n" + c["user"])
        return out

    def all_text(self) -> list[str]:
        return [c["system"] + "\n" + c["user"] for c in self.calls]


def install_keyed_fake(mp: pytest.MonkeyPatch, fake: KeyedFakeLLM | None = None) -> KeyedFakeLLM:
    from senna_backend.simulation import importance_scoring, orchestrator, single_author

    fake = fake or KeyedFakeLLM()
    mp.setattr(orchestrator, "llm_complete", fake)
    mp.setattr(single_author, "llm_complete", fake)
    mp.setattr(importance_scoring, "llm_complete", fake)
    return fake


class KeyedWire:
    """Real ``llm_complete`` over ``FakeAnthropicTransport``; each wire payload labelled by key."""

    def __init__(self, transport: Any) -> None:
        self.transport = transport
        self.by_key: dict[tuple[Any, Any, Any], list[str]] = {}
        self.unlabelled: list[str] = []

    def wrap(self, real: Callable[..., Any]) -> Callable[..., Any]:
        async def _wrapped(**kw: Any):
            before = len(self.transport.calls)
            try:
                return await real(**kw)
            finally:
                new = self.transport.calls[before:]
                key = _key_of(kw)
                self.by_key.setdefault(key, []).extend(json.dumps(c.json, ensure_ascii=False) for c in new)

        return _wrapped

    def reset(self) -> None:
        self.by_key = {}
        self.transport.calls.clear()

    def all_payloads(self) -> list[str]:
        """Every captured wire payload (including any not produced through a wrapped call)."""
        return [json.dumps(c.json, ensure_ascii=False) for c in self.transport.calls]

    def keyed(self, site: str | None = None) -> dict[tuple[Any, Any, Any], list[str]]:
        return {k: v for k, v in self.by_key.items() if site is None or k[2] == site}


def install_keyed_wire(mp: pytest.MonkeyPatch) -> KeyedWire:
    from senna_backend.simulation import importance_scoring, orchestrator, single_author

    paid_env(mp)
    wire = KeyedWire(install_anthropic_transport(mp))
    for mod in (orchestrator, single_author, importance_scoring):
        mp.setattr(mod, "llm_complete", wire.wrap(getattr(mod, "llm_complete")))
    return wire


def key_str(k: tuple[Any, Any, Any]) -> str:
    return f"{k[0]}|{k[1]}|{k[2]}"


def diff_keyed(
    a: dict[tuple[Any, Any, Any], list[str]],
    b: dict[tuple[Any, Any, Any], list[str]],
    keys: Iterable[tuple[Any, Any, Any]] | None = None,
) -> list[str]:
    """Keys (as strings) whose payload lists differ (missing on one side counts as a difference)."""
    ks = set(keys) if keys is not None else set(a) | set(b)
    return sorted(key_str(k) for k in ks if a.get(k) != b.get(k))


def core_keys(keyed: dict[tuple[Any, Any, Any], list[str]], core_ids: Iterable[str]) -> set[tuple[Any, Any, Any]]:
    ids = set(core_ids)
    return {k for k in keyed if k[1] in ids}


def first_diff_excerpt(a: list[str] | None, b: list[str] | None, width: int = 160) -> str:
    sa, sb = "\n".join(a or []), "\n".join(b or [])
    for i, (x, y) in enumerate(zip(sa, sb)):
        if x != y:
            return f"@{i}: {sa[max(0, i - 40): i + width]!r} != {sb[max(0, i - 40): i + width]!r}"
    return f"length {len(sa)} vs {len(sb)}"


# ---------------------------------------------------------------------------
# Leak scan
# ---------------------------------------------------------------------------


def leak_hits(texts: Iterable[str], needles: Iterable[str]) -> list[tuple[int, str, str]]:
    """(text index, needle, excerpt) for every needle found in any text."""
    out: list[tuple[int, str, str]] = []
    nd = [n for n in needles if n]
    for i, t in enumerate(texts):
        for n in nd:
            j = t.find(n)
            if j >= 0:
                out.append((i, n, t[max(0, j - 60): j + 60]))
    return out


def remainder_names(sid: str) -> list[str]:
    """Every name a remainder agent carries in this run (from its Tier-3 audit rows) + its ids."""
    rows = db_rows(
        "SELECT DISTINCT agent_id, agent_name FROM agent_turns WHERE simulation_id = ? AND agent_id LIKE ?",
        sid,
        f"{REMAINDER_ID_PREFIX}%",
    )
    names: set[str] = set()
    for r in rows:
        names.add(str(r["agent_id"]))
        if r.get("agent_name"):
            names.add(str(r["agent_name"]))
    return sorted(names)


# ---------------------------------------------------------------------------
# DB views
# ---------------------------------------------------------------------------


def turns_of(sid: str) -> list[dict[str, Any]]:
    return db_rows(
        "SELECT * FROM agent_turns WHERE simulation_id = ? ORDER BY round_number, turn_index",
        sid,
    )


def likert_rows_of(sid: str) -> list[dict[str, Any]]:
    return db_rows("SELECT * FROM agent_round_likert WHERE simulation_id = ? ORDER BY round_number, agent_id", sid)


def likert_agent_rounds(sid: str) -> set[tuple[int, str]]:
    return {(int(r["round_number"]), str(r["agent_id"])) for r in likert_rows_of(sid)}


def is_remainder(agent_id: Any) -> bool:
    return str(agent_id or "").startswith(REMAINDER_ID_PREFIX)


def tiers_by_agent(status: dict[str, Any]) -> dict[str, int]:
    audit = (status.get("config_snapshot") or {}).get("sampling_audit") or {}
    return {str(r["agent_id"]): int(r["tier"]) for r in audit.get("per_agent") or []}


def core_turn_signature(sid: str) -> list[tuple[Any, ...]]:
    """Core agents' (LLM) turn rows: round, turn, agent, interaction type, target, response."""
    return [
        (
            t["round_number"],
            t["turn_index"],
            t["agent_id"],
            t.get("interaction_type"),
            t.get("target_agent_id"),
            t.get("raw_response"),
        )
        for t in turns_of(sid)
        if not is_remainder(t["agent_id"])
    ]


def nothing_ran() -> list[str]:
    bad = []
    if db_count("simulation_runs"):
        bad.append(f"simulation_runs={db_count('simulation_runs')}")
    if db_count("experiments"):
        bad.append(f"experiments={db_count('experiments')}")
    return bad


def detail_text(resp: Any) -> str:
    try:
        return json.dumps(resp.json(), ensure_ascii=False)
    except Exception:
        return resp.text


def post_settled(client, path: str, body: dict[str, Any]) -> Any:
    """POST; if a run was queued anyway, wait for it so no background task outlives the test."""
    r = client.post(path, json=body)
    if r.status_code == 200:
        try:
            js = r.json()
        except Exception:
            js = {}
        sids = []
        if isinstance(js, dict):
            if js.get("id") and path.endswith("/run"):
                sids.append(js["id"])
            sids.extend(js.get("simulation_ids") or [])
        for sid in sids:
            try:
                wait_done(client, sid)
            except AssertionError:
                pass
    return r


def run_capture(client, wire: "KeyedWire", body: dict[str, Any]) -> tuple[dict[str, Any], dict[tuple[Any, Any, Any], list[str]], list[str]]:
    """Run to completion with a fresh capture; returns (status, keyed payloads, all payloads)."""
    wire.reset()
    _, done = run_ok(client, body)
    return done, dict(wire.by_key), wire.all_payloads()


def run_fake(client, fake: "KeyedFakeLLM", body: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Run to completion with the patched fake; returns (status, the calls of this run only)."""
    start = len(fake.calls)
    _, done = run_ok(client, body)
    return done, fake.calls[start:]


# ---------------------------------------------------------------------------
# Loopback-safe socket hook (M-SAMPLING handoff 4; same rule as test_m_sampling_matrix M4)
# ---------------------------------------------------------------------------


def _is_loopback(address: Any) -> bool:
    if not isinstance(address, tuple) or not address:
        return False
    try:
        return ipaddress.ip_address(str(address[0]).split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def block_non_loopback_sockets(mp: pytest.MonkeyPatch) -> list[Any]:
    """Allow literal loopback connects (event-loop self-pipe / socketpair); record and refuse the rest."""
    attempts: list[Any] = []
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def _connect(self, address, *a, **k):
        if _is_loopback(address):
            return real_connect(self, address, *a, **k)
        attempts.append(address)
        raise OSError(f"socket connect blocked in test: {address}")

    def _connect_ex(self, address, *a, **k):
        if _is_loopback(address):
            return real_connect_ex(self, address, *a, **k)
        attempts.append(address)
        raise OSError(f"socket connect blocked in test: {address}")

    mp.setattr(socket.socket, "connect", _connect)
    mp.setattr(socket.socket, "connect_ex", _connect_ex)
    return attempts


# ---------------------------------------------------------------------------
# Batch-gate wrapper (records the DB state at the moment the gate is reached)
# ---------------------------------------------------------------------------


def wrap_batch_gate(mp: pytest.MonkeyPatch, *, refuse_on_call: int | None = None) -> list[dict[str, Any]]:
    import senna_backend.api.experiments as exp_mod
    import senna_backend.spend as spend_pkg
    import senna_backend.spend.guard as guard_mod
    from senna_backend.spend.errors import SpendGuardRefused, SpendReason

    real = guard_mod.gate_batch_or_refuse
    seen: list[dict[str, Any]] = []

    def wrapper(*a, **k):
        specs = k.get("run_specs") if "run_specs" in k else (a[0] if a else [])
        seen.append(
            {
                "n": len(list(specs or [])),
                "simulation_runs": db_count("simulation_runs"),
                "experiments": db_count("experiments"),
            }
        )
        if refuse_on_call is not None and len(seen) == refuse_on_call:
            raise SpendGuardRefused.from_verdict(
                {"verdict": "refused"}, [SpendReason("cap_exceeded", "m4 test: batch refused at the gate")]
            )
        return real(*a, **k)

    for mod in (guard_mod, exp_mod, spend_pkg):
        if hasattr(mod, "gate_batch_or_refuse"):
            mp.setattr(mod, "gate_batch_or_refuse", wrapper)
    return seen


# ---------------------------------------------------------------------------
# Dry-run output parsing (tolerant; numbers matched with has_number elsewhere)
# ---------------------------------------------------------------------------

_ROW_RE = re.compile(r"(?m)^\s*(?P<cell>[A-Za-z][\w\-]*)\s+(?P<rep>\d+)\s+[^\n]*?est\W{0,3}(?P<est>\d+\.\d+)")


def dry_rows(text: str) -> list[tuple[str, int, float]]:
    """(cell_id, replicate_id, est_usd) for every per-run line that carries an ``est`` figure."""
    return [(m.group("cell"), int(m.group("rep")), float(m.group("est"))) for m in _ROW_RE.finditer(text)]


def total_usd_from(text: str) -> float | None:
    m = re.search(r"total_usd\W{0,3}(\d+\.\d+)", text)
    return float(m.group(1)) if m else None


def reserve_usd_from(text: str) -> float | None:
    m = re.search(r"matrix_reserve_usd\W{0,3}(\d+\.\d+)", text)
    return float(m.group(1)) if m else None


def prereg_copy(tmp_path: Path, *, hybrid_remainder: int | None) -> Path:
    """Temp copy of the repo's prereg-shaped example; optionally set ``remainder_count`` on the
    ``rq2_hybrid_check`` cell (other cells untouched; relative paths still resolve to the repo root)."""
    doc = yaml.safe_load(PREREG_MATRIX_YAML.read_text(encoding="utf-8"))
    if hybrid_remainder is not None:
        for cell in doc["cells"]:
            if cell["cell_id"] == "rq2_hybrid_check":
                cell["remainder_count"] = hybrid_remainder
    p = tmp_path / "prereg_copy.yaml"
    p.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# Goldens — identical code path for generation and for the tests
# ---------------------------------------------------------------------------

T30_SCENARIO = "m4_t30_case"
PF_SCENARIO_WIN = "m4_pf_windowed"
PF_SCENARIO_SA = "m4_pf_single_author"
T17_SCENARIO = "m4_t17_case"

# 9 agents, 15 rounds; active counts 7 (r1-5) / 8 (r6-10) / 7 (r11-15): sum = 110 agent-rounds.
WINDOWS_9x15: dict[int, tuple[int, int]] = {5: (1, 10), 6: (6, 15), 7: (1, 10), 8: (11, 15)}


def golden_t12(mp: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    """Legacy strategies on the 19-actor pool: sampling_audit + speaking order (M-SAMPLING S1 path)."""
    return golden_s1(mp, tmp_path)


def golden_t30(mp: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    """Census and random_inclusion: every wire payload keyed by (round, agent, call site)."""
    out: dict[str, Any] = {}
    mapping = hv_mapping(T30_SCENARIO, n=6, rounds=2, likert=True)
    with api_client() as client:
        add_scenario(client, mapping)
        for strat, extra in (("full_census", {}), ("random_inclusion", {"inclusion_size": 4})):
            wire = install_keyed_wire(mp)
            body = body_for(T30_SCENARIO, n_core=6, rounds=2, strategy=strat, paid=True, **extra)
            _, done = run_ok(client, body)
            snap = done["config_snapshot"] or {}
            out[strat] = {
                "payloads": {key_str(k): v for k, v in sorted(wire.by_key.items(), key=lambda kv: key_str(kv[0]))},
                "payload_count": len(wire.all_payloads()),
                "sampling_audit": snap.get("sampling_audit"),
                "speaking_order": speaking_order(done),
                "inclusion_draw": snap.get("inclusion_draw"),
            }
    return out


def _pf(client, body: dict[str, Any]) -> dict[str, Any]:
    r = client.post("/simulations/preflight", json=body)
    assert r.status_code == 200, f"preflight -> {r.status_code}: {r.text[:600]}"
    pf = dict(r.json()["preflight"])
    pf.pop("spend_guard", None)
    return pf


def golden_t25(mp: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    """Single-author preflight (9 actors x 15 rounds, census, no windows, Likert off)."""
    with api_client() as client:
        add_scenario(client, hv_mapping(PF_SCENARIO_SA, n=9, rounds=15, likert=False, anchors=None))
        body = preflight_body(
            PF_SCENARIO_SA, n_core=9, rounds=15, strategy="full_census", likert=False, run_arm="single_author_baseline"
        )
        return {"single_author": _pf(client, body)}


def golden_preflight(mp: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    """'Before' preflight numbers: demo census 19 x 20, demo hybrid 19 + 5 (banded), windowed census 9 x 15."""
    demo = demo_mapping()
    with api_client() as client:
        add_scenario(client, demo)
        census = _pf(client, preflight_body(demo["scenario_id"], n_core=19, rounds=20, strategy="full_census"))
        hybrid5 = _pf(client, preflight_body(demo["scenario_id"], n_core=19, rounds=20, remainder=5))
        add_scenario(client, hv_mapping(PF_SCENARIO_WIN, n=9, rounds=15, windows=WINDOWS_9x15))
        windowed = _pf(client, preflight_body(PF_SCENARIO_WIN, n_core=9, rounds=15, strategy="full_census"))
    return {"demo_census_19x20": census, "demo_hybrid_19p5_x20": hybrid5, "windowed_census_9x15": windowed}


def run_t17_census(mp: pytest.MonkeyPatch) -> str:
    install_keyed_fake(mp)
    with api_client() as client:
        add_scenario(client, hv_mapping(T17_SCENARIO))
        _, done = run_ok(client, body_for(T17_SCENARIO, n_core=CORE_N, strategy="full_census"))
        r = client.get(f"/simulations/{done['id']}/rater-transcript")
        assert r.status_code == 200, r.text[:400]
        return r.text


def golden_t17(mp: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    return {"census_rater_transcript": run_t17_census(mp)}


def golden_t29(mp: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    return {"skip_gate_callers": sorted({(c["file"], c["function"]) for c in skip_gate_callers()})}


def golden_t33(mp: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    """Dry-run of the unmodified prereg-shaped example (FX 1.28, temp ledger)."""
    path = prereg_copy(tmp_path, hybrid_remainder=None)
    r = matrix_cli(str(path), "--dry-run", "--fx", "1.28", "--ledger", str(tmp_path / "t33_ledger.sqlite"))
    assert r.code in (0, 2), r.text[:2000]
    rows = dry_rows(r.out)
    assert len(rows) == 58, (len(rows), r.out[:2000])
    return {
        "rows": [list(x) for x in rows],
        "total_usd": total_usd_from(r.out),
        "matrix_reserve_usd": reserve_usd_from(r.out),
    }


GOLDENS: dict[str, Callable[[pytest.MonkeyPatch, Path], dict[str, Any]]] = {
    "golden_t12_sampling_audit.json": golden_t12,
    "golden_t17_rater.json": golden_t17,
    "golden_t25_single_author_preflight.json": golden_t25,
    "golden_t23_t24_preflight_before.json": golden_preflight,
    "golden_t29_skip_gate_callers.json": golden_t29,
    "golden_t30_wire.json": golden_t30,
    "golden_t33_dry_run.json": golden_t33,
}


def _normalise(obj: Any) -> Any:
    return json.loads(json.dumps(obj, ensure_ascii=False))


def load_m4_golden(name: str) -> dict[str, Any]:
    p = FIXTURES_M4 / name
    assert p.is_file(), f"golden fixture missing: {p}"
    return json.loads(p.read_text(encoding="utf-8"))


def write_golden(out_dir: Path, only: list[str] | None = None) -> None:
    import senna_backend

    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"senna_backend from: {Path(senna_backend.__file__).resolve()}")
    for name, fn in GOLDENS.items():
        if only and name not in only:
            continue
        if (out_dir / name).exists():
            print(f"skip {name}: exists (goldens are never regenerated)")
            continue
        first = _normalise(_isolated(fn))
        second = _normalise(_isolated(fn))
        assert first == second, f"{name}: not deterministic across two runs"
        doc = {"_generated_from": "main @ 74824e2 (m4-tests worktree, product code unmodified)", **first}
        (out_dir / name).write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {name}")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--write-golden":
        write_golden(Path(sys.argv[2]), sys.argv[3:] or None)
    else:
        print("usage: test_m4_support.py --write-golden <dir> [name ...]")
        sys.exit(2)
