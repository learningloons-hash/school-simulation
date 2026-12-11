"""M-anchors report, CLI and determinism: spec v3 §7 T23–T27, T42."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable

import pytest

from test_m_anchors_support import (
    ANY,
    LIST_SCHEMA,
    NETWORK_HEADER,
    REPORT_KEYS,
    REPORT_SCHEMA,
    SRC_KEY,
    STYLE_TEMPLATE,
    Case,
    V,
    W,
    argv_for,
    assert_clean,
    assert_violation,
    check,
    dump_yaml,
    input_error_cls,
    library,
    patch_demographics_off,
    rename_persona,
    report_sha_of,
    run_cli,
    run_dir,
    sha256_file,
)
from test_m_anchors_uniqueness import RUN8, _initial_state_alias_case

SENTINEL = "zebraquill"
_ID_KEYS = {"persona_id", "scenario_id", "group_id"}


def _tag(obj: Any) -> Any:
    """Append the sentinel to every string value (not keys, not ids)."""
    if isinstance(obj, dict):
        return {k: (v if k in _ID_KEYS else _tag(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_tag(v) for v in obj]
    if isinstance(obj, str):
        return f"{obj} {SENTINEL}"
    return obj


def _sentinel_case() -> Case:
    c = Case()
    c.set_field("actor_00", "attitudes.habit", f"In practice she {RUN8} each week.", "paraphrase", "p. 5")
    c.set_field("actor_01", "beliefs.habit", f"He also {RUN8} when possible.", "paraphrase", "p. 8")
    c.set_field("actor_01", "attitudes.echo", "Repeats a careful first step toward shared planning.", "paraphrase", "p. 8")
    c.prov("actor_01")["anchors"].append(
        {"id": "b5", "type": "quotation", "field": "attitudes.echo", "quote": "a careful first step toward shared planning", "cite": {"source": SRC_KEY, "loc": "p. 8"}}
    )
    c.set_field("actor_01", "identity.note", "A quiet harbour bell rings", "paraphrase", "p. 8")
    c.fixture = _tag(c.fixture)
    c.sidecar["role_class_style_template"] = f"{STYLE_TEMPLATE} {SENTINEL}"
    c.clist = {"schema": LIST_SCHEMA, "entries": [{"id": "prop_hit", "class": "can_emerge", "phrases": [f"quiet harbour bell rings {SENTINEL}"]}]}
    c.extract_lines = [
        f"Page 3. Avery Quillon {SENTINEL} led the planning team. Bryn Tolliver {SENTINEL} mentored one year group.",
        "Page 5. Avery Quillon called the trial a careful first step toward shared planning.",
        'Page 8. Bryn Tolliver said: "I doubt that extra meetings will lighten the marking load."',
    ]
    return c


# ---------------------------------------------------------------------------
# T23: report keys, no persona text anywhere, text_hash8 rules
# ---------------------------------------------------------------------------


def test_T23_report_keys_and_schema(tmp_path):
    r = check(tmp_path, Case())
    assert set(r.report) == REPORT_KEYS, (sorted(set(r.report) - REPORT_KEYS), sorted(REPORT_KEYS - set(r.report)))
    assert r.report["schema"] == REPORT_SCHEMA
    assert r.report["mode"] == "default"
    for kind in ("violations", "warnings"):
        for item in r.report[kind]:
            assert {"check", "persona_id", "field_path", "detail_code"} <= set(item), item


def test_T23_no_persona_text_in_report_or_output(tmp_path, capsys):
    c = _sentinel_case()
    assert SENTINEL in dump_yaml(c.fixture)
    r = check(tmp_path, c)  # -o file
    assert r.code == 1 and r.report is not None, r.summary()
    r2 = check(tmp_path, c, to_file=False)  # report on stdout
    assert r2.code == 1 and r2.report is not None, r2.summary()
    r3 = check(tmp_path, c, freeze=True)
    bad = Case()
    bad.fixture_text = f"scenario_id: m_anchors_case\nname: [{SENTINEL} unclosed\n"
    r4 = check(tmp_path, bad)
    assert r4.code == 2, r4.err[:300]
    cap = capsys.readouterr()
    for label, blob in (
        ("report file", r.report_text), ("stdout(-o)", r.out), ("stderr(-o)", r.err),
        ("stdout report", r2.out), ("stderr", r2.err), ("freeze report", r3.report_text), ("freeze stderr", r3.err),
        ("exit-2 stdout", r4.out), ("exit-2 stderr", r4.err), ("captured", cap.out + cap.err),
    ):
        assert SENTINEL not in blob.lower(), f"sentinel leaked into {label}"
    # text_hash8 rules (nit 12).
    vs = r.report["violations"]
    assert all("text_hash8" in v for v in vs), vs
    for v in vs:
        h = v.get("text_hash8")
        assert h is None or re.fullmatch(r"[0-9a-f]{8}", str(h)), v
    h8 = V(r.report, "H8")
    assert h8 and all(v.get("text_hash8") is None for v in h8), h8
    short = V(r.report, "H4", "quote_shared")  # a 7-word quotation
    assert short and all(v.get("text_hash8") is None for v in short), r.summary()
    run = V(r.report, "H4", "text_run_shared")  # an 8+-word run
    assert run and all(re.fullmatch(r"[0-9a-f]{8}", str(v.get("text_hash8"))) for v in run), run


# ---------------------------------------------------------------------------
# T24: determinism and hashes
# ---------------------------------------------------------------------------


def test_T24_deterministic_and_hashes(tmp_path):
    c = Case()
    d = run_dir(tmp_path)
    paths = c.write(d)
    a = argv_for(paths)
    r1 = run_cli(a + ["-o", str(d / "r1.json")], report_path=d / "r1.json")
    r2 = run_cli(a + ["-o", str(d / "r2.json")], report_path=d / "r2.json")
    b1 = {k: v for k, v in r1.report.items() if k != "generated_at"}
    b2 = {k: v for k, v in r2.report.items() if k != "generated_at"}
    assert b1 == b2
    assert r1.report["report_sha256"] == r2.report["report_sha256"]
    assert r1.report["report_sha256"] in {report_sha_of(r1.report), report_sha_of(r1.report, ensure_ascii=True)}
    assert r1.report["fixture_sha256"] == sha256_file(paths.fixture)
    assert r1.report["provenance_sha256"] == sha256_file(paths.sidecar)
    assert r1.report["source_text_sha256"] == {SRC_KEY: sha256_file(paths.extract)}
    assert r1.report["contamination_list_sha256"] == sha256_file(paths.clist)

    # Editing one character of the fixture changes fixture_sha256 and report_sha256.
    text = paths.fixture.read_text(encoding="utf-8")
    assert "Invented timetable case" in text
    paths.fixture.write_text(text.replace("Invented timetable case", "Invented timetable cast", 1), encoding="utf-8")
    r3 = run_cli(a + ["-o", str(d / "r3.json")], report_path=d / "r3.json")
    assert r3.report["fixture_sha256"] == sha256_file(paths.fixture) != r1.report["fixture_sha256"]
    assert r3.report["report_sha256"] != r1.report["report_sha256"]


# ---------------------------------------------------------------------------
# T25: exit codes and HygieneInputError
# ---------------------------------------------------------------------------


def _bad_inputs() -> dict[str, Callable[[Case], None]]:
    def missing_schema(c: Case) -> None:
        del c.sidecar["schema"]

    def unknown_schema(c: Case) -> None:
        c.sidecar["schema"] = "senna.fixture_provenance/9"

    def yaml_error(c: Case) -> None:
        c.fixture_text = "scenario_id: m_anchors_case\npersonas: [unclosed\n"

    return {"sidecar_schema_absent": missing_schema, "sidecar_schema_unknown": unknown_schema, "fixture_yaml_syntax": yaml_error}


def test_T25_exit_0_and_1(tmp_path):
    assert check(tmp_path, Case()).code == 0
    c = Case()
    c.set_field("actor_01", "attitudes.view", "Thinks the new rota is fair to part-time staff.", basis=None)
    assert check(tmp_path, c).code == 1


@pytest.mark.parametrize("kind", list(_bad_inputs()))
def test_T25_exit_2_bad_input(tmp_path, kind):
    c = Case()
    _bad_inputs()[kind](c)
    r = check(tmp_path, c)
    assert r.code == 2, (r.code, r.err[:300])
    assert r.report_text == "", "exit 2 must write nothing"


def test_T25_exit_2_missing_file(tmp_path):
    d = run_dir(tmp_path)
    paths = Case().write(d)
    out = d / "report.json"
    r = run_cli(["--fixture", str(d / "no_such_fixture.yaml"), "--provenance", str(paths.sidecar), "-o", str(out)], report_path=out)
    assert r.code == 2 and not out.exists()
    r = run_cli(["--fixture", str(paths.fixture), "--provenance", str(d / "no_such.provenance.yaml"), "-o", str(out)], report_path=out)
    assert r.code == 2 and not out.exists()


@pytest.mark.parametrize("argv_kind", ["unknown_flag", "missing_provenance", "no_args"])
def test_T25_usage_error_returns_2(tmp_path, argv_kind):
    d = run_dir(tmp_path)
    paths = Case().write(d)
    argv = {
        "unknown_flag": ["--fixture", str(paths.fixture), "--provenance", str(paths.sidecar), "--bogus-flag"],
        "missing_provenance": ["--fixture", str(paths.fixture)],
        "no_args": [],
    }[argv_kind]
    r = run_cli(argv)  # fails the test if SystemExit escapes main
    assert r.code == 2


@pytest.mark.parametrize("kind", [*list(_bad_inputs()), "missing_file"])
def test_T25_library_raises_hygiene_input_error(tmp_path, kind):
    err = input_error_cls()
    c = Case()
    if kind == "missing_file":
        d = run_dir(tmp_path)
        paths = c.write(d)
        from test_m_anchors_support import check_fixture_fn

        with pytest.raises(err):
            check_fixture_fn()(str(d / "no_such_fixture.yaml"), str(paths.sidecar))
        return
    _bad_inputs()[kind](c)
    with pytest.raises(err):
        library(tmp_path, c)


# ---------------------------------------------------------------------------
# T26: --freeze is stricter on exactly the listed points
# ---------------------------------------------------------------------------


def _csv(tmp_path: Path, name: str) -> Path:
    p = run_dir(tmp_path)
    p.mkdir(parents=True, exist_ok=True)
    f = p / name
    f.write_text("slot,name\n1,Invented Person\n", encoding="utf-8")
    return f


def _point(tmp_path: Path, point: str) -> tuple[Case, dict[str, Any], str]:
    """(case, check() kwargs, the freeze-only detail_code)."""
    c = Case()
    kw: dict[str, Any] = {}
    if point == "source_text":
        kw["source"] = False
        code = "source_text_missing"
    elif point == "list_missing":
        kw["clist"] = False
        code = "contamination_list_empty"
    elif point == "list_effectively_empty":
        c.clist = {"schema": LIST_SCHEMA, "entries": [{"id": "gi_1", "class": "given_as_input", "phrases": ["an absent synthetic phrase"]}]}
        code = "contamination_list_empty"
    elif point == "alias_other":
        c = _initial_state_alias_case()
        code = "alias_other"
    elif point == "persona_id_not_neutral":
        rename_persona(c, "actor_02", "staff_a")
        code = "persona_id_not_neutral"
    elif point == "synthetic_demographics_injected":
        code = "synthetic_demographics_injected"
    elif point == "likert_disabled":
        c.fixture["likert_self_report_enabled"] = False
        code = "likert_disabled"
    elif point == "roster_overlay":
        kw["extra"] = ["--roster-csv", str(_csv(tmp_path, "roster.csv"))]
        code = "roster_overlay_in_freeze"
    elif point == "population_overlay":
        kw["extra"] = ["--population-csv", str(_csv(tmp_path, "population.csv"))]
        code = "population_overlay_in_freeze"
    else:  # pragma: no cover
        raise AssertionError(point)
    return c, kw, code


STRICT_POINTS = [
    "source_text",
    "list_missing",
    "list_effectively_empty",
    "alias_other",
    "persona_id_not_neutral",
    "synthetic_demographics_injected",
    "likert_disabled",
    "roster_overlay",
    "population_overlay",
]


@pytest.mark.parametrize("point", STRICT_POINTS)
def test_T26_freeze_stricter_on_point(tmp_path, monkeypatch, point):
    c, kw, code = _point(tmp_path, point)
    if point != "synthetic_demographics_injected":
        patch_demographics_off(monkeypatch)
    r = check(tmp_path, c, **kw)
    assert r.code == 0 and r.report.get("passed") is True and V(r.report) == [], r.summary()
    rf = check(tmp_path, c, freeze=True, **kw)
    assert_violation(rf, ANY, code)
    assert rf.report.get("mode") == "freeze"


def _key(v: dict[str, Any]) -> tuple:
    return (v.get("check"), v.get("persona_id"), v.get("field_path"), v.get("other_persona_id"), v.get("detail_code"))


@pytest.mark.parametrize("variant", ["clean", "uncited_content"])
def test_T26_no_extra_strictness(tmp_path, monkeypatch, variant):
    patch_demographics_off(monkeypatch)
    c = Case()
    if variant == "uncited_content":
        c.set_field("actor_01", "attitudes.view", "Thinks the new rota is fair to part-time staff.", basis=None)
    rd = check(tmp_path, c)
    rf = check(tmp_path, c, freeze=True)
    assert rd.report.get("passed") == rf.report.get("passed"), (rd.summary(), rf.summary())
    assert sorted(map(_key, V(rd.report))) == sorted(map(_key, V(rf.report))), (rd.summary(), rf.summary())
    assert W(rf.report) == [], rf.summary()


# ---------------------------------------------------------------------------
# T27: overlays and the network CSV
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("flag,freeze_code,warn_code", [
    ("--roster-csv", "roster_overlay_in_freeze", "roster_overlay_not_checked"),
    ("--population-csv", "population_overlay_in_freeze", "population_overlay_not_checked"),
])
def test_T27_overlay_flags(tmp_path, monkeypatch, flag, freeze_code, warn_code):
    patch_demographics_off(monkeypatch)
    readable = _csv(tmp_path, "overlay.csv")
    garbage = run_dir(tmp_path)
    garbage.mkdir(parents=True, exist_ok=True)
    undecodable = garbage / "overlay.csv"
    undecodable.write_bytes(b"\xff\xfe\x00\x80\x81 not,a,csv\n\xc3\x28\xa0\xa1")
    results = {}
    for label, path in (("readable", readable), ("undecodable", undecodable)):
        rd = check(tmp_path, Case(), extra=[flag, str(path)])
        assert rd.code == 0 and rd.report.get("passed") is True, rd.summary()
        assert W(rd.report, "H0", warn_code), rd.summary()
        rf = check(tmp_path, Case(), freeze=True, extra=[flag, str(path)])
        assert_violation(rf, "H0", freeze_code)
        results[label] = (rd.code, sorted(map(_key, V(rd.report))), sorted(map(_key, W(rd.report))), rf.code, sorted(map(_key, V(rf.report))))
    assert results["readable"] == results["undecodable"], "overlay CSV content must not be read"


def _network(tmp_path: Path, text: str) -> Path:
    d = run_dir(tmp_path)
    d.mkdir(parents=True, exist_ok=True)
    p = d / "network.csv"
    p.write_text(text, encoding="utf-8")
    return p


@pytest.mark.parametrize(
    "text",
    [
        "source_agent_id,target_agent_id,influence_weight,name\nactor_00_000,actor_01_001,0.5,Avery Quillon\n",
        f"{NETWORK_HEADER}\nAvery Quillon,actor_01_001,0.5\n",
    ],
    ids=["extra_name_column", "free_text_id"],
)
def test_T27_network_csv_not_identity_free(tmp_path, text):
    p = _network(tmp_path, text)
    assert_violation(check(tmp_path, Case(), extra=["--network-csv", str(p)]), "H0", "network_csv_not_identity_free")


def test_T27_three_column_network_csv_passes(tmp_path):
    p = _network(tmp_path, f"{NETWORK_HEADER}\nactor_00_000,actor_01_001,0.5\nactor_01_001,actor_02_002,1\n")
    r = check(tmp_path, Case(), extra=["--network-csv", str(p)])
    assert_clean(r)
    assert r.report.get("network_csv_sha256") == sha256_file(p)


# ---------------------------------------------------------------------------
# T42: neutral persona ids (nit 12)
# ---------------------------------------------------------------------------


def test_T42_neutral_id_nothing(tmp_path):
    c = Case()
    rename_persona(c, "actor_02", "actor_07")
    r = check(tmp_path, c)
    assert_clean(r)
    assert W(r.report, ANY, "persona_id_not_neutral") == [] and V(r.report, ANY, "persona_id_not_neutral") == []


def test_T42_non_neutral_id_default_warning(tmp_path):
    c = Case()
    rename_persona(c, "actor_02", "teacher_a")
    r = check(tmp_path, c)
    assert r.code == 0 and r.report.get("passed") is True, r.summary()
    assert W(r.report, "H0", "persona_id_not_neutral", "teacher_a"), r.summary()


def test_T42_non_neutral_id_freeze_violation(tmp_path, monkeypatch):
    patch_demographics_off(monkeypatch)
    c = Case()
    rename_persona(c, "actor_02", "teacher_a")
    assert_violation(check(tmp_path, c, freeze=True), "H0", "persona_id_not_neutral", "teacher_a")
