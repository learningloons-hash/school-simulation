"""M5 spec §10 X1–X3 (surfaces) and Z1–Z2 (safety).

CLIs run in process through their ``main()`` (so the root conftest's .env isolation applies);
the only subprocess in the M5 tests is the L6 race, which never builds Settings. A sentinel
key is the only "key" ever set. Fake HTTP only; synthetic data only.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import socket
import zipfile
from pathlib import Path

import pytest
from fastapi import HTTPException

from senna_backend.api.simulations import SimulationRunRequest, queue_simulation_run
from senna_backend.config import get_settings
from senna_backend.db.schema import init_db
from test_m5_support import (  # noqa: F401
    LABEL,
    SENTINEL_KEY,
    FakeHTTP,
    add_synth_scenario,
    api_client,
    baseline_cli,
    cli,
    cli_ok,
    db_count,
    db_rows,
    events,
    experiment_body,
    gate,
    install_http,
    ledger_path,
    ledger_snapshot,
    m5_env,
    paid_env,
    paid_experiment_run,
    run_body,
    setup_ledger,
    status_json,
    wait_done,
    wait_experiment,
)

CLI_SCENARIO = "sq_reading_culture"


def _sim_actuals(sid: str) -> list[dict]:
    return [e for e in events("actual") if e["simulation_id"] == sid]


# ---------------------------------------------------------------------------
# X1 — API surfaces
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("arm", ["simulation", "single_author_baseline"])
def test_X1_post_simulations_run_gates_and_meters_both_arms(m5_env, monkeypatch, arm):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c, rounds=6)
        r = c.post("/simulations/run", json=run_body(arm=arm, study_label=LABEL, total_rounds=6))
        assert r.status_code == 200, (r.status_code, r.text[:300])
        run = wait_done(c, r.json()["id"])
    assert run["status"] == "completed", run.get("failure_reason")
    assert [e for e in events("reserve") if e["simulation_id"] == run["id"]]
    assert len(_sim_actuals(run["id"])) == len(fake.calls) > 0


@pytest.mark.parametrize("arm", ["simulation", "single_author_baseline"])
def test_X1_post_experiments_gates_and_meters_both_arms(m5_env, monkeypatch, arm):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c, rounds=6)
        run = paid_experiment_run(c, run_arm=arm, total_rounds=6)
    assert run["status"] == "completed", run.get("failure_reason")
    assert [e for e in events("reserve") if e["simulation_id"] == run["id"]]
    assert len(_sim_actuals(run["id"])) == len(fake.calls) > 0


# ---------------------------------------------------------------------------
# X1 — CLI (scripts/run_single_author_baseline.py)
# ---------------------------------------------------------------------------


def _cli_args(*extra: str, rounds: int = 6) -> list[str]:
    return [
        "--scenario",
        CLI_SCENARIO,
        "--rounds",
        str(rounds),
        "--agents",
        "3",
        "--model-profile-id",
        "anthropic_sonnet_5_5",
        *extra,
    ]


def test_X1_cli_paid_still_requires_yes_spend(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch)
    before = ledger_snapshot()
    code, out, err = baseline_cli(_cli_args("--study-label", LABEL))
    assert code == 2, (code, err[-600:])
    assert fake.calls == [] and ledger_snapshot() == before


@pytest.mark.parametrize("label", [None, "never-registered"])
def test_X1_cli_guard_refusal_exits_3(m5_env, monkeypatch, label):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch)
    extra = ["--yes-spend"] + (["--study-label", label] if label else [])
    code, out, err = baseline_cli(_cli_args(*extra))
    assert code == 3, (code, err[-800:])
    assert fake.calls == [] and db_count("simulation_runs") == 0
    assert ("study_label_required" if label is None else "study_label_unregistered") in err


def test_X1_cli_labelled_paid_run_is_metered(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch)
    code, out, err = baseline_cli(_cli_args("--yes-spend", "--study-label", LABEL))
    assert code == 0, (code, err[-800:])
    runs = db_rows("SELECT id, status, study_label FROM simulation_runs")
    assert len(runs) == 1 and runs[0]["status"] == "completed" and runs[0]["study_label"] == LABEL
    assert len(_sim_actuals(runs[0]["id"])) == len(fake.calls) > 0


def test_X1_cli_seeds_batch_gated_once_refused_whole(m5_env, monkeypatch):
    """--seeds is a batch: if 3 seeds do not fit, nothing runs (not 'first two run, third refused')."""
    from senna_backend.simulation.preflight import preflight_cost_for_request

    paid_env(monkeypatch)
    asyncio.run(init_db(get_settings().sqlite_path))
    req = SimulationRunRequest(
        scenario_id=CLI_SCENARIO,
        total_rounds=6,
        agent_limit=3,
        model_profile_id="anthropic_sonnet_5_5",
        llm_provider="anthropic",
        run_arm="single_author_baseline",
    )
    per_seed_reserve = 2 * preflight_cost_for_request(req)
    assert per_seed_reserve > 0
    setup_ledger(label_caps={LABEL: round(2.5 * per_seed_reserve * 1.28, 6)})
    fake = install_http(monkeypatch)
    code, out, err = baseline_cli(_cli_args("--yes-spend", "--study-label", LABEL, "--seeds", "1,2,3"))
    assert code == 3, (code, err[-800:])
    assert db_count("simulation_runs") == 0, "some seeds ran before the batch was refused"
    assert fake.calls == [] and events("reserve") == []


# ---------------------------------------------------------------------------
# X2
# ---------------------------------------------------------------------------


def test_X2_spend_ledger_cli_has_eight_subcommands_and_never_prints_a_key(m5_env, monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(k, SENTINEL_KEY)
    outputs = []
    outputs.append(cli_ok("init"))
    outputs.append(cli_ok("set-fx", "--rate", "1.28", "--note", "test"))
    outputs.append(cli_ok("set-budget", "--margin", "1.0"))
    outputs.append(cli_ok("register-label", "--label", LABEL, "--kind", "dev", "--purpose", "x"))
    outputs.append(cli_ok("adjust", "--usd", "1.25", "--label", LABEL, "--reason", "console"))
    ok, codes, _ = gate(estimate=1.0)
    assert ok, codes
    sid = events("reserve")[0]["simulation_id"]
    outputs.append(cli_ok("reconcile-open", "--simulation-id", sid, "--reason", "test"))
    outputs.append(cli_ok("status"))
    out_file = tmp_path / "ledger_export.json"
    outputs.append(cli_ok("export", "--out", str(out_file)))
    help_text = cli("--help").out
    for sub in ("init", "set-fx", "set-budget", "register-label", "status", "adjust", "reconcile-open", "export"):
        assert sub in help_text, sub
    for o in outputs:
        assert SENTINEL_KEY not in o.out and SENTINEL_KEY not in o.err
    assert out_file.is_file()
    exported = out_file.read_text(encoding="utf-8")
    assert SENTINEL_KEY not in exported
    assert len(json.loads(exported)["events"]) == len(events())


def test_X2_export_writes_csv_and_json(m5_env, tmp_path):
    """Spec §8.5: 'export writes CSV and JSON'."""
    setup_ledger()
    cli_ok("adjust", "--usd", "1", "--label", LABEL, "--reason", "x")
    out_file = tmp_path / "exp" / "ledger.json"
    out_file.parent.mkdir()
    cli_ok("export", "--out", str(out_file))
    written = sorted(p.suffix for p in out_file.parent.iterdir())
    assert ".json" in written and ".csv" in written, written


# ---------------------------------------------------------------------------
# X3
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ledger", ["initialised", "absent"])
def test_X3_queue_simulation_run_direct_paid_without_label_refused(m5_env, monkeypatch, ledger):
    paid_env(monkeypatch)
    if ledger == "initialised":
        setup_ledger()
    fake = install_http(monkeypatch)
    settings = get_settings()
    req = SimulationRunRequest(
        scenario_id=CLI_SCENARIO,
        total_rounds=2,
        agent_limit=2,
        model_profile_id="anthropic_sonnet_5_5",
        llm_provider="anthropic",
    )

    async def go():
        await init_db(settings.sqlite_path)
        try:
            await queue_simulation_run(settings, req)
        finally:
            for t in asyncio.all_tasks() - {asyncio.current_task()}:
                t.cancel()

    with pytest.raises(HTTPException) as ei:
        asyncio.run(go())
    assert ei.value.status_code == 409
    codes = [r["code"] for r in ei.value.detail["reasons"]]
    assert {"study_label_required", "ledger_unavailable"} & set(codes), codes
    assert db_count("simulation_runs") == 0 and fake.calls == []


# ---------------------------------------------------------------------------
# Z1
# ---------------------------------------------------------------------------


def _all_bytes_under(p: Path) -> bytes:
    if not p.exists():
        return b""
    return b"".join(f.read_bytes() for f in p.rglob("*") if f.is_file())


def test_Z1_sentinel_key_never_persisted_or_logged(m5_env, monkeypatch, caplog, tmp_path):
    paid_env(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", SENTINEL_KEY)
    monkeypatch.setenv("OPENROUTER_API_KEY", SENTINEL_KEY)
    caplog.set_level(logging.DEBUG)
    setup_ledger()
    fake = install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c, rounds=6)
        sim = paid_experiment_run(c, total_rounds=2)
        base = paid_experiment_run(c, run_arm="single_author_baseline", total_rounds=6)
        refused = c.post("/experiments", json=experiment_body(study_label="nope-label"))
        pf = c.post("/simulations/preflight", json=run_body(study_label=LABEL))
        blobs = {
            "refusal_response": refused.content,
            "preflight_response": pf.content,
            "spend_status": c.get("/spend/status").content,
            "spend_ledger": c.get("/spend/ledger", params={"study_label": LABEL}).content,
        }
        for run in (sim, base):
            sid = run["id"]
            blobs[f"snapshot_{sid}"] = json.dumps(run.get("config_snapshot")).encode()
            blobs[f"export_json_{sid}"] = c.get(f"/simulations/{sid}/export.json").content
            z = c.get(f"/simulations/{sid}/export.zip")
            if z.status_code == 200:
                with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
                    blobs[f"export_zip_{sid}"] = b"".join(zf.read(n) for n in zf.namelist())
    assert fake.calls, "no wire call was made; the run did not exercise the client"
    assert any(SENTINEL_KEY in json.dumps(x["headers"]) for x in fake.calls)  # sanity: key reached the wire
    export_file = tmp_path / "ledger_export.json"
    cli_ok("export", "--out", str(export_file))
    blobs["ledger_file"] = Path(ledger_path()).read_bytes()
    blobs["ledger_export"] = export_file.read_bytes()
    blobs["status_cli"] = cli_ok("status").out.encode()
    blobs["simulation_db"] = Path(os.environ["SQLITE_PATH"]).read_bytes()
    blobs["llm_request_logs"] = _all_bytes_under(tmp_path / "llm_requests")
    blobs["transcripts"] = _all_bytes_under(tmp_path / "transcripts")
    blobs["captured_logs"] = caplog.text.encode()
    leaked = [k for k, v in blobs.items() if SENTINEL_KEY.encode() in v]
    assert leaked == []


# ---------------------------------------------------------------------------
# Z2
# ---------------------------------------------------------------------------


def test_Z2_guard_and_ledger_make_no_network_call(m5_env, monkeypatch):
    attempts: list = []

    def _blocked(self, *a, **k):
        attempts.append(a)
        raise OSError("network blocked in Z2")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: _blocked(None, *a))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: _blocked(None, *a))
    from senna_backend.spend import spend_guard_dry_run_verdict
    from senna_backend.spend.ledger import SpendLedger

    setup_ledger()
    cli_ok("set-fx", "--rate", "1.30", "--note", "z2")
    cli_ok("adjust", "--usd", "2", "--label", LABEL, "--reason", "z2")
    ok, codes, _ = gate(estimate=1.0)
    assert ok, codes
    ok, codes, _ = gate(estimate=1.0, label="unregistered-z2")
    assert not ok
    spend_guard_dry_run_verdict(
        paid=True,
        study_label=LABEL,
        preflight_estimate_usd=1.0,
        pricing_keys=["anthropic_sonnet_5_5"],
        spend_cap_sgd=None,
        spend_override_reason=None,
    )
    SpendLedger(ledger_path()).derived_totals()
    cli_ok("reconcile-open", "--simulation-id", events("reserve")[0]["simulation_id"], "--reason", "z2")
    cli_ok("status")
    assert attempts == []
