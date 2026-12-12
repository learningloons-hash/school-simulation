"""M-anchors provenance and completeness: spec v3 §7 T1–T8, T33, T34, T37, T39, T40, T41 (+ self-checks)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import yaml

from test_m_anchors_support import (
    ANY,
    CURLY_CLOSE,
    CURLY_OPEN,
    EXAMPLES,
    LINEBREAK_HYPHEN_SAMPLE,
    OWN_EXTRACT,
    OWN_FIXTURE,
    OWN_LIST,
    OWN_SIDECAR,
    SRC_KEY,
    STYLE_TEMPLATE,
    Case,
    V,
    W,
    assert_clean,
    assert_violation,
    canonical_sha,
    check,
    entry,
    gate,
    patch_demographics_off,
    run_cli,
    validate_mapping,
)

DEMO_FIXTURE = EXAMPLES / "m_anchors_demo_fixture.yaml"
DEMO_SIDECAR = EXAMPLES / "m_anchors_demo_fixture.provenance.yaml"
DEMO_LIST = EXAMPLES / "m_anchors_demo_contamination.yaml"
DEMO_EXTRACT = EXAMPLES / "m_anchors_demo_source_src_a.txt"


# ---------------------------------------------------------------------------
# Self-checks (must PASS on main): the fixtures are valid under the existing validator
# ---------------------------------------------------------------------------


def test_selfcheck_base_case_validates():
    errors, _warnings = validate_mapping(Case().fixture)
    assert errors == [], errors


def test_selfcheck_generated_personas_validate():
    c = Case()
    c.add_individual(3)
    c.add_individual(4)
    c.add_role_class(5)
    errors, _ = validate_mapping(c.fixture)
    assert errors == [], errors


def test_selfcheck_own_pair_validates_and_matches_sidecar():
    doc = yaml.safe_load(OWN_FIXTURE.read_text(encoding="utf-8"))
    errors, _ = validate_mapping(doc)
    assert errors == [], errors
    side = yaml.safe_load(OWN_SIDECAR.read_text(encoding="utf-8"))
    assert side["fixture"] == OWN_FIXTURE.name
    assert set(side["personas"]) == {p["persona_id"] for p in doc["personas"]}
    lst = yaml.safe_load(OWN_LIST.read_text(encoding="utf-8"))
    assert lst["schema"] == "senna.contamination_list/1"
    assert "Avery Quillon" in OWN_EXTRACT.read_text(encoding="utf-8")


def test_selfcheck_normaliser_samples():
    assert CURLY_OPEN == "“" and CURLY_CLOSE == "”"
    assert "-\n" in LINEBREAK_HYPHEN_SAMPLE
    # The base anchors really sit inside their fields (raw substring, before any normalisation).
    c = Case()
    assert c.prov("actor_00")["anchors"][0]["quote"] in c.p("actor_00")["attitudes"]["view"]
    assert c.prov("actor_00")["anchors"][1]["value"] in c.p("actor_00")["personal_history"]["move"]
    assert c.prov("actor_01")["anchors"][0]["quote"] in c.p("actor_01")["beliefs"]["stance"]
    assert c.prov("actor_01")["anchors"][1]["value"] in c.p("actor_01")["identity"]["subject"]


# ---------------------------------------------------------------------------
# T1: demo set and own pair, default / freeze / freeze with demographics patched off
# ---------------------------------------------------------------------------


def _t1_three_modes(mp: pytest.MonkeyPatch, fixture: Path, sidecar: Path, extract: Path, clist: Path) -> None:
    # Default mode, no extras (report on stdout).
    r = run_cli(["--fixture", str(fixture), "--provenance", str(sidecar)])
    assert r.code == 0, r.summary()
    assert r.report is not None and r.report.get("passed") is True and V(r.report) == [], r.summary()
    # Spec v3 conflict resolved 12 Dec 2026 (orchestrator for Mark Lee): §5.2 H7/H8 and T18/T21 win over
    # T1's "exactly one warning". Without --source-text, H7 warns source_text_not_checked once per cited
    # source needing an extract (one here: SRC_KEY); without a list, H8 warns contamination_scan_skipped once.
    ws = W(r.report)
    assert len(ws) == 3, r.summary()
    assert sorted((w.get("check"), w.get("detail_code")) for w in ws) == [
        ("H0", "synthetic_demographics_injected"),
        ("H7", "source_text_not_checked"),
        ("H8", "contamination_scan_skipped"),
    ], r.summary()
    h0 = [w for w in ws if w.get("check") == "H0"]
    assert h0[0].get("persona_id") is None

    freeze_args = [
        "--fixture", str(fixture), "--provenance", str(sidecar),
        "--source-text", f"{SRC_KEY}={extract}", "--contamination-list", str(clist), "--freeze",
    ]
    r = run_cli(freeze_args)
    assert r.code == 1, r.summary()
    vs = V(r.report)
    assert len(vs) == 1, r.summary()
    assert vs[0].get("check") == "H0" and vs[0].get("detail_code") == "synthetic_demographics_injected", r.summary()
    assert vs[0].get("persona_id") is None
    assert W(r.report) == [], r.summary()

    patch_demographics_off(mp)
    r = run_cli(freeze_args)
    assert r.code == 0, r.summary()
    assert r.report.get("passed") is True and V(r.report) == [] and W(r.report) == [], r.summary()


def test_T1_demo_set_passes(monkeypatch):
    gate()
    missing = [p.name for p in (DEMO_FIXTURE, DEMO_SIDECAR, DEMO_LIST, DEMO_EXTRACT) if not p.is_file()]
    if missing:
        pytest.fail(f"M-anchors module not built: demo set missing {missing}")
    side = yaml.safe_load(DEMO_SIDECAR.read_text(encoding="utf-8"))
    fx = yaml.safe_load(DEMO_FIXTURE.read_text(encoding="utf-8"))
    personas = side.get("personas") or {}
    individuals = [b for b in personas.values() if b.get("kind") == "individual"]
    assert any({a.get("type") for a in (b.get("anchors") or [])} >= {"quotation", "bio_fact"} for b in individuals), (
        "demo set needs an individual with a quotation and a bio_fact anchor"
    )
    assert any(
        b.get("kind") == "role_class" and (b.get("fields") or {}).get("style_cues", {}).get("basis") == "frozen_template"
        for b in personas.values()
    ), "demo set needs a role_class persona on frozen_template"
    assert fx.get("likert_self_report_enabled") is True
    _t1_three_modes(monkeypatch, DEMO_FIXTURE, DEMO_SIDECAR, DEMO_EXTRACT, DEMO_LIST)


def test_T1_own_pair_passes(monkeypatch):
    _t1_three_modes(monkeypatch, OWN_FIXTURE, OWN_SIDECAR, OWN_EXTRACT, OWN_LIST)


def test_T1_base_case_is_clean_in_default_mode(tmp_path):
    r = check(tmp_path, Case())
    assert_clean(r)
    assert [w.get("detail_code") for w in W(r.report)] == ["synthetic_demographics_injected"], r.summary()


# ---------------------------------------------------------------------------
# T2: required fields of an individual
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["role", "name", "style_cues"])
def test_T2_required_field_removed(tmp_path, field):
    c = Case()
    c.drop_field("actor_00", field)
    r = check(tmp_path, c)
    # Mark decision 11 Dec 15:08 SGT: a key that validate_scenario_document already requires
    # (validate.py l. 71), when missing entirely, is H0 fixture_invalid (exit 1), not H1
    # required_missing. Persona/field attribution on the H0 violation is not required.
    assert_violation(r, "H0", "fixture_invalid")


def _actor00_without_attitudes(c: Case) -> None:
    c.p("actor_00").pop("attitudes", None)
    c.fields("actor_00").pop("attitudes.view", None)
    c.prov("actor_00")["anchors"] = [a for a in c.prov("actor_00")["anchors"] if a["field"] != "attitudes.view"]


def test_T2_dispositions_missing(tmp_path):
    c = Case()
    _actor00_without_attitudes(c)
    r = check(tmp_path, c)
    assert_violation(r, "H1", "required_missing", "actor_00", "dispositions")


def test_T2_identity_only_does_not_satisfy_dispositions(tmp_path):
    c = Case()
    _actor00_without_attitudes(c)
    c.set_field("actor_00", "identity.hometown", "Grew up beside an invented canal town.", "paraphrase", "p. 3")
    r = check(tmp_path, c)
    assert_violation(r, "H1", "required_missing", "actor_00", "dispositions")


def test_T2_all_anchors_removed(tmp_path):
    c = Case()
    c.prov("actor_00")["anchors"] = []
    r = check(tmp_path, c)
    assert_violation(r, "H1", "anchor_missing", "actor_00", "anchors")


# ---------------------------------------------------------------------------
# T3: placeholders in a required field
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,code",
    [
        ("TBD", "required_placeholder"),
        ("n/a", "required_placeholder"),
        ("   ", "required_empty"),
        ("…", "required_placeholder"),
        ("...", "required_placeholder"),
    ],
    ids=["TBD", "n_a", "whitespace", "ellipsis_char", "three_dots"],
)
def test_T3_placeholder_in_required_field(tmp_path, value, code):
    c = Case()
    c.p("actor_00")["style_cues"] = value
    r = check(tmp_path, c)
    assert_violation(r, "H1", code, "actor_00", "style_cues")


def test_T3_placeholder_role(tmp_path):
    c = Case()
    c.p("actor_01")["role"] = "TBD"
    r = check(tmp_path, c)
    assert_violation(r, "H1", "required_placeholder", "actor_01", "role")


# ---------------------------------------------------------------------------
# T4: uncited content
# ---------------------------------------------------------------------------


def test_T4_filled_field_without_entry(tmp_path):
    c = Case()
    c.set_field("actor_01", "attitudes.view", "Thinks the new rota is fair to part-time staff.", basis=None)
    r = check(tmp_path, c)
    assert_violation(r, "H3", "uncited_content", "actor_01", "attitudes.view")


def test_T4_empty_non_required_field_without_entry_passes(tmp_path):
    c = Case()
    c.set_field("actor_01", "attitudes.view", "", basis=None)
    assert_clean(check(tmp_path, c))


def test_T4_empty_required_field_fails_h1(tmp_path):
    c = Case()
    c.p("actor_00")["style_cues"] = ""
    c.fields("actor_00").pop("style_cues")
    r = check(tmp_path, c)
    hits = V(r.report, "H1", ANY, "actor_00", "style_cues")
    assert hits and r.code == 1, r.summary()


# ---------------------------------------------------------------------------
# T5: citation grammar and range
# ---------------------------------------------------------------------------


def test_T5_four_distinct_h2_codes(tmp_path):
    c = Case()
    c.fields("actor_00")["style_cues"] = entry("paraphrase", "somewhere")
    c.fields("actor_00")["role"] = entry("paraphrase", "p. 3", source="src_zz")
    c.fields("actor_01")["style_cues"] = entry("paraphrase", "p. 99")
    c.fields("actor_01")["role_level"] = entry("verbatim", "Table 1")
    r = check(tmp_path, c)
    assert_violation(r, "H2", "loc_grammar", "actor_00", "style_cues")
    assert_violation(r, "H2", "source_unknown", "actor_00", "role")
    assert_violation(r, "H2", "page_out_of_range", "actor_01", "style_cues")
    assert_violation(r, "H2", "basis_not_allowed", "actor_01", "role_level")


@pytest.mark.parametrize("loc", ["p. 3", "pp. 5–6", "pp. 5-6", "Table 2", "Figure 1", "Method section"])
def test_T5_accepted_locators(tmp_path, loc):
    c = Case()
    c.fields("actor_00")["style_cues"] = entry("paraphrase", loc)
    r = check(tmp_path, c)
    assert V(r.report, "H2", ANY, "actor_00", "style_cues") == [], r.summary()
    assert_clean(r)


@pytest.mark.parametrize("loc", ["pp. 6–5", "p.3", "section", "§ Method", "§"])
def test_T5_rejected_locators(tmp_path, loc):
    c = Case()
    c.fields("actor_00")["style_cues"] = entry("paraphrase", loc)
    r = check(tmp_path, c)
    assert_violation(r, "H2", "loc_grammar", "actor_00", "style_cues")


# ---------------------------------------------------------------------------
# T6: basis table (§5.1)
# ---------------------------------------------------------------------------


def test_T6_frozen_draw_on_window_fields_accepted(tmp_path):
    c = Case()
    p = c.p("actor_00")
    p["active_from_round"], p["active_until_round"], p["window_basis"] = 1, 2, "frozen tenure draw"
    for f in ("active_from_round", "active_until_round", "window_basis"):
        c.fields("actor_00")[f] = {"basis": "frozen_draw"}
    assert_clean(check(tmp_path, c))


def test_T6_frozen_draw_on_identity_rejected(tmp_path):
    c = Case()
    c.fields("actor_01")["identity.subject"] = {"basis": "frozen_draw"}
    assert_violation(check(tmp_path, c), "H2", "basis_not_allowed", "actor_01", "identity.subject")


def test_T6_scenario_construct_on_role_class_name_accepted(tmp_path):
    c = Case()
    assert c.fields("actor_02")["name"] == {"basis": "scenario_construct"}
    r = check(tmp_path, c)
    assert V(r.report, ANY, ANY, "actor_02", "name") == [], r.summary()
    assert_clean(r)


@pytest.mark.parametrize(
    "pid,field",
    [("actor_00", "name"), ("actor_00", "role_level"), ("actor_02", "role_level"), ("actor_00", "style_cues"), ("actor_02", "style_cues")],
)
def test_T6_scenario_construct_rejected(tmp_path, pid, field):
    c = Case()
    c.fields(pid)[field] = {"basis": "scenario_construct"}
    assert_violation(check(tmp_path, c), "H2", "basis_not_allowed", pid, field)


def test_T6_verbatim_individual_name_and_inferred_role_level_accepted(tmp_path):
    c = Case()
    assert c.fields("actor_00")["name"]["basis"] == "verbatim"
    assert c.fields("actor_00")["role_level"]["basis"] == "inferred_from_table"
    assert_clean(check(tmp_path, c))


def test_T6_paraphrase_on_individual_name_rejected(tmp_path):
    c = Case()
    c.fields("actor_00")["name"] = entry("paraphrase", "p. 3")
    assert_violation(check(tmp_path, c), "H2", "basis_not_allowed", "actor_00", "name")


def test_T6_paraphrase_on_role_class_name_rejected(tmp_path):
    # §5.1: a role-class name with any basis other than scenario_construct is role_class_named.
    c = Case()
    c.fields("actor_02")["name"] = entry("paraphrase", "p. 7")
    assert_violation(check(tmp_path, c), "H1", "role_class_named", "actor_02", "name")


def test_T6_frozen_template_on_role_class_accepted_and_on_individual_rejected(tmp_path):
    c = Case()
    assert c.fields("actor_02")["style_cues"] == {"basis": "frozen_template"}
    assert_clean(check(tmp_path, c))
    c2 = Case()
    c2.p("actor_00")["style_cues"] = STYLE_TEMPLATE
    c2.fields("actor_00")["style_cues"] = {"basis": "frozen_template"}
    assert_violation(check(tmp_path, c2), "H2", "basis_not_allowed", "actor_00", "style_cues")


@pytest.mark.parametrize("basis", ["verbatim", "paraphrase"])
def test_T6_entry_without_cite(tmp_path, basis):
    c = Case()
    c.fields("actor_00")["style_cues"] = {"basis": basis}
    if basis == "verbatim":
        c.add_extract("Speaks with measured warmth and asks direct questions.")
    assert_violation(check(tmp_path, c), "H2", "cite_missing", "actor_00", "style_cues")


# ---------------------------------------------------------------------------
# T7: H0 consistency
# ---------------------------------------------------------------------------


def test_T7_sidecar_persona_not_in_fixture(tmp_path):
    c = Case()
    c.sidecar["personas"]["actor_09"] = {"kind": "role_class", "fields": {"role": entry("paraphrase", "p. 7")}}
    assert_violation(check(tmp_path, c), "H0", "persona_set_mismatch")


def test_T7_fixture_persona_not_in_sidecar(tmp_path):
    c = Case()
    c.add_role_class(3)
    del c.sidecar["personas"]["actor_03"]
    assert_violation(check(tmp_path, c), "H0", "persona_set_mismatch")


def test_T7_field_path_missing(tmp_path):
    c = Case()
    c.fields("actor_00")["identity.nonexistent"] = entry("paraphrase", "p. 3")
    assert_violation(check(tmp_path, c), "H0", "field_path_missing", "actor_00")


def test_T7_fixture_name_mismatch(tmp_path):
    c = Case()
    c.sidecar["fixture"] = "some_other_fixture.yaml"
    assert_violation(check(tmp_path, c), "H0", "provenance_fixture_mismatch")


def test_T7_persona_without_kind(tmp_path):
    c = Case()
    del c.prov("actor_02")["kind"]
    assert_violation(check(tmp_path, c), "H0", "provenance_schema_invalid")


# ---------------------------------------------------------------------------
# T8: kinds and dispositions; windows
# ---------------------------------------------------------------------------


def test_T8_role_class_without_dispositions_passes(tmp_path):
    r = check(tmp_path, Case())
    assert V(r.report, ANY, ANY, "actor_02") == [], r.summary()
    assert_clean(r)


def test_T8_same_persona_typed_individual_fails(tmp_path):
    c = Case()
    c.prov("actor_02")["kind"] = "individual"
    assert_violation(check(tmp_path, c), "H1", "required_missing", "actor_02", "dispositions")


def _declared(c: Case) -> None:
    _actor00_without_attitudes(c)
    c.prov("actor_00")["dispositions_not_in_source"] = {"cite": {"source": SRC_KEY, "loc": "p. 9"}}


def test_T8_declaration_with_empty_dispositions_passes(tmp_path):
    c = Case()
    _declared(c)
    r = check(tmp_path, c)
    assert_clean(r)
    assert r.report.get("dispositions_not_in_source") == ["actor_00"], r.report.get("dispositions_not_in_source")


def test_T8_declaration_plus_attitudes_conflicts(tmp_path):
    c = Case()
    _declared(c)
    c.set_field("actor_00", "attitudes.tone", "Generally upbeat about the change.", "paraphrase", "p. 5")
    assert_violation(check(tmp_path, c), "H1", "dispositions_declaration_conflict", "actor_00")


def test_T8_declaration_on_role_class_is_schema_error(tmp_path):
    c = Case()
    c.prov("actor_02")["dispositions_not_in_source"] = {"cite": {"source": SRC_KEY, "loc": "p. 9"}}
    assert_violation(check(tmp_path, c), "H0", "provenance_schema_invalid")


@pytest.mark.parametrize("pid", ["actor_00", "actor_02"])
def test_T8_window_without_window_basis(tmp_path, pid):
    c = Case()
    p = c.p(pid)
    p["active_from_round"], p["active_until_round"] = 1, 1
    for f in ("active_from_round", "active_until_round"):
        c.fields(pid)[f] = {"basis": "frozen_draw"}
    r = check(tmp_path, c)
    hits = V(r.report, "H1", ANY, pid, "window_basis")
    assert hits and r.code == 1, r.summary()


# ---------------------------------------------------------------------------
# T33: kinds are constrained and signed (B2)
# ---------------------------------------------------------------------------


def test_T33_role_class_with_verbatim_name(tmp_path):
    c = Case()
    c.fields("actor_02")["name"] = entry("verbatim", "p. 7")
    c.add_extract("Page 7. A Staff Member spoke.")
    assert_violation(check(tmp_path, c), "H1", "role_class_named", "actor_02", "name")


def test_T33_role_class_name_not_role_label(tmp_path):
    c = Case()
    c.p("actor_02")["name"] = "Morwen Ashdale"
    assert_violation(check(tmp_path, c), "H1", "role_class_name_not_role_label", "actor_02", "name")


@pytest.mark.parametrize("name", ["Staff Member", "Staff Member 3"])
def test_T33_role_label_names_pass(tmp_path, name):
    c = Case()
    c.p("actor_02")["name"] = name
    assert_clean(check(tmp_path, c))


@pytest.mark.parametrize("section", ["attitudes", "beliefs", "psychological_profile"])
def test_T33_role_class_dispositions(tmp_path, section):
    c = Case()
    c.set_field("actor_02", f"{section}.tone", "Quietly sceptical of new rotas.", "paraphrase", "p. 7")
    r = check(tmp_path, c)
    hits = V(r.report, "H1", "role_class_dispositions", "actor_02")
    assert hits and r.code == 1, r.summary()


def test_T33_v2_failure_shape_fails(tmp_path):
    """Every persona typed role_class, empty identity/attitude/belief fields, shared role text,
    names that are published-looking personal names (the v2 empty-persona shape)."""
    c = Case()
    names = ["Avery Quillon", "Bryn Tolliver", "Corin Marrowby", "Dallow Pellam"]
    shared = "Takes part in the weekly planning meeting for all teaching staff."
    personas = []
    side = {}
    for i, nm in enumerate(names):
        pid = f"actor_{i:02d}"
        personas.append(
            {"persona_id": pid, "role": "Teacher", "name": nm, "role_level": 3, "style_cues": STYLE_TEMPLATE,
             "identity": {"role_text": shared}, "attitudes": {}, "beliefs": {}}
        )
        side[pid] = {
            "kind": "role_class",
            "fields": {
                "role": entry("paraphrase", "p. 7"),
                "name": {"basis": "scenario_construct"},
                "role_level": entry("inferred_from_table", "Table 1"),
                "style_cues": {"basis": "frozen_template"},
                "identity.role_text": entry("paraphrase", "p. 7"),
            },
        }
    c.fixture["personas"] = personas
    c.sidecar["personas"] = side
    c.sidecar["shared_by_design"] = [
        {"id": "sbd1", "personas": list(side), "field": "identity.role_text", "cite": {"source": SRC_KEY, "loc": "p. 7"}}
    ]
    r = check(tmp_path, c)
    assert r.code == 1 and r.report.get("passed") is False, r.summary()
    for pid in side:
        got = {v.get("detail_code") for v in V(r.report, "H1", ANY, pid)}
        assert got & {"role_class_named", "role_class_name_not_role_label"}, (pid, r.summary())


def test_T33_report_persona_kinds(tmp_path):
    r = check(tmp_path, Case())
    kinds = {"actor_00": "individual", "actor_01": "individual", "actor_02": "role_class"}
    assert r.report.get("persona_kinds") == kinds, r.report.get("persona_kinds")
    assert r.report.get("kind_counts") == {"individual": 2, "role_class": 1}, r.report.get("kind_counts")
    assert r.report.get("persona_kinds_sha256") in canonical_sha(kinds)


# ---------------------------------------------------------------------------
# T34: role-class style template (B3)
# ---------------------------------------------------------------------------


def test_T34_template_match_passes_after_normalisation(tmp_path):
    c = Case()
    c.p("actor_02")["style_cues"] = "SPEAKS briefly,  and stays with the agreed agenda"
    r = check(tmp_path, c)
    assert_clean(r)
    assert r.report.get("style_template_sha256") == hashlib.sha256(STYLE_TEMPLATE.encode("utf-8")).hexdigest()


def test_T34_template_mismatch(tmp_path):
    c = Case()
    c.p("actor_02")["style_cues"] = "Speaks at length and often changes the agenda."
    assert_violation(check(tmp_path, c), "H1", "style_template_mismatch", "actor_02", "style_cues")


def test_T34_frozen_template_without_template(tmp_path):
    c = Case()
    del c.sidecar["role_class_style_template"]
    assert_violation(check(tmp_path, c), "H0", "provenance_schema_invalid")


def test_T34_style_template_sha_null_without_template(tmp_path):
    c = Case()
    del c.sidecar["role_class_style_template"]
    c.fields("actor_02")["style_cues"] = entry("paraphrase", "p. 7")
    r = check(tmp_path, c)
    assert_clean(r)
    assert "style_template_sha256" in r.report and r.report["style_template_sha256"] is None


# ---------------------------------------------------------------------------
# T37: absence_reason (B6)
# ---------------------------------------------------------------------------


def test_T37_absence_reason_uncited(tmp_path):
    c = Case()
    c.p("actor_00")["absence_reason"] = "On an invented study leave this term."
    assert_violation(check(tmp_path, c), "H3", "uncited_content", "actor_00", "absence_reason")


@pytest.mark.parametrize("basis", ["scenario_construct", "frozen_draw"])
def test_T37_absence_reason_bad_basis(tmp_path, basis):
    c = Case()
    c.p("actor_00")["absence_reason"] = "On an invented study leave this term."
    c.fields("actor_00")["absence_reason"] = {"basis": basis}
    assert_violation(check(tmp_path, c), "H2", "basis_not_allowed", "actor_00", "absence_reason")


def test_T37_absence_reason_cited_passes(tmp_path):
    c = Case()
    c.set_field("actor_00", "absence_reason", "On an invented study leave this term.", "paraphrase", "p. 12")
    assert_clean(check(tmp_path, c))


def test_T37_empty_absence_reason_passes(tmp_path):
    c = Case()
    c.p("actor_00")["absence_reason"] = ""
    assert_clean(check(tmp_path, c))


# ---------------------------------------------------------------------------
# T39: placeholders (nit 7)
# ---------------------------------------------------------------------------

PLACEHOLDERS = ["-", "none", "null", "?", "xxx", "[redacted]", "Lorem ipsum dolor"]


@pytest.mark.parametrize("value", PLACEHOLDERS)
def test_T39_placeholder_in_non_required_leaf(tmp_path, value):
    c = Case()
    c.set_field("actor_01", "identity.hometown", value, "paraphrase", "p. 3")
    assert_violation(check(tmp_path, c), "H3", "placeholder_content", "actor_01", "identity.hometown")


@pytest.mark.parametrize("value", PLACEHOLDERS)
def test_T39_placeholder_in_required_field(tmp_path, value):
    c = Case()
    c.p("actor_00")["style_cues"] = value
    assert_violation(check(tmp_path, c), "H1", "required_placeholder", "actor_00", "style_cues")


def test_T39_none_inside_sentence_passes(tmp_path):
    c = Case()
    c.set_field("actor_01", "identity.hometown", "Has none of the usual planning duties this term.", "paraphrase", "p. 3")
    assert_clean(check(tmp_path, c))


# ---------------------------------------------------------------------------
# T40: groups (nit 5)
# ---------------------------------------------------------------------------


def _with_groups(c: Case, *, persona_cited: bool, scenario_cited: bool) -> None:
    c.fixture["groups"] = [{"group_id": "g_plan", "name": "Invented Planning Group"}]
    c.p("actor_00")["groups"] = ["g_plan"]
    if persona_cited:
        c.fields("actor_00")["groups"] = entry("inferred_from_table", "Table 2")
    if scenario_cited:
        c.sidecar["scenario_fields"]["groups"] = entry("inferred_from_table", "Table 2")


def test_T40_persona_groups_uncited(tmp_path):
    c = Case()
    _with_groups(c, persona_cited=False, scenario_cited=True)
    assert_violation(check(tmp_path, c), "H3", "uncited_content", "actor_00", "groups")


def test_T40_scenario_groups_uncited(tmp_path):
    c = Case()
    _with_groups(c, persona_cited=True, scenario_cited=False)
    assert_violation(check(tmp_path, c), "H3", "uncited_content", None, "groups")


def test_T40_groups_cited_pass(tmp_path):
    c = Case()
    _with_groups(c, persona_cited=True, scenario_cited=True)
    errors, _ = validate_mapping(c.fixture)
    assert errors == []
    assert_clean(check(tmp_path, c))


# ---------------------------------------------------------------------------
# T41: locator inventory and excluded pages (nits 3, 15)
# ---------------------------------------------------------------------------


def test_T41_page_excluded(tmp_path):
    c = Case()
    c.sidecar["sources"][SRC_KEY]["excluded_pages"] = [[15, 18]]
    c.fields("actor_00")["style_cues"] = entry("paraphrase", "p. 16")
    assert_violation(check(tmp_path, c), "H2", "page_excluded", "actor_00", "style_cues")


def test_T41_table_not_in_inventory(tmp_path):
    c = Case()
    c.sidecar["sources"][SRC_KEY]["tables"] = [1, 2]
    c.fields("actor_00")["style_cues"] = entry("paraphrase", "Table 9")
    assert_violation(check(tmp_path, c), "H2", "loc_not_in_inventory", "actor_00", "style_cues")


def test_T41_section_not_in_inventory(tmp_path):
    c = Case()
    c.sidecar["sources"][SRC_KEY]["sections"] = ["Method", "Setting"]
    c.fields("actor_00")["style_cues"] = entry("paraphrase", "Discussion section")
    assert_violation(check(tmp_path, c), "H2", "loc_not_in_inventory", "actor_00", "style_cues")


def test_T41_no_inventory_table_9_passes(tmp_path):
    c = Case()
    c.fields("actor_00")["style_cues"] = entry("paraphrase", "Table 9")
    assert_clean(check(tmp_path, c))
