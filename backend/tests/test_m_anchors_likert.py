"""M-anchors Likert anchors (H6): spec v3 §7 T16, T17."""

from __future__ import annotations

import pytest

from test_m_anchors_support import (
    ANY,
    LIKERT_LABELS,
    SRC_KEY,
    Case,
    V,
    W,
    assert_clean,
    assert_violation,
    check,
    gate,
    patch_demographics_off,
    validate_mapping,
)

FIVE = ["one", "two", "three", "four", "five"]


def test_T16_default_construct_missing(tmp_path):
    c = Case()
    del c.fixture["likert_anchor_labels"]["workload_stress"]
    assert_violation(check(tmp_path, c), "H6", "likert_default_missing")


def test_T16_blank_label_invalid_scenario_level(tmp_path):
    # Six entries (so the existing upload validator still accepts the fixture), one blank.
    c = Case()
    c.fixture["likert_anchor_labels"]["support"] = ["firmly against", "against", "  ", "leaning for", "for", "firmly for"]
    assert validate_mapping(c.fixture)[0] == []
    assert_violation(check(tmp_path, c), "H6", "likert_labels_invalid")


def test_T16_five_labels_invalid(tmp_path):
    # Scenario-level 5-label lists are refused by validate_scenario_document (fixture_invalid), so the
    # 5-label construct is written as a persona-level override, which the existing validator does not size-check.
    c = Case()
    c.p("actor_00")["likert_anchor_labels"] = {"support": list(FIVE)}
    assert validate_mapping(c.fixture)[0] == []
    r = check(tmp_path, c)
    assert_violation(r, "H6", "likert_labels_invalid", "actor_00")


@pytest.mark.parametrize(
    "labels",
    [
        ["firmly against", "against", "against", "leaning for", "for", "firmly for"],
        ["firmly against", "Against", "AGAINST", "leaning for", "for", "firmly for"],
    ],
    ids=["exact_duplicate", "case_only_duplicate"],
)
def test_T16_labels_not_distinct(tmp_path, labels):
    c = Case()
    c.fixture["likert_anchor_labels"]["resistance"] = labels
    assert_violation(check(tmp_path, c), "H6", "likert_labels_not_distinct")


def test_T16_extra_construct_uncited(tmp_path):
    c = Case()
    c.fixture["likert_anchor_labels"]["morale"] = list(LIKERT_LABELS)
    assert_violation(check(tmp_path, c), "H6", "likert_extra_uncited")


def test_T16_extra_construct_cited_passes(tmp_path):
    c = Case()
    c.fixture["likert_anchor_labels"]["morale"] = list(LIKERT_LABELS)
    c.sidecar["extra_likert_constructs"] = {"morale": {"source": SRC_KEY, "loc": "p. 12"}}
    assert_clean(check(tmp_path, c))


def test_T16_persona_override_bad_labels(tmp_path):
    c = Case()
    c.p("actor_01")["likert_anchor_labels"] = {"resistance": ["low", "low", "mid", "mid", "high", "high"]}
    r = check(tmp_path, c)
    hits = V(r.report, "H6", ANY, "actor_01")
    assert hits and r.code == 1, r.summary()


@pytest.mark.parametrize("mode", ["false", "absent"])
def test_T16_likert_off_default_mode_warning(tmp_path, mode):
    c = Case()
    if mode == "false":
        c.fixture["likert_self_report_enabled"] = False
    else:
        del c.fixture["likert_self_report_enabled"]
    r = check(tmp_path, c)
    assert r.code == 0 and r.report.get("passed") is True, r.summary()
    assert W(r.report, "H6", "likert_disabled"), r.summary()
    assert V(r.report, "H6") == [] and [w for w in W(r.report, "H6") if w.get("detail_code") != "likert_disabled"] == [], r.summary()


def test_T16_likert_off_freeze_violation(tmp_path, monkeypatch):
    patch_demographics_off(monkeypatch)
    c = Case()
    c.fixture["likert_self_report_enabled"] = False
    r = check(tmp_path, c, freeze=True)
    assert_violation(r, "H6", "likert_disabled")


def test_T17_labels_valid_is_the_m4_helper():
    from senna_backend.simulation import likert

    g = gate()
    assert g._labels_valid is likert._labels_valid
    assert likert._labels_valid(list(FIVE)) is False
    assert g._labels_valid(list(FIVE)) is False
    assert g._labels_valid(list(LIKERT_LABELS)) is True
