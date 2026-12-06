"""M4 spec §7 C — M4-T23 … M4-T25: preflight and cost (offline; nothing is called).

Profile ``anthropic_sonnet_5_5``; defaults (``LLM_MAX_TOKENS`` unset -> ``llm_max_tokens`` 1024).
Expected to fail on ``main`` @ 74824e2 except T25 (golden) and the golden-sanity checks.
"""

from __future__ import annotations

import pytest

from test_m4_support import (
    PF_SCENARIO_SA,
    PF_SCENARIO_WIN,
    WINDOWS_9x15,
    _pf,
    demo_mapping,
    golden_t25,
    hv_mapping,
    load_m4_golden,
    preflight_body,
)
from test_m_sampling_support import add_scenario, api_client, ms_env  # noqa: F401

CENSUS_19x20_USD = 7.6912
WINDOWED_AFTER_USD = 2.4794
WINDOWED_BEFORE_USD = 2.7324


def test_T23_hybrid_preflight_equals_census_for_any_remainder(monkeypatch):
    demo = demo_mapping()
    sid = demo["scenario_id"]
    golden = load_m4_golden("golden_t23_t24_preflight_before.json")
    with api_client() as c:
        add_scenario(c, demo)
        census = _pf(c, preflight_body(sid, n_core=19, rounds=20, strategy="full_census", likert=True))
        hybrids = {r: _pf(c, preflight_body(sid, n_core=19, rounds=20, remainder=r, likert=True)) for r in (1, 5, 10, 20)}
    # Census itself is unchanged by M4 (golden from main).
    assert census["estimated_cost_usd"] == golden["demo_census_19x20"]["estimated_cost_usd"]
    assert census["llm_turns"] == golden["demo_census_19x20"]["llm_turns"] == 760
    assert abs(float(census["estimated_cost_usd"]) - CENSUS_19x20_USD) <= 0.0001
    problems = []
    for r, pf in hybrids.items():
        if pf["llm_turns"] != census["llm_turns"]:
            problems.append(f"R={r}: llm_turns {pf['llm_turns']} != census {census['llm_turns']} (heuristic {pf.get('heuristic_turns')})")
        if abs(float(pf["estimated_cost_usd"]) - float(census["estimated_cost_usd"])) > 0.0001:
            problems.append(f"R={r}: estimated_cost_usd {pf['estimated_cost_usd']} != census {census['estimated_cost_usd']}")
        if abs(float(pf["estimated_cost_usd"]) - CENSUS_19x20_USD) > 0.0001:
            problems.append(f"R={r}: estimated_cost_usd {pf['estimated_cost_usd']} != {CENSUS_19x20_USD}")
        if pf.get("heuristic_turns") != 20 * r:
            problems.append(f"R={r}: heuristic_turns {pf.get('heuristic_turns')} != {20 * r} (remainder speaking turns are heuristic)")
    assert problems == [], problems


def test_T24_windowed_census_headline_likert_counts_active_agent_rounds(monkeypatch):
    golden = load_m4_golden("golden_t23_t24_preflight_before.json")["windowed_census_9x15"]
    assert abs(float(golden["estimated_cost_usd"]) - WINDOWED_BEFORE_USD) <= 0.0001  # "before" pinned from main
    assert golden["active_window_adjusted"]["active_agents_per_round"] == [7] * 5 + [8] * 5 + [7] * 5
    with api_client() as c:
        add_scenario(c, hv_mapping(PF_SCENARIO_WIN, n=9, rounds=15, windows=WINDOWS_9x15))
        pf = _pf(c, preflight_body(PF_SCENARIO_WIN, n_core=9, rounds=15, strategy="full_census", likert=True))
    assert pf["total_speaking_turns"] == 135, "speaking turns must not change (S7 a)"
    likert_turns = int(pf["llm_turns"]) - 135
    assert likert_turns == 110, f"headline Likert turns {likert_turns} (llm_turns {pf['llm_turns']}); want 110 active agent-rounds, not 135"
    assert abs(float(pf["estimated_cost_usd"]) - WINDOWED_AFTER_USD) <= 0.0001, (
        f"headline estimated_cost_usd {pf['estimated_cost_usd']} (want {WINDOWED_AFTER_USD}; main {WINDOWED_BEFORE_USD})"
    )
    adj = pf.get("active_window_adjusted") or {}
    assert adj.get("likert_llm_turns") == 110


def test_T25_single_author_preflight_unchanged_vs_main_golden(monkeypatch, tmp_path):
    """Guard (passes on main). ``git diff main -- backend/src/senna_backend/spend`` is the verifier's check."""
    golden = load_m4_golden("golden_t25_single_author_preflight.json")["single_author"]
    now = golden_t25(monkeypatch, tmp_path)["single_author"]
    assert now == golden
    assert abs(float(now["estimated_cost_usd"]) - 1.0759) <= 0.0001
