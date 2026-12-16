"""M-anchors ties to runtime behaviour: spec v3 §7 T35 (initial_state), T36 (synthetic demographics)."""

from __future__ import annotations

import dataclasses
import inspect
import re

import pytest

from test_m_anchors_support import (
    CLI_PATH,
    Case,
    V,
    W,
    assert_clean,
    assert_violation,
    check,
    check_fixture_fn,
    gate,
    entry,
)

NEUTRAL = {"support_level": 0.5, "resistance_level": 0.35, "workload_stress": 0.45, "belief_posture": "neutral"}


# ---------------------------------------------------------------------------
# T35
# ---------------------------------------------------------------------------


def test_T35_absent_initial_state_passes(tmp_path):
    assert "initial_state" not in Case().p("actor_00")
    assert_clean(check(tmp_path, Case()))


def test_T35_neutral_initial_state_without_entry_passes(tmp_path):
    c = Case()
    c.p("actor_00")["initial_state"] = dict(NEUTRAL)
    assert_clean(check(tmp_path, c))


CASES = {
    "support_level": ("support_level", 0.8),
    "belief_posture": ("belief_posture", "hopeful"),
    "extra_key": ("mood", "calm"),
}


@pytest.mark.parametrize("case", list(CASES))
def test_T35_non_neutral_uncited(tmp_path, case):
    key, value = CASES[case]
    c = Case()
    c.p("actor_00")["initial_state"] = {**NEUTRAL, key: value}
    assert_violation(check(tmp_path, c), "H3", "initial_state_uncited", "actor_00", f"initial_state.{key}")


@pytest.mark.parametrize("case", list(CASES))
def test_T35_non_neutral_cited_passes(tmp_path, case):
    key, value = CASES[case]
    c = Case()
    c.p("actor_00")["initial_state"] = {**NEUTRAL, key: value}
    c.fields("actor_00")[f"initial_state.{key}"] = entry("paraphrase", "p. 5")
    assert_clean(check(tmp_path, c))


def test_T35_neutral_constant_matches_orchestrator():
    from senna_backend.simulation import orchestrator

    g = gate()
    assert dict(g.NEUTRAL_INITIAL_STATE) == NEUTRAL
    assert dict(g.NEUTRAL_INITIAL_STATE) == dataclasses.asdict(orchestrator._neutral_initial_state())


# ---------------------------------------------------------------------------
# T36
# ---------------------------------------------------------------------------


def test_T36_default_warning(tmp_path):
    r = check(tmp_path, Case())
    ws = W(r.report, "H0", "synthetic_demographics_injected")
    assert r.code == 0 and len(ws) == 1 and ws[0].get("persona_id") is None, r.summary()


def test_T36_freeze_violation(tmp_path):
    r = check(tmp_path, Case(), freeze=True)
    hits = assert_violation(r, "H0", "synthetic_demographics_injected", None)
    assert len(hits) == 1


def test_T36_constant_tied_to_runtime():
    from senna_backend.simulation import orchestrator

    injects = any(
        (d := orchestrator._build_demographics(role_level=r, idx=i)).get("age") is not None or d.get("sex") != "unspecified"
        for r in range(1, 7)
        for i in range(0, 3)
    )
    assert gate().RUNTIME_INJECTS_SYNTHETIC_DEMOGRAPHICS is injects


def test_T36_no_switch_off():
    params = set(inspect.signature(check_fixture_fn()).parameters)
    assert params == {
        "fixture_path", "provenance_path", "source_texts", "contamination_list", "network_csv", "roster_csv", "population_csv", "freeze",
    }, sorted(params)
    if not CLI_PATH.is_file():
        pytest.fail("M-anchors module not built: CLI missing")
    flags = set(re.findall(r"""add_argument\(\s*["'](--?[\w-]+)""", CLI_PATH.read_text(encoding="utf-8")))
    suspicious = sorted(f for f in flags if re.search(r"demograph|synthetic|skip|allow|override|no-|ignore|disable", f))
    assert not suspicious, suspicious
