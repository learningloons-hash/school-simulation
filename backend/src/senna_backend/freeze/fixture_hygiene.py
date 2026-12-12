"""Offline fixture-hygiene freeze gate (M-anchors)."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from senna_backend.scenarios.registry import ScenarioConfig, scenario_from_mapping
from senna_backend.scenarios.validate import list_allowed_corpus_paths, validate_scenario_document
from senna_backend.simulation import likert as likert_mod

_labels_valid = likert_mod._labels_valid

SCRIPT_VERSION = "1.0.0"
REPORT_SCHEMA = "senna.fixture_hygiene_report/1"
PROVENANCE_SCHEMA = "senna.fixture_provenance/1"
CONTAMINATION_SCHEMA = "senna.contamination_list/1"

H4_RUN_WORDS = 8
H8_WINDOW_WORDS = 6

NEUTRAL_INITIAL_STATE: dict[str, Any] = {
    "support_level": 0.50,
    "resistance_level": 0.35,
    "workload_stress": 0.45,
    "belief_posture": "neutral",
}

RUNTIME_INJECTS_SYNTHETIC_DEMOGRAPHICS: bool = True

GENERATOR_VISIBLE_SURFACES: frozenset[str] = frozenset(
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

H3_PERSONA_PREFIXES = (
    "identity",
    "attitudes",
    "personal_history",
    "beliefs",
    "psychological_profile",
    "implementation_profile",
)
H3_PERSONA_SCALARS = frozenset({"style_cues", "absence_reason", "groups"})
ANCHOR_SECTIONS = frozenset({"identity", "attitudes", "personal_history", "beliefs"})

PLACEHOLDERS = frozenset(
    {
        "tbd",
        "todo",
        "n/a",
        "na",
        "…",
        "...",
        "-",
        "none",
        "null",
        "?",
        "xxx",
        "[redacted]",
    }
)

PERSONA_ID_NEUTRAL_RE = re.compile(r"^actor_[0-9]{2,3}$")
NETWORK_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
ALLOWED_NETWORK_COLUMNS = frozenset({"source_agent_id", "target_agent_id", "influence_weight"})

LOC_PAGE_RE = re.compile(r"^p\. (\d+)$")
LOC_PAGES_RE = re.compile(r"^pp\. (\d+)[–-](\d+)$")
LOC_TABLE_RE = re.compile(r"^Table (\d+)$")
LOC_FIGURE_RE = re.compile(r"^Figure (\d+)$")
LOC_SECTION_RE = re.compile(r"^(.+?) section$")

DEFAULT_LIKERT_CONSTRUCTS = ("support", "resistance", "workload_stress")


class HygieneInputError(Exception):
    """Unreadable inputs or wrong schema version (CLI exit 2)."""


@dataclass
class HygieneReport:
    passed: bool
    violations: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    report: dict[str, Any]
    report_sha256: str

    def to_json(self) -> str:
        return json.dumps(self.report, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass
class _Finding:
    check: str
    persona_id: str | None
    field_path: str
    detail_code: str
    other_persona_id: str | None = None
    other_field_path: str | None = None
    list_entry_id: str | None = None
    text_hash8: str | None = None
    is_warning: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "persona_id": self.persona_id,
            "field_path": self.field_path,
            "other_persona_id": self.other_persona_id,
            "other_field_path": self.other_field_path,
            "list_entry_id": self.list_entry_id,
            "detail_code": self.detail_code,
            "text_hash8": self.text_hash8,
        }


@dataclass
class _Ctx:
    freeze: bool
    violations: list[_Finding] = field(default_factory=list)
    warnings: list[_Finding] = field(default_factory=list)
    dispositions_declared: list[str] = field(default_factory=list)
    shared_by_design_report: list[dict[str, Any]] = field(default_factory=list)
    common_attributes_report: list[dict[str, Any]] = field(default_factory=list)
    given_as_input_hits: list[dict[str, Any]] = field(default_factory=list)

    def add(self, f: _Finding) -> None:
        if f.is_warning:
            self.warnings.append(f)
        else:
            self.violations.append(f)

    def warn_or_violate(self, *, freeze_codes: frozenset[str], finding: _Finding) -> None:
        if self.freeze and finding.detail_code in freeze_codes:
            finding.is_warning = False
            self.violations.append(finding)
        elif finding.detail_code in freeze_codes and not self.freeze:
            finding.is_warning = True
            self.warnings.append(finding)
        else:
            self.add(finding)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _canonical_json(obj: dict[str, Any]) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _normalize(text: str) -> str:
    s = unicodedata.normalize("NFKC", text)
    s = s.lower()
    s = s.replace("\u2018", "'").replace("\u2019", "'")
    s = s.replace("\u201c", '"').replace("\u201d", '"')
    s = re.sub(r"-\s*\n\s*", "", s)
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _words(text: str) -> list[str]:
    return _normalize(text).split() if _normalize(text) else []


def _text_hash8(text: str) -> str | None:
    w = _words(text)
    if len(w) < H4_RUN_WORDS:
        return None
    return hashlib.sha256(_normalize(text).encode("utf-8")).hexdigest()[:8]


def _is_placeholder(value: str) -> bool:
    t = value.strip().casefold()
    if t in PLACEHOLDERS:
        return True
    return t.startswith("lorem")


def _is_empty_leaf(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict)):
        return len(value) == 0
    return False


def _load_yaml_mapping(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = path.read_bytes()
    try:
        doc = yaml.safe_load(raw.decode("utf-8"))
    except yaml.YAMLError as e:
        raise HygieneInputError(f"YAML syntax error in {path.name}") from e
    if not isinstance(doc, dict):
        raise HygieneInputError(f"YAML root must be a mapping: {path.name}")
    return doc, raw


def _alias_paths_in_personas(fixture_text: str) -> list[tuple[str, str]]:
    """Return (persona_id, field_path) for each alias/merge value under a persona mapping."""
    try:
        events = list(yaml.parse(fixture_text))
    except yaml.YAMLError as e:
        raise HygieneInputError("YAML syntax error in fixture") from e
    hits: list[tuple[str, str]] = []
    struct: list[str] = []
    path: list[str] = []
    pending_key: str | None = None
    persona_id: str | None = None
    seq_next_index: list[int] = []

    def field_path_for_alias() -> str:
        if len(path) < 3 or path[0] != "personas" or not path[1].isdigit():
            return ""
        return ".".join(path[2:])

    def add_hit(field_path: str) -> None:
        if persona_id and field_path:
            hits.append((persona_id, field_path))

    for ev in events:
        kind = type(ev).__name__
        if kind in ("StreamStartEvent", "StreamEndEvent", "DocumentStartEvent", "DocumentEndEvent"):
            continue
        if kind == "MappingStartEvent":
            if (
                len(struct) >= 1
                and struct[-1] == "seq"
                and path == ["personas"]
                and seq_next_index
            ):
                idx = seq_next_index[-1]
                path.append(str(idx))
                seq_next_index[-1] = idx + 1
            struct.append("map")
            if pending_key:
                path.append(pending_key)
                pending_key = None
            continue
        if kind == "MappingEndEvent":
            if struct:
                struct.pop()
            if path:
                if len(path) == 2 and path[0] == "personas":
                    persona_id = None
                path.pop()
            pending_key = None
            continue
        if kind == "SequenceStartEvent":
            struct.append("seq")
            seq_next_index.append(0)
            if pending_key:
                path.append(pending_key)
                pending_key = None
            continue
        if kind == "SequenceEndEvent":
            if struct:
                struct.pop()
            if seq_next_index:
                seq_next_index.pop()
            if path and path[-1].isdigit():
                path.pop()
            continue
        if kind == "ScalarEvent":
            if not struct or struct[-1] != "map":
                continue
            if pending_key is None:
                pending_key = str(ev.value)
                continue
            if pending_key == "persona_id" and len(path) == 2 and path[0] == "personas":
                persona_id = str(ev.value)
            pending_key = None
            continue
        if kind == "AliasEvent":
            if pending_key == "<<":
                parent = field_path_for_alias()
                add_hit(f"{parent}.<<" if parent else "<<")
                pending_key = None
                continue
            if pending_key:
                path.append(pending_key)
                add_hit(field_path_for_alias())
                path.pop()
                pending_key = None
            continue
    return hits


def _persona_raw_map(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    personas = doc.get("personas")
    if not isinstance(personas, list):
        return out
    for p in personas:
        if isinstance(p, dict) and "persona_id" in p:
            out[str(p["persona_id"])] = p
    return out


def _get_path(data: dict[str, Any], dotted: str) -> Any:
    parts = dotted.split(".")
    cur: Any = data
    for part in parts:
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


class _MISSING_TYPE:
    pass


_MISSING = _MISSING_TYPE()


def _path_exists_in_persona(persona: dict[str, Any], dotted: str) -> bool:
    return _get_path(persona, dotted) is not _MISSING


def _iter_persona_leaves(persona: dict[str, Any]) -> list[tuple[str, Any]]:
    leaves: list[tuple[str, Any]] = []

    def walk(obj: Any, prefix: str) -> None:
        if isinstance(obj, dict):
            if not obj and prefix:
                leaves.append((prefix, obj))
                return
            for k, v in obj.items():
                p = f"{prefix}.{k}" if prefix else k
                walk(v, p)
        elif isinstance(obj, list):
            leaves.append((prefix, obj))
        else:
            leaves.append((prefix, obj))

    for top in list(H3_PERSONA_PREFIXES) + list(H3_PERSONA_SCALARS):
        if top in persona:
            walk(persona[top], top)
    return leaves


def _iter_scenario_leaves(doc: dict[str, Any]) -> list[tuple[str, Any]]:
    leaves: list[tuple[str, Any]] = []
    ctx = doc.get("context")
    if isinstance(ctx, dict):
        for k, v in ctx.items():
            leaves.append((f"context.{k}", v))
    groups = doc.get("groups")
    if isinstance(groups, list):
        leaves.append(("groups", groups))
    return leaves


def _is_h3_persona_path(field_path: str) -> bool:
    if field_path in H3_PERSONA_SCALARS:
        return True
    root = field_path.split(".", 1)[0]
    return root in H3_PERSONA_PREFIXES


def _basis_allowed(field_path: str, kind: str, basis: str) -> bool:
    base = field_path.split(".", 1)[0]
    if field_path == "persona_id":
        return basis == "scenario_construct"
    if field_path == "name":
        if kind == "role_class":
            return basis == "scenario_construct"
        return basis == "verbatim"
    if field_path == "role_level":
        return basis in ("inferred_from_table", "paraphrase")
    if field_path == "style_cues":
        if kind == "role_class":
            return basis in ("frozen_template", "verbatim", "paraphrase", "inferred_from_table")
        return basis in ("verbatim", "paraphrase", "inferred_from_table")
    if field_path in ("active_from_round", "active_until_round", "window_basis"):
        return basis in ("frozen_draw", "inferred_from_table", "paraphrase", "verbatim")
    if field_path == "absence_reason":
        return basis in ("verbatim", "paraphrase")
    return basis in ("verbatim", "paraphrase", "inferred_from_table")


def _cite_required(basis: str) -> bool:
    return basis not in ("frozen_draw", "frozen_template", "scenario_construct")


def _parse_loc(loc: str) -> tuple[str, Any] | None:
    loc = loc.strip()
    m = LOC_PAGE_RE.match(loc)
    if m:
        return ("page", int(m.group(1)))
    m = LOC_PAGES_RE.match(loc)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if b >= a:
            return ("pages", (a, b))
        return None
    m = LOC_TABLE_RE.match(loc)
    if m:
        return ("table", int(m.group(1)))
    m = LOC_FIGURE_RE.match(loc)
    if m:
        return ("figure", int(m.group(1)))
    m = LOC_SECTION_RE.match(loc)
    if m and m.group(1).strip():
        return ("section", m.group(1).strip())
    return None


def _page_in_range(page: int, pages: list[int], excluded: list[list[int]]) -> tuple[bool, str | None]:
    if len(pages) != 2 or pages[0] > pages[1]:
        return False, "provenance_schema_invalid"
    lo, hi = pages[0], pages[1]
    if page < lo or page > hi:
        return False, "page_out_of_range"
    for ex in excluded:
        if len(ex) == 2 and ex[0] <= page <= ex[1]:
            return False, "page_excluded"
    return True, None


def _loc_inventory_check(kind: str, num_or_name: Any, source_meta: dict[str, Any]) -> str | None:
    if kind == "table":
        tables = source_meta.get("tables")
        if isinstance(tables, list) and int(num_or_name) not in tables:
            return "loc_not_in_inventory"
    elif kind == "figure":
        figures = source_meta.get("figures")
        if isinstance(figures, list) and int(num_or_name) not in figures:
            return "loc_not_in_inventory"
    elif kind == "section":
        sections = source_meta.get("sections")
        if isinstance(sections, list) and num_or_name not in sections:
            return "loc_not_in_inventory"
    return None


def _validate_cite_list(
    cites: list[dict[str, Any]] | dict[str, Any] | None,
    *,
    sources: dict[str, Any],
    field_path: str,
    persona_id: str | None,
    ctx: _Ctx,
) -> None:
    if cites is None:
        ctx.add(
            _Finding("H2", persona_id, field_path, "cite_missing"),
        )
        return
    if isinstance(cites, dict):
        cites = [cites]
    if not cites:
        ctx.add(_Finding("H2", persona_id, field_path, "cite_missing"))
        return
    for cite in cites:
        if not isinstance(cite, dict):
            ctx.add(_Finding("H2", persona_id, field_path, "cite_missing"))
            continue
        src = cite.get("source")
        loc = cite.get("loc")
        if not isinstance(src, str) or src not in sources:
            ctx.add(_Finding("H2", persona_id, field_path, "source_unknown"))
            continue
        if not isinstance(loc, str):
            ctx.add(_Finding("H2", persona_id, field_path, "loc_grammar"))
            continue
        parsed = _parse_loc(loc)
        if parsed is None:
            ctx.add(_Finding("H2", persona_id, field_path, "loc_grammar"))
            continue
        meta = sources[src]
        if parsed[0] == "page":
            ok, code = _page_in_range(parsed[1], meta.get("pages", []), meta.get("excluded_pages", []))
            if not ok and code:
                ctx.add(_Finding("H2", persona_id, field_path, code))
        elif parsed[0] == "pages":
            a, b = parsed[1]
            for pg in (a, b):
                ok, code = _page_in_range(pg, meta.get("pages", []), meta.get("excluded_pages", []))
                if not ok and code:
                    ctx.add(_Finding("H2", persona_id, field_path, code))
        inv = _loc_inventory_check(parsed[0], parsed[1], meta)
        if inv:
            ctx.add(_Finding("H2", persona_id, field_path, inv))


def _field_entry(prov_persona: dict[str, Any], field_path: str) -> dict[str, Any] | None:
    fields = prov_persona.get("fields")
    if not isinstance(fields, dict):
        return None
    ent = fields.get(field_path)
    return ent if isinstance(ent, dict) else None


def _scenario_field_entry(provenance: dict[str, Any], field_path: str) -> dict[str, Any] | None:
    sf = provenance.get("scenario_fields")
    if not isinstance(sf, dict):
        return None
    ent = sf.get(field_path)
    return ent if isinstance(ent, dict) else None


def _contains_normalized(haystack: str, needle: str) -> bool:
    return _normalize(needle) in _normalize(haystack)


def _word_boundary_contains(haystack: str, phrase: str) -> bool:
    h = _normalize(haystack)
    p = _normalize(phrase)
    if not p:
        return False
    pw = p.split()
    if len(pw) < H8_WINDOW_WORDS:
        return re.search(r"(?<!\w)" + re.escape(p) + r"(?!\w)", h) is not None
    for i in range(len(pw) - H8_WINDOW_WORDS + 1):
        window = " ".join(pw[i : i + H8_WINDOW_WORDS])
        if window in h:
            return True
    return False


def _role_class_name_ok(role: str, name: str) -> bool:
    if _normalize(name) == _normalize(role):
        return True
    role_n = role.strip()
    name_s = name.strip()
    if not name_s.startswith(role_n):
        return False
    suffix = name_s[len(role_n) :].strip()
    if not suffix:
        return True
    if len(suffix) > 3:
        return False
    return suffix.replace(" ", "").isalnum()


def _section_dict(persona: dict[str, Any], section: str) -> dict[str, Any]:
    val = persona.get(section)
    return val if isinstance(val, dict) else {}


def _normalized_section(persona: dict[str, Any], section: str) -> str:
    d = _section_dict(persona, section)
    return _normalize(json.dumps(d, sort_keys=True))


def _collect_generator_text(
    doc: dict[str, Any],
    scenario: ScenarioConfig,
    style_template: str | None,
) -> list[tuple[str, str | None, str]]:
    """surface field_path, persona_id, text"""
    out: list[tuple[str, str | None, str]] = []
    out.append(("scenario.scenario_id", None, scenario.scenario_id))
    out.append(("scenario.name", None, scenario.name))
    for rk, rv in scenario.context.items():
        out.append(("scenario.context", None, f"{rk}: {rv}"))
    for rnd, text in scenario.policy_events.items():
        out.append(("scenario.policy_events", None, text))
    if scenario.roster_windows and scenario.roster_windows.handover_template:
        out.append(
            (
                "scenario.roster_windows.handover_template",
                None,
                scenario.roster_windows.handover_template,
            )
        )
    for k, v in scenario.prompt_variants.items():
        out.append(("scenario.prompt_variants", None, v))
    for g in scenario.groups:
        out.append(("scenario.groups", None, g.name))
    for construct, labels in scenario.likert_anchor_labels.items():
        out.append(("scenario.likert_anchor_labels", None, construct))
        for lab in labels:
            out.append(("scenario.likert_anchor_labels", None, lab))
    for p in scenario.personas:
        pid = p.persona_id
        out.append(("persona.persona_id", pid, pid))
        out.append(("persona.role", pid, p.role))
        out.append(("persona.name", pid, p.name))
        out.append(("persona.style_cues", pid, p.style_cues))
        for k, v in p.beliefs.items():
            out.append(("persona.beliefs", pid, f"{k}: {v}"))
        for k, v in p.psychological_profile.items():
            out.append(("persona.psychological_profile", pid, f"{k}: {v}"))
        for k, v in p.implementation_profile.items():
            out.append(("persona.implementation_profile", pid, f"{k}: {v}"))
        for k, v in p.identity.items():
            out.append(("persona.identity", pid, f"{k}: {v}"))
        for k, v in p.attitudes.items():
            out.append(("persona.attitudes", pid, f"{k}: {v}"))
        for k, v in p.personal_history.items():
            out.append(("persona.personal_history", pid, f"{k}: {v}"))
        if p.absence_reason:
            out.append(("persona.absence_reason", pid, p.absence_reason))
        if p.groups:
            out.append(("persona.groups", pid, " ".join(p.groups)))
        for k, v in p.initial_state.items():
            out.append(("persona.initial_state", pid, f"{k}: {v}"))
        for construct, labels in p.likert_anchor_labels.items():
            out.append(("persona.likert_anchor_labels", pid, construct))
            for lab in labels:
                out.append(("persona.likert_anchor_labels", pid, lab))
    if style_template:
        for pr in doc.get("personas") or []:
            if isinstance(pr, dict) and pr.get("style_cues") == style_template:
                out.append(("persona.style_cues", str(pr.get("persona_id")), style_template))
    return out


def _sort_findings(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def key(d: dict[str, Any]) -> tuple:
        return (
            d.get("check") or "",
            d.get("persona_id") or "",
            d.get("field_path") or "",
            d.get("other_persona_id") or "",
            d.get("detail_code") or "",
        )

    return sorted(items, key=key)


def _sort_hits(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        items,
        key=lambda d: (
            d.get("list_entry_id") or "",
            d.get("persona_id") or "",
            d.get("field_path") or "",
        ),
    )


def _parse_provenance(doc: dict[str, Any], fixture_name: str, ctx: _Ctx) -> dict[str, Any] | None:
    if doc.get("schema") != PROVENANCE_SCHEMA:
        raise HygieneInputError("unknown or absent provenance schema version")
    if doc.get("fixture") != fixture_name:
        ctx.add(_Finding("H0", None, "fixture", "provenance_fixture_mismatch"))
    sources = doc.get("sources")
    if not isinstance(sources, dict) or not sources:
        ctx.add(_Finding("H0", None, "sources", "provenance_schema_invalid"))
    else:
        for key, meta in sources.items():
            if not isinstance(meta, dict):
                ctx.add(_Finding("H0", None, f"sources.{key}", "provenance_schema_invalid"))
                continue
            pages = meta.get("pages")
            if not isinstance(pages, list) or len(pages) != 2:
                ctx.add(_Finding("H0", None, f"sources.{key}.pages", "provenance_schema_invalid"))
            elif pages[0] > pages[1]:
                ctx.add(_Finding("H0", None, f"sources.{key}.pages", "provenance_schema_invalid"))
            ex = meta.get("excluded_pages", [])
            if ex is not None:
                if not isinstance(ex, list):
                    ctx.add(_Finding("H0", None, f"sources.{key}.excluded_pages", "provenance_schema_invalid"))
                else:
                    for rng in ex:
                        if not isinstance(rng, list) or len(rng) != 2 or rng[0] > rng[1]:
                            ctx.add(
                                _Finding(
                                    "H0",
                                    None,
                                    f"sources.{key}.excluded_pages",
                                    "provenance_schema_invalid",
                                )
                            )
    personas = doc.get("personas")
    if not isinstance(personas, dict):
        ctx.add(_Finding("H0", None, "personas", "provenance_schema_invalid"))
    style_template = doc.get("role_class_style_template")
    if style_template is not None and (not isinstance(style_template, str) or not style_template.strip()):
        ctx.add(_Finding("H0", None, "role_class_style_template", "provenance_schema_invalid"))
    return doc


def _validate_anchor_schema(anchor: Any, persona_id: str, ctx: _Ctx) -> None:
    if not isinstance(anchor, dict):
        ctx.add(_Finding("H0", persona_id, "anchors", "provenance_schema_invalid"))
        return
    field = anchor.get("field")
    if not isinstance(field, str):
        ctx.add(_Finding("H0", persona_id, "anchors", "provenance_schema_invalid"))
        return
    root = field.split(".", 1)[0]
    if root not in ANCHOR_SECTIONS:
        ctx.add(_Finding("H0", persona_id, f"anchors.{field}", "provenance_schema_invalid"))


def _run_h0_fixture_load(
    doc: dict[str, Any],
    scenario: ScenarioConfig | None,
    ctx: _Ctx,
) -> ScenarioConfig | None:
    allowed = frozenset(list_allowed_corpus_paths())
    errors, _warnings = validate_scenario_document(doc, is_update=False, allowed_corpus_paths=allowed)
    if errors:
        ctx.add(_Finding("H0", None, "fixture", "fixture_invalid"))
        return None
    try:
        return scenario_from_mapping(doc)
    except (KeyError, TypeError, ValueError):
        ctx.add(_Finding("H0", None, "fixture", "fixture_invalid"))
        return None


def _run_h0_persona_provenance_sync(
    provenance: dict[str, Any],
    persona_map: dict[str, dict[str, Any]],
    ctx: _Ctx,
) -> dict[str, dict[str, Any]]:
    prov_personas = provenance.get("personas")
    kinds: dict[str, str] = {}
    if not isinstance(prov_personas, dict):
        return kinds
    fixture_ids = set(persona_map.keys())
    prov_ids = set(prov_personas.keys())
    for missing in fixture_ids - prov_ids:
        ctx.add(_Finding("H0", missing, "persona", "persona_set_mismatch"))
    for extra in prov_ids - fixture_ids:
        ctx.add(_Finding("H0", extra, "persona", "persona_set_mismatch"))
    for pid, block in prov_personas.items():
        if pid not in persona_map:
            continue
        if not isinstance(block, dict):
            ctx.add(_Finding("H0", pid, "persona", "provenance_schema_invalid"))
            continue
        kind = block.get("kind")
        if kind not in ("individual", "role_class"):
            ctx.add(_Finding("H0", pid, "kind", "provenance_schema_invalid"))
            continue
        kinds[pid] = kind
        if kind == "role_class" and "dispositions_not_in_source" in block:
            ctx.add(_Finding("H0", pid, "dispositions_not_in_source", "provenance_schema_invalid"))
        anchors = block.get("anchors", [])
        if kind == "individual":
            if not isinstance(anchors, list) or not anchors:
                pass  # H1 anchor_missing
            else:
                for anch in anchors:
                    _validate_anchor_schema(anch, pid, ctx)
        fields = block.get("fields", {})
        if isinstance(fields, dict):
            for fp in fields:
                if not _path_exists_in_persona(persona_map[pid], fp) and fp not in (
                    "role",
                    "name",
                    "role_level",
                    "style_cues",
                    "groups",
                    "absence_reason",
                    "active_from_round",
                    "active_until_round",
                    "window_basis",
                ):
                    # window fields exist as keys even when null in YAML
                    if fp in ("active_from_round", "active_until_round", "window_basis"):
                        if fp not in persona_map[pid]:
                            ctx.add(_Finding("H0", pid, fp, "field_path_missing"))
                    elif "." in fp:
                        if _get_path(persona_map[pid], fp) is _MISSING:
                            ctx.add(_Finding("H0", pid, fp, "field_path_missing"))
                    elif fp not in persona_map[pid]:
                        ctx.add(_Finding("H0", pid, fp, "field_path_missing"))
        if "dispositions_not_in_source" in block:
            ctx.dispositions_declared.append(pid)
    return kinds


def _check_network_csv(path: Path, ctx: _Ctx) -> str:
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
    except OSError as e:
        raise HygieneInputError(f"cannot read network CSV: {path}") from e
    digest = _sha256_file(path)
    rows = list(csv.reader(text.splitlines()))
    if not rows:
        ctx.add(_Finding("H0", None, "network_csv", "network_csv_not_identity_free"))
        return digest
    header = rows[0]
    if set(header) - ALLOWED_NETWORK_COLUMNS or len(header) != len(set(header)):
        ctx.add(_Finding("H0", None, "network_csv", "network_csv_not_identity_free"))
    col_idx = {h: i for i, h in enumerate(header)}
    for row in rows[1:]:
        if not row:
            continue
        for id_col in ("source_agent_id", "target_agent_id"):
            if id_col in col_idx:
                i = col_idx[id_col]
                if i >= len(row) or not NETWORK_ID_RE.match(row[i].strip()):
                    ctx.add(_Finding("H0", None, "network_csv", "network_csv_not_identity_free"))
        if "influence_weight" in col_idx:
            wi = col_idx["influence_weight"]
            if wi < len(row):
                try:
                    float(row[wi])
                except ValueError:
                    ctx.add(_Finding("H0", None, "network_csv", "network_csv_not_identity_free"))
    return digest


_FREEZE_WARN_CODES = frozenset(
    {
        "alias_other",
        "persona_id_not_neutral",
        "synthetic_demographics_injected",
        "likert_disabled",
        "roster_overlay_in_freeze",
        "population_overlay_in_freeze",
        "source_text_missing",
        "contamination_list_empty",
    }
)


def _has_dispositions_leaf(persona: dict[str, Any]) -> bool:
    for sec in ("attitudes", "beliefs"):
        d = persona.get(sec)
        if isinstance(d, dict):
            for v in d.values():
                if not _is_empty_leaf(v):
                    return True
    return False


def _run_h1_h2(
    *,
    doc: dict[str, Any],
    provenance: dict[str, Any],
    persona_map: dict[str, dict[str, Any]],
    kinds: dict[str, str],
    style_template: str | None,
    ctx: _Ctx,
) -> None:
    prov_personas = provenance.get("personas") or {}
    sources = provenance.get("sources") or {}
    for pid, persona in persona_map.items():
        kind = kinds.get(pid)
        if not kind:
            continue
        prov_p = prov_personas.get(pid) if isinstance(prov_personas, dict) else None
        if not isinstance(prov_p, dict):
            continue
        fields = prov_p.get("fields") or {}
        # H1 required scalars
        for req in ("role", "name", "role_level", "style_cues"):
            val = persona.get(req)
            if _is_empty_leaf(val):
                code = "required_empty" if isinstance(val, str) and not val.strip() else "required_missing"
                if isinstance(val, str) and val.strip() and _is_placeholder(str(val)):
                    code = "required_placeholder"
                elif isinstance(val, str) and not val.strip():
                    code = "required_empty"
                ctx.add(_Finding("H1", pid, req, code))
            elif isinstance(val, str) and _is_placeholder(val):
                ctx.add(_Finding("H1", pid, req, "required_placeholder"))
        # windows
        afr, aur = persona.get("active_from_round"), persona.get("active_until_round")
        if (afr is not None or aur is not None) and _is_empty_leaf(persona.get("window_basis")):
            ctx.add(_Finding("H1", pid, "window_basis", "required_missing"))
        if kind == "individual":
            has_disp = _has_dispositions_leaf(persona)
            declared = pid in ctx.dispositions_declared
            if has_disp and declared:
                ctx.add(_Finding("H1", pid, "dispositions", "dispositions_declaration_conflict"))
            elif not has_disp and not declared:
                ctx.add(_Finding("H1", pid, "dispositions", "required_missing"))
            anchors = prov_p.get("anchors")
            if not isinstance(anchors, list) or not anchors:
                ctx.add(_Finding("H1", pid, "anchors", "anchor_missing"))
            for sec in ("attitudes", "beliefs", "psychological_profile"):
                d = persona.get(sec)
                if isinstance(d, dict):
                    for k, v in d.items():
                        if not _is_empty_leaf(v):
                            if sec == "psychological_profile":
                                pass
            for sec in ("attitudes", "beliefs"):
                pass
        else:
            name_ent = fields.get("name") if isinstance(fields, dict) else None
            if isinstance(name_ent, dict):
                basis = name_ent.get("basis")
                if basis != "scenario_construct":
                    ctx.add(_Finding("H1", pid, "name", "role_class_named"))
            else:
                ctx.add(_Finding("H2", pid, "name", "cite_missing"))
            if not _role_class_name_ok(str(persona.get("role", "")), str(persona.get("name", ""))):
                ctx.add(_Finding("H1", pid, "name", "role_class_name_not_role_label"))
            for sec in ("attitudes", "beliefs", "psychological_profile"):
                d = persona.get(sec)
                if isinstance(d, dict):
                    for k, v in d.items():
                        if not _is_empty_leaf(v):
                            ctx.add(_Finding("H1", pid, f"{sec}.{k}", "role_class_dispositions"))
            sc_ent = fields.get("style_cues") if isinstance(fields, dict) else None
            if isinstance(sc_ent, dict) and sc_ent.get("basis") == "frozen_template":
                if style_template is None:
                    ctx.add(_Finding("H0", None, "role_class_style_template", "provenance_schema_invalid"))
                elif _normalize(str(persona.get("style_cues", ""))) != _normalize(style_template):
                    ctx.add(_Finding("H1", pid, "style_cues", "style_template_mismatch"))
        # H2 field entries
        if isinstance(fields, dict):
            for fp, ent in fields.items():
                if not isinstance(ent, dict):
                    continue
                basis = ent.get("basis")
                if not isinstance(basis, str):
                    ctx.add(_Finding("H2", pid, fp, "cite_missing"))
                    continue
                if kind == "role_class" and fp == "name" and basis == "verbatim":
                    ctx.add(_Finding("H1", pid, fp, "role_class_named"))
                if not _basis_allowed(fp, kind, basis):
                    ctx.add(_Finding("H2", pid, fp, "basis_not_allowed"))
                if _cite_required(basis):
                    cite = ent.get("cite")
                    if cite is None:
                        ctx.add(_Finding("H2", pid, fp, "cite_missing"))
                    else:
                        _validate_cite_list(cite, sources=sources, field_path=fp, persona_id=pid, ctx=ctx)
        disp = prov_p.get("dispositions_not_in_source")
        if isinstance(disp, dict):
            cite = disp.get("cite")
            _validate_cite_list(cite, sources=sources, field_path="dispositions_not_in_source", persona_id=pid, ctx=ctx)
    # scenario fields H2
    sf = provenance.get("scenario_fields")
    if isinstance(sf, dict):
        for fp, ent in sf.items():
            if not isinstance(ent, dict):
                continue
            basis = ent.get("basis")
            if not isinstance(basis, str):
                ctx.add(_Finding("H2", None, fp, "cite_missing"))
                continue
            if not _basis_allowed(fp, "individual", basis):
                ctx.add(_Finding("H2", None, fp, "basis_not_allowed"))
            if _cite_required(basis):
                cite = ent.get("cite")
                if cite is None:
                    ctx.add(_Finding("H2", None, fp, "cite_missing"))
                else:
                    _validate_cite_list(cite, sources=sources, field_path=fp, persona_id=None, ctx=ctx)
    extra_likert = provenance.get("extra_likert_constructs")
    if isinstance(extra_likert, dict):
        for name, ent in extra_likert.items():
            if not isinstance(ent, dict):
                continue
            _validate_cite_list(
                {"source": ent.get("source"), "loc": ent.get("loc")},
                sources=sources,
                field_path=f"extra_likert_constructs.{name}",
                persona_id=None,
                ctx=ctx,
            )


def _run_h3(
    *,
    doc: dict[str, Any],
    provenance: dict[str, Any],
    persona_map: dict[str, dict[str, Any]],
    kinds: dict[str, str],
    ctx: _Ctx,
) -> None:
    prov_personas = provenance.get("personas") or {}

    def has_sidecar_entry(pid: str | None, fp: str) -> bool:
        if pid is None:
            ent = _scenario_field_entry(provenance, fp)
            return ent is not None
        pp = prov_personas.get(pid) if isinstance(prov_personas, dict) else None
        if not isinstance(pp, dict):
            return False
        fields = pp.get("fields")
        return isinstance(fields, dict) and fp in fields

    for pid, persona in persona_map.items():
        for fp, val in _iter_persona_leaves(persona):
            if not _is_h3_persona_path(fp):
                continue
            if _is_empty_leaf(val):
                continue
            if not has_sidecar_entry(pid, fp):
                ctx.add(_Finding("H3", pid, fp, "uncited_content"))
            if isinstance(val, str) and _is_placeholder(val):
                ctx.add(_Finding("H3", pid, fp, "placeholder_content"))
        # initial_state
        init = persona.get("initial_state")
        if isinstance(init, dict):
            for key, val in init.items():
                neutral_val = NEUTRAL_INITIAL_STATE.get(key)
                same = val == neutral_val or (
                    key in ("support_level", "resistance_level", "workload_stress")
                    and neutral_val is not None
                    and abs(float(val) - float(neutral_val)) < 1e-9
                )
                if key not in NEUTRAL_INITIAL_STATE or not same:
                    fp = f"initial_state.{key}"
                    if not has_sidecar_entry(pid, fp):
                        ctx.add(_Finding("H3", pid, fp, "initial_state_uncited"))
            for key in init:
                pass
            for key in NEUTRAL_INITIAL_STATE:
                if key in init:
                    continue
            extra_keys = set(init) - set(NEUTRAL_INITIAL_STATE)
            for key in extra_keys:
                if not has_sidecar_entry(pid, f"initial_state.{key}"):
                    ctx.add(_Finding("H3", pid, f"initial_state.{key}", "initial_state_uncited"))

    for fp, val in _iter_scenario_leaves(doc):
        if _is_empty_leaf(val):
            continue
        if not has_sidecar_entry(None, fp):
            ctx.add(_Finding("H3", None, fp, "uncited_content"))
        if isinstance(val, str) and _is_placeholder(val):
            ctx.add(_Finding("H3", None, fp, "placeholder_content"))


def _leaf_string_values(val: Any) -> list[str]:
    if isinstance(val, str):
        return [val]
    if isinstance(val, list):
        out: list[str] = []
        for item in val:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, (int, float)):
                out.append(str(item))
        return out
    if isinstance(val, (int, float)):
        return [str(val)]
    return []


def _run_h4_h5(
    *,
    doc: dict[str, Any],
    provenance: dict[str, Any],
    persona_map: dict[str, dict[str, Any]],
    kinds: dict[str, str],
    alias_hits: list[tuple[str, str]],
    ctx: _Ctx,
) -> None:
    prov_personas = provenance.get("personas") or {}
    quotes: dict[str, tuple[str, str]] = {}
    facts: dict[str, tuple[str, str]] = {}
    anchor_fields: set[tuple[str, str]] = set()

    for pid, block in (prov_personas.items() if isinstance(prov_personas, dict) else []):
        if not isinstance(block, dict):
            continue
        for anch in block.get("anchors") or []:
            if not isinstance(anch, dict):
                continue
            field = str(anch.get("field", ""))
            anchor_fields.add((pid, field))
            atype = anch.get("type")
            if atype == "quotation":
                q = str(anch.get("quote", ""))
                nq = _normalize(q)
                if nq in quotes:
                    o_pid, o_field = quotes[nq]
                    pair = sorted([pid, o_pid])
                    ctx.add(
                        _Finding(
                            "H4",
                            pair[0],
                            field,
                            "quote_shared",
                            other_persona_id=pair[1],
                            text_hash8=_text_hash8(q),
                        )
                    )
                else:
                    quotes[nq] = (pid, field)
                # anchor in field
                persona = persona_map.get(pid, {})
                fval = _get_path(persona, field)
                if fval is not _MISSING and not _anchor_in_field(fval, q):
                    ctx.add(_Finding("H4", pid, field, "anchor_not_in_field", text_hash8=_text_hash8(q)))
            elif atype == "bio_fact":
                val = str(anch.get("value", ""))
                nv = _normalize(val)
                if nv in facts:
                    o_pid, o_f = facts[nv]
                    pair = sorted([pid, o_pid])
                    ctx.add(
                        _Finding(
                            "H4",
                            pair[0],
                            field,
                            "fact_shared",
                            other_persona_id=pair[1],
                            text_hash8=_text_hash8(val),
                        )
                    )
                else:
                    facts[nv] = (pid, field)
                persona = persona_map.get(pid, {})
                fval = _get_path(persona, field)
                if fval is not _MISSING and not _anchor_in_field(fval, val):
                    ctx.add(_Finding("H4", pid, field, "anchor_not_in_field", text_hash8=_text_hash8(val)))

    # common_attributes / shared_by_design
    sbd_exempt: set[tuple[str, str, str]] = set()
    sbd_entries: list[dict[str, Any]] = []
    ca_exempt: set[tuple[str, str, str]] = set()
    for entry in provenance.get("shared_by_design") or []:
        if not isinstance(entry, dict):
            continue
        eid = str(entry.get("id", ""))
        personas = entry.get("personas") or []
        field = str(entry.get("field", ""))
        if not isinstance(personas, list) or len(personas) < 2:
            continue
        kinds_ok = all(kinds.get(p) == "role_class" for p in personas)
        if not kinds_ok:
            for p in personas:
                if kinds.get(p) == "individual":
                    ctx.add(_Finding("H4", p, field, "shared_by_design_individual"))
            continue
        entry_rec = {"entry_id": eid, "persona_ids": sorted(personas), "field_path": field}
        ctx.shared_by_design_report.append(entry_rec)
        sbd_entries.append(entry_rec)
        for i, p1 in enumerate(personas):
            for p2 in personas[i + 1 :]:
                sbd_exempt.add(tuple(sorted((p1, p2))) + (field,))

    for entry in provenance.get("common_attributes") or []:
        if not isinstance(entry, dict):
            continue
        eid = str(entry.get("id", ""))
        personas = entry.get("personas") or []
        field = str(entry.get("field", ""))
        if not isinstance(personas, list) or len(personas) < 2:
            continue
        if not all(kinds.get(p) == "individual" for p in personas):
            continue
        for p in personas:
            if (p, field) in anchor_fields:
                ctx.add(_Finding("H4", p, field, "anchor_in_common_attribute"))
        ctx.common_attributes_report.append(
            {"entry_id": eid, "persona_ids": sorted(personas), "field_path": field}
        )
        for i, p1 in enumerate(personas):
            for p2 in personas[i + 1 :]:
                ca_exempt.add(tuple(sorted((p1, p2))) + (field,))

    # text runs and sections
    pids = sorted(persona_map.keys())
    leaves_by_persona: dict[str, list[tuple[str, Any, str | None]]] = {}
    for pid, persona in persona_map.items():
        lb: list[tuple[str, Any, str | None]] = []
        pp = prov_personas.get(pid) if isinstance(prov_personas, dict) else {}
        fields = pp.get("fields") if isinstance(pp, dict) else {}
        for fp, val in _iter_persona_leaves(persona):
            basis = None
            if isinstance(fields, dict) and fp in fields:
                basis = fields[fp].get("basis")
            lb.append((fp, val, basis))
        leaves_by_persona[pid] = lb

    for i, p1 in enumerate(pids):
        for p2 in pids[i + 1 :]:
            for fp1, v1, b1 in leaves_by_persona[p1]:
                if b1 == "frozen_template":
                    continue
                for fp2, v2, b2 in leaves_by_persona[p2]:
                    if b2 == "frozen_template":
                        continue
                    pair_key = tuple(sorted((p1, p2)))
                    if (pair_key + (fp1,)) in sbd_exempt and fp1 == fp2:
                        continue
                    if isinstance(v1, str) and isinstance(v2, str):
                        _check_text_run_shared(p1, fp1, v1, p2, fp2, v2, ctx)
                    # section identical
            for sec in (
                "identity",
                "attitudes",
                "personal_history",
                "beliefs",
                "psychological_profile",
                "implementation_profile",
            ):
                s1 = _normalized_section(persona_map[p1], sec)
                s2 = _normalized_section(persona_map[p2], sec)
                if not s1 or s1 != s2:
                    continue
                if _shared_section_exempt(persona_map, p1, p2, sec, sbd_entries):
                    continue
                ctx.add(
                    _Finding(
                        "H4",
                        sorted((p1, p2))[0],
                        sec,
                        "section_identical",
                        other_persona_id=sorted((p1, p2))[1],
                    )
                )
            # value_identical individuals
            if kinds.get(p1) == "individual" and kinds.get(p2) == "individual":
                for sec in ("identity", "personal_history"):
                    d1 = _section_dict(persona_map[p1], sec)
                    d2 = _section_dict(persona_map[p2], sec)
                    for k1, v1 in d1.items():
                        for k2, v2 in d2.items():
                            if _is_empty_leaf(v1) or _is_empty_leaf(v2):
                                continue
                            if _normalize(str(v1)) == _normalize(str(v2)):
                                fp = f"{sec}.{k1}"
                                fp2 = f"{sec}.{k2}"
                                ex_key = tuple(sorted((p1, p2))) + (fp,)
                                if ex_key in ca_exempt or (tuple(sorted((p1, p2))) + (fp2,)) in ca_exempt:
                                    continue
                                ctx.add(
                                    _Finding(
                                        "H4",
                                        sorted((p1, p2))[0],
                                        fp,
                                        "value_identical",
                                        other_persona_id=sorted((p1, p2))[1],
                                        other_field_path=fp2,
                                        text_hash8=_text_hash8(str(v1)),
                                    )
                                )

    for persona_id, field_path in alias_hits:
        if _is_h3_persona_path(field_path) or field_path.split(".", 1)[0] in H3_PERSONA_PREFIXES:
            ctx.add(_Finding("H5", persona_id, field_path, "alias_identity"))
        else:
            ctx.warn_or_violate(
                freeze_codes=frozenset({"alias_other"}),
                finding=_Finding("H5", persona_id, field_path, "alias_other", is_warning=True),
            )


def _shared_section_exempt(
    persona_map: dict[str, dict[str, Any]],
    p1: str,
    p2: str,
    section: str,
    sbd_entries: list[dict[str, Any]],
) -> bool:
    leaves: set[str] = set()
    for pid in (p1, p2):
        for fp, val in _iter_persona_leaves(persona_map[pid]):
            if fp.startswith(section + ".") and not _is_empty_leaf(val):
                leaves.add(fp)
    if not leaves:
        return True
    covered: set[str] = set()
    for ent in sbd_entries:
        ids = ent.get("persona_ids") or []
        if p1 in ids and p2 in ids:
            covered.add(str(ent.get("field_path")))
    return leaves <= covered


def _anchor_in_field(field_val: Any, needle: str) -> bool:
    nn = _normalize(needle)
    for piece in _leaf_string_values(field_val):
        if re.search(r"(?<!\w)" + re.escape(nn) + r"(?!\w)", _normalize(piece)):
            return True
    return False


def _check_text_run_shared(p1: str, fp1: str, v1: str, p2: str, fp2: str, v2: str, ctx: _Ctx) -> None:
    w1 = _words(v1)
    w2 = _words(v2)
    if len(w1) < H4_RUN_WORDS or len(w2) < H4_RUN_WORDS:
        return
    for i in range(len(w1) - H4_RUN_WORDS + 1):
        run = " ".join(w1[i : i + H4_RUN_WORDS])
        blob2 = " ".join(w2)
        if run in blob2:
            pair = sorted([p1, p2])
            ctx.add(
                _Finding(
                    "H4",
                    pair[0],
                    fp1,
                    "text_run_shared",
                    other_persona_id=pair[1],
                    other_field_path=fp2,
                    text_hash8=_text_hash8(run),
                )
            )
            return


def _run_h6(doc: dict[str, Any], persona_map: dict[str, dict[str, Any]], provenance: dict[str, Any], ctx: _Ctx) -> None:
    likert_on = bool(doc.get("likert_self_report_enabled"))
    if not likert_on:
        ctx.warn_or_violate(
            freeze_codes=frozenset({"likert_disabled"}),
            finding=_Finding("H6", None, "likert_self_report_enabled", "likert_disabled", is_warning=True),
        )
        return
    labels = doc.get("likert_anchor_labels") or {}
    if not isinstance(labels, dict):
        labels = {}
    extra = provenance.get("extra_likert_constructs") or {}

    def _check_likert_list(
        lab_list: Any,
        *,
        persona_id: str | None,
        construct: str,
    ) -> None:
        fp = f"likert_anchor_labels.{construct}"
        if construct not in DEFAULT_LIKERT_CONSTRUCTS and construct not in extra:
            ctx.add(_Finding("H6", persona_id, fp, "likert_extra_uncited"))
        if not _labels_valid(lab_list):
            ctx.add(_Finding("H6", persona_id, fp, "likert_labels_invalid"))
            return
        normed = [str(x).strip().casefold() for x in lab_list]
        if len(set(normed)) != 6:
            ctx.add(_Finding("H6", persona_id, fp, "likert_labels_not_distinct"))

    for construct in DEFAULT_LIKERT_CONSTRUCTS:
        if construct not in labels:
            ctx.add(_Finding("H6", None, f"likert_anchor_labels.{construct}", "likert_default_missing"))
    for construct, val in labels.items():
        if construct not in DEFAULT_LIKERT_CONSTRUCTS:
            _check_likert_list(val, persona_id=None, construct=str(construct))
        else:
            if not _labels_valid(val):
                ctx.add(
                    _Finding("H6", None, f"likert_anchor_labels.{construct}", "likert_labels_invalid")
                )
            else:
                normed = [str(x).strip().casefold() for x in val]
                if len(set(normed)) != 6:
                    ctx.add(
                        _Finding(
                            "H6",
                            None,
                            f"likert_anchor_labels.{construct}",
                            "likert_labels_not_distinct",
                        )
                    )
    for pid, persona in persona_map.items():
        pl = persona.get("likert_anchor_labels")
        if not isinstance(pl, dict):
            continue
        for construct, val in pl.items():
            _check_likert_list(val, persona_id=pid, construct=str(construct))


def _sources_needing_extract(provenance: dict[str, Any]) -> set[str]:
    needed: set[str] = set()
    prov_personas = provenance.get("personas") or {}
    if isinstance(prov_personas, dict):
        for block in prov_personas.values():
            if not isinstance(block, dict):
                continue
            fields = block.get("fields") or {}
            if isinstance(fields, dict):
                for ent in fields.values():
                    if isinstance(ent, dict) and ent.get("basis") == "verbatim":
                        for c in ent.get("cite") or []:
                            if isinstance(c, dict) and isinstance(c.get("source"), str):
                                needed.add(c["source"])
            for anch in block.get("anchors") or []:
                if isinstance(anch, dict) and anch.get("type") == "quotation":
                    cite = anch.get("cite")
                    if isinstance(cite, dict) and isinstance(cite.get("source"), str):
                        needed.add(cite["source"])
    return needed


def _run_h7(
    provenance: dict[str, Any],
    persona_map: dict[str, dict[str, Any]],
    source_texts: dict[str, str],
    ctx: _Ctx,
) -> None:
    needed = _sources_needing_extract(provenance)
    for src in needed:
        if src not in source_texts:
            if ctx.freeze:
                ctx.add(_Finding("H7", None, f"source:{src}", "source_text_missing"))
            else:
                ctx.add(
                    _Finding(
                        "H7",
                        None,
                        f"source:{src}",
                        "source_text_not_checked",
                        is_warning=True,
                    )
                )
    prov_personas = provenance.get("personas") or {}
    if not isinstance(prov_personas, dict):
        return
    for pid, block in prov_personas.items():
        if not isinstance(block, dict):
            continue
        persona = persona_map.get(pid, {})
        fields = block.get("fields") or {}
        if isinstance(fields, dict):
            for fp, ent in fields.items():
                if not isinstance(ent, dict) or ent.get("basis") != "verbatim":
                    continue
                cite = ent.get("cite")
                cites = cite if isinstance(cite, list) else [cite] if isinstance(cite, dict) else []
                src_key = cites[0].get("source") if cites else None
                if not isinstance(src_key, str) or src_key not in source_texts:
                    continue
                extract = source_texts[src_key]
                val = _get_path(persona, fp)
                if val is _MISSING:
                    val = persona.get(fp)
                if isinstance(val, str) and not _contains_normalized(extract, val):
                    ctx.add(
                        _Finding(
                            "H7",
                            pid,
                            fp,
                            "verbatim_not_in_source",
                            text_hash8=_text_hash8(val),
                        )
                    )
        for anch in block.get("anchors") or []:
            if not isinstance(anch, dict) or anch.get("type") != "quotation":
                continue
            cite = anch.get("cite")
            src_key = cite.get("source") if isinstance(cite, dict) else None
            quote = str(anch.get("quote", ""))
            if isinstance(src_key, str) and src_key in source_texts:
                if not _contains_normalized(source_texts[src_key], quote):
                    ctx.add(
                        _Finding(
                            "H7",
                            pid,
                            str(anch.get("field", "anchors")),
                            "quote_not_in_source",
                            text_hash8=_text_hash8(quote),
                        )
                    )


def _parse_contamination_list(path: Path) -> dict[str, Any]:
    """Parse contamination list YAML.

    Entries may use ``phrases: []`` (effectively empty for freeze); blank phrase strings,
    missing ids/classes, or a wrong schema version remain input errors (exit 2).
    """
    doc, _ = _load_yaml_mapping(path)
    if doc.get("schema") != CONTAMINATION_SCHEMA:
        raise HygieneInputError("unknown or absent contamination list schema version")
    entries = doc.get("entries")
    if entries is None:
        entries = []
    if not isinstance(entries, list):
        raise HygieneInputError("contamination list entries must be a list")
    for ent in entries:
        if not isinstance(ent, dict):
            raise HygieneInputError("contamination list entry must be a mapping")
        if not ent.get("id"):
            raise HygieneInputError("contamination list entry missing id")
        cls = ent.get("class")
        if cls not in ("can_emerge", "given_as_input"):
            raise HygieneInputError("contamination list entry has unknown class")
        phrases = ent.get("phrases")
        if not isinstance(phrases, list):
            raise HygieneInputError("contamination list entry phrases invalid")
        for p in phrases:
            if not isinstance(p, str) or not p.strip():
                raise HygieneInputError("contamination list entry phrases invalid")
    return doc


def _run_h8(
    *,
    doc: dict[str, Any],
    scenario: ScenarioConfig,
    contamination: dict[str, Any] | None,
    style_template: str | None,
    ctx: _Ctx,
) -> None:
    if contamination is None:
        if ctx.freeze:
            ctx.add(_Finding("H8", None, "contamination_list", "contamination_list_empty"))
        else:
            ctx.add(
                _Finding(
                    "H8",
                    None,
                    "contamination_list",
                    "contamination_scan_skipped",
                    is_warning=True,
                )
            )
        return
    entries = contamination.get("entries") or []
    has_can = any(
        isinstance(e, dict) and e.get("class") == "can_emerge" and (e.get("phrases") or [])
        for e in entries
    )
    if not has_can:
        ctx.warn_or_violate(
            freeze_codes=frozenset({"contamination_list_empty"}),
            finding=_Finding("H8", None, "contamination_list", "contamination_list_empty"),
        )
        if ctx.freeze:
            return
    surfaces = _collect_generator_text(doc, scenario, style_template)
    for ent in entries:
        if not isinstance(ent, dict):
            continue
        eid = str(ent.get("id"))
        cls = ent.get("class")
        for phrase in ent.get("phrases") or []:
            if not isinstance(phrase, str):
                continue
            for surface, persona_id, text in surfaces:
                if not _word_boundary_contains(text, phrase):
                    continue
                fp = surface.replace("scenario.", "").replace("persona.", "")
                if cls == "given_as_input":
                    ctx.given_as_input_hits.append(
                        {
                            "list_entry_id": eid,
                            "persona_id": persona_id,
                            "field_path": surface,
                        }
                    )
                else:
                    ctx.add(
                        _Finding(
                            "H8",
                            persona_id,
                            surface,
                            "contamination_hit",
                            list_entry_id=eid,
                            text_hash8=None,
                        )
                    )


def check_fixture(
    fixture_path: str | Path,
    provenance_path: str | Path,
    *,
    source_texts: dict[str, str] | None = None,
    source_text_paths: dict[str, Path] | None = None,
    contamination_list: str | Path | None = None,
    network_csv: str | Path | None = None,
    roster_csv: str | Path | None = None,
    population_csv: str | Path | None = None,
    freeze: bool = False,
) -> HygieneReport:
    fixture_path = Path(fixture_path)
    provenance_path = Path(provenance_path)
    if not fixture_path.is_file():
        raise HygieneInputError(f"fixture not found: {fixture_path}")
    if not provenance_path.is_file():
        raise HygieneInputError(f"provenance not found: {provenance_path}")

    ctx = _Ctx(freeze=freeze)
    source_texts = dict(source_texts or {})
    source_text_paths = dict(source_text_paths or {})

    fixture_sha = _sha256_file(fixture_path)
    fixture_text = fixture_path.read_text(encoding="utf-8")
    fixture_name = fixture_path.name

    prov_doc, _prov_bytes = _load_yaml_mapping(provenance_path)
    prov_sha = _sha256_file(provenance_path)

    try:
        doc = yaml.safe_load(fixture_text)
    except yaml.YAMLError as e:
        raise HygieneInputError("YAML syntax error in fixture") from e
    if not isinstance(doc, dict):
        raise HygieneInputError("fixture root must be a mapping")

    alias_hits = _alias_paths_in_personas(fixture_text)

    provenance = _parse_provenance(prov_doc, fixture_name, ctx) or prov_doc
    style_template = provenance.get("role_class_style_template")
    if style_template is not None:
        style_template = str(style_template)

    scenario = _run_h0_fixture_load(doc, None, ctx)
    persona_map = _persona_raw_map(doc)

    kinds = _run_h0_persona_provenance_sync(provenance, persona_map, ctx)

    network_sha = None
    if network_csv is not None:
        network_sha = _check_network_csv(Path(network_csv), ctx)

    if roster_csv is not None:
        code = "roster_overlay_in_freeze" if freeze else "roster_overlay_not_checked"
        f = _Finding("H0", None, "roster_csv", code, is_warning=not freeze)
        ctx.add(f)

    if population_csv is not None:
        code = "population_overlay_in_freeze" if freeze else "population_overlay_not_checked"
        f = _Finding("H0", None, "population_csv", code, is_warning=not freeze)
        ctx.add(f)

    for pid in persona_map:
        if not PERSONA_ID_NEUTRAL_RE.match(pid):
            ctx.warn_or_violate(
                freeze_codes=frozenset({"persona_id_not_neutral"}),
                finding=_Finding("H0", pid, "persona_id", "persona_id_not_neutral", is_warning=True),
            )

    if RUNTIME_INJECTS_SYNTHETIC_DEMOGRAPHICS:
        ctx.warn_or_violate(
            freeze_codes=frozenset({"synthetic_demographics_injected"}),
            finding=_Finding(
                "H0",
                None,
                "runtime",
                "synthetic_demographics_injected",
                is_warning=True,
            ),
        )

    source_text_sha: dict[str, str] = {}
    all_source_keys = set(source_texts) | set(source_text_paths)
    for key in sorted(all_source_keys):
        if key in source_text_paths:
            source_text_sha[key] = _sha256_file(source_text_paths[key])
            if key not in source_texts:
                source_texts[key] = source_text_paths[key].read_text(encoding="utf-8")
        elif key in source_texts:
            source_text_sha[key] = _sha256_bytes(source_texts[key].encode("utf-8"))

    contamination_doc = None
    contamination_sha = None
    contamination_counts = None
    if contamination_list is not None:
        cpath = Path(contamination_list)
        if not cpath.is_file():
            raise HygieneInputError(f"contamination list not found: {cpath}")
        contamination_doc = _parse_contamination_list(cpath)
        contamination_sha = _sha256_file(cpath)
        entries = contamination_doc.get("entries") or []
        contamination_counts = {
            "can_emerge": sum(1 for e in entries if isinstance(e, dict) and e.get("class") == "can_emerge"),
            "given_as_input": sum(
                1 for e in entries if isinstance(e, dict) and e.get("class") == "given_as_input"
            ),
        }

    if scenario is not None:
        _run_h1_h2(
            doc=doc,
            provenance=provenance,
            persona_map=persona_map,
            kinds=kinds,
            style_template=style_template,
            ctx=ctx,
        )
        _run_h3(doc=doc, provenance=provenance, persona_map=persona_map, kinds=kinds, ctx=ctx)
        _run_h4_h5(
            doc=doc,
            provenance=provenance,
            persona_map=persona_map,
            kinds=kinds,
            alias_hits=alias_hits,
            ctx=ctx,
        )
        _run_h6(doc, persona_map, provenance, ctx)
        _run_h7(provenance, persona_map, source_texts, ctx)
        _run_h8(
            doc=doc,
            scenario=scenario,
            contamination=contamination_doc,
            style_template=style_template,
            ctx=ctx,
        )

    violations = _sort_findings([f.as_dict() for f in ctx.violations])
    warnings = _sort_findings([f.as_dict() for f in ctx.warnings])

    kind_counts = {"individual": 0, "role_class": 0}
    for k in kinds.values():
        kind_counts[k] = kind_counts.get(k, 0) + 1
    persona_kinds = dict(sorted(kinds.items()))
    persona_kinds_sha = hashlib.sha256(_canonical_json(persona_kinds).encode("utf-8")).hexdigest()

    style_template_sha = None
    if isinstance(style_template, str) and style_template.strip():
        style_template_sha = _sha256_bytes(style_template.encode("utf-8"))

    counts: dict[str, int] = {}
    for v in violations:
        counts[v["check"]] = counts.get(v["check"], 0) + 1

    passed = len(violations) == 0
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    report_body: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "script_version": SCRIPT_VERSION,
        "mode": "freeze" if freeze else "default",
        "fixture_name": fixture_name,
        "fixture_sha256": fixture_sha,
        "provenance_sha256": prov_sha,
        "source_text_sha256": dict(sorted(source_text_sha.items())),
        "contamination_list_sha256": contamination_sha,
        "contamination_list_counts": contamination_counts,
        "network_csv_sha256": network_sha,
        "style_template_sha256": style_template_sha,
        "h4_run_words": H4_RUN_WORDS,
        "h8_window_words": H8_WINDOW_WORDS,
        "persona_kinds": persona_kinds,
        "kind_counts": kind_counts,
        "persona_kinds_sha256": persona_kinds_sha,
        "dispositions_not_in_source": sorted(ctx.dispositions_declared),
        "passed": passed,
        "violations": violations,
        "warnings": warnings,
        "counts": dict(sorted(counts.items())),
        "shared_by_design": sorted(
            ctx.shared_by_design_report, key=lambda x: (x.get("entry_id"), x.get("field_path"))
        ),
        "common_attributes": sorted(
            ctx.common_attributes_report, key=lambda x: (x.get("entry_id"), x.get("field_path"))
        ),
        "given_as_input_hits": _sort_hits(ctx.given_as_input_hits),
    }

    report_sha256 = hashlib.sha256(_canonical_json(report_body).encode("utf-8")).hexdigest()
    full_report = {**report_body, "report_sha256": report_sha256, "generated_at": generated_at}

    return HygieneReport(
        passed=passed,
        violations=violations,
        warnings=warnings,
        report=full_report,
        report_sha256=report_sha256,
    )