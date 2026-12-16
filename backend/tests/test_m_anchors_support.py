"""
Shared helpers for the M-anchors independent tests (no tests in this module).

Written against ``docs/research/M_ANCHORS_SPEC.md`` **v3** (sha256 9eabda0b...a201e, branch
``m-anchors-spec`` @ f289cb0) before the builder PR exists. The gate is an offline library
(``senna_backend.freeze.fixture_hygiene``) plus a CLI (``scripts/check_fixture_hygiene.py``).

* The feature is imported lazily (``gate()`` / ``cli()``): on ``main`` every test is collected and
  then fails with "M-anchors module not built".
* Synthetic data only: one fictional source ``src_a`` ("Synthetic, A. (2001)"), invented personas
  ``actor_NN`` and invented sentences. Extracts are written to ``tmp_path``.
* Assertions use ``check`` / ``persona_id`` / ``field_path`` / ``detail_code`` only, never message text.

Goldens for M-anchors-T28 are written once by::

    uv run --extra dev python tests/test_m_anchors_support.py --write-golden

while this worktree's product code is ``main`` @ ``00e2dff``. Never regenerate.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import pytest
import yaml

TESTS_DIR = Path(__file__).resolve().parent
BACKEND_DIR = TESTS_DIR.parent
REPO_ROOT = TESTS_DIR.parents[1]
SRC = BACKEND_DIR / "src" / "senna_backend"
FIX = TESTS_DIR / "fixtures" / "m_anchors"
EXAMPLES = REPO_ROOT / "docs" / "examples"
CLI_PATH = REPO_ROOT / "scripts" / "check_fixture_hygiene.py"
GATE_MODULE = "senna_backend.freeze.fixture_hygiene"

BASE_COMMIT = "00e2dff"

REPORT_SCHEMA = "senna.fixture_hygiene_report/1"
PROV_SCHEMA = "senna.fixture_provenance/1"
LIST_SCHEMA = "senna.contamination_list/1"

# Spec §5.3 report keys (v3).
REPORT_KEYS = frozenset(
    {
        "schema",
        "script_version",
        "mode",
        "fixture_name",
        "fixture_sha256",
        "provenance_sha256",
        "source_text_sha256",
        "contamination_list_sha256",
        "contamination_list_counts",
        "network_csv_sha256",
        "style_template_sha256",
        "h4_run_words",
        "h8_window_words",
        "persona_kinds",
        "kind_counts",
        "persona_kinds_sha256",
        "dispositions_not_in_source",
        "passed",
        "violations",
        "warnings",
        "counts",
        "shared_by_design",
        "common_attributes",
        "given_as_input_hits",
        "report_sha256",
        "generated_at",
    }
)

# Spec §5.2 GENERATOR_VISIBLE_SURFACES (22 names).
SURFACES_22 = frozenset(
    {
        "persona.role",
        "persona.name",
        "persona.persona_id",
        "persona.style_cues",
        "persona.beliefs",
        "persona.psychological_profile",
        "persona.implementation_profile",
        "persona.identity",
        "persona.attitudes",
        "persona.personal_history",
        "persona.absence_reason",
        "persona.groups",
        "persona.initial_state",
        "persona.likert_anchor_labels",
        "scenario.scenario_id",
        "scenario.name",
        "scenario.context",
        "scenario.policy_events",
        "scenario.roster_windows.handover_template",
        "scenario.prompt_variants",
        "scenario.groups",
        "scenario.likert_anchor_labels",
    }
)

# Spec §5.1 sidecar example values (fictional source).
SRC_KEY = "src_a"
SRC_REFERENCE = "Synthetic, A. (2001). A fictional source for tests. Synthetic Journal, 1(1), 1–20."
STYLE_TEMPLATE = "Speaks briefly and stays with the agreed agenda."

LIKERT_LABELS = ["firmly against", "against", "leaning against", "leaning for", "for", "firmly for"]
DEFAULT_CONSTRUCTS = ("support", "resistance", "workload_stress")

FIXTURE_FILE = "case_fixture.yaml"
SIDECAR_FILE = "case_fixture.provenance.yaml"
EXTRACT_FILE = "case_source_src_a.txt"
LIST_FILE = "case_contamination.yaml"

# A can_emerge phrase that never occurs in the base case (8 words).
ABSENT_PHRASE = "the lunar tide schedule decides every staff rota"

NETWORK_HEADER = "source_agent_id,target_agent_id,influence_weight"


# ---------------------------------------------------------------------------
# Lazy feature loaders
# ---------------------------------------------------------------------------


def gate():
    """The library module, or a clean test failure on ``main``."""
    try:
        return importlib.import_module(GATE_MODULE)
    except ImportError as e:  # ModuleNotFoundError on main
        pytest.fail(f"M-anchors module not built: cannot import {GATE_MODULE} ({e})")


_CLI_MOD: Any = None


def cli():
    """``scripts/check_fixture_hygiene.py`` loaded from its path, or a clean failure on ``main``."""
    global _CLI_MOD
    if _CLI_MOD is None:
        if not CLI_PATH.is_file():
            pytest.fail("M-anchors module not built: scripts/check_fixture_hygiene.py does not exist")
        spec = importlib.util.spec_from_file_location("m_anchors_check_fixture_hygiene", CLI_PATH)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except ImportError as e:
            pytest.fail(f"M-anchors module not built: CLI import failed ({e})")
        if not callable(getattr(mod, "main", None)):
            pytest.fail("scripts/check_fixture_hygiene.py has no main(argv) (spec §5.3)")
        _CLI_MOD = mod
    return _CLI_MOD


def check_fixture_fn():
    fn = getattr(gate(), "check_fixture", None)
    if not callable(fn):
        pytest.fail("fixture_hygiene.check_fixture missing (spec §5.3 name difference)")
    return fn


def input_error_cls():
    cls = getattr(gate(), "HygieneInputError", None)
    if not (isinstance(cls, type) and issubclass(cls, BaseException)):
        pytest.fail("fixture_hygiene.HygieneInputError missing (spec §5.3 name difference)")
    return cls


def patch_demographics_off(mp: pytest.MonkeyPatch) -> None:
    """The one patch the spec allows (§7): RUNTIME_INJECTS_SYNTHETIC_DEMOGRAPHICS -> False."""
    g = gate()
    if not hasattr(g, "RUNTIME_INJECTS_SYNTHETIC_DEMOGRAPHICS"):
        pytest.fail("fixture_hygiene.RUNTIME_INJECTS_SYNTHETIC_DEMOGRAPHICS missing (spec §5.2)")
    mp.setattr(g, "RUNTIME_INJECTS_SYNTHETIC_DEMOGRAPHICS", False)


# ---------------------------------------------------------------------------
# CLI runner (in process; main(argv) -> int, never SystemExit)
# ---------------------------------------------------------------------------


@dataclass
class CliRun:
    code: int
    out: str
    err: str
    report: dict[str, Any] | None
    report_text: str

    def summary(self) -> str:
        r = self.report or {}
        return (
            f"exit={self.code} passed={r.get('passed')!r}\n"
            f"violations={fmt(r.get('violations'))}\nwarnings={fmt(r.get('warnings'))}\n"
            f"stderr={self.err[:400]!r}"
        )


def fmt(items: Any) -> str:
    if not isinstance(items, list):
        return repr(items)
    return "[" + "; ".join(
        f"{i.get('check')}/{i.get('detail_code')}@{i.get('persona_id')}:{i.get('field_path')}" for i in items if isinstance(i, dict)
    ) + "]"


def run_cli(argv: Iterable[str], *, report_path: Path | None = None) -> CliRun:
    mod = cli()
    out, err = io.StringIO(), io.StringIO()
    exit_exc: SystemExit | None = None
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = mod.main([str(a) for a in argv])
        except SystemExit as e:  # spec §5.3: no SystemExit escapes main
            exit_exc = e
    if exit_exc is not None:
        pytest.fail(f"main() raised SystemExit({exit_exc.code!r}); spec §5.3 requires main to return the code")
    assert isinstance(code, int) and not isinstance(code, bool), f"main() returned {code!r}, expected int"
    report_text = ""
    if report_path is not None and Path(report_path).is_file():
        report_text = Path(report_path).read_text(encoding="utf-8")
    elif out.getvalue().strip():
        report_text = out.getvalue()
    report = None
    if report_text.strip():
        try:
            parsed = json.loads(report_text)
            report = parsed if isinstance(parsed, dict) else None
        except ValueError:
            report = None
    return CliRun(code, out.getvalue(), err.getvalue(), report, report_text)


# ---------------------------------------------------------------------------
# Report helpers
# ---------------------------------------------------------------------------

ANY = object()


def _match(item: dict[str, Any], check: Any, code: Any, pid: Any, field: Any) -> bool:
    if check is not ANY and item.get("check") != check:
        return False
    if code is not ANY and item.get("detail_code") != code:
        return False
    if pid is not ANY and item.get("persona_id") != pid:
        return False
    if field is not ANY and item.get("field_path") != field:
        return False
    return True


def findings(report: dict[str, Any] | None, kind: str, check: Any = ANY, code: Any = ANY, pid: Any = ANY, field: Any = ANY) -> list[dict[str, Any]]:
    assert report is not None, "no report produced"
    items = report.get(kind)
    assert isinstance(items, list), f"report[{kind!r}] is not a list: {items!r}"
    return [i for i in items if isinstance(i, dict) and _match(i, check, code, pid, field)]


def V(report, check=ANY, code=ANY, pid=ANY, field=ANY) -> list[dict[str, Any]]:
    return findings(report, "violations", check, code, pid, field)


def W(report, check=ANY, code=ANY, pid=ANY, field=ANY) -> list[dict[str, Any]]:
    return findings(report, "warnings", check, code, pid, field)


def codes(report: dict[str, Any] | None, kind: str = "violations") -> set[str]:
    return {str(i.get("detail_code")) for i in findings(report, kind)}


def report_sha_of(report: dict[str, Any], *, ensure_ascii: bool = False) -> str:
    """Spec §5.3: sha256 of canonical JSON (sorted keys, (",", ":"), UTF-8) without the two keys."""
    body = {k: v for k, v in report.items() if k not in ("report_sha256", "generated_at")}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=ensure_ascii)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_sha(obj: Any) -> set[str]:
    """Both ensure_ascii spellings (identical for ASCII content)."""
    return {
        hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=a).encode("utf-8")).hexdigest()
        for a in (False, True)
    }


def sha256_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def git_blob_sha(data: bytes) -> str:
    """git blob hash of the LF-normalised bytes (git stores text normalised; core.autocrlf on Roach)."""
    norm = data.replace(b"\r\n", b"\n")
    return hashlib.sha1(b"blob " + str(len(norm)).encode() + b"\0" + norm).hexdigest()


# ---------------------------------------------------------------------------
# YAML writing (never emits anchors/aliases unless a test writes them by hand)
# ---------------------------------------------------------------------------


class _NoAliasDumper(yaml.SafeDumper):
    def ignore_aliases(self, data: Any) -> bool:  # noqa: ARG002
        return True


def dump_yaml(obj: Any) -> str:
    return yaml.dump(obj, Dumper=_NoAliasDumper, sort_keys=False, allow_unicode=True, default_flow_style=False, width=4096)


# ---------------------------------------------------------------------------
# Synthetic case builder
# ---------------------------------------------------------------------------

# Invented vocabulary for generated individuals (index k >= 2).
_FIRST = ["Avery", "Bryn", "Corin", "Dallow", "Emrys", "Faro", "Gile", "Hollis", "Ivo", "Jessamy", "Kell", "Linnet"]
_LAST = ["Quillon", "Tolliver", "Marrowby", "Pellam", "Varden", "Oxley", "Brantow", "Selcombe", "Rudd", "Halloway", "Feriday", "Upwell"]
_ADJ = ["calm", "wary", "hopeful", "cautious", "eager", "doubtful", "patient", "restless", "steady", "curious", "guarded", "brisk"]
_NOUN = ["timetable", "rota", "ledger", "corridor", "garden", "library", "canteen", "workshop", "studio", "archive", "orchard", "terrace"]
_NOUN2 = ["staffing", "budget", "seating", "transport", "storage", "lighting", "heating", "signage", "printing", "catering", "parking", "cleaning"]
_PLACE = ["coastal", "upland", "riverside", "market", "harbour", "valley", "hilltop", "lakeside", "forest", "island", "border", "moorland"]
_ROLEW = ["Lead", "Year", "Garden", "Archive", "Studio", "Library", "Canteen", "Workshop", "Corridor", "Orchard", "Terrace", "Ledger"]


def cite(loc: str, source: str = SRC_KEY) -> list[dict[str, str]]:
    return [{"source": source, "loc": loc}]


def entry(basis: str, loc: str | None = None, source: str = SRC_KEY) -> dict[str, Any]:
    e: dict[str, Any] = {"basis": basis}
    if loc is not None:
        e["cite"] = cite(loc, source)
    return e


class Case:
    """One synthetic fixture + sidecar + source extract + contamination list.

    Base case (passes every check in default mode, and in ``--freeze`` with the demographics
    constant patched ``False``): two ``individual`` personas (each with a quotation and a bio-fact
    anchor) and one ``role_class`` persona on the frozen style template; Likert on with the three
    default constructs.
    """

    def __init__(self) -> None:
        self.fixture: dict[str, Any] = {
            "scenario_id": "m_anchors_case",
            "name": "Invented timetable case",
            "policy_events": {
                1: "Round one bulletin: the shared timetable trial begins.",
                2: "Round two bulletin: staff review the first week of the trial.",
            },
            "context": {"setting": "An invented secondary school trying a shared timetable."},
            "likert_self_report_enabled": True,
            "likert_anchor_labels": {c: list(LIKERT_LABELS) for c in DEFAULT_CONSTRUCTS},
            "personas": [
                {
                    "persona_id": "actor_00",
                    "role": "Lead Planner",
                    "name": "Avery Quillon",
                    "role_level": 1,
                    "style_cues": "Speaks with measured warmth and asks direct questions.",
                    "attitudes": {"view": "Sees the timetable trial as a careful first step toward shared planning."},
                    "personal_history": {"move": "Joined the staff after a long stint in a rural district office."},
                },
                {
                    "persona_id": "actor_01",
                    "role": "Year Mentor",
                    "name": "Bryn Tolliver",
                    "role_level": 2,
                    "style_cues": "Prefers written notes and checks every figure twice.",
                    "beliefs": {"stance": "Doubts that extra meetings will lighten the marking load."},
                    "identity": {"subject": "Teaches an invented geography course."},
                },
                {
                    "persona_id": "actor_02",
                    "role": "Staff Member",
                    "name": "Staff Member",
                    "role_level": 3,
                    "style_cues": STYLE_TEMPLATE,
                },
            ],
        }
        self.sidecar: dict[str, Any] = {
            "schema": PROV_SCHEMA,
            "fixture": FIXTURE_FILE,
            "sources": {SRC_KEY: {"reference": SRC_REFERENCE, "pages": [1, 20]}},
            "role_class_style_template": STYLE_TEMPLATE,
            "scenario_fields": {"context.setting": entry("paraphrase", "p. 2")},
            "personas": {
                "actor_00": {
                    "kind": "individual",
                    "fields": {
                        "role": entry("paraphrase", "p. 3"),
                        "name": entry("verbatim", "p. 3"),
                        "role_level": entry("inferred_from_table", "Table 1"),
                        "style_cues": entry("paraphrase", "p. 4"),
                        "attitudes.view": entry("paraphrase", "pp. 5–6"),
                        "personal_history.move": entry("paraphrase", "Method section"),
                    },
                    "anchors": [
                        {
                            "id": "a1",
                            "type": "quotation",
                            "field": "attitudes.view",
                            "quote": "a careful first step toward shared planning",
                            "cite": {"source": SRC_KEY, "loc": "pp. 5–6"},
                        },
                        {
                            "id": "a2",
                            "type": "bio_fact",
                            "field": "personal_history.move",
                            "fact_key": "joined_from",
                            "value": "a rural district office",
                            "cite": {"source": SRC_KEY, "loc": "Method section"},
                        },
                    ],
                },
                "actor_01": {
                    "kind": "individual",
                    "fields": {
                        "role": entry("paraphrase", "p. 3"),
                        "name": entry("verbatim", "p. 3"),
                        "role_level": entry("inferred_from_table", "Table 1"),
                        "style_cues": entry("paraphrase", "p. 4"),
                        "beliefs.stance": entry("paraphrase", "p. 8"),
                        "identity.subject": entry("inferred_from_table", "Table 1"),
                    },
                    "anchors": [
                        {
                            "id": "b1",
                            "type": "quotation",
                            "field": "beliefs.stance",
                            "quote": "extra meetings will lighten the marking load",
                            "cite": {"source": SRC_KEY, "loc": "p. 8"},
                        },
                        {
                            "id": "b2",
                            "type": "bio_fact",
                            "field": "identity.subject",
                            "fact_key": "subject",
                            "value": "an invented geography course",
                            "cite": {"source": SRC_KEY, "loc": "Table 1"},
                        },
                    ],
                },
                "actor_02": {
                    "kind": "role_class",
                    "fields": {
                        "role": entry("paraphrase", "p. 7"),
                        "name": {"basis": "scenario_construct"},
                        "role_level": entry("inferred_from_table", "Table 1"),
                        "style_cues": {"basis": "frozen_template"},
                    },
                },
            },
        }
        self.extract_lines: list[str] = [
            "Synthetic extract for tests only (fictional source src_a).",
            "Page 3. Avery Quillon led the planning team. Bryn Tolliver mentored one year group.",
            "Page 5. Avery Quillon called the timetable trial a careful first step toward shared planning.",
            'Page 8. Bryn Tolliver said: "I doubt that extra meetings will lighten the marking load."',
        ]
        self.clist: dict[str, Any] = {
            "schema": LIST_SCHEMA,
            "entries": [{"id": "prop_synth_1", "class": "can_emerge", "phrases": [ABSENT_PHRASE]}],
        }
        # Raw text overrides (for hand-written YAML, e.g. aliases).
        self.fixture_text: str | None = None
        self.sidecar_text: str | None = None
        self.list_text: str | None = None
        self.extract_text: str | None = None

    # --- access -----------------------------------------------------------
    def p(self, pid: str) -> dict[str, Any]:
        for p in self.fixture["personas"]:
            if p["persona_id"] == pid:
                return p
        raise KeyError(pid)

    def prov(self, pid: str) -> dict[str, Any]:
        return self.sidecar["personas"][pid]

    def fields(self, pid: str) -> dict[str, Any]:
        return self.prov(pid).setdefault("fields", {})

    def set_field(self, pid: str, path: str, value: Any, basis: str | None = "paraphrase", loc: str | None = "p. 9") -> None:
        """Set a dotted fixture path and (optionally) its sidecar entry."""
        node = self.p(pid)
        parts = path.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
        if basis is not None:
            self.fields(pid)[path] = entry(basis, loc)

    def drop_field(self, pid: str, path: str, *, sidecar: bool = True) -> None:
        node = self.p(pid)
        parts = path.split(".")
        for part in parts[:-1]:
            node = node.get(part, {})
        node.pop(parts[-1], None)
        if sidecar:
            self.fields(pid).pop(path, None)

    def add_extract(self, line: str) -> None:
        self.extract_lines.append(line)

    # --- generated personas -----------------------------------------------
    def add_individual(self, k: int, *, role: str | None = None) -> str:
        pid = f"actor_{k:02d}"
        name = f"{_FIRST[k]} {_LAST[k]}"
        quote = f"the {_NOUN[k]} proposal"
        fact = f"a {_PLACE[k]} posting"
        self.fixture["personas"].append(
            {
                "persona_id": pid,
                "role": role or f"{_ROLEW[k]} Mentor",
                "name": name,
                "role_level": 2,
                "style_cues": f"Sounds {_ADJ[k]} and keeps to {_NOUN2[k]} questions.",
                "attitudes": {"view": f"Is {_ADJ[k]} about {quote} and its {_NOUN2[k]} effects."},
                "personal_history": {"move": f"Came from {fact} in year {1990 + k}."},
            }
        )
        self.sidecar["personas"][pid] = {
            "kind": "individual",
            "fields": {
                "role": entry("paraphrase", "p. 3"),
                "name": entry("verbatim", "p. 3"),
                "role_level": entry("inferred_from_table", "Table 1"),
                "style_cues": entry("paraphrase", "p. 4"),
                "attitudes.view": entry("paraphrase", "p. 10"),
                "personal_history.move": entry("paraphrase", "p. 11"),
            },
            "anchors": [
                {"id": f"q{k}", "type": "quotation", "field": "attitudes.view", "quote": quote, "cite": {"source": SRC_KEY, "loc": "p. 10"}},
                {"id": f"f{k}", "type": "bio_fact", "field": "personal_history.move", "fact_key": "origin", "value": fact, "cite": {"source": SRC_KEY, "loc": "p. 11"}},
            ],
        }
        self.add_extract(f"Page 10. {name} spoke about {quote} at length.")
        return pid

    def add_role_class(self, k: int, *, role: str = "Staff Member", name: str | None = None, template: bool = True) -> str:
        pid = f"actor_{k:02d}"
        self.fixture["personas"].append(
            {
                "persona_id": pid,
                "role": role,
                "name": name if name is not None else role,
                "role_level": 3,
                "style_cues": STYLE_TEMPLATE if template else f"Keeps to {_NOUN2[k]} matters in meetings.",
            }
        )
        self.sidecar["personas"][pid] = {
            "kind": "role_class",
            "fields": {
                "role": entry("paraphrase", "p. 7"),
                "name": {"basis": "scenario_construct"},
                "role_level": entry("inferred_from_table", "Table 1"),
                "style_cues": {"basis": "frozen_template"} if template else entry("paraphrase", "p. 7"),
            },
        }
        return pid

    # --- output -----------------------------------------------------------
    def extract(self) -> str:
        return self.extract_text if self.extract_text is not None else "\n".join(self.extract_lines) + "\n"

    def write(self, d: Path) -> "Paths":
        d.mkdir(parents=True, exist_ok=True)
        fx = d / FIXTURE_FILE
        sc = d / SIDECAR_FILE
        ex = d / EXTRACT_FILE
        cl = d / LIST_FILE
        fx.write_text(self.fixture_text if self.fixture_text is not None else dump_yaml(self.fixture), encoding="utf-8")
        sc.write_text(self.sidecar_text if self.sidecar_text is not None else dump_yaml(self.sidecar), encoding="utf-8")
        ex.write_text(self.extract(), encoding="utf-8")
        cl.write_text(self.list_text if self.list_text is not None else dump_yaml(self.clist), encoding="utf-8")
        return Paths(fx, sc, ex, cl)

    def copy(self) -> "Case":
        return copy.deepcopy(self)


@dataclass
class Paths:
    fixture: Path
    sidecar: Path
    extract: Path
    clist: Path


_RUN_COUNTER = {"n": 0}


OWN_FIXTURE = FIX / "own_fixture.yaml"
OWN_SIDECAR = FIX / "own_fixture.provenance.yaml"
OWN_EXTRACT = FIX / "own_source_src_a.txt"
OWN_LIST = FIX / "own_contamination.yaml"


def write_own_pair() -> None:
    """One-off: the tester's committed synthetic pair for T1 (the base Case, renamed)."""
    c = Case()
    c.sidecar["fixture"] = OWN_FIXTURE.name
    for p, text in (
        (OWN_FIXTURE, dump_yaml(c.fixture)),
        (OWN_SIDECAR, dump_yaml(c.sidecar)),
        (OWN_EXTRACT, c.extract()),
        (OWN_LIST, dump_yaml(c.clist)),
    ):
        if p.exists():
            print(f"skip {p.name}: exists")
            continue
        p.write_text(text, encoding="utf-8")
        print(f"wrote {p.name}")


def rename_persona(case: "Case", old: str, new: str) -> None:
    case.p(old)["persona_id"] = new
    sc = case.sidecar["personas"]
    sc[new] = sc.pop(old)


def run_dir(tmp_path: Path) -> Path:
    _RUN_COUNTER["n"] += 1
    return tmp_path / f"run{_RUN_COUNTER['n']:03d}"


def argv_for(
    paths: Paths,
    *,
    freeze: bool = False,
    source: bool = True,
    clist: bool = True,
    extra: Iterable[str] = (),
) -> list[str]:
    a = ["--fixture", str(paths.fixture), "--provenance", str(paths.sidecar)]
    if source:
        a += ["--source-text", f"{SRC_KEY}={paths.extract}"]
    if clist:
        a += ["--contamination-list", str(paths.clist)]
    if freeze:
        a.append("--freeze")
    a += list(extra)
    return a


def check(
    tmp_path: Path,
    case: Case,
    *,
    freeze: bool = False,
    source: bool = True,
    clist: bool = True,
    extra: Iterable[str] = (),
    to_file: bool = True,
) -> CliRun:
    """Write the case to a fresh directory and run the CLI on it (report via ``-o``)."""
    d = run_dir(tmp_path)
    paths = case.write(d)
    a = argv_for(paths, freeze=freeze, source=source, clist=clist, extra=extra)
    rp = d / "report.json"
    if to_file:
        a += ["-o", str(rp)]
    r = run_cli(a, report_path=rp if to_file else None)
    if r.code in (0, 1):
        assert r.report is not None, f"exit {r.code} but no JSON report\n{r.summary()}\nstdout={r.out[:400]!r}"
    return r


def library(tmp_path: Path, case: Case, *, source: bool = True, clist: bool = True, **kw: Any):
    d = run_dir(tmp_path)
    paths = case.write(d)
    kwargs: dict[str, Any] = dict(kw)
    if source:
        kwargs.setdefault("source_texts", {SRC_KEY: str(paths.extract)})
    if clist:
        kwargs.setdefault("contamination_list", str(paths.clist))
    return check_fixture_fn()(str(paths.fixture), str(paths.sidecar), **kwargs)


def assert_clean(r: CliRun) -> None:
    """Default-mode pass: exit 0, passed, zero violations (warnings allowed)."""
    assert r.code == 0 and r.report is not None and r.report.get("passed") is True and V(r.report) == [], r.summary()


def assert_violation(r: CliRun, check_id: str, code: str, pid: Any = ANY, field: Any = ANY) -> list[dict[str, Any]]:
    assert r.report is not None, r.summary()
    hits = V(r.report, check_id, code, pid, field)
    assert hits, f"expected {check_id}/{code} @{pid if pid is not ANY else '*'}:{field if field is not ANY else '*'}\n{r.summary()}"
    assert r.code == 1 and r.report.get("passed") is False, r.summary()
    return hits


def warning_codes(r: CliRun) -> list[str]:
    return sorted(str(w.get("detail_code")) for w in W(r.report))


# ---------------------------------------------------------------------------
# Self-check data (normaliser-sensitive strings)
# ---------------------------------------------------------------------------

CURLY_OPEN = "“"
CURLY_CLOSE = "”"
CURLY_APOS = "’"
LINEBREAK_HYPHEN_SAMPLE = "a care-\nful first step"


def validate_mapping(mapping: dict[str, Any]) -> tuple[list[str], list[str]]:
    from senna_backend.scenarios.validate import validate_scenario_document

    return validate_scenario_document(json.loads(json.dumps(mapping)), is_update=False, allowed_corpus_paths=frozenset())


# ---------------------------------------------------------------------------
# Token denylist (T30)
# ---------------------------------------------------------------------------


def denylist() -> set[str]:
    text = (FIX / "token_denylist.sha256").read_text(encoding="utf-8")
    return {ln.strip().lower() for ln in text.splitlines() if re.fullmatch(r"[0-9a-fA-F]{64}", ln.strip())}


def token_hits(text: str, deny: set[str]) -> int:
    toks = {t for t in re.split(r"[^0-9a-z]+", text.lower()) if t}
    return sum(1 for t in toks if hashlib.sha256(t.encode("utf-8")).hexdigest() in deny)


# ---------------------------------------------------------------------------
# T28 goldens (written once on main @ 00e2dff; never regenerated)
# ---------------------------------------------------------------------------

PROTECTED_DIRS = ("simulation", "llm", "api", "spend", "population", "roster")
PROTECTED_FILES = (
    "study_matrix.py",
    "scenarios/validate.py",
    "scenarios/registry.py",
    "scenarios/serialize.py",
    "export_bundle.py",
)
PROTECTED_BLOBS = FIX / "protected_blobs.json"
GOLDEN_PROMPT = FIX / "golden_system_prompt.txt"


def protected_rel_paths_on_disk() -> list[str]:
    """Repo-relative paths of every protected file in the working tree (no caches)."""
    out: list[str] = []
    for d in PROTECTED_DIRS:
        root = SRC / d
        for p in sorted(root.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"):
                out.append(p.relative_to(REPO_ROOT).as_posix())
    for f in PROTECTED_FILES:
        out.append((SRC / f).relative_to(REPO_ROOT).as_posix())
    return sorted(out)


def golden_system_prompt_text() -> str:
    """Built system prompt for one fixed synthetic persona (spec T28)."""
    from senna_backend.llm.prompt_templates import build_system_prompt

    return build_system_prompt(
        scenario_id="m_anchors_golden_case",
        role="Invented Coordinator",
        name="Actor Fennel",
        style_cues="Speaks plainly about the shared timetable.",
        beliefs={"practice_change": 0.4, "priority": "steady rollout"},
        demographics={"age": 41, "sex": "female", "ethnicity": "unspecified", "ses": "unspecified"},
        state={"support_level": 0.5, "resistance_level": 0.35, "workload_stress": 0.45, "belief_posture": "neutral"},
        prompt_version="v1",
        psychological_profile={"openness": "moderate"},
        implementation_profile={"pace": "steady"},
        group_affiliations=("Invented Planning Group",),
        identity={"subject": "an invented geography course"},
        attitudes={"view": "the trial is a careful first step"},
        personal_history={"move": "came from a coastal posting"},
        organisational_context={"setting": "an invented school trying a shared timetable"},
    )


def write_golden() -> None:
    FIX.mkdir(parents=True, exist_ok=True)
    if PROTECTED_BLOBS.exists() or GOLDEN_PROMPT.exists():
        print("goldens exist; never regenerated")
        return
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout.strip()
    assert head.startswith(BASE_COMMIT), f"product code must be main @ {BASE_COMMIT}, HEAD is {head}"
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "backend/src"], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout
    assert not dirty.strip(), f"backend/src is not clean:\n{dirty}"
    blobs: dict[str, str] = {}
    for rel in protected_rel_paths_on_disk():
        sha = subprocess.run(["git", "rev-parse", f"{BASE_COMMIT}:{rel}"], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout.strip()
        local = git_blob_sha((REPO_ROOT / rel).read_bytes())
        assert sha == local, f"{rel}: git {sha} != working tree {local}"
        blobs[rel] = sha
    tracked = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", BASE_COMMIT, "--", *[f"backend/src/senna_backend/{d}" for d in PROTECTED_DIRS]],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert sorted(tracked) == sorted(r for r in blobs if any(r.startswith(f"backend/src/senna_backend/{d}/") for d in PROTECTED_DIRS)), "untracked files in protected dirs"
    prompt = golden_system_prompt_text()
    doc = {
        "_generated_from": f"main @ {BASE_COMMIT} (m-anchors-tests worktree, product code unmodified)",
        "_hash_rule": "git blob sha1 of LF-normalised file bytes",
        "golden_system_prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "blobs": blobs,
    }
    PROTECTED_BLOBS.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    GOLDEN_PROMPT.write_bytes(prompt.encode("utf-8"))
    print(f"wrote {PROTECTED_BLOBS.name} ({len(blobs)} files) and {GOLDEN_PROMPT.name}")


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "--write-golden":
        sys.path.insert(0, str(TESTS_DIR))
        write_golden()
    elif len(sys.argv) == 2 and sys.argv[1] == "--write-own-pair":
        write_own_pair()
    else:
        print("usage: test_m_anchors_support.py --write-golden")
        sys.exit(2)
