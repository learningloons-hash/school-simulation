"""M-SAMPLING spec §7 X1–X2: safety.

X1 is a static audit (AST of ``backend/src`` and ``scripts``) and should PASS on ``afb91d7`` and
after the build unless a new ungated ``skip_spend_gate=True`` caller appears. X2 runs the matrix
CLI (dry run + execute on the fake transport) with every provider key set to the sentinel and
scans every output; expected to fail until the build lands.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from test_m5_support import install_http
from test_m_sampling_support import (  # noqa: F401
    LABEL,
    SENTINEL_KEY,
    add_scenario,
    api_client,
    matrix_cli,
    matrix_sha_from,
    ms_env,
    register_label,
    setup_case,
    skip_gate_callers,
    write_matrix,
)
from test_m_sampling_matrix import _census, _incl, matrix_args

KNOWN_GATED = {("backend/src/senna_backend/api/experiments.py", "create_experiment_endpoint")}


def test_X1_every_skip_spend_gate_caller_is_preceded_by_a_batch_gate():
    callers = skip_gate_callers()
    print("skip_spend_gate callers:", json.dumps(callers, indent=1))
    assert callers, "audit found no skip_spend_gate caller at all (the audit itself is broken)"
    ungated = [c for c in callers if not any(g < c["line"] for g in c["gate_lines"])]
    assert not ungated, f"queue_simulation_run(skip_spend_gate=...) without a prior gate_batch_or_refuse: {ungated}"
    new = sorted({(c["file"], c["function"]) for c in callers} - KNOWN_GATED)
    if new:
        print(f"NEW gated skip_spend_gate callers (report): {new}")


def _scan_tree(root: Path, needle: bytes) -> list[str]:
    hits = []
    if root.is_dir():
        for p in root.rglob("*"):
            if p.is_file() and needle in p.read_bytes():
                hits.append(str(p))
    return hits


def test_X2_sentinel_key_never_in_matrix_outputs_draws_snapshots_or_logs(monkeypatch, tmp_path, caplog):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(k, SENTINEL_KEY)
    register_label(LABEL)
    install_http(monkeypatch)
    caplog.set_level(logging.DEBUG)
    with api_client() as c:
        case = setup_case(c, tmp_path, "msamp_x2", n=4, horizon=15, prefix="x2_")
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census(), _incl()], replicate_ids=[9101])
    draws = tmp_path / "draws.json"
    d = matrix_cli(*matrix_args(path), "--dry-run", "--study-label", LABEL, "--draws", str(draws))
    assert d.code == 0, d.text[:1500]
    sha = matrix_sha_from(d.text)
    x = matrix_cli(*matrix_args(path), "--execute", "--study-label", LABEL, "--confirm-matrix-sha256", sha)
    assert x.code == 0, x.text[:1500]

    assert SENTINEL_KEY not in d.text and SENTINEL_KEY not in x.text, "sentinel in CLI output"
    assert draws.is_file() and SENTINEL_KEY.encode() not in draws.read_bytes()
    assert SENTINEL_KEY not in caplog.text, "sentinel in logs"
    hits = _scan_tree(tmp_path / "transcripts", SENTINEL_KEY.encode()) + _scan_tree(tmp_path / "llm_requests", SENTINEL_KEY.encode())
    assert not hits, f"sentinel in files: {hits}"
    from test_m5_support import scan_db_text

    assert scan_db_text((SENTINEL_KEY,)) == [], "sentinel in the simulation DB (snapshots)"
    import os

    assert SENTINEL_KEY.encode() not in Path(os.environ["SENNA_SPEND_LEDGER_PATH"]).read_bytes()
