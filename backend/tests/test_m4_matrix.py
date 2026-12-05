"""M4 spec §7 M — M4-T26 … M4-T29, M4-T33, M4-T34: matrix ``remainder_count`` and the lifted refusal.

The matrix CLI runs in process (``matrix_cli``; it calls ``asyncio.run`` itself, so these tests
are synchronous). Paid paths use the real ``llm_complete`` over ``test_m5_support.FakeHTTP`` with
the sentinel key; free paths patch ``llm_complete``. Ledger: the per-test temp ledger (FX 1.28).
Expected to fail on ``main`` @ 74824e2 except the guards: T26 unlabelled half, T29 audit.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
import yaml

from test_m4_support import (
    HYBRID,
    PREREG_MATRIX_YAML,
    block_non_loopback_sockets,
    dry_rows,
    install_keyed_fake,
    load_m4_golden,
    prereg_copy,
    reserve_usd_from,
    skip_gate_callers,
    total_usd_from,
    wrap_batch_gate,
)
from test_m5_support import FakeHTTP, install_http
from test_m_sampling_support import (  # noqa: F401
    LABEL,
    api_client,
    db_count,
    get,
    has_number,
    ledger_counts,
    ledger_events,
    matrix_cli,
    matrix_sha_from,
    ms_env,
    paid_env,
    prereg_cells,
    register_label,
    run_snapshots,
    setup_case,
    study_matrix_module,
    write_matrix,
)


def _paid_setup(monkeypatch) -> FakeHTTP:
    paid_env(monkeypatch)
    register_label(LABEL)
    return install_http(monkeypatch)


def _small_case(c, tmp_path, sid="m4_mx_s", n=4, horizon=15, prefix="m4s_"):
    return setup_case(c, tmp_path, sid, n=n, horizon=horizon, prefix=prefix)


def _census(cell_id="c_census", case="case_s", replicates=(0,), **kw):
    return {"cell_id": cell_id, "case": case, "run_arm": "simulation", "sampling_strategy": "full_census", "replicates": list(replicates), **kw}


def _hybrid(cell_id="c_hybrid", case="case_s", replicates=(0,), **kw):
    return {"cell_id": cell_id, "case": case, "run_arm": "simulation", "sampling_strategy": HYBRID, "replicates": list(replicates), **kw}


def _dry(path, *extra):
    return matrix_cli(str(path), "--dry-run", *extra)


def _execute(path, sha, *extra, label=LABEL):
    a = [str(path), "--execute"]
    if label:
        a += ["--study-label", label]
    if sha:
        a += ["--confirm-matrix-sha256", sha]
    return matrix_cli(*a, *extra)


def _expand(path, study_label):
    sm = study_matrix_module()
    return sm.expand_matrix(sm.load_matrix(path), repo_root=None, sqlite_path=os.environ["SQLITE_PATH"], study_label=study_label)


def _names_cell(text: str, cell_id: str, index: int) -> bool:
    return cell_id in text or re.search(rf"cells\[{index}\]", text) is not None


# ---------------------------------------------------------------------------
# T26 — matrix remainder_count validation and expansion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("remainder", [None, 0])
def test_T26_study_labelled_hybrid_cell_requires_remainder_count(monkeypatch, tmp_path, remainder):
    register_label(LABEL)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    hyb = _hybrid() if remainder is None else _hybrid(remainder_count=remainder)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census(), hyb], replicate_ids=[9101])
    runs, errors = _expand(path, LABEL)
    joined = "\n".join(map(str, errors))
    assert errors, f"study-labelled hybrid cell with remainder_count={remainder!r} expanded without error ({len(runs)} runs)"
    assert _names_cell(joined, "c_hybrid", 1) and "remainder_count" in joined, joined


def test_T26_remainder_count_on_non_hybrid_cell_is_an_error(monkeypatch, tmp_path):
    register_label(LABEL)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census("c_census_rc", remainder_count=3)], replicate_ids=[9101])
    for label in (None, LABEL):
        runs, errors = _expand(path, label)
        joined = "\n".join(map(str, errors))
        assert errors, f"remainder_count on a full_census cell accepted (study_label={label!r}, {len(runs)} runs)"
        assert _names_cell(joined, "c_census_rc", 0) and "remainder_count" in joined, joined


def test_T26_prereg_shaped_expansion_with_remainder_keeps_52_plus_6_and_core_plus_r(monkeypatch, tmp_path):
    register_label(LABEL)
    with api_client() as c:
        case_a = setup_case(c, tmp_path, "m4_case_a", n=9, horizon=15, prefix="m4a_")
        case_b = setup_case(c, tmp_path, "m4_case_b", n=19, horizon=20, prefix="m4b_")
    cells = prereg_cells()
    for cell in cells:
        if cell["cell_id"] == "rq2_hybrid_check":
            cell["remainder_count"] = 5
    path = write_matrix(tmp_path, cases={"case_a": case_a, "case_b": case_b}, cells=cells)
    runs, errors = _expand(path, LABEL)
    assert errors == [], errors
    openai = [r for r in runs if str(get(r, "cell_id")).startswith("rq2_openai")]
    anthropic = [r for r in runs if r not in openai]
    assert len(anthropic) == 52 and len(openai) == 6, (len(anthropic), len(openai))
    hyb = [r for r in runs if get(r, "cell_id") == "rq2_hybrid_check"]
    assert len(hyb) == 2
    for r in hyb:
        assert int(get(r, "agent_limit")) == 19 + 5, f"hybrid run agent_limit {get(r, 'agent_limit')} (want case 19 + R 5)"
        assert get(r, "remainder_count") == 5, f"MatrixRunSpec.remainder_count = {get(r, 'remainder_count')!r}"
    for r in runs:
        if get(r, "cell_id") != "rq2_hybrid_check":
            assert int(get(r, "agent_limit")) in (9, 19), (get(r, "cell_id"), get(r, "agent_limit"))


def test_T26_unlabelled_matrix_keeps_remainder_count_optional(monkeypatch, tmp_path):
    """Guard (passes on main): the M-SAMPLING M2-style expansion without remainder_count still works."""
    with api_client() as c:
        case_a = setup_case(c, tmp_path, "m4_case_a", n=9, horizon=15, prefix="m4a_")
        case_b = setup_case(c, tmp_path, "m4_case_b", n=19, horizon=20, prefix="m4b_")
    path = write_matrix(tmp_path, cases={"case_a": case_a, "case_b": case_b}, cells=prereg_cells())
    runs, errors = _expand(path, None)
    assert errors == [], errors
    assert len(runs) == 58
    assert len([r for r in runs if get(r, "cell_id") == "rq2_hybrid_check"]) == 2


# ---------------------------------------------------------------------------
# T27 — dry-run prices hybrid at census for any R; no ledger write, no network; snapshot has R
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("remainder", [1, 5, 10])
def test_T27_dry_run_prices_hybrid_at_census_and_snapshot_records_remainder(monkeypatch, tmp_path, remainder):
    _paid_setup(monkeypatch)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(
        tmp_path, cases={"case_s": case}, cells=[_census(), _hybrid(remainder_count=remainder)], replicate_ids=[9101]
    )
    attempts = block_non_loopback_sockets(monkeypatch)
    before, ev_before = ledger_counts(), len(ledger_events())
    d = _dry(path, "--study-label", LABEL)
    assert d.code == 0, f"dry-run exit {d.code}\n{d.text[:2000]}"
    assert attempts == [], f"dry run attempted non-loopback connects: {attempts}"
    assert ledger_counts() == before and len(ledger_events()) == ev_before, "dry run wrote to the ledger"
    rows = {(cell, rep): est for cell, rep, est in dry_rows(d.out)}
    census_est, hybrid_est = rows.get(("c_census", 9101)), rows.get(("c_hybrid", 9101))
    assert census_est is not None and hybrid_est is not None, f"rows not found in dry-run output:\n{d.out[:1500]}"
    assert abs(hybrid_est - census_est) <= 0.0001, f"R={remainder}: hybrid priced {hybrid_est}, census {census_est}"
    assert has_number(d.out, census_est * 2), "total is not 2 x census"
    assert db_count("simulation_runs") == 0

    install_keyed_fake(monkeypatch)
    sha = matrix_sha_from(_dry(path, "--provider", "lmstudio").text)
    r = _execute(path, sha, "--provider", "lmstudio", label=None)
    assert r.code == 0, f"lmstudio execute exit {r.code}\n{r.text[:2000]}"
    snaps = {s["config_snapshot"]["matrix"]["cell_id"]: s for s in run_snapshots()}
    assert set(snaps) == {"c_census", "c_hybrid"}
    hm = snaps["c_hybrid"]["config_snapshot"]["matrix"]
    assert hm.get("remainder_count") == remainder, f"config_snapshot.matrix.remainder_count = {hm.get('remainder_count')!r}"
    assert snaps["c_hybrid"]["config_snapshot"].get("synthetic_remainder_count") == remainder
    assert snaps["c_hybrid"]["status"] == "completed"


# ---------------------------------------------------------------------------
# T28 — --provider lmstudio end to end with a hybrid cell: free, only exempt_free events
# ---------------------------------------------------------------------------


def test_T28_provider_lmstudio_end_to_end_with_hybrid_cell(monkeypatch, tmp_path):
    http = install_http(monkeypatch)
    llm = install_keyed_fake(monkeypatch)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census(), _hybrid(remainder_count=3)], replicate_ids=[9101])
    events_before = len(ledger_events())
    d = _dry(path, "--provider", "lmstudio")
    assert d.code == 0, d.text[:1500]
    r = _execute(path, matrix_sha_from(d.text), "--provider", "lmstudio", label=None)
    assert r.code == 0, f"exit {r.code}\n{r.text[:2000]}"
    assert "hybrid_requires_m4" not in r.text
    snaps = run_snapshots()
    assert len(snaps) == 2 and all(s["status"] == "completed" for s in snaps), [(s["status"], s.get("failure_reason")) for s in snaps]
    hyb = [s for s in snaps if s["config_snapshot"]["matrix"]["cell_id"] == "c_hybrid"]
    assert hyb and hyb[0]["config_snapshot"].get("synthetic_remainder_count") == 3
    assert all(s["config_snapshot"].get("llm_provider") == "lmstudio" for s in snaps)
    assert llm.calls, "fake local model never called"
    paid_calls = [x for x in http.calls if "anthropic" in x["url"] or "openai.com" in x["url"] or "openrouter" in x["url"]]
    assert paid_calls == []
    new = ledger_events()[events_before:]
    bad = [e for e in new if e.get("kind") in ("reserve", "commit") or int(e.get("usd_micro") or 0) != 0]
    assert bad == [], f"paid ledger events on the free path: {bad}"
    assert all(e.get("kind") == "exempt_free" for e in new), [e.get("kind") for e in new]


# ---------------------------------------------------------------------------
# T29 — a paid hybrid batch reaches the batch gate before any row; refusal string gone
# ---------------------------------------------------------------------------


def test_T29_paid_hybrid_batch_reaches_gate_before_any_row(monkeypatch, tmp_path):
    fake = _paid_setup(monkeypatch)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_hybrid(remainder_count=5)], replicate_ids=[9101])
    d = _dry(path, "--study-label", LABEL)
    assert d.code == 0, d.text[:1500]
    sha = matrix_sha_from(d.text)
    seen = wrap_batch_gate(monkeypatch, refuse_on_call=1)
    r = _execute(path, sha)
    assert "hybrid_requires_m4" not in r.text, f"execute still emits hybrid_requires_m4:\n{r.text[:800]}"
    assert seen, f"gate_batch_or_refuse never reached (exit {r.code}):\n{r.text[:1200]}"
    assert seen[0] == {"n": 1, "simulation_runs": 0, "experiments": 0}, f"rows existed before the gate: {seen}"
    assert r.code != 0, "a refused batch must stop the runner"
    assert db_count("simulation_runs") == 0 and db_count("experiments") == 0
    assert fake.calls == [] and ledger_events("reserve") == []


def test_T29_no_new_skip_spend_gate_caller(monkeypatch):
    """Guard (passes on main): same queue_simulation_run(skip_spend_gate=...) callers as main."""
    golden = {tuple(x) for x in load_m4_golden("golden_t29_skip_gate_callers.json")["skip_gate_callers"]}
    now = {(c["file"], c["function"]) for c in skip_gate_callers()}
    assert now == golden, f"skip_spend_gate callers changed: added {sorted(now - golden)}, removed {sorted(golden - now)}"


# ---------------------------------------------------------------------------
# T33 — dry-run of the prereg-shaped example with remainder_count 5 on the hybrid cell
# ---------------------------------------------------------------------------


def test_T33_prereg_example_with_remainder_5_dry_run_totals(monkeypatch, tmp_path):
    golden = load_m4_golden("golden_t33_dry_run.json")
    assert abs(golden["total_usd"] - 230.4009) <= 0.0001  # main dry-run, pinned at generation
    g_rows = {(c, int(rep)): est for c, rep, est in golden["rows"]}
    assert all(abs(v - 5.8696) <= 0.0001 for (c, _), v in g_rows.items() if c == "rq2_hybrid_check")
    path = prereg_copy(tmp_path, hybrid_remainder=5)
    attempts = block_non_loopback_sockets(monkeypatch)
    ledger = tmp_path / "t33_ledger.sqlite"
    r = matrix_cli(str(path), "--dry-run", "--fx", "1.28", "--ledger", str(ledger))
    assert r.code in (0, 2), f"exit {r.code}\n{r.text[:2000]}"
    assert attempts == [], attempts
    rows = dry_rows(r.out)
    assert len(rows) == 58, f"{len(rows)} rows"
    assert has_number(r.out, 234.0441), f"total_usd 234.0441 not printed (got {total_usd_from(r.out)})"
    assert has_number(r.out, 468.0882), f"matrix_reserve_usd 468.0882 not printed (got {reserve_usd_from(r.out)})"
    now = {(c, rep): est for c, rep, est in rows}
    hyb = {k: v for k, v in now.items() if k[0] == "rq2_hybrid_check"}
    assert len(hyb) == 2 and all(abs(v - 7.6912) <= 0.0001 for v in hyb.values()), hyb
    others = {k: v for k, v in now.items() if k[0] != "rq2_hybrid_check"}
    changed = {k: (g_rows.get(k), v) for k, v in others.items() if g_rows.get(k) is None or abs(g_rows[k] - v) > 0.00005}
    assert len(others) == 56 and changed == {}, f"non-hybrid rows changed vs main: {changed}"


# ---------------------------------------------------------------------------
# T34 — the repo's own example (as edited by the builder) validates for a study label
# ---------------------------------------------------------------------------


def test_T34_repo_example_matrix_expands_with_zero_errors_for_study_label(monkeypatch):
    doc = yaml.safe_load(PREREG_MATRIX_YAML.read_text(encoding="utf-8"))
    hyb_cells = [c for c in doc["cells"] if c.get("sampling_strategy") == HYBRID]
    assert [c["cell_id"] for c in hyb_cells] == ["rq2_hybrid_check"]
    assert hyb_cells[0].get("remainder_count") == 5, (
        f"docs/examples/m_sampling_matrix_prereg_shaped.yaml rq2_hybrid_check carries remainder_count="
        f"{hyb_cells[0].get('remainder_count')!r} (spec §8 / M4-T34: 5)"
    )
    runs, errors = _expand(PREREG_MATRIX_YAML, LABEL)
    assert errors == [], errors
    assert len(runs) == 58
    for r in runs:
        if get(r, "cell_id") == "rq2_hybrid_check":
            assert get(r, "remainder_count") == 5 and int(get(r, "agent_limit")) == 24, (get(r, "remainder_count"), get(r, "agent_limit"))
