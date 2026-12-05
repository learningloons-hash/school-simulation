"""Study run matrix: load, validate, expand, and cost (M-SAMPLING)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

ScenarioResolutionSource = Literal["scenario_yaml", "user_scenarios", "builtin"]

import yaml

from senna_backend.config import Settings, get_settings
from senna_backend.llm.model_profiles import SELECTABLE_PROFILE_IDS, resolve_run_profiles, resolve_run_llm_provider
from senna_backend.scenarios.registry import PersonaTemplate, ScenarioConfig, scenario_from_mapping
from senna_backend.simulation.inclusion_sampling import (
    draw_inclusion_for_core_pool,
    is_inclusion_sampling_strategy,
)
from senna_backend.simulation.roster_windows import activity_windows_table_sha256
from senna_backend.spend.guard import is_price_verified

BUILTIN_DENY_REPLICATE_IDS: frozenset[int] = frozenset(
    list(range(42, 45)) + list(range(101, 111)) + list(range(500, 510))
)

HYBRID_STRATEGY = "hybrid_core_remainder"
STUDY_HORIZONS = frozenset({15, 20})

REQUIRED_INVARIANT_KEYS = (
    "convergence_threshold",
    "likert_self_report_enabled",
    "importance_scoring_enabled",
    "weighted_retrieval_enabled",
    "reflection_enabled",
    "turn_order_policy",
    "visibility_policy",
    "simulation_mode",
)


@dataclass(frozen=True)
class MatrixRunSpec:
    cell_id: str
    replicate_id: int
    case_key: str
    scenario_id: str
    scenario_yaml_path: str | None
    total_rounds: int
    run_arm: str
    sampling_strategy: str
    inclusion_size: int
    prompt_variant_id: str
    model_profile_id: str
    network_csv_path: str | None
    agent_limit: int
    invariants: dict[str, Any]
    matrix_id: str
    matrix_sha256: str
    tenure_draw_id: str
    activity_windows_sha256: str | None
    pricing_status: str  # priced | unpriced
    scenario_resolution_source: ScenarioResolutionSource
    remainder_count: int = 0


def load_scenario_document(path: Path) -> ScenarioConfig:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"scenario file must be a mapping: {path}")
    return scenario_from_mapping(doc)


def _load_mapping(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in (".yaml", ".yml"):
        doc = yaml.safe_load(text)
    else:
        doc = json.loads(text)
    if not isinstance(doc, dict):
        raise ValueError("matrix file must be a mapping")
    return doc


def matrix_canonical_sha256(doc: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def default_repo_root() -> Path:
    """Repository root (school-simulation/), derived from this module location."""
    return Path(__file__).resolve().parents[3]


def _read_user_scenario_json_readonly(sqlite_path: str, scenario_id: str) -> str | None:
    """Read-only SELECT from user_scenarios; never creates or writes the DB file."""
    abs_path = Path(sqlite_path).resolve()
    uri = f"file:{abs_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        row = conn.execute(
            "SELECT document_json FROM user_scenarios WHERE scenario_id = ?;",
            (scenario_id,),
        ).fetchone()
        if row is None:
            return None
        return str(row[0])
    finally:
        conn.close()


def resolve_scenario_config(
    scenario_id: str,
    *,
    scenario_yaml_path: str | None,
    repo_root: Path,
    sqlite_path: str | None = None,
) -> tuple[ScenarioConfig, ScenarioResolutionSource]:
    """yaml file (if set on case) → user_scenarios (read-only) → builtin registry."""
    if scenario_yaml_path:
        path = Path(str(scenario_yaml_path))
        if not path.is_absolute():
            path = repo_root / path
        return load_scenario_document(path), "scenario_yaml"
    if sqlite_path and Path(sqlite_path).is_file():
        raw = _read_user_scenario_json_readonly(sqlite_path, scenario_id)
        if raw:
            doc = json.loads(raw)
            if not isinstance(doc, dict):
                raise ValueError(f"stored user scenario {scenario_id!r} is not a JSON object")
            return scenario_from_mapping(doc), "user_scenarios"
    from senna_backend.scenarios.registry import get_scenario

    return get_scenario(scenario_id), "builtin"


def _deny_ids(extra_file: str | None, repo_root: Path) -> set[int]:
    out = set(BUILTIN_DENY_REPLICATE_IDS)
    if extra_file:
        p = Path(extra_file)
        if not p.is_absolute():
            p = repo_root / p
        if p.is_file():
            for line in p.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                out.add(int(s))
    return out


def _pricing_status_for_profile(profile_id: str, *, settings: Settings | None = None) -> str:
    settings = settings or get_settings()
    if profile_id not in SELECTABLE_PROFILE_IDS:
        return "unpriced"
    llm_provider = resolve_run_llm_provider(
        request_llm_provider=None,
        model_profile_id=profile_id,
        settings=settings,
    )
    resolution = resolve_run_profiles(
        model_profile_id=profile_id,
        llm_provider=llm_provider,
        settings=settings,
    )
    pk = resolution.requested_profile_id or profile_id
    frontier = resolution.frontier_profile.pricing_key if resolution.frontier_profile else pk
    if pk == "openai_default" or (frontier or "").startswith("openai"):
        return "unpriced"
    if frontier and not is_price_verified(frontier):
        return "unpriced"
    if pk != "lmstudio" and not is_price_verified(pk if pk != "lmstudio" else frontier):
        if llm_provider == "lmstudio":
            return "priced"
        return "unpriced"
    return "priced"


def _personas_and_tiers_for_cell(
    cell: dict[str, Any],
    case: dict[str, Any],
    *,
    repo_root: Path,
    replicate_id: int,
    sqlite_path: str | None,
) -> tuple[ScenarioConfig, list[PersonaTemplate], list[int], list[int] | None, bool]:
    from senna_backend.simulation.remainder import build_synthetic_remainder_personas
    from senna_backend.simulation.run_roster import prepare_run_roster

    cfg, personas_core = _personas_for_case(case, repo_root, sqlite_path=sqlite_path)
    strat = str(cell.get("sampling_strategy", "full_census"))
    remainder_count = int(cell.get("remainder_count", 0) or 0)
    inc = int(cell.get("inclusion_size", 10))
    net_path = case.get("network_csv_path")
    edges = None
    if net_path:
        from senna_backend.simulation.network import parse_network_csv

        p = Path(str(net_path))
        if not p.is_absolute():
            p = repo_root / p
        pool_ids = frozenset(f"{personas_core[i].persona_id}_{i:03d}" for i in range(len(personas_core)))
        edges = list(parse_network_csv(p.read_text(encoding="utf-8"), known_agent_ids=pool_ids).edges)
    rem_personas: list[PersonaTemplate] = []
    if remainder_count > 0 and strat == HYBRID_STRATEGY:
        rem_personas = build_synthetic_remainder_personas(cfg, remainder_count, random_seed=replicate_id)
    prepared = prepare_run_roster(
        sampling_strategy=strat,
        scenario=cfg,
        personas_core=personas_core,
        slot_overrides_core=None,
        remainder_personas=rem_personas,
        remainder_slot_overrides=[{}] * len(rem_personas) if rem_personas else None,
        inclusion_size=inc,
        replicate_id=replicate_id,
        roster_by_slot=None,
        network_edges=edges,
        network_centrality_by_agent=None,
    )
    return cfg, prepared.personas, prepared.tier_list, prepared.roster_slot_indices, is_inclusion_sampling_strategy(strat)


def validate_matrix_doc(
    doc: dict[str, Any],
    *,
    repo_root: Path,
    study_label: str | None = None,
    settings: Settings | None = None,
    sqlite_path: str | None = None,
) -> list[str]:
    settings = settings or get_settings()
    errors: list[str] = []
    if not doc.get("matrix_id"):
        errors.append("matrix_id required")
    reps = doc.get("replicate_ids")
    if not isinstance(reps, list) or not reps:
        errors.append("replicate_ids must be a non-empty list")
    deny = _deny_ids(doc.get("deny_replicate_ids_file"), repo_root)
    if isinstance(reps, list):
        seen: set[int] = set()
        for r in reps:
            try:
                rid = int(r)
            except (TypeError, ValueError):
                errors.append(f"invalid replicate_id {r!r}")
                continue
            if rid in deny:
                errors.append(f"replicate_id {rid} is deny-listed")
            if rid in seen:
                errors.append(f"duplicate replicate_id {rid}")
            seen.add(rid)
    inv = doc.get("invariants") or {}
    if not isinstance(inv, dict):
        errors.append("invariants must be a mapping")
        inv = {}
    if inv.get("convergence_threshold") is not None:
        errors.append("invariants.convergence_threshold must be null")
    for key in REQUIRED_INVARIANT_KEYS:
        if key not in inv:
            errors.append(f"invariants missing required key {key!r}")
    cases = doc.get("cases") or {}
    if not isinstance(cases, dict):
        errors.append("cases must be a mapping")
        return errors
    cells = doc.get("cells") or []
    if not isinstance(cells, list):
        errors.append("cells must be a list")
        return errors
    default_profile = str(doc.get("model_profile_id", "anthropic_sonnet_5_5"))
    if default_profile not in SELECTABLE_PROFILE_IDS:
        errors.append(f"unknown model_profile_id {default_profile!r}")

    for i, cell in enumerate(cells):
        if not isinstance(cell, dict):
            errors.append(f"cells[{i}] must be a mapping")
            continue
        case_name = cell.get("case")
        case = cases.get(case_name) if isinstance(case_name, str) else None
        if not case:
            errors.append(f"cells[{i}] unknown case {case_name!r}")
            continue
        horizon = int(case.get("horizon", 0))
        if study_label and horizon not in STUDY_HORIZONS:
            errors.append(f"cells[{i}] horizon {horizon} not in {{15, 20}} for study-labelled matrix")
        if "total_rounds" in cell and int(cell["total_rounds"]) != horizon:
            errors.append(f"cells[{i}] total_rounds must equal case horizon {horizon}")
        for key in inv:
            if key in cell and cell.get(key) != inv.get(key):
                errors.append(f"cells[{i}] overrides invariant {key}")
        strat = str(cell.get("sampling_strategy", "full_census"))
        arm = str(cell.get("run_arm", "simulation"))
        rem_raw = cell.get("remainder_count", 0)
        try:
            remainder_count = int(rem_raw) if rem_raw is not None else 0
        except (TypeError, ValueError):
            errors.append(f"cells[{i}] remainder_count must be an integer")
            remainder_count = 0
        if remainder_count < 0:
            errors.append(f"cells[{i}] remainder_count must be >= 0")
        if remainder_count > 0 and strat != HYBRID_STRATEGY:
            errors.append(f"cells[{i}] remainder_count only valid for hybrid_core_remainder")
        if study_label and strat == HYBRID_STRATEGY and arm == "simulation" and remainder_count < 1:
            errors.append(
                f"cells[{i}] study-labelled hybrid_core_remainder requires remainder_count >= 1"
            )
        if is_inclusion_sampling_strategy(strat) and arm != "simulation":
            errors.append(f"cells[{i}] inclusion strategy requires simulation arm")
        pv = str(cell.get("prompt_variant_id", "primary"))
        if pv != "primary" and (strat != "full_census" or arm != "simulation"):
            errors.append(f"cells[{i}] paraphrase requires full_census simulation arm")
        raw_reps = cell.get("replicates")
        if raw_reps != "all" and isinstance(raw_reps, list):
            for idx in raw_reps:
                if not isinstance(idx, int) and not str(idx).isdigit():
                    errors.append(f"cells[{i}] replicate index {idx!r} invalid")
                elif int(idx) < 0 or int(idx) >= len(reps):
                    errors.append(f"cells[{i}] replicate index {idx} out of range")
        profile = str(cell.get("model_profile_id", default_profile))
        if profile not in SELECTABLE_PROFILE_IDS:
            errors.append(f"cells[{i}] unknown model_profile_id {profile!r}")
        if inv.get("likert_self_report_enabled") is True and arm == "simulation":
            rep_for_val = int(reps[0]) if isinstance(reps, list) and reps else 0
            try:
                cfg_m, personas_m, tiers_m, slots_m, inclusion_m = _personas_and_tiers_for_cell(
                    cell,
                    case,
                    repo_root=repo_root,
                    replicate_id=rep_for_val,
                    sqlite_path=sqlite_path,
                )
                from senna_backend.simulation.likert import LikertAnchorMissingError, validate_likert_anchors
                from senna_backend.simulation.roster_windows import resolve_activity_windows, windowing_active

                agent_ids_m = [
                    f"{personas_m[j].persona_id}_{slots_m[j]:03d}" for j in range(len(personas_m))
                ] if slots_m and len(slots_m) == len(personas_m) else None
                windows_m, _ = resolve_activity_windows(
                    agent_ids_m
                    or [f"{p.persona_id}_{j:03d}" for j, p in enumerate(personas_m)],
                    personas_m,
                    horizon,
                    allow_empty_active_rounds=inclusion_m,
                )
                rw_m = windowing_active(windows_m, horizon)
                validate_likert_anchors(
                    cfg_m,
                    personas_m,
                    tiers_m,
                    total_rounds=horizon,
                    agent_ids=agent_ids_m,
                    activity_windows=windows_m if rw_m else None,
                    roster_windowing=rw_m,
                )
            except LikertAnchorMissingError as e:
                errors.append(f"cells[{i}] cell_id={cell.get('cell_id')!r}: {e}")
            except ValueError as e:
                errors.append(f"cells[{i}] cell_id={cell.get('cell_id')!r}: {e}")
    return errors


def resolved_agent_limit_for_case(case: dict[str, Any], cfg: ScenarioConfig) -> int:
    """Match experiment / API default: explicit case agent_limit, else full resolved roster."""
    if "agent_limit" in case and case.get("agent_limit") is not None:
        return int(case["agent_limit"])
    return len(cfg.personas)


def _personas_for_case(
    case: dict[str, Any],
    repo_root: Path,
    *,
    sqlite_path: str | None = None,
) -> tuple[ScenarioConfig, list[PersonaTemplate]]:
    cfg, _src = resolve_scenario_config(
        str(case["scenario_id"]),
        scenario_yaml_path=case.get("scenario_yaml_path"),
        repo_root=repo_root,
        sqlite_path=sqlite_path,
    )
    limit = resolved_agent_limit_for_case(case, cfg)
    return cfg, list(cfg.personas[:limit])


def _windows_sha_for_cell(
    *,
    case: dict[str, Any],
    repo_root: Path,
    cell: dict[str, Any],
    replicate_id: int,
    sqlite_path: str | None = None,
) -> str | None:
    cfg, personas_core = _personas_for_case(case, repo_root, sqlite_path=sqlite_path)
    horizon = int(case["horizon"])
    strat = str(cell.get("sampling_strategy", "full_census"))
    inc = int(cell.get("inclusion_size", 10))
    net_path = case.get("network_csv_path")
    edges = None
    if net_path:
        from senna_backend.simulation.network import parse_network_csv

        p = Path(str(net_path))
        if not p.is_absolute():
            p = repo_root / p
        pool_ids = frozenset(f"{personas_core[i].persona_id}_{i:03d}" for i in range(len(personas_core)))
        edges = list(parse_network_csv(p.read_text(encoding="utf-8"), known_agent_ids=pool_ids).edges)
    if is_inclusion_sampling_strategy(strat):
        from senna_backend.simulation.run_roster import prepare_run_roster

        prepared = prepare_run_roster(
            sampling_strategy=strat,
            scenario=cfg,
            personas_core=personas_core,
            slot_overrides_core=None,
            remainder_personas=[],
            remainder_slot_overrides=None,
            inclusion_size=inc,
            replicate_id=replicate_id,
            roster_by_slot=None,
            network_edges=edges,
        )
        personas = prepared.personas
        slots = prepared.roster_slot_indices
        allow_empty = True
    else:
        personas = personas_core
        slots = list(range(len(personas)))
        allow_empty = False
    agent_ids = [f"{personas[i].persona_id}_{slots[i]:03d}" for i in range(len(personas))]
    return activity_windows_table_sha256(
        agent_ids,
        personas,
        horizon,
        allow_empty_active_rounds=allow_empty,
    )


def expand_matrix(
    doc: dict[str, Any],
    *,
    repo_root: Path | None = None,
    study_label: str | None = None,
    settings: Settings | None = None,
    sqlite_path: str | None = None,
) -> tuple[list[MatrixRunSpec], list[str]]:
    repo_root = repo_root or default_repo_root()
    errors = validate_matrix_doc(
        doc,
        repo_root=repo_root,
        study_label=study_label,
        settings=settings,
        sqlite_path=sqlite_path,
    )
    if errors:
        return [], errors
    settings = settings or get_settings()
    matrix_id = str(doc["matrix_id"])
    sha = matrix_canonical_sha256(doc)
    reps: list[int] = [int(x) for x in doc["replicate_ids"]]
    inv = dict(doc.get("invariants") or {})
    cases = dict(doc.get("cases") or {})
    default_profile = str(doc.get("model_profile_id", "anthropic_sonnet_5_5"))
    tenure_draw_id = str(doc.get("tenure_draw_id", ""))
    out: list[MatrixRunSpec] = []
    for cell in doc.get("cells") or []:
        case_key = str(cell["case"])
        case = cases[case_key]
        horizon = int(case["horizon"])
        scenario_id = str(case["scenario_id"])
        yaml_path = case.get("scenario_yaml_path")
        net_raw = case.get("network_csv_path")
        net_path = None
        if net_raw:
            p = Path(str(net_raw))
            net_path = str(p if p.is_absolute() else (repo_root / p))
        _resolved_case, scenario_src = resolve_scenario_config(
            scenario_id,
            scenario_yaml_path=str(yaml_path) if yaml_path else None,
            repo_root=repo_root,
            sqlite_path=sqlite_path,
        )
        core_limit = resolved_agent_limit_for_case(case, _resolved_case)
        remainder_count = int(cell.get("remainder_count", 0) or 0)
        agent_limit = core_limit + remainder_count if remainder_count > 0 else core_limit
        reps_sel = reps
        raw_reps = cell.get("replicates")
        if raw_reps != "all":
            if isinstance(raw_reps, list):
                reps_sel = [reps[int(i)] for i in raw_reps]
        strat = str(cell.get("sampling_strategy", "full_census"))
        inc_size = int(cell.get("inclusion_size", 10))
        pv = str(cell.get("prompt_variant_id", "primary"))
        arm = str(cell.get("run_arm", "simulation"))
        profile = str(cell.get("model_profile_id", default_profile))
        pricing = _pricing_status_for_profile(profile, settings=settings)
        for rid in reps_sel:
            windows_sha = _windows_sha_for_cell(
                case=case,
                repo_root=repo_root,
                cell=cell,
                replicate_id=rid,
                sqlite_path=sqlite_path,
            )
            out.append(
                MatrixRunSpec(
                    cell_id=str(cell["cell_id"]),
                    replicate_id=rid,
                    case_key=case_key,
                    scenario_id=scenario_id,
                    scenario_yaml_path=str(yaml_path) if yaml_path else None,
                    total_rounds=horizon,
                    run_arm=arm,
                    sampling_strategy=strat,
                    inclusion_size=inc_size,
                    prompt_variant_id=pv,
                    model_profile_id=profile,
                    network_csv_path=net_path,
                    agent_limit=agent_limit,
                    invariants=inv,
                    matrix_id=matrix_id,
                    matrix_sha256=sha,
                    tenure_draw_id=tenure_draw_id,
                    activity_windows_sha256=windows_sha,
                    pricing_status=pricing,
                    scenario_resolution_source=scenario_src,
                    remainder_count=remainder_count,
                )
            )
    return out, []


def load_matrix(path: Path) -> dict[str, Any]:
    return _load_mapping(path)


def scenario_config_for_run(
    run: MatrixRunSpec,
    *,
    repo_root: Path | None = None,
    sqlite_path: str | None = None,
) -> ScenarioConfig:
    repo_root = repo_root or default_repo_root()
    cfg, _src = resolve_scenario_config(
        run.scenario_id,
        scenario_yaml_path=run.scenario_yaml_path,
        repo_root=repo_root,
        sqlite_path=sqlite_path,
    )
    return cfg


def inclusion_draws_for_matrix(
    *,
    doc: dict[str, Any],
    repo_root: Path | None = None,
    sqlite_path: str | None = None,
    scenario_resolver: Callable[[str], tuple[ScenarioConfig, list[PersonaTemplate]]] | None = None,
) -> list[dict[str, Any]]:
    repo_root = repo_root or default_repo_root()

    def _default_resolver(scenario_id: str) -> tuple[ScenarioConfig, list[PersonaTemplate]]:
        for case in (doc.get("cases") or {}).values():
            if str(case.get("scenario_id")) == scenario_id:
                return _personas_for_case(case, repo_root, sqlite_path=sqlite_path)
        cfg, _src = resolve_scenario_config(
            scenario_id,
            scenario_yaml_path=None,
            repo_root=repo_root,
            sqlite_path=sqlite_path,
        )
        return cfg, list(cfg.personas)

    resolve = scenario_resolver or _default_resolver
    runs, errs = expand_matrix(doc, repo_root=repo_root, sqlite_path=sqlite_path)
    if errs:
        raise ValueError("; ".join(errs))
    draws: list[dict[str, Any]] = []
    for run in runs:
        if not is_inclusion_sampling_strategy(run.sampling_strategy):
            continue
        cfg, personas_core = resolve(run.scenario_id)
        personas_core = personas_core[: run.agent_limit]
        edges = None
        if run.network_csv_path:
            from senna_backend.simulation.network import parse_network_csv

            pool_ids = frozenset(f"{p.persona_id}_{i:03d}" for i, p in enumerate(personas_core))
            parsed = parse_network_csv(
                Path(run.network_csv_path).read_text(encoding="utf-8"),
                known_agent_ids=pool_ids,
            )
            edges = list(parsed.edges)
        draw = draw_inclusion_for_core_pool(
            strategy=run.sampling_strategy,
            scenario=cfg,
            personas_core=personas_core,
            inclusion_size=run.inclusion_size,
            replicate_id=run.replicate_id,
            network_edges=edges,
        )
        draws.append(
            {
                "cell_id": run.cell_id,
                "replicate_id": run.replicate_id,
                **draw.to_snapshot_dict(),
            }
        )
    return draws