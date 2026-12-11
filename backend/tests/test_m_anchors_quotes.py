"""M-anchors quotations in the source extract (H7): spec v3 §7 T18."""

from __future__ import annotations

from test_m_anchors_support import (
    CURLY_CLOSE,
    CURLY_OPEN,
    SRC_KEY,
    Case,
    V,
    W,
    assert_clean,
    assert_violation,
    check,
    entry,
    patch_demographics_off,
)


def test_T18_quote_absent_from_extract(tmp_path):
    c = Case()
    c.extract_lines = [ln for ln in c.extract_lines if "careful first step" not in ln]
    assert_violation(check(tmp_path, c), "H7", "quote_not_in_source", "actor_00")


def test_T18_verbatim_name_absent(tmp_path):
    c = Case()
    c.p("actor_01")["name"] = "Corin Marrowby"
    assert_violation(check(tmp_path, c), "H7", "verbatim_not_in_source", "actor_01", "name")


def test_T18_verbatim_field_absent(tmp_path):
    c = Case()
    c.fields("actor_01")["identity.subject"] = entry("verbatim", "Table 1")
    assert_violation(check(tmp_path, c), "H7", "verbatim_not_in_source", "actor_01", "identity.subject")


def test_T18_present_despite_hyphen_curly_quote_and_case(tmp_path):
    c = Case()
    c.extract_text = (
        "Synthetic extract for tests only (fictional source src_a).\n"
        "Page 3. AVERY QUILLON led the planning team. bryn tolliver mentored one year group.\n"
        f"Page 5. Avery Quillon called the trial {CURLY_OPEN}A care-\nful first step toward Shared Planning{CURLY_CLOSE}.\n"
        f"Page 8. Bryn Tolliver said: {CURLY_OPEN}I doubt that EXTRA meetings will lighten the marking load.{CURLY_CLOSE}\n"
    )
    r = check(tmp_path, c)
    assert V(r.report, "H7") == [], r.summary()
    assert_clean(r)


def test_T18_default_mode_without_extract_warns(tmp_path):
    r = check(tmp_path, Case(), source=False)
    assert r.code == 0 and r.report.get("passed") is True, r.summary()
    assert W(r.report, "H7", "source_text_not_checked"), r.summary()


def test_T18_freeze_without_extract_fails(tmp_path, monkeypatch):
    patch_demographics_off(monkeypatch)
    r = check(tmp_path, Case(), freeze=True, source=False)
    assert_violation(r, "H7", "source_text_missing")


def test_T18_paraphrase_only_source_needs_no_extract(tmp_path, monkeypatch):
    patch_demographics_off(monkeypatch)
    c = Case()
    c.sidecar["sources"]["src_b"] = {"reference": "Synthetic, B. (2002). A second fictional source. Synthetic Notes, 2(1), 1–10.", "pages": [1, 10]}
    c.fields("actor_00")["style_cues"] = entry("paraphrase", "p. 4", source="src_b")
    c.fields("actor_01")["role_level"] = entry("inferred_from_table", "Table 1", source="src_b")
    r = check(tmp_path, c, freeze=True)  # --source-text only for src_a
    assert V(r.report, "H7", "source_text_missing") == [], r.summary()
    assert r.code == 0 and r.report.get("passed") is True and V(r.report) == [] and W(r.report) == [], r.summary()
