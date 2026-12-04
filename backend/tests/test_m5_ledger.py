"""M5 spec §10 L1–L9: the append-only spend ledger and its CLI / read-only API.

Ledger is a per-test temp file (root conftest sets SENNA_SPEND_LEDGER_PATH). FX is pinned
by each test. Synthetic data only; no network; no paid call.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from senna_backend.config import Settings
from senna_backend.spend.ledger import SpendLedger, default_ledger_path
from test_m5_support import (  # noqa: F401
    LABEL,
    add_synth_scenario,
    api_client,
    cli,
    cli_ok,
    db_rows,
    events,
    experiment_body,
    gate,
    install_http,
    ledger_path,
    ledger_snapshot,
    m5_env,
    paid_env,
    reason_codes,
    run_body,
    setup_ledger,
    status_json,
    wait_experiment,
)

# ---------------------------------------------------------------------------
# L1
# ---------------------------------------------------------------------------


def test_L1_ledger_is_separate_file_at_env_path(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        wait_experiment(c, c.post("/experiments", json=experiment_body(study_label=LABEL)))
    assert Path(ledger_path()).is_file()
    assert events("actual"), "paid run wrote no actual events to the ledger at SENNA_SPEND_LEDGER_PATH"
    tables = {r["name"] for r in db_rows("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not ({"spend_events", "budget_config", "spend_labels"} & tables)


def test_L1_default_path_is_sibling_of_sqlite_path(monkeypatch, tmp_path):
    monkeypatch.delenv("SENNA_SPEND_LEDGER_PATH", raising=False)
    s = Settings(sqlite_path=str(tmp_path / "sub" / "senna.sqlite"))
    assert Path(default_ledger_path(s)) == (tmp_path / "sub" / "spend_ledger.sqlite").resolve()


@pytest.mark.parametrize("surface", ["gate", "run", "experiment"])
@pytest.mark.parametrize("state", ["missing", "uninitialised"])
def test_L1_missing_or_uninitialised_ledger_refuses_paid_run(m5_env, monkeypatch, surface, state):
    """Spec Q0 is fail-closed. The builder skips the guard when no initialised ledger exists."""
    paid_env(monkeypatch)
    if state == "uninitialised":
        Path(ledger_path()).write_bytes(b"")
    fake = install_http(monkeypatch)
    if surface == "gate":
        ok, codes, _ = gate(label=LABEL)
        assert not ok and "ledger_unavailable" in codes, codes
        return
    with api_client() as c:
        add_synth_scenario(c)
        if surface == "run":
            r = c.post("/simulations/run", json=run_body(study_label=LABEL))
        else:
            r = c.post("/experiments", json=experiment_body(study_label=LABEL))
        try:
            assert r.status_code == 409, (r.status_code, r.text[:300])
            assert "ledger_unavailable" in reason_codes(r)
        finally:
            if r.status_code == 200:  # let the background run finish before teardown
                for sid in r.json().get("simulation_ids") or [r.json().get("id")]:
                    from test_m5_support import wait_done

                    wait_done(c, sid)
    assert fake.calls == [], f"{len(fake.calls)} paid HTTP calls were sent with no ledger"


# ---------------------------------------------------------------------------
# L2
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE spend_events SET usd_micro = 0",
        "DELETE FROM spend_events",
        "UPDATE budget_config SET fx_sgd_per_usd = 9.99",
        "DELETE FROM budget_config",
    ],
)
def test_L2_update_and_delete_refused_by_database(m5_env, sql):
    setup_ledger()
    cli_ok("adjust", "--usd", "1.5", "--label", LABEL, "--reason", "seed row")
    before = ledger_snapshot()
    conn = sqlite3.connect(ledger_path())
    try:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute(sql)
            conn.commit()
    finally:
        conn.close()
    assert ledger_snapshot() == before


# ---------------------------------------------------------------------------
# L3
# ---------------------------------------------------------------------------


def test_L3_integer_micro_usd_sums_exactly(m5_env):
    setup_ledger()
    led = SpendLedger(ledger_path())
    conn = sqlite3.connect(ledger_path())
    try:
        for _ in range(1000):
            led.append_event(conn, kind="adjust", study_label=LABEL, usd_micro=1, counts_against_ceiling=1)
        conn.commit()
    finally:
        conn.close()
    conn = sqlite3.connect(ledger_path())
    try:
        col_type = {r[1]: r[2].upper() for r in conn.execute("PRAGMA table_info(spend_events)")}["usd_micro"]
        total, typ = conn.execute("SELECT SUM(usd_micro), typeof(SUM(usd_micro)) FROM spend_events").fetchone()
    finally:
        conn.close()
    assert col_type == "INTEGER"
    assert (total, typ) == (1000, "integer")
    st = status_json()
    assert st["spent_usd_micro"] == 1000
    assert st["spent_usd"] == 0.001


def test_L3_boundary_reserve_equal_to_remaining_allowed_one_micro_more_refused(m5_env):
    setup_ledger(margin=0.0)
    # remaining = cap_usd_effective = 1093.75 exactly (fx 1.28, working 1400, release 0)
    ok, codes, _ = gate(estimate=1093.750001)
    assert not ok and "cap_exceeded" in codes, codes
    ok, codes, _ = gate(estimate=1093.75)
    assert ok, codes
    assert status_json()["remaining_usd_micro"] == 0


# ---------------------------------------------------------------------------
# L4
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("surface", ["gate", "experiment"])
def test_L4_fx_unset_refuses_paid_run(m5_env, monkeypatch, surface):
    paid_env(monkeypatch)
    setup_ledger(fx=None)
    if surface == "gate":
        ok, codes, _ = gate()
        assert not ok and "fx_not_pinned" in codes, codes
        return
    fake = install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        r = c.post("/experiments", json=experiment_body(study_label=LABEL))
        assert r.status_code == 409, r.text[:300]
        assert "fx_not_pinned" in reason_codes(r)
    assert fake.calls == []


def test_L4_fx_used_recorded_and_later_set_fx_does_not_rewrite(m5_env):
    setup_ledger(fx=1.28)
    cli_ok("adjust", "--usd", "1", "--label", LABEL, "--reason", "first")
    first = events()
    assert first and all(e["fx_used"] == 1.28 for e in first)
    cli_ok("set-fx", "--rate", "1.35", "--note", "later pin")
    cli_ok("adjust", "--usd", "2", "--label", LABEL, "--reason", "second")
    after = events()
    assert after[: len(first)] == first
    assert after[-1]["fx_used"] == 1.35


# ---------------------------------------------------------------------------
# L5
# ---------------------------------------------------------------------------


def _budget_rows() -> list[dict]:
    conn = sqlite3.connect(ledger_path())
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM budget_config ORDER BY id")]
    finally:
        conn.close()


def test_L5_set_budget_reserve_release_limits(m5_env):
    setup_ledger()
    n = len(_budget_rows())
    assert cli("set-budget", "--release-reserve-sgd", "700.01", "--amendment-ref", "AMD-1").code != 0
    assert cli("set-budget", "--release-reserve-sgd", "100").code != 0  # no --amendment-ref
    assert cli("set-budget", "--release-reserve-sgd", "100", "--amendment-ref", "  ").code != 0
    assert len(_budget_rows()) == n
    cli_ok("set-budget", "--release-reserve-sgd", "700", "--amendment-ref", "AMD-1")
    assert _budget_rows()[-1]["reserve_released_sgd"] == 700.0


def test_L5_ceiling_above_2100_rejected(m5_env):
    setup_ledger()
    # The CLI exposes no ceiling option; any attempt to set one must not succeed.
    assert cli("set-budget", "--ceiling-sgd", "2100.01").code != 0
    cli_ok("set-budget", "--working-sgd", "2500")
    assert all(r["ceiling_sgd"] <= 2100.0 for r in _budget_rows())
    assert status_json()["cap_sgd_effective"] <= 2100.0


# ---------------------------------------------------------------------------
# L6
# ---------------------------------------------------------------------------


def test_L6_two_threads_racing_one_reserve_exactly_one_wins(m5_env):
    setup_ledger()
    barrier = threading.Barrier(2)
    results: list[tuple[bool, list[str]]] = []
    lock = threading.Lock()

    def worker():
        barrier.wait()
        ok, codes, _ = gate(estimate=300.0)  # reserve 600 each; remaining 1093.75
        with lock:
            results.append((ok, codes))

    ts = [threading.Thread(target=worker) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert sorted(ok for ok, _ in results) == [False, True], results
    assert [c for ok, c in results if not ok][0] == ["cap_exceeded"]
    assert len(events("reserve")) == 1


_PROC_SCRIPT = textwrap.dedent(
    """
    import json, sys, time
    from senna_backend.spend.ledger import SpendLedger
    path, start, label = sys.argv[1], float(sys.argv[2]), sys.argv[3]
    while time.time() < start:
        time.sleep(0.001)
    ok, verdict, reasons = SpendLedger(path).try_reserve_batch(
        runs=[{"study_label": label, "run_arm": "simulation", "experiment_id": None,
               "reserve_usd_micro": 600_000_000, "_precheck_reasons": []}]
    )
    print(json.dumps({"ok": ok, "codes": [r["code"] for r in reasons]}))
    """
)


def test_L6_two_processes_racing_one_reserve_exactly_one_wins(m5_env, tmp_path):
    setup_ledger()
    script = tmp_path / "race.py"
    script.write_text(_PROC_SCRIPT, encoding="utf-8")
    start = time.time() + 3.0
    env = {k: v for k, v in os.environ.items() if "KEY" not in k.upper()}
    procs = [
        subprocess.Popen(
            [sys.executable, str(script), ledger_path(), str(start), LABEL],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            cwd=str(tmp_path),
        )
        for _ in range(2)
    ]
    outs = []
    for p in procs:
        o, e = p.communicate(timeout=120)
        assert p.returncode == 0, e
        outs.append(json.loads(o.strip().splitlines()[-1]))
    assert sorted(o["ok"] for o in outs) == [False, True], outs
    assert len(events("reserve")) == 1


# ---------------------------------------------------------------------------
# L7
# ---------------------------------------------------------------------------


def test_L7_adjust_no_count_excluded_from_spent(m5_env):
    setup_ledger()
    cli_ok("adjust", "--usd", "5", "--label", LABEL, "--reason", "console total pre-grant", "--no-count")
    assert status_json()["spent_usd"] == 0.0
    cli_ok("adjust", "--usd", "3", "--label", LABEL, "--reason", "console total counted")
    st = status_json()
    assert st["spent_usd"] == 3.0
    assert st["remaining_usd"] == pytest.approx(1093.75 - 3.0, abs=1e-6)


def test_L7_status_shows_counted_and_uncounted_adjustments(m5_env):
    """Spec L7 'status shows both': the uncounted amount must be visible in status output."""
    setup_ledger()
    cli_ok("adjust", "--usd", "5.25", "--label", LABEL, "--reason", "uncounted", "--no-count")
    cli_ok("adjust", "--usd", "3.5", "--label", LABEL, "--reason", "counted")
    out = cli_ok("status").out
    assert "3.5" in out
    assert "5.25" in out, "status output does not show the --no-count adjustment"


# ---------------------------------------------------------------------------
# L8
# ---------------------------------------------------------------------------


def test_L8_reconcile_open_appends_release_and_frees_reserve(m5_env):
    setup_ledger()
    ok, codes, block = gate(estimate=3.1426)
    assert ok, codes
    sid = events("reserve")[0]["simulation_id"]
    st = status_json()
    assert st["open_usd"] == pytest.approx(6.2852, abs=1e-6)
    assert st["remaining_usd"] == pytest.approx(1093.75 - 6.2852, abs=1e-6)
    before = events()
    r = cli_ok("reconcile-open", "--simulation-id", sid, "--reason", "crashed run")
    after = events()
    assert after[: len(before)] == before  # nothing deleted or changed
    new = after[len(before):]
    assert [e["kind"] for e in new] == ["release"] and new[0]["simulation_id"] == sid
    st = status_json()
    assert st["open_usd"] == 0.0 and st["remaining_usd"] == pytest.approx(1093.75, abs=1e-6)
    assert sid in r.out or "release" in r.out


# ---------------------------------------------------------------------------
# L9
# ---------------------------------------------------------------------------


def test_L9_every_spend_route_is_read_only(m5_env):
    from senna_backend.main import create_app

    app = create_app()
    spend_routes = [r for r in app.routes if getattr(r, "path", "").startswith("/spend")]
    paths = {r.path for r in spend_routes}
    assert {"/spend/status", "/spend/ledger"} <= paths
    for r in spend_routes:
        assert set(r.methods) <= {"GET", "HEAD"}, (r.path, r.methods)
    setup_ledger()
    before = ledger_snapshot()
    with api_client() as c:
        for p in ("/spend/status", "/spend/ledger", "/spend/budget", "/spend/labels", "/spend/adjust"):
            for m in ("post", "put", "patch", "delete"):
                assert getattr(c, m)(p).status_code in (404, 405), (m, p)
    assert ledger_snapshot() == before


def test_L9_non_run_routes_do_not_write_the_ledger(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    install_http(monkeypatch)
    before = ledger_snapshot()
    with api_client() as c:
        add_synth_scenario(c)
        for path in ("/health", "/capabilities", "/scenarios", "/simulations", "/experiments", "/spend/status"):
            c.get(path)
        c.get("/spend/ledger", params={"study_label": LABEL})
        c.post("/simulations/preflight", json=run_body(study_label=LABEL))
        c.post("/simulations/preflight", json=run_body())  # would be refused
    assert ledger_snapshot() == before


def test_L9_status_endpoint_matches_cli_in_usd_and_sgd(m5_env):
    setup_ledger()
    cli_ok("adjust", "--usd", "12.345678", "--label", LABEL, "--reason", "seed")
    ok, codes, _ = gate(estimate=1.0)
    assert ok, codes
    cli_st = status_json()
    with api_client() as c:
        api = c.get("/spend/status").json()
        led = c.get("/spend/ledger", params={"study_label": LABEL}).json()
    for k in ("spent_usd", "open_usd", "remaining_usd"):
        assert api[k] == pytest.approx(cli_st[k], abs=1e-6), k
        assert api[k.replace("_usd", "_sgd")] == pytest.approx(cli_st[k] * 1.28, abs=1e-5), k
    assert api["cap_usd_effective"] == pytest.approx(1093.75, abs=1e-6)
    assert api["fx_sgd_per_usd"] == 1.28
    assert led["study_label"] == LABEL and led["event_count"] >= 2
