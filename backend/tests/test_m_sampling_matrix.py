"""M-SAMPLING spec §7 M1–M12: study run matrix (``scripts/run_study_matrix.py`` + ``senna_backend.study_matrix``).

The CLI runs in process through its ``main()`` (root conftest isolation applies; the in-process
call is what lets sockets be blocked and the fake transport be installed). Paid paths use the real
``llm_complete`` over ``test_m5_support.FakeHTTP`` with the sentinel key; M11 patches ``llm_complete``.
Ledger: the per-test temp ledger from the root conftest (FX pinned 1.28), plus a test label.
Synthetic cases only. Expected to fail until the builder PR lands.

Assumption to adapt if the builder differs (name difference, not behaviour): the matrix file is
the CLI's positional argument (``matrix_args``).
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import socket
from pathlib import Path

import pytest

from test_m5_support import FakeHTTP, install_http
from test_m_sampling_support import (  # noqa: F401
    DEFAULT_INVARIANTS,
    LABEL,
    NET_PAIRS_19,
    OPENAI_PROFILE,
    REPLICATE_IDS,
    SONNET_PROFILE,
    add_scenario,
    agent_ids_of,
    api_client,
    consume_cap,
    db_count,
    draws_in,
    first_attr,
    get,
    has_number,
    install_fake,
    ledger_counts,
    ledger_events,
    make_mapping,
    matrix_cli,
    matrix_sha_from,
    ms_env,
    network_csv,
    paid_env,
    personas_of,
    prereg_cells,
    register_label,
    run_snapshots,
    setup_case,
    spend_cli_ok,
    study_matrix_module,
    write_matrix,
)

MATRIX_FIELDS = {
    "matrix_id",
    "matrix_sha256",
    "cell_id",
    "replicate_id",
    "run_arm",
    "sampling_strategy",
    "inclusion_size",
    "prompt_variant_id",
    "total_rounds",
    "horizon_rule",
    "tenure_draw_id",
    "activity_windows_sha256",
    "model_profile_id",
}


def matrix_args(path: Path) -> list[str]:
    return [str(path)]


def _small_case(c, tmp_path, sid="msamp_mx_s", n=4, horizon=15, prefix="mxs_"):
    return setup_case(c, tmp_path, sid, n=n, horizon=horizon, prefix=prefix)


def _reps(replicates):
    return replicates if isinstance(replicates, str) else list(replicates)


def _census(cell_id="c_census", case="case_s", replicates=(0,), **kw):
    return {"cell_id": cell_id, "case": case, "run_arm": "simulation", "sampling_strategy": "full_census", "replicates": _reps(replicates), **kw}


def _incl(cell_id="c_random", case="case_s", replicates=(0,), size=2, strategy="random_inclusion", **kw):
    return {
        "cell_id": cell_id, "case": case, "run_arm": "simulation", "sampling_strategy": strategy,
        "inclusion_size": size, "replicates": _reps(replicates), **kw,
    }


def _nothing_ran(before_ledger) -> None:
    assert db_count("simulation_runs") == 0, "a run was created"
    assert db_count("experiments") == 0, "an experiment was created"
    assert ledger_counts() == before_ledger, "ledger written"


def _paid_setup(monkeypatch) -> FakeHTTP:
    paid_env(monkeypatch)
    register_label(LABEL)
    return install_http(monkeypatch)


def _dry(path, *extra):
    return matrix_cli(*matrix_args(path), "--dry-run", *extra)


def _execute(path, sha, *extra, label=LABEL):
    a = [*matrix_args(path), "--execute"]
    if label:
        a += ["--study-label", label]
    if sha:
        a += ["--confirm-matrix-sha256", sha]
    return matrix_cli(*a, *extra)


def _expected_preflight(c, case, cell, replicate_id) -> float:
    arm = cell["run_arm"]
    body = {
        "scenario_id": case["scenario_id"],
        "total_rounds": case["horizon"],
        "agent_limit": len(case["_mapping"]["personas"]),
        "random_seed": replicate_id,
        "model_profile_id": SONNET_PROFILE,
        "llm_provider": "anthropic",
        "run_arm": arm,
        "likert_self_report_enabled": arm == "simulation",
        "importance_scoring_enabled": False,
        "weighted_retrieval_enabled": False,
        "reflection_enabled": False,
        "turn_order_policy": "hierarchical",
        "visibility_policy": "network_bounded",
        "simulation_mode": "full_round_robin",
        "network_csv": Path(case["network_csv_path"]).read_text(encoding="utf-8"),
    }
    r = c.post("/simulations/preflight", json=body)
    assert r.status_code == 200, r.text[:400]
    return float(r.json()["preflight"]["estimated_cost_usd"])


# ---------------------------------------------------------------------------
# M1 — validation errors: each reported, nothing runs
# ---------------------------------------------------------------------------

# Each entry: (regex matching the runner's descriptive error, naming the offending cell/field; mutation).
# Cell ids such as ``bad_horizon`` are only labels — the runner names cells by index (``cells[i]``).
M1_CASES = {
    "horizon_ne_case": (
        r"cells\[\d+\] total_rounds must equal case horizon",
        lambda m: m["cells"].append(_census("bad_horizon", total_rounds=10)),
    ),
    "convergence_not_null": (
        r"invariants\.convergence_threshold must be null",
        lambda m: m["invariants"].update(convergence_threshold=0.05),
    ),
    "invariant_override": (
        r"cells\[\d+\] overrides invariant turn_order_policy",
        lambda m: m["cells"].append(_census("bad_override", turn_order_policy="round_robin")),
    ),
    "deny_listed_replicate": (
        r"replicate_id 42 is deny-listed",
        lambda m: m.__setitem__("replicate_ids", [9101, 42]),
    ),
    "duplicate_replicate": (
        r"duplicate replicate_id 9199",
        lambda m: m.__setitem__("replicate_ids", [9101, 9199, 9199]),
    ),
    "paraphrase_on_non_census": (
        r"cells\[\d+\] paraphrase requires full_census",
        lambda m: m["cells"].append(_incl("bad_para", prompt_variant_id="p1")),
    ),
    "inclusion_on_single_author": (
        r"cells\[\d+\] inclusion strategy requires simulation arm",
        lambda m: m["cells"].append(_incl("bad_sa_incl", run_arm="single_author_baseline")),
    ),
}


def _m1_doc(tmp_path, case):
    return {
        "cases": {"case_s": case},
        "cells": [_census("ok_census")],
        "replicate_ids": [9101],
        "invariants": dict(DEFAULT_INVARIANTS),
    }


@pytest.mark.parametrize("kind", sorted(M1_CASES))
def test_M1_validation_error_reported_and_nothing_runs(monkeypatch, tmp_path, kind):
    _paid_setup(monkeypatch)
    pattern, mutate = M1_CASES[kind]
    with api_client() as c:
        case = _small_case(c, tmp_path)
    doc = _m1_doc(tmp_path, case)
    mutate(doc)
    path = write_matrix(tmp_path, **doc)
    before = ledger_counts()
    r = _dry(path)
    assert r.code == 1, f"{kind}: exit {r.code} (want 1 = validation error)\n{r.text[:1500]}"
    assert re.search(pattern, r.text), f"{kind}: error does not match {pattern!r}\n{r.text[:1500]}"
    rx = _execute(path, "0" * 64)
    assert rx.code != 0, f"{kind}: execute accepted an invalid matrix"
    _nothing_ran(before)


def test_M1_all_errors_listed_together(monkeypatch, tmp_path):
    _paid_setup(monkeypatch)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    doc = _m1_doc(tmp_path, case)
    for _, mutate in M1_CASES.values():
        mutate(doc)
    doc["replicate_ids"] = [9101, 42, 9199, 9199]
    path = write_matrix(tmp_path, **doc)
    before = ledger_counts()
    r = _dry(path)
    assert r.code == 1, r.text[:1500]
    missing = [pat for pat, _ in M1_CASES.values() if not re.search(pat, r.text)]
    assert not missing, f"not every validation error is listed; missing {missing}\n{r.text[:2000]}"
    _nothing_ran(before)


def test_M1_non_study_horizon_refused_for_study_labelled_execute(monkeypatch, tmp_path):
    _paid_setup(monkeypatch)
    with api_client() as c:
        case = _small_case(c, tmp_path, horizon=12)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census()], replicate_ids=[9101])
    before = ledger_counts()
    r = _execute(path, "0" * 64)
    assert r.code != 0, r.text[:1000]
    assert "15" in r.text and "20" in r.text or "horizon" in r.text.lower(), r.text[:1000]
    _nothing_ran(before)


# ---------------------------------------------------------------------------
# M2 — expansion count for the pre-reg-shaped synthetic matrix
# ---------------------------------------------------------------------------


def test_M2_prereg_shaped_matrix_expands_to_52_anthropic_runs_plus_unpriced_openai(monkeypatch, tmp_path):
    _paid_setup(monkeypatch)
    with api_client() as c:
        case_a = setup_case(c, tmp_path, "msamp_case_a", n=9, horizon=15, prefix="ca_")
        case_b = setup_case(c, tmp_path, "msamp_case_b", n=19, horizon=20, prefix="cb_")
    path = write_matrix(tmp_path, cases={"case_a": case_a, "case_b": case_b}, cells=prereg_cells())
    before = ledger_counts()

    sm = study_matrix_module()
    load = first_attr(sm, ("load_matrix", "load_matrix_file", "load"))
    expand = first_attr(sm, ("expand_matrix", "expand_runs", "expand"))
    # Public API: expand_matrix(doc, *, repo_root=None, sqlite_path=None) -> (runs, errors).
    # Fixture scenarios live in the test app DB (SQLITE_PATH, set by ms_env).
    res = expand(load(path), sqlite_path=os.environ["SQLITE_PATH"])
    if isinstance(res, tuple) and len(res) == 2 and isinstance(res[1], list):
        runs, errors = list(res[0]), res[1]
        assert not errors, f"pre-reg-shaped matrix failed validation: {errors}"
    else:
        runs = list(res)
    openai = [r for r in runs if str(get(r, "cell_id")).startswith("rq2_openai")]
    anthropic = [r for r in runs if r not in openai]
    assert len(anthropic) == 52, f"{len(anthropic)} Anthropic runs (want 52)"
    assert len(openai) == 6
    per_cell: dict[str, int] = {}
    for r in anthropic:
        per_cell[get(r, "cell_id")] = per_cell.get(get(r, "cell_id"), 0) + 1
    assert per_cell == {
        "rq1_census": 6, "rq1_single_author": 6, "rq2_census": 6, "rq2_single_author": 6,
        "rq2_hybrid_check": 2, "rq2_role_stratified": 6, "rq2_network_priority": 6, "rq2_random_inclusion": 6,
        "rq1_paraphrase_p1": 2, "rq1_paraphrase_p2": 2, "rq2_paraphrase_p1": 2, "rq2_paraphrase_p2": 2,
    }, per_cell
    for r in anthropic:
        assert int(get(r, "replicate_id")) in REPLICATE_IDS
        want_h = 15 if str(get(r, "cell_id")).startswith("rq1") else 20
        assert int(get(r, "total_rounds")) == want_h, (get(r, "cell_id"), get(r, "total_rounds"))

    res = _dry(path)
    assert res.code in (0, 2), f"dry run exit {res.code}\n{res.text[:2000]}"
    assert "unpriced" in res.text.lower(), "OpenAI cells not reported as unpriced"
    for cid in ("rq2_openai_census", "rq2_openai_single_author"):
        assert cid in res.text
    assert re.search(r"\b52\b", res.text), "dry run does not show the 52-run total"
    assert ledger_counts() == before and db_count("simulation_runs") == 0


# ---------------------------------------------------------------------------
# M4 — dry run writes nothing to the ledger and opens no socket
# ---------------------------------------------------------------------------


def test_M4_dry_run_no_ledger_writes_no_network(monkeypatch, tmp_path):
    _paid_setup(monkeypatch)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census(replicates=(0, 1)), _incl(replicates=(0, 1))])
    attempts: list = []
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def _is_loopback(address) -> bool:
        # Only literal loopback IPs pass (Windows Proactor self-pipe / socketpair
        # connects to 127.0.0.1 or ::1 on an ephemeral port). Hostnames, provider
        # IPs and any non-loopback address are blocked.
        if not isinstance(address, tuple) or not address:
            return False
        try:
            return ipaddress.ip_address(str(address[0]).split("%", 1)[0]).is_loopback
        except ValueError:
            return False

    def _blocked_connect(self, address, *a, **k):
        if _is_loopback(address):
            return real_connect(self, address, *a, **k)
        attempts.append(address)
        raise OSError(f"socket connect blocked in test: {address}")

    def _blocked_connect_ex(self, address, *a, **k):
        if _is_loopback(address):
            return real_connect_ex(self, address, *a, **k)
        attempts.append(address)
        raise OSError(f"socket connect blocked in test: {address}")

    monkeypatch.setattr(socket.socket, "connect", _blocked_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked_connect_ex)
    before = ledger_counts()
    events_before = len(ledger_events())
    r = _dry(path, "--study-label", LABEL)
    assert r.code in (0, 2), f"exit {r.code}\n{r.text[:1500]}"
    assert attempts == [], f"dry run opened sockets: {attempts}"
    assert ledger_counts() == before and len(ledger_events()) == events_before
    assert db_count("simulation_runs") == 0


# ---------------------------------------------------------------------------
# M5 — dry-run totals, SGD at the ledger FX, reserve = 2 x estimate, FX required
# ---------------------------------------------------------------------------


def test_M5_dry_run_totals_sgd_and_reserve(monkeypatch, tmp_path):
    _paid_setup(monkeypatch)
    spend_cli_ok("set-fx", "--rate", "1.37", "--note", "msamp distinct pin")  # not the 1.28 default
    with api_client() as c:
        case = _small_case(c, tmp_path)
        cells = [
            _census(replicates=(0, 1)),
            {"cell_id": "c_sa", "case": "case_s", "run_arm": "single_author_baseline", "sampling_strategy": "full_census", "replicates": [0]},
        ]
        expected = [_expected_preflight(c, case, cells[0], 9101), _expected_preflight(c, case, cells[0], 9102), _expected_preflight(c, case, cells[1], 9101)]
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=cells, replicate_ids=[9101, 9102])
    r = _dry(path, "--study-label", LABEL)
    assert r.code == 0, f"exit {r.code}\n{r.text[:2000]}"
    total = sum(expected)
    assert has_number(r.text, total), f"USD total {total:.4f} not printed\n{r.text[:2000]}"
    assert has_number(r.text, total * 1.37), f"SGD total {total * 1.37:.4f} (fx 1.37) not printed\n{r.text[:2000]}"
    assert has_number(r.text, 2 * total), f"reserve {2 * total:.4f} (margin 1.00) not printed\n{r.text[:2000]}"
    assert "1.37" in r.text, "dry run does not show the ledger's pinned FX (1.37)"


def test_M5_dry_run_refuses_clearly_without_pinned_fx(monkeypatch, tmp_path):
    _paid_setup(monkeypatch)
    fresh = str(tmp_path / "fresh_ledger.sqlite")
    monkeypatch.setenv("SENNA_SPEND_LEDGER_PATH", fresh)
    spend_cli_ok("--ledger", fresh, "init")
    register_label(LABEL)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census()], replicate_ids=[9101])
    before = ledger_counts(fresh)
    r = _dry(path, "--study-label", LABEL)
    assert r.code != 0, r.text[:1000]
    assert "fx" in r.text.lower(), f"refusal does not mention FX:\n{r.text[:1000]}"
    assert ledger_counts(fresh) == before


# ---------------------------------------------------------------------------
# M3 — every executed run carries a complete config_snapshot.matrix block
# ---------------------------------------------------------------------------


def _dry_sha(path, *extra) -> str:
    r = _dry(path, "--study-label", LABEL, *extra)
    assert r.code == 0, f"dry run exit {r.code}\n{r.text[:2000]}"
    return matrix_sha_from(r.text)


def test_M3_executed_runs_have_complete_matrix_block(monkeypatch, tmp_path):
    _paid_setup(monkeypatch)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census(), _incl()], replicate_ids=[9101])
    sha = _dry_sha(path)
    r = _execute(path, sha)
    assert r.code == 0, f"execute exit {r.code}\n{r.text[:2000]}"
    snaps = run_snapshots()
    assert len(snaps) == 2, len(snaps)
    by_cell = {}
    for row in snaps:
        assert row["status"] == "completed", row.get("failure_reason")
        m = row["config_snapshot"].get("matrix")
        assert isinstance(m, dict), f"config_snapshot.matrix missing; keys={sorted(row['config_snapshot'])}"
        assert MATRIX_FIELDS <= set(m), f"missing matrix fields {sorted(MATRIX_FIELDS - set(m))}"
        by_cell[m["cell_id"]] = (m, row)
    assert set(by_cell) == {"c_census", "c_random"}
    for cid, (m, row) in by_cell.items():
        snap = row["config_snapshot"]
        assert m["matrix_id"] == "msamp-test-matrix-v1"
        assert m["matrix_sha256"] == sha
        assert m["replicate_id"] == 9101 and snap.get("random_seed") == 9101
        assert m["run_arm"] == "simulation"
        assert m["total_rounds"] == 15 == snap.get("total_rounds")
        assert m["horizon_rule"] == "fixed"
        assert m["tenure_draw_id"] == "synthetic-draw-001"
        assert re.fullmatch(r"[0-9a-f]{64}", str(m["activity_windows_sha256"]))
        assert m["model_profile_id"] == SONNET_PROFILE == snap.get("model_profile_id")
        assert m["prompt_variant_id"] == "primary"
        assert snap.get("study_label") == LABEL
    assert by_cell["c_census"][0]["sampling_strategy"] == "full_census"
    assert by_cell["c_random"][0]["sampling_strategy"] == "random_inclusion"
    assert by_cell["c_random"][0]["inclusion_size"] == 2


# ---------------------------------------------------------------------------
# M6 / M7 — execute refusals (nothing runs)
# ---------------------------------------------------------------------------


def test_M6_execute_refuses_when_whole_matrix_reserve_exceeds_remaining(monkeypatch, tmp_path):
    fake = _paid_setup(monkeypatch)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census(replicates=(0, 1))], replicate_ids=[9101, 9102])
    sha = _dry_sha(path)
    consume_cap(leave_usd=0.5, label=LABEL)
    before = ledger_counts()
    r = _execute(path, sha)
    assert r.code != 0, r.text[:1500]
    assert "cap" in r.text.lower() or "refused" in r.text.lower(), r.text[:1500]
    assert fake.calls == []
    assert db_count("simulation_runs") == 0 and db_count("experiments") == 0
    assert ledger_events("reserve") == []
    assert ledger_counts()[0] == before[0]


@pytest.mark.parametrize("env_default_label", [False, True])
def test_M7_execute_without_study_label_refused(monkeypatch, tmp_path, env_default_label):
    fake = _paid_setup(monkeypatch)
    if not env_default_label:
        monkeypatch.delenv("SENNA_STUDY_LABEL", raising=False)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census()], replicate_ids=[9101])
    sha = _dry_sha(path)
    before = ledger_counts()
    r = _execute(path, sha, label=None)
    assert r.code != 0, r.text[:1500]
    assert fake.calls == [] and db_count("simulation_runs") == 0
    assert ledger_events("reserve") == [] and ledger_counts()[0] == before[0]


def test_M7_execute_with_wrong_matrix_sha_refused(monkeypatch, tmp_path):
    fake = _paid_setup(monkeypatch)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census()], replicate_ids=[9101])
    sha = _dry_sha(path)
    wrong = hashlib.sha256(b"not the matrix").hexdigest()
    assert wrong != sha
    r = _execute(path, wrong)
    assert r.code != 0, r.text[:1500]
    assert fake.calls == [] and db_count("simulation_runs") == 0 and ledger_events("reserve") == []
    r2 = _execute(path, None)  # no confirmation at all
    assert r2.code != 0 and db_count("simulation_runs") == 0


# ---------------------------------------------------------------------------
# M8 — batches <= 16, each reserved; a refused later batch stops the runner
# ---------------------------------------------------------------------------


def _wrap_batch_gate(monkeypatch, refuse_on_call: int | None = None) -> list[int]:
    import senna_backend.api.experiments as exp_mod
    import senna_backend.spend as spend_pkg
    import senna_backend.spend.guard as guard_mod
    from senna_backend.spend.errors import SpendGuardRefused, SpendReason

    real = guard_mod.gate_batch_or_refuse
    sizes: list[int] = []

    def wrapper(*a, **k):
        specs = k.get("run_specs") if "run_specs" in k else (a[0] if a else [])
        sizes.append(len(list(specs)))
        if refuse_on_call is not None and len(sizes) == refuse_on_call:
            raise SpendGuardRefused.from_verdict({"verdict": "refused"}, [SpendReason("cap_exceeded", "test: second batch refused")])
        return real(*a, **k)

    for mod in (guard_mod, exp_mod, spend_pkg):
        if hasattr(mod, "gate_batch_or_refuse"):
            monkeypatch.setattr(mod, "gate_batch_or_refuse", wrapper)
    return sizes


def test_M8_batches_at_most_16_runs_each_reserved(monkeypatch, tmp_path):
    _paid_setup(monkeypatch)
    sizes = _wrap_batch_gate(monkeypatch)
    ids = list(range(9101, 9118))  # 17 replicate IDs -> 17 runs in one case
    with api_client() as c:
        case = _small_case(c, tmp_path, n=2, prefix="mx2_")
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census(replicates="all")], replicate_ids=ids)
    sha = _dry_sha(path)
    r = _execute(path, sha)
    assert r.code == 0, f"exit {r.code}\n{r.text[:2000]}"
    assert sizes and max(sizes) <= 16 and sum(sizes) == 17 and len(sizes) >= 2, sizes
    reserved = {e["simulation_id"] for e in ledger_events("reserve")}
    snaps = run_snapshots()
    assert len(snaps) == 17 and {s["id"] for s in snaps} <= reserved


def test_M8_refused_second_batch_keeps_first_and_stops(monkeypatch, tmp_path):
    _paid_setup(monkeypatch)
    sizes = _wrap_batch_gate(monkeypatch, refuse_on_call=2)
    with api_client() as c:
        case_s = _small_case(c, tmp_path, "msamp_mx_s", n=3, prefix="mxa_")
        case_t = _small_case(c, tmp_path, "msamp_mx_t", n=3, prefix="mxb_")
    path = write_matrix(
        tmp_path,
        cases={"case_s": case_s, "case_t": case_t},
        cells=[_census("c_s", case="case_s"), _census("c_t", case="case_t")],
        replicate_ids=[9101],
    )
    sha = _dry_sha(path)
    r = _execute(path, sha)
    assert r.code != 0, f"runner did not stop on a refused batch\n{r.text[:2000]}"
    assert len(sizes) == 2, f"runner did not stop after the refused batch: gate calls {sizes}"
    snaps = run_snapshots()
    assert len(snaps) == 1 and snaps[0]["status"] == "completed", [(s["id"], s["status"]) for s in snaps]
    assert snaps[0]["config_snapshot"]["matrix"]["cell_id"] in ("c_s", "c_t")


# ---------------------------------------------------------------------------
# M9 — --skip-completed
# ---------------------------------------------------------------------------


def test_M9_skip_completed_resumes_without_rerunning(monkeypatch, tmp_path):
    fake = _paid_setup(monkeypatch)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census(replicates=(0, 1))], replicate_ids=[9101, 9102])
    sha = _dry_sha(path)
    assert _execute(path, sha).code == 0
    rows, reserves, calls = db_count("simulation_runs"), len(ledger_events("reserve")), len(fake.calls)
    assert rows == 2
    r = _execute(path, sha, "--skip-completed")
    assert r.code == 0, r.text[:1500]
    assert db_count("simulation_runs") == rows and len(ledger_events("reserve")) == reserves and len(fake.calls) == calls


# ---------------------------------------------------------------------------
# M10 — hybrid cells costed in dry run, executed through the batch gate (post-M4, spec M4 §5.7 / M4-T29)
# ---------------------------------------------------------------------------


def test_M10_hybrid_cell_costed_then_executes_through_gate(monkeypatch, tmp_path):
    fake = _paid_setup(monkeypatch)
    sizes = _wrap_batch_gate(monkeypatch)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    cells = [{"cell_id": "c_hybrid", "case": "case_s", "run_arm": "simulation", "sampling_strategy": "hybrid_core_remainder", "remainder_count": 5, "replicates": [0]}]
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=cells, replicate_ids=[9101])
    d = _dry(path, "--study-label", LABEL)
    assert d.code in (0, 2), d.text[:1500]
    assert "c_hybrid" in d.text
    sha = matrix_sha_from(d.text)
    r = _execute(path, sha)
    assert "hybrid_requires_m4" not in r.text, r.text[:1500]
    assert r.code == 0, f"execute exit {r.code}\n{r.text[:1500]}"
    assert sizes == [1], f"hybrid batch did not go through gate_batch_or_refuse once: {sizes}"
    snaps = run_snapshots()
    assert len(snaps) == 1 and snaps[0]["status"] == "completed", [(s["status"], s.get("failure_reason")) for s in snaps]
    assert snaps[0]["config_snapshot"]["matrix"]["cell_id"] == "c_hybrid"
    assert snaps[0]["config_snapshot"].get("synthetic_remainder_count") == 5
    assert fake.calls, "paid hybrid run made no (fake) HTTP call"
    assert {s["id"] for s in snaps} <= {e["simulation_id"] for e in ledger_events("reserve")}, "hybrid run not reserved"


# ---------------------------------------------------------------------------
# M11 — --provider lmstudio end to end: zero ledger events, zero paid calls
# ---------------------------------------------------------------------------


def test_M11_provider_lmstudio_end_to_end_free(monkeypatch, tmp_path):
    http = install_http(monkeypatch)  # records any wire call that slips past the patched llm_complete
    llm = install_fake(monkeypatch)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census(), _incl()], replicate_ids=[9101])
    events_before = len(ledger_events())
    d = _dry(path, "--provider", "lmstudio")
    assert d.code == 0, d.text[:1500]
    sha = matrix_sha_from(d.text)
    r = _execute(path, sha, "--provider", "lmstudio", label=None)
    assert r.code == 0, f"exit {r.code}\n{r.text[:2000]}"
    snaps = run_snapshots()
    assert len(snaps) == 2 and all(s["status"] == "completed" for s in snaps)
    for s in snaps:
        assert s["config_snapshot"].get("llm_provider") == "lmstudio"
    assert llm.calls, "fake local model never called"
    assert [x for x in http.calls if "anthropic" in x["url"] or "openai.com" in x["url"] or "openrouter" in x["url"]] == []
    # Spec line 219 (clarified 4 Dec 2026): the existing M5 guard logs free runs as exempt_free at
    # usd_micro=0; anything else (other kind, or non-zero usd_micro) is a failure.
    new_events = ledger_events()[events_before:]
    unexpected = [e for e in new_events if e.get("kind") != "exempt_free" or int(e.get("usd_micro") or 0) != 0]
    assert unexpected == [], f"non-exempt_free or non-zero ledger events written on the free path: {unexpected}"


def test_M11_provider_lmstudio_refuses_a_study_label(monkeypatch, tmp_path):
    install_fake(monkeypatch)
    register_label(LABEL)
    with api_client() as c:
        case = _small_case(c, tmp_path)
    path = write_matrix(tmp_path, cases={"case_s": case}, cells=[_census()], replicate_ids=[9101])
    d = _dry(path, "--provider", "lmstudio")
    sha = matrix_sha_from(d.text)
    r = _execute(path, sha, "--provider", "lmstudio", label=LABEL)
    assert r.code != 0, r.text[:1000]
    assert db_count("simulation_runs") == 0


# ---------------------------------------------------------------------------
# M12 — draw audit file
# ---------------------------------------------------------------------------


def test_M12_draws_file_lists_every_inclusion_draw_and_is_byte_stable(monkeypatch, tmp_path):
    _paid_setup(monkeypatch)
    with api_client() as c:
        case_b = setup_case(c, tmp_path, "msamp_case_b", n=19, horizon=20, prefix="cb_")
    cells = [
        _incl("c_rs", case="case_b", replicates=(0, 1), size=10, strategy="role_stratified_inclusion"),
        _incl("c_np", case="case_b", replicates=(0, 1), size=10, strategy="network_priority"),
        _incl("c_ri", case="case_b", replicates=(0, 1), size=10, strategy="random_inclusion"),
        _census("c_census", case="case_b", replicates=(0,)),
    ]
    path = write_matrix(tmp_path, cases={"case_b": case_b}, cells=cells, replicate_ids=[9101, 9102])
    out1, out2 = tmp_path / "draws1.json", tmp_path / "draws2.json"
    r1 = _dry(path, "--draws", str(out1))
    r2 = _dry(path, "--draws", str(out2))
    assert r1.code in (0, 2) and r2.code in (0, 2), r1.text[:1500]
    assert out1.is_file(), "--draws file not written"
    assert out1.read_bytes() == out2.read_bytes(), "draw audit file is not byte-identical across runs"
    draws = draws_in(json.loads(out1.read_text(encoding="utf-8")))
    assert len(draws) == 6, f"{len(draws)} draws listed (want 6 = 3 inclusion cells x 2 replicates)"
    for d in draws:
        assert len(d["included_agent_ids"]) == 10
    try:
        from senna_backend.simulation.inclusion_sampling import draw_inclusion
    except ModuleNotFoundError as e:
        pytest.fail(f"feature absent: inclusion_sampling ({e})")
    mapping = case_b["_mapping"]
    ids = agent_ids_of(mapping)
    pure = {
        draw_inclusion(
            strategy="random_inclusion", personas=personas_of(mapping), pool_agent_ids=ids,
            inclusion_size=10, replicate_id=rid,
        ).draw_sha256
        for rid in (9101, 9102)
    }
    assert pure <= {d["draw_sha256"] for d in draws}, "matrix random draws differ from draw_inclusion for the same replicate IDs"
