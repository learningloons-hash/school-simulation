"""M4 spec §7 R — M4-T30, M4-T32 and guard T35 (all pass on ``main`` @ 74824e2 and must keep passing).

T31 (full-suite diff against Roach's baseline) is the verifier's job.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from test_m4_support import (
    CORE_N,
    SENTINEL_KEY,
    _normalise,
    body_for,
    golden_t30,
    hv_mapping,
    install_keyed_wire,
    load_m4_golden,
    run_capture,
)
from test_m5_support import scan_db_text
from test_m_sampling_support import (  # noqa: F401
    add_scenario,
    all_strings,
    api_client,
    export_json,
    ledger_path,
    ms_env,
)


def test_T30_census_and_random_inclusion_wire_payloads_match_main_golden(monkeypatch, tmp_path):
    golden = load_m4_golden("golden_t30_wire.json")
    now = _normalise(golden_t30(monkeypatch, tmp_path))
    for strat in ("full_census", "random_inclusion"):
        g, n = golden[strat], now[strat]
        assert n["payload_count"] == g["payload_count"], f"{strat}: {n['payload_count']} wire payloads (main {g['payload_count']})"
        assert set(n["payloads"]) == set(g["payloads"]), f"{strat}: keys differ {sorted(set(n['payloads']) ^ set(g['payloads']))[:6]}"
        changed = sorted(k for k in g["payloads"] if g["payloads"][k] != n["payloads"][k])
        assert changed == [], f"{strat}: wire payloads differ from main at {changed[:6]}"
        assert n["sampling_audit"] == g["sampling_audit"], f"{strat}: sampling_audit changed"
        assert n["speaking_order"] == g["speaking_order"], f"{strat}: speaking order changed"
        assert n["inclusion_draw"] == g["inclusion_draw"], f"{strat}: inclusion_draw changed"
    assert golden["full_census"]["inclusion_draw"] is None and golden["random_inclusion"]["inclusion_draw"]


def _files_text(*dirs: str) -> list[tuple[str, str]]:
    out = []
    for d in dirs:
        p = Path(d)
        if not p.exists():
            continue
        for f in p.rglob("*"):
            if f.is_file():
                out.append((str(f), f.read_text(encoding="utf-8", errors="replace")))
    return out


def test_T32_sentinel_key_never_in_outputs_snapshots_exports_or_logs(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    wire = install_keyed_wire(monkeypatch)  # sets ANTHROPIC_API_KEY to the sentinel
    assert os.environ["ANTHROPIC_API_KEY"] == SENTINEL_KEY
    m = hv_mapping("m4_t32")
    texts: list[tuple[str, str]] = []
    with api_client() as c:
        add_scenario(c, m)
        for body in (
            body_for(m["scenario_id"], n_core=CORE_N, remainder=3, paid=True),
            body_for(m["scenario_id"], n_core=CORE_N, strategy="full_census", paid=True),
        ):
            pf = c.post("/simulations/preflight", json=body)
            texts.append(("preflight", pf.text))
            done, _, payloads = run_capture(c, wire, body)
            assert done["status"] == "completed", done.get("failure_reason")
            sid = done["id"]
            texts.append(("status", json.dumps(done)))
            texts.append(("export.json", json.dumps(export_json(c, sid))))
            texts.append(("rater", c.get(f"/simulations/{sid}/rater-transcript").text))
            texts.append(("payload bodies", "\n".join(payloads)))
            z = c.get(f"/simulations/{sid}/export.zip")
            texts.append(("export.zip", z.content.decode("latin-1")))
        texts.append(("capabilities", c.get("/capabilities").text))
    texts.extend(_files_text(os.environ["TRANSCRIPT_DIR"], os.environ["LLM_REQUEST_LOG_DIR"]))
    texts.append(("logs", "\n".join(r.getMessage() for r in caplog.records)))
    hits = [name for name, t in texts if SENTINEL_KEY in t]
    assert hits == [], f"sentinel key appears in: {hits}"
    assert scan_db_text((SENTINEL_KEY,)) == [], "sentinel key stored in the app DB"
    assert scan_db_text((SENTINEL_KEY,), path=ledger_path()) == [], "sentinel key stored in the ledger"


def test_T35_export_version_stays_17(monkeypatch):
    from senna_backend.export_bundle import EXPORT_VERSION

    assert EXPORT_VERSION == "17"
    with api_client() as c:
        r = c.get("/capabilities")
    assert r.status_code == 200 and r.json().get("export_version") == "17", r.text[:300]
