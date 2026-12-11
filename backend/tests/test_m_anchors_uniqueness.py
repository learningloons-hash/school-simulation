"""M-anchors uniqueness: spec v3 §7 T9–T15, T31, T32."""

from __future__ import annotations

import pytest

from test_m_anchors_support import (
    ANY,
    CURLY_CLOSE,
    CURLY_OPEN,
    SRC_KEY,
    STYLE_TEMPLATE,
    Case,
    V,
    W,
    assert_clean,
    assert_violation,
    check,
    dump_yaml,
    entry,
    gate,
    patch_demographics_off,
    validate_mapping,
)


def pair_hits(report, check_id: str, code: str, a: str, b: str) -> list[dict]:
    """Pair findings are reported once per unordered pair with persona_id < other_persona_id."""
    lo, hi = sorted((a, b))
    return [v for v in V(report, check_id, code) if v.get("persona_id") == lo and v.get("other_persona_id") == hi]


# ---------------------------------------------------------------------------
# T9: shared quotation, normalisation variants
# ---------------------------------------------------------------------------

QUOTE_VARIANTS = {
    "case": "A CAREFUL First Step toward shared PLANNING",
    "whitespace": "a careful   first step\ttoward  shared planning",
    "curly_quotes": f"{CURLY_OPEN}a careful first step toward shared planning{CURLY_CLOSE}",
    "hyphen_linebreak": "a care-\nful first step toward shared planning",
}


@pytest.mark.parametrize("variant", list(QUOTE_VARIANTS))
def test_T9_quote_shared(tmp_path, variant):
    c = Case()
    c.set_field("actor_01", "attitudes.echo", "Repeats that the plan is a careful first step toward shared planning.", "paraphrase", "p. 8")
    c.prov("actor_01")["anchors"].append(
        {"id": "b3", "type": "quotation", "field": "attitudes.echo", "quote": QUOTE_VARIANTS[variant], "cite": {"source": SRC_KEY, "loc": "p. 8"}}
    )
    r = check(tmp_path, c)
    assert pair_hits(r.report, "H4", "quote_shared", "actor_00", "actor_01"), r.summary()
    assert r.code == 1


# ---------------------------------------------------------------------------
# T10: shared bio-fact value, same and different fact_key
# ---------------------------------------------------------------------------


def _second_fact(c: Case, value: str, fact_key: str, field_text: str) -> None:
    c.set_field("actor_01", "personal_history.before", field_text, "paraphrase", "p. 8")
    c.prov("actor_01")["anchors"].append(
        {"id": "b4", "type": "bio_fact", "field": "personal_history.before", "fact_key": fact_key, "value": value, "cite": {"source": SRC_KEY, "loc": "p. 8"}}
    )


@pytest.mark.parametrize("fact_key", ["joined_from", "earlier_post"], ids=["same_key", "different_key"])
@pytest.mark.parametrize("value", ["A Rural District  Office", "a rural district office"], ids=["case_ws", "exact"])
def test_T10_fact_shared(tmp_path, fact_key, value):
    c = Case()
    _second_fact(c, value, fact_key, "Worked in A Rural District  Office for a decade.")
    r = check(tmp_path, c)
    assert pair_hits(r.report, "H4", "fact_shared", "actor_00", "actor_01"), r.summary()
    assert r.code == 1


def test_T10_different_values_pass(tmp_path):
    c = Case()
    _second_fact(c, "an upland district office", "joined_from", "Worked in an upland district office for a decade.")
    assert_clean(check(tmp_path, c))


# ---------------------------------------------------------------------------
# T11: shared 8-word runs
# ---------------------------------------------------------------------------

RUN8 = "plans every lesson around the shared staff calendar"  # 8 words


def test_T11_eight_word_run_shared(tmp_path):
    assert len(RUN8.split()) == 8
    c = Case()
    c.set_field("actor_00", "attitudes.habit", f"In practice she {RUN8} each week.", "paraphrase", "p. 5")
    c.set_field("actor_01", "beliefs.habit", f"He also {RUN8} when possible.", "paraphrase", "p. 8")
    r = check(tmp_path, c)
    assert pair_hits(r.report, "H4", "text_run_shared", "actor_00", "actor_01"), r.summary()
    assert r.code == 1


def test_T11_seven_word_run_passes(tmp_path):
    c = Case()
    c.set_field("actor_00", "attitudes.habit", "In practice she plans every lesson around the shared staff timetable each week.", "paraphrase", "p. 5")
    c.set_field("actor_01", "beliefs.habit", "He also plans every lesson around the shared staff diary when possible.", "paraphrase", "p. 8")
    r = check(tmp_path, c)
    assert V(r.report, "H4", "text_run_shared") == [], r.summary()
    assert_clean(r)


def test_T11_run_split_across_two_fields_is_not_a_match(tmp_path):
    c = Case()
    c.set_field("actor_00", "attitudes.habit_a", "Mostly she plans every lesson around", "paraphrase", "p. 5")
    c.set_field("actor_00", "attitudes.habit_b", "the shared staff calendar each week.", "paraphrase", "p. 5")
    c.set_field("actor_01", "beliefs.habit", f"He also {RUN8} when possible.", "paraphrase", "p. 8")
    r = check(tmp_path, c)
    assert V(r.report, "H4", "text_run_shared") == [], r.summary()
    assert_clean(r)


def test_T11_run_split_across_list_items_is_not_a_match(tmp_path):
    c = Case()
    c.set_field("actor_00", "attitudes.habits", ["Mostly she plans every lesson around", "the shared staff calendar each week."], "paraphrase", "p. 5")
    c.set_field("actor_01", "beliefs.habit", f"He also {RUN8} when possible.", "paraphrase", "p. 8")
    r = check(tmp_path, c)
    assert V(r.report, "H4", "text_run_shared") == [], r.summary()
    assert_clean(r)


def test_T11_constant_and_report(tmp_path):
    assert gate().H4_RUN_WORDS == 8
    r = check(tmp_path, Case())
    assert r.report.get("h4_run_words") == 8


# ---------------------------------------------------------------------------
# T12: identical whole sections
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("section", ["attitudes", "beliefs", "psychological_profile", "implementation_profile"])
def test_T12_section_identical(tmp_path, section):
    c = Case()
    a, b = c.add_individual(3), c.add_individual(4)
    for pid in (a, b):
        if section == "attitudes":
            c.p(pid)["attitudes"] = {}
            c.fields(pid).pop("attitudes.view")
            c.prov(pid)["anchors"] = [x for x in c.prov(pid)["anchors"] if x["field"] != "attitudes.view"]
        c.set_field(pid, f"{section}.tone", "Mild and even.", "paraphrase", "p. 10")
    assert validate_mapping(c.fixture)[0] == []
    r = check(tmp_path, c)
    hits = pair_hits(r.report, "H4", "section_identical", a, b)
    assert hits, r.summary()
    assert any(str(h.get("field_path", "")).startswith(section) for h in hits), r.summary()


def test_T12_both_sections_empty_pass(tmp_path):
    c = Case()
    for pid in ("actor_00", "actor_01"):
        c.p(pid)["psychological_profile"] = {}
        c.p(pid)["implementation_profile"] = {}
    r = check(tmp_path, c)
    assert V(r.report, "H4", "section_identical") == [], r.summary()
    assert_clean(r)


# ---------------------------------------------------------------------------
# T13: shared_by_design
# ---------------------------------------------------------------------------

ROLE_TEXT = "Takes part in the weekly planning meeting for all staff members."  # 11 words


def _shared_role_text(c: Case, pids: list[str]) -> None:
    for pid in pids:
        c.set_field(pid, "identity.role_text", ROLE_TEXT, "paraphrase", "p. 7")
    c.sidecar["shared_by_design"] = [
        {"id": "sbd1", "personas": list(pids), "field": "identity.role_text", "cite": {"source": SRC_KEY, "loc": "p. 7"}}
    ]


def test_T13_shared_by_design_role_class_exempt(tmp_path):
    c = Case()
    c.add_role_class(3)
    _shared_role_text(c, ["actor_02", "actor_03"])
    r = check(tmp_path, c)
    assert_clean(r)
    sbd = r.report.get("shared_by_design")
    assert isinstance(sbd, list) and sbd, r.report.get("shared_by_design")
    e = sbd[0]
    assert e.get("entry_id") == "sbd1" and sorted(e.get("persona_ids") or []) == ["actor_02", "actor_03"]
    assert e.get("field_path") == "identity.role_text"


def test_T13_shared_by_design_with_individual_not_exempt(tmp_path):
    c = Case()
    _shared_role_text(c, ["actor_00", "actor_02"])
    r = check(tmp_path, c)
    assert_violation(r, "H4", "shared_by_design_individual")
    assert pair_hits(r.report, "H4", "text_run_shared", "actor_00", "actor_02"), r.summary()


def test_T13_shared_by_design_never_exempts_quote(tmp_path):
    c = Case()
    c.add_role_class(3)
    _shared_role_text(c, ["actor_02", "actor_03"])
    for pid in ("actor_02", "actor_03"):
        c.prov(pid)["anchors"] = [
            {"id": f"r{pid[-1]}", "type": "quotation", "field": "identity.role_text", "quote": "the weekly planning meeting", "cite": {"source": SRC_KEY, "loc": "p. 7"}}
        ]
    c.add_extract("Page 7. Staff attend the weekly planning meeting.")
    r = check(tmp_path, c)
    assert pair_hits(r.report, "H4", "quote_shared", "actor_02", "actor_03"), r.summary()
    assert r.code == 1


def test_T13_shared_frozen_template_is_not_a_run(tmp_path):
    assert len(STYLE_TEMPLATE.split()) >= 8
    c = Case()
    c.add_role_class(3)
    r = check(tmp_path, c)
    assert V(r.report, "H4", "text_run_shared") == [], r.summary()
    assert_clean(r)


# ---------------------------------------------------------------------------
# T14: short labels / numbers / < 8-word strings never trigger H4(c)
# ---------------------------------------------------------------------------


def test_T14_short_shared_values_do_not_trigger_runs(tmp_path):
    c = Case()
    short = "Calm, concise and careful in meetings."
    for pid in ("actor_00", "actor_01"):
        c.p(pid)["style_cues"] = short
        c.set_field(pid, "attitudes.tone", "concise", "paraphrase", "p. 5")
        c.set_field(pid, "beliefs.level", 3, "paraphrase", "p. 5")
        c.set_field(pid, "psychological_profile.trait", "concise", "paraphrase", "p. 5")
        c.set_field(pid, "attitudes.motto", "Fewer meetings and clearer notes for all.", "paraphrase", "p. 5")
    c.set_field("actor_00", "psychological_profile.pace", "quick", "paraphrase", "p. 5")
    c.set_field("actor_01", "psychological_profile.pace", "slow", "paraphrase", "p. 5")
    r = check(tmp_path, c)
    assert V(r.report, "H4", "text_run_shared") == [], r.summary()
    assert_clean(r)


# ---------------------------------------------------------------------------
# T15: YAML aliases
# ---------------------------------------------------------------------------

ALIAS_ID_DEF = "__T15_IDENTITY_ALIAS__"
ALIAS_IS_DEF = "__T15_STATE_ANCHOR__"
ALIAS_IS_REF = "__T15_STATE_ALIAS__"


def test_T15_identity_aliased_by_three_of_five(tmp_path):
    c = Case()
    ids = [c.add_individual(3), c.add_individual(4)]
    trio = ["actor_01", *ids]
    for pid in trio:
        c.p(pid)["identity"] = ALIAS_ID_DEF
        c.fields(pid).pop("identity.subject", None)
        c.fields(pid)["identity.subject"] = entry("paraphrase", "p. 3")
    # actor_01's bio-fact anchor lived in identity.subject; keep it valid against the shared text.
    c.prov("actor_01")["anchors"][1]["value"] = "an invented geography course"
    text = dump_yaml(c.fixture)
    text = text.replace(
        "scenario_id: m_anchors_case\n",
        "scenario_id: m_anchors_case\nx_shared_identity: &shared_identity {subject: Teaches an invented geography course.}\n",
        1,
    )
    assert text.count(f"identity: {ALIAS_ID_DEF}") == 3
    text = text.replace(f"identity: {ALIAS_ID_DEF}", "identity: *shared_identity")
    c.fixture_text = text
    import yaml as _y

    loaded = _y.safe_load(text)
    assert validate_mapping(loaded)[0] == []
    assert sum(1 for p in loaded["personas"] if p.get("identity") == {"subject": "Teaches an invented geography course."}) == 3
    r = check(tmp_path, c)
    for pid in trio:
        assert V(r.report, "H5", "alias_identity", pid), (pid, r.summary())
    for i, a in enumerate(trio):
        for b in trio[i + 1:]:
            assert pair_hits(r.report, "H4", "section_identical", a, b), (a, b, r.summary())
    assert r.code == 1


NEUTRAL = {"support_level": 0.5, "resistance_level": 0.35, "workload_stress": 0.45, "belief_posture": "neutral"}


def _initial_state_alias_case() -> Case:
    c = Case()
    c.p("actor_00")["initial_state"] = ALIAS_IS_DEF
    c.p("actor_01")["initial_state"] = ALIAS_IS_REF
    text = dump_yaml(c.fixture)
    assert text.count(ALIAS_IS_DEF) == 1 and text.count(ALIAS_IS_REF) == 1
    text = text.replace(
        ALIAS_IS_DEF,
        "&neutral_state {support_level: 0.5, resistance_level: 0.35, workload_stress: 0.45, belief_posture: neutral}",
    ).replace(ALIAS_IS_REF, "*neutral_state")
    c.fixture_text = text
    import yaml as _y

    loaded = _y.safe_load(text)
    assert validate_mapping(loaded)[0] == []
    assert loaded["personas"][1]["initial_state"] == NEUTRAL
    return c


def test_T15_initial_state_alias_default_is_one_warning(tmp_path):
    r = check(tmp_path, _initial_state_alias_case())
    assert r.code == 0 and r.report.get("passed") is True, r.summary()
    alias = W(r.report, "H5", "alias_other")
    assert len(alias) == 1, r.summary()
    assert alias[0].get("persona_id") == "actor_01", r.summary()


def test_T15_initial_state_alias_freeze_is_violation(tmp_path, monkeypatch):
    patch_demographics_off(monkeypatch)
    r = check(tmp_path, _initial_state_alias_case(), freeze=True)
    assert r.code == 1, r.summary()
    assert V(r.report, "H5", "alias_other"), r.summary()


# ---------------------------------------------------------------------------
# T31: anchors really occur in their field (B1)
# ---------------------------------------------------------------------------


def test_T31_quote_not_in_field(tmp_path):
    c = Case()
    c.prov("actor_00")["anchors"][0]["quote"] = "a bold leap toward shared planning"
    c.add_extract("Page 6. Avery Quillon once called it a bold leap toward shared planning.")
    r = check(tmp_path, c)
    assert_violation(r, "H4", "anchor_not_in_field", "actor_00")


def test_T31_fact_not_in_field(tmp_path):
    c = Case()
    c.prov("actor_00")["anchors"][1]["value"] = "an upland district office"
    assert_violation(check(tmp_path, c), "H4", "anchor_not_in_field", "actor_00")


def test_T31_present_after_normalisation_passes(tmp_path):
    c = Case()
    c.prov("actor_00")["anchors"][0]["quote"] = f"A CAREFUL {CURLY_OPEN}first step{CURLY_CLOSE} toward  shared planning"
    c.prov("actor_00")["anchors"][1]["value"] = "A  Rural District Office"
    r = check(tmp_path, c)
    assert V(r.report, "H4", "anchor_not_in_field") == [], r.summary()
    assert_clean(r)


def _list_leaf(c: Case, value: str) -> None:
    c.p("actor_01")["identity"] = {"subjects": ["an invented geography course", "a fictional history club"]}
    c.fields("actor_01").pop("identity.subject")
    c.fields("actor_01")["identity.subjects"] = entry("inferred_from_table", "Table 1")
    anc = c.prov("actor_01")["anchors"][1]
    anc["field"] = "identity.subjects"
    anc["value"] = value


def test_T31_list_leaf_inside_one_item_passes(tmp_path):
    c = Case()
    _list_leaf(c, "an invented geography course")
    assert_clean(check(tmp_path, c))


def test_T31_list_leaf_across_items_fails(tmp_path):
    c = Case()
    _list_leaf(c, "geography course a fictional history")
    assert_violation(check(tmp_path, c), "H4", "anchor_not_in_field", "actor_01")


@pytest.mark.parametrize("field", ["style_cues", "context.setting"])
def test_T31_anchor_field_outside_anchor_sections(tmp_path, field):
    c = Case()
    quote = "measured warmth" if field == "style_cues" else "an invented secondary school"
    c.prov("actor_00")["anchors"].append({"id": "a9", "type": "quotation", "field": field, "quote": quote, "cite": {"source": SRC_KEY, "loc": "p. 4"}})
    c.add_extract(f"Page 4. It mentions {quote}.")
    assert_violation(check(tmp_path, c), "H0", "provenance_schema_invalid")


# ---------------------------------------------------------------------------
# T32: exact-match check between individuals (B1)
# ---------------------------------------------------------------------------


def test_T32_identity_two_word_value_different_keys(tmp_path):
    c = Case()
    c.set_field("actor_00", "identity.dept", "invented geography", "inferred_from_table", "Table 1")
    c.set_field("actor_01", "identity.team", "invented geography", "inferred_from_table", "Table 1")
    r = check(tmp_path, c)
    assert pair_hits(r.report, "H4", "value_identical", "actor_00", "actor_01"), r.summary()


def test_T32_personal_history_value(tmp_path):
    c = Case()
    c.set_field("actor_00", "personal_history.town", "Elmbridge Vale", "paraphrase", "p. 3")
    c.set_field("actor_01", "personal_history.base", "Elmbridge Vale", "paraphrase", "p. 3")
    r = check(tmp_path, c)
    assert pair_hits(r.report, "H4", "value_identical", "actor_00", "actor_01"), r.summary()


def test_T32_shared_number(tmp_path):
    c = Case()
    c.set_field("actor_00", "personal_history.years", 12, "inferred_from_table", "Table 1")
    c.set_field("actor_01", "personal_history.tenure", 12, "inferred_from_table", "Table 1")
    r = check(tmp_path, c)
    assert pair_hits(r.report, "H4", "value_identical", "actor_00", "actor_01"), r.summary()


def _common_area(c: Case, personas: list[str]) -> None:
    c.set_field("actor_00", "identity.subject_area", "invented geography", "inferred_from_table", "Table 1")
    c.set_field("actor_01", "identity.subject_area", "invented geography", "inferred_from_table", "Table 1")
    c.sidecar["common_attributes"] = [
        {"id": "ca1", "personas": personas, "field": "identity.subject_area", "cite": {"source": SRC_KEY, "loc": "Table 1"}}
    ]


def test_T32_common_attribute_exempts(tmp_path):
    c = Case()
    _common_area(c, ["actor_00", "actor_01"])
    r = check(tmp_path, c)
    assert_clean(r)
    ca = r.report.get("common_attributes")
    assert isinstance(ca, list) and ca, ca
    assert ca[0].get("entry_id") == "ca1" and sorted(ca[0].get("persona_ids") or []) == ["actor_00", "actor_01"]
    assert ca[0].get("field_path") == "identity.subject_area"


def test_T32_common_attribute_holding_anchor(tmp_path):
    c = Case()
    c.set_field("actor_00", "identity.subject", "Teaches an invented geography course.", "inferred_from_table", "Table 1")
    c.sidecar["common_attributes"] = [
        {"id": "ca2", "personas": ["actor_00", "actor_01"], "field": "identity.subject", "cite": {"source": SRC_KEY, "loc": "Table 1"}}
    ]
    assert_violation(check(tmp_path, c), "H4", "anchor_in_common_attribute")


def test_T32_common_attribute_listing_role_class_does_not_exempt(tmp_path):
    c = Case()
    c.set_field("actor_02", "identity.subject_area", "invented geography", "inferred_from_table", "Table 1")
    _common_area(c, ["actor_00", "actor_01", "actor_02"])
    r = check(tmp_path, c)
    assert pair_hits(r.report, "H4", "value_identical", "actor_00", "actor_01"), r.summary()


def test_T32_role_class_pair_short_value_not_value_identical(tmp_path):
    c = Case()
    c.add_role_class(3)
    c.set_field("actor_02", "identity.unit", "invented geography", "paraphrase", "p. 7")
    c.set_field("actor_03", "identity.unit", "invented geography", "paraphrase", "p. 7")
    c.set_field("actor_03", "identity.floor", "second floor", "paraphrase", "p. 7")
    r = check(tmp_path, c)
    assert V(r.report, "H4", "value_identical") == [], r.summary()
