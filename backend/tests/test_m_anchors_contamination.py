"""M-anchors contamination engine (H8): spec v3 §7 T19–T22, T38."""

from __future__ import annotations

import json
import re
from typing import Any, Callable

import pytest

from test_m_anchors_support import ANY as ANY_CHECK
from test_m_anchors_support import (
    ABSENT_PHRASE,
    LIKERT_LABELS,
    LIST_SCHEMA,
    SRC_KEY,
    STYLE_TEMPLATE,
    SURFACES_22,
    Case,
    V,
    W,
    assert_clean,
    assert_violation,
    check,
    entry,
    gate,
    patch_demographics_off,
    validate_mapping,
)

HIT_PHRASE = "the quiet harbour bell rings for every staff meeting"  # 9 words


def _list(c: Case, *entries: dict[str, Any]) -> None:
    c.clist = {"schema": LIST_SCHEMA, "entries": list(entries)}


def _hit_list(c: Case, phrase: str = HIT_PHRASE, cls: str = "can_emerge", eid: str = "prop_hit") -> None:
    _list(c, {"id": eid, "class": cls, "phrases": [phrase]})


# ---------------------------------------------------------------------------
# T19: one H8 hit per surface family
# ---------------------------------------------------------------------------


def _s_identity(c: Case) -> None:
    c.set_field("actor_01", "identity.note", f"Often says {HIT_PHRASE}.", "paraphrase", "p. 8")


def _s_style(c: Case) -> None:
    c.p("actor_00")["style_cues"] = f"Speaks plainly; {HIT_PHRASE}."


def _s_context(c: Case) -> None:
    c.fixture["context"]["note"] = f"Locals say {HIT_PHRASE}."
    c.sidecar["scenario_fields"]["context.note"] = entry("paraphrase", "p. 2")


def _s_policy(c: Case) -> None:
    c.fixture["policy_events"][2] = f"Bulletin: {HIT_PHRASE}."


def _s_handover(c: Case) -> None:
    c.fixture["roster_windows"] = {"absence_notice_scope": "all_inactive", "handover_template": f"Welcome {{name}}. {HIT_PHRASE}."}


def _s_absence(c: Case) -> None:
    c.set_field("actor_00", "absence_reason", f"Away because {HIT_PHRASE}.", "paraphrase", "p. 12")


def _s_variants(c: Case) -> None:
    c.fixture["prompt_variants"] = {"p1": f"Variant framing: {HIT_PHRASE}."}


def _s_groups(c: Case) -> None:
    c.fixture["groups"] = [{"group_id": "g_one", "name": f"Group where {HIT_PHRASE}"}]
    c.sidecar["scenario_fields"]["groups"] = entry("inferred_from_table", "Table 2")


def _s_name(c: Case) -> None:
    c.fixture["name"] = f"Case where {HIT_PHRASE}"


def _s_likert(c: Case) -> None:
    labels = list(LIKERT_LABELS)
    labels[0] = HIT_PHRASE
    c.fixture["likert_anchor_labels"]["support"] = labels


def _s_posture(c: Case) -> None:
    c.p("actor_00")["initial_state"] = {"belief_posture": HIT_PHRASE}
    c.fields("actor_00")["initial_state.belief_posture"] = entry("paraphrase", "p. 5")


def _s_template(c: Case) -> None:
    t = f"{STYLE_TEMPLATE} {HIT_PHRASE}."
    c.sidecar["role_class_style_template"] = t
    c.p("actor_02")["style_cues"] = t


# (setup, expected persona_id or ANY-sentinel None-able, field_path needle, exactly one hit?)
SURFACE_CASES: dict[str, tuple[Callable[[Case], None], Any, str, bool]] = {
    "identity": (_s_identity, "actor_01", "identity", True),
    "style_cues": (_s_style, "actor_00", "style_cues", True),
    "context": (_s_context, None, "context", True),
    "policy_events": (_s_policy, None, "policy_events", True),
    "handover_template": (_s_handover, None, "handover_template", True),
    "absence_reason": (_s_absence, "actor_00", "absence_reason", True),
    "prompt_variants": (_s_variants, None, "prompt_variants", True),
    "scenario_groups": (_s_groups, None, "groups", True),
    "scenario_name": (_s_name, None, "name", True),
    "likert_label": (_s_likert, None, "likert_anchor_labels", True),
    "belief_posture": (_s_posture, "actor_00", "initial_state", True),
    "style_template": (_s_template, "skip", "style", False),
}


@pytest.mark.parametrize("surface", list(SURFACE_CASES))
def test_T19_hit_per_surface(tmp_path, surface):
    setup, pid, needle, exactly_one = SURFACE_CASES[surface]
    c = Case()
    setup(c)
    _hit_list(c)
    assert validate_mapping(c.fixture)[0] == []
    r = check(tmp_path, c)
    hits = V(r.report, "H8", "contamination_hit")
    assert hits and r.code == 1, r.summary()
    if exactly_one:
        assert len(hits) == 1, r.summary()
    for h in hits:
        assert h.get("list_entry_id") == "prop_hit", h
        assert "text_hash8" in h and h["text_hash8"] is None, h
    assert any(needle in str(h.get("field_path") or "") for h in hits), r.summary()
    if pid != "skip":
        assert any(h.get("persona_id") == pid for h in hits), r.summary()
    low = r.report_text.lower()
    assert HIT_PHRASE not in low
    for word in ("harbour", "bell", "rings"):
        assert word not in low, word


# ---------------------------------------------------------------------------
# T20: match rule
# ---------------------------------------------------------------------------

P8 = "the copper kettle signals the end of term"
P4 = "brass lantern night shift"


@pytest.mark.parametrize(
    "phrase,text,match",
    [
        (P8, "THE cop-\nper kettle, signals the end of term!", True),
        (P8, "A copper kettle signals the end of lessons.", True),  # 6 consecutive words
        (P8, "A copper kettle signals the end today.", False),  # only 5
        (P4, "We met during the Brass Lantern night-shift? No: brass lantern night shift again.", True),
        (P4, "We met at the brass lantern night market.", False),  # only 3
    ],
    ids=["case_punct_hyphen", "six_of_eight", "five_of_eight", "four_word_whole", "three_of_four"],
)
def test_T20_match_rule(tmp_path, phrase, text, match):
    assert len(P8.split()) == 8 and len(P4.split()) == 4
    c = Case()
    c.set_field("actor_01", "identity.note", text, "paraphrase", "p. 8")
    _hit_list(c, phrase)
    r = check(tmp_path, c)
    if match:
        assert_violation(r, "H8", "contamination_hit", "actor_01")
    else:
        assert V(r.report, "H8") == [], r.summary()
        assert_clean(r)


def test_T20_constant_and_report(tmp_path):
    assert gate().H8_WINDOW_WORDS == 6
    r = check(tmp_path, Case())
    assert r.report.get("h8_window_words") == 6


# ---------------------------------------------------------------------------
# T21: empty / malformed lists
# ---------------------------------------------------------------------------


def test_T21_freeze_without_list(tmp_path, monkeypatch):
    patch_demographics_off(monkeypatch)
    r = check(tmp_path, Case(), freeze=True, clist=False)
    assert_violation(r, ANY_CHECK, "contamination_list_empty")


EMPTY_LISTS = {
    "zero_entries": {"schema": LIST_SCHEMA, "entries": []},
    "zero_phrases": {"schema": LIST_SCHEMA, "entries": [{"id": "prop_1", "class": "can_emerge", "phrases": []}]},
    "only_given_as_input": {"schema": LIST_SCHEMA, "entries": [{"id": "gi_1", "class": "given_as_input", "phrases": [ABSENT_PHRASE]}]},
}


@pytest.mark.parametrize("kind", list(EMPTY_LISTS))
def test_T21_freeze_effectively_empty_list(tmp_path, monkeypatch, kind):
    patch_demographics_off(monkeypatch)
    c = Case()
    c.clist = EMPTY_LISTS[kind]
    r = check(tmp_path, c, freeze=True)
    assert_violation(r, ANY_CHECK, "contamination_list_empty")


def test_T21_default_without_list_skips(tmp_path):
    r = check(tmp_path, Case(), clist=False)
    assert r.code == 0 and r.report.get("passed") is True, r.summary()
    assert W(r.report, ANY_CHECK, "contamination_scan_skipped"), r.summary()


BAD_LISTS = {
    "blank_phrase": {"schema": LIST_SCHEMA, "entries": [{"id": "p1", "class": "can_emerge", "phrases": ["   "]}]},
    "missing_class": {"schema": LIST_SCHEMA, "entries": [{"id": "p1", "phrases": [ABSENT_PHRASE]}]},
    "unknown_class": {"schema": LIST_SCHEMA, "entries": [{"id": "p1", "class": "maybe", "phrases": [ABSENT_PHRASE]}]},
    "wrong_schema": {"schema": "senna.contamination_list/9", "entries": [{"id": "p1", "class": "can_emerge", "phrases": [ABSENT_PHRASE]}]},
}


@pytest.mark.parametrize("kind", list(BAD_LISTS))
@pytest.mark.parametrize("freeze", [False, True], ids=["default", "freeze"])
def test_T21_malformed_list_exit_2(tmp_path, kind, freeze):
    c = Case()
    c.clist = BAD_LISTS[kind]
    r = check(tmp_path, c, freeze=freeze)
    assert r.code == 2, (r.code, r.err[:400])
    assert r.report is None and r.report_text == "", "exit 2 must write nothing"


# ---------------------------------------------------------------------------
# T38: list classes
# ---------------------------------------------------------------------------


def _phrase_in_identity(c: Case) -> None:
    c.set_field("actor_01", "identity.note", f"Often says {HIT_PHRASE}.", "paraphrase", "p. 8")


def test_T38_given_as_input_hit_does_not_fail(tmp_path):
    c = Case()
    _phrase_in_identity(c)
    _list(
        c,
        {"id": "gi_1", "class": "given_as_input", "phrases": [HIT_PHRASE]},
        {"id": "prop_synth_1", "class": "can_emerge", "phrases": [ABSENT_PHRASE]},
    )
    r = check(tmp_path, c)
    assert_clean(r)
    hits = r.report.get("given_as_input_hits")
    assert isinstance(hits, list) and hits, r.report.get("given_as_input_hits")
    assert any(h.get("list_entry_id") == "gi_1" and h.get("persona_id") == "actor_01" and "identity" in str(h.get("field_path")) for h in hits), hits
    assert r.report.get("contamination_list_counts") == {"can_emerge": 1, "given_as_input": 1}


def test_T38_same_phrase_can_emerge_fails(tmp_path):
    c = Case()
    _phrase_in_identity(c)
    _list(
        c,
        {"id": "gi_1", "class": "given_as_input", "phrases": [ABSENT_PHRASE]},
        {"id": "prop_hit", "class": "can_emerge", "phrases": [HIT_PHRASE]},
    )
    r = check(tmp_path, c)
    hits = assert_violation(r, "H8", "contamination_hit", "actor_01")
    assert hits[0].get("list_entry_id") == "prop_hit"
    assert r.report.get("contamination_list_counts") == {"can_emerge": 1, "given_as_input": 1}


# ---------------------------------------------------------------------------
# T22: every fixture field that reaches a prompt is a declared surface
# ---------------------------------------------------------------------------


class _Sentinels:
    def __init__(self) -> None:
        self.n = 0
        self.where: dict[str, tuple[str, tuple[str, ...]]] = {}  # token -> (fixture location, acceptable surfaces)

    def tok(self, location: str, *surfaces: str) -> str:
        self.n += 1
        t = f"zq{self.n:03d}q"
        self.where[t] = (location, tuple(surfaces))
        return t


def _sentinel_mapping(s: _Sentinels) -> dict[str, Any]:
    def section(pfx: str, surface: str) -> dict[str, str]:
        return {f"k{s.tok(pfx + '.<key>', surface)}": f"value {s.tok(pfx + '.<value>', surface)}"}

    def labels(where: str, surface: str) -> list[str]:
        return [f"label {i} {s.tok(where, surface)}" for i in range(6)]

    gid = s.tok("scenario.groups[].group_id / persona.groups[]", "scenario.groups", "persona.groups")
    role_a = f"Role {s.tok('persona.role (actor 0 and 2)', 'persona.role')}"
    personas = []
    for i, role in enumerate((role_a, f"Role {s.tok('persona.role (actor 1)', 'persona.role')}", role_a)):
        pfx = f"personas[{i}]"
        p: dict[str, Any] = {
            "persona_id": s.tok(f"{pfx}.persona_id", "persona.persona_id"),
            "role": role,
            "name": f"Name {s.tok(f'{pfx}.name', 'persona.name')}",
            "role_level": 1 + i % 2,
            "style_cues": f"Style {s.tok(f'{pfx}.style_cues', 'persona.style_cues')}",
            "beliefs": section(f"{pfx}.beliefs", "persona.beliefs"),
            "psychological_profile": section(f"{pfx}.psychological_profile", "persona.psychological_profile"),
            "implementation_profile": section(f"{pfx}.implementation_profile", "persona.implementation_profile"),
            "identity": section(f"{pfx}.identity", "persona.identity"),
            "attitudes": section(f"{pfx}.attitudes", "persona.attitudes"),
            "personal_history": section(f"{pfx}.personal_history", "persona.personal_history"),
            "groups": [gid],
            "initial_state": {
                "support_level": 0.5,
                "resistance_level": 0.35,
                "workload_stress": 0.45,
                "belief_posture": f"posture {s.tok(f'{pfx}.initial_state.belief_posture', 'persona.initial_state')}",
            },
            "implementation_posture": s.tok(f"{pfx}.implementation_posture"),  # no surface: must not reach a prompt
        }
        if i == 0:
            p["likert_anchor_labels"] = {"support": labels(f"{pfx}.likert_anchor_labels.support", "persona.likert_anchor_labels")}
        if i == 2:
            p["active_from_round"] = 2
            p["active_until_round"] = 2
            p["absence_reason"] = f"absent {s.tok(f'{pfx}.absence_reason', 'persona.absence_reason')}"
            p["window_basis"] = s.tok(f"{pfx}.window_basis")  # no surface: must not reach a prompt
        personas.append(p)
    extra = s.tok("scenario.likert_anchor_labels.<construct name>", "scenario.likert_anchor_labels")
    return {
        "scenario_id": s.tok("scenario.scenario_id", "scenario.scenario_id"),
        "name": f"Case {s.tok('scenario.name', 'scenario.name')}",
        "policy_events": {
            1: f"Bulletin {s.tok('scenario.policy_events.1', 'scenario.policy_events')}",
            2: f"Bulletin {s.tok('scenario.policy_events.2', 'scenario.policy_events')}",
        },
        "context": section("scenario.context", "scenario.context"),
        "groups": [
            {
                "group_id": gid,
                "name": f"Group {s.tok('scenario.groups[].name', 'scenario.groups')}",
                "description": f"About {s.tok('scenario.groups[].description', 'scenario.groups')}",
            }
        ],
        "roster_windows": {
            "absence_notice_scope": "all_inactive",
            "handover_template": f"Handover {s.tok('scenario.roster_windows.handover_template', 'scenario.roster_windows.handover_template')} for {{name}}.",
        },
        "prompt_variants": {"p1": f"Framing {s.tok('scenario.prompt_variants.p1', 'scenario.prompt_variants')}."},
        "likert_self_report_enabled": True,
        "likert_anchor_labels": {
            "support": labels("scenario.likert_anchor_labels.support", "scenario.likert_anchor_labels"),
            "resistance": labels("scenario.likert_anchor_labels.resistance", "scenario.likert_anchor_labels"),
            "workload_stress": labels("scenario.likert_anchor_labels.workload_stress", "scenario.likert_anchor_labels"),
            extra: labels("scenario.likert_anchor_labels.<extra labels>", "scenario.likert_anchor_labels"),
        },
        "personas": personas,
    }


_LIKERT_LINE = re.compile(r'^- (\S+): choose exactly one of \[(.*)\]\s*$', re.M)


class _Recorder:
    """Offline stand-in for ``llm_complete``: records every message, answers each call site."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kw: Any):
        from senna_backend.llm.router import LLMCompletion
        from test_m_baseline_support import author_reply

        ctx = kw.get("llm_request_context") or {}
        site = kw.get("llm_call_site")
        site = site if site and site != "llm_complete" else ctx.get("call_site", site)
        msgs = kw.get("messages") or []
        self.calls.append({"site": site, "texts": [str(m.get("content", "")) for m in msgs]})
        user = msgs[-1]["content"] if msgs else ""
        if site == "single_author_round":
            return LLMCompletion(text=author_reply(user), input_tokens=50, output_tokens=20)
        if site and "likert" in str(site):
            answer = {}
            for ind, opts in _LIKERT_LINE.findall(user):
                first = re.match(r'\s*"([^"]*)"', opts)
                answer[ind] = first.group(1) if first else ""
            return LLMCompletion(text=f"<likert>{json.dumps(answer)}</likert>", input_tokens=5, output_tokens=5)
        if site and "importance" in str(site):
            return LLMCompletion(text='<importance_score>{"score": 1}</importance_score>', input_tokens=5, output_tokens=5)
        state = {"support_level": 0.5, "resistance_level": 0.4, "workload_stress": 0.5, "belief_posture": "mixed", "perceived_conflict": False}
        return LLMCompletion(text=f"Invented reply.\n\n<state>\n{json.dumps(state)}\n</state>", input_tokens=10, output_tokens=5)

    def text(self) -> str:
        return "\n".join(t for c in self.calls for t in c["texts"])


def test_T22_every_reached_field_is_a_surface(tmp_path, monkeypatch):
    from test_m_sampling_support import add_scenario, api_client, apply_ms_env, install_fake, run_ok

    apply_ms_env(monkeypatch, tmp_path)
    rec = install_fake(monkeypatch, _Recorder())
    s = _Sentinels()
    mapping = _sentinel_mapping(s)
    assert validate_mapping(mapping)[0] == [], validate_mapping(mapping)[0]
    sid = mapping["scenario_id"]
    base = {
        "scenario_id": sid,
        "total_rounds": 2,  # handover notes need a join round > 1 (round 1: absence notice, round 2: handover)
        "agent_limit": 3,
        "random_seed": 9101,
        "llm_provider": "lmstudio",
        "llm_concurrency_cap": 1,
        "likert_self_report_enabled": True,
    }
    with api_client() as client:
        add_scenario(client, mapping)
        _, sim = run_ok(client, {**base, "sampling_strategy": "role_stratified"})
        run_ok(client, {**base, "sampling_strategy": "role_stratified", "prompt_variant_id": "p1"})
        # The single-author arm refuses Likert (422 at 00e2dff), so that run has it off.
        run_ok(client, {**base, "sampling_strategy": "full_census", "run_arm": "single_author_baseline", "likert_self_report_enabled": False})
    tiers = sorted(int(r["tier"]) for r in ((sim.get("config_snapshot") or {}).get("sampling_audit") or {}).get("per_agent") or [])
    assert tiers == [1, 1, 2], f"expected Tier 1 + Tier 2 agents, got {tiers}"
    sites = {c["site"] for c in rec.calls}
    assert {"agent_turn", "single_author_round"} <= sites and any("likert" in str(x) for x in sites), sites

    text = rec.text()
    found ={t: s.where[t] for t in s.where if t in text}
    # The harness really reached the call sites (guards against an empty capture).
    must_reach = {
        "scenario.scenario_id", "scenario.name", "persona.name", "persona.persona_id", "persona.identity",
        "persona.style_cues", "scenario.policy_events", "scenario.roster_windows.handover_template",
        "persona.absence_reason", "scenario.prompt_variants", "scenario.likert_anchor_labels", "persona.initial_state",
    }
    reached = {surf for _loc, surfs in found.values() for surf in surfs}
    assert must_reach <= reached, f"not reached through the call sites: {sorted(must_reach - reached)}"
    print("T22 fixture locations found in prompts:", sorted({loc for loc, _ in found.values()}))
    print("T22 fixture locations never found:", sorted({loc for t, (loc, _) in s.where.items() if t not in found}))

    g = gate()
    surfaces = getattr(g, "GENERATOR_VISIBLE_SURFACES", None)
    assert isinstance(surfaces, frozenset), type(surfaces)
    assert surfaces == SURFACES_22, (sorted(surfaces - SURFACES_22), sorted(SURFACES_22 - surfaces))
    unmapped = sorted(f"{t} <- {loc}" for t, (loc, surfs) in found.items() if not (set(surfs) & surfaces))
    assert not unmapped, f"fixture fields reach a prompt but are not in GENERATOR_VISIBLE_SURFACES: {unmapped}"
