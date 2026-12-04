"""Study run matrix: load, validate, expand, and cost (M-SAMPLING)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from senna_backend.simulation.inclusion_sampling import draw_inclusion, is_inclusion_sampling_strategy

BUILTIN_DENY_REPLICATE_IDS: frozenset[int] = frozenset(
    list(range(42, 45)) + list(range(101, 111)) + list(range(500, 510))
)

HYBRID_STRATEGY = "hybrid_core_remainder"


@dataclass(frozen=True)
class MatrixRunSpec:
    cell_id: str
    replicate_id: int
    scenario_id: str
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
    pricing_status: str  # priced | unpriced | hybrid_execute_refused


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


def _deny_ids(extra_file: str | None) -> set[int]:
    out = set(BUILTIN_DENY_REPLICATE_IDS)
    if extra_file:
        p = Path(extra_file)
        if p.is_file():
            for line in p.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                out.add(int(s))
    return out


def validate_matrix_doc(doc: dict[str, Any], *, repo_root: Path) -> list[str]:
    errors: list[str] = []
    if not doc.get("matrix_id"):
        errors.append("matrix_id required")
    reps = doc.get("replicate_ids")
    if not isinstance(reps, list) or not reps:
        errors.append("replicate_ids must be a non-empty list")
    deny = _deny_ids(doc.get("deny_replicate_ids_file"))
    if isinstance(reps, list):
        seen: set[int] = set()
        for r in reps:
            rid = int(r)
            if rid in deny:
                errors.append(f"replicate_id {rid} is deny-listed")
            if rid in seen:
                errors.append(f"duplicate replicate_id {rid}")
            seen.add(rid)
    inv = doc.get("invariants") or {}
    if not isinstance(inv, dict):
        errors.append("invariants must be a mapping")
    cases = doc.get("cases") or {}
    cells = doc.get("cells") or []
    if not isinstance(cells, list):
        errors.append("cells must be a list")
        return errors
    for i, cell in enumerate(cells):
        if not isinstance(cell, dict):
            errors.append(f"cells[{i}] must be a mapping")
            continue
        case_name = cell.get("case")
        case = cases.get(case_name) if isinstance(cases, dict) else None
        if not case:
            errors.append(f"cells[{i}] unknown case {case_name!r}")
            continue
        horizon = int(case.get("horizon", 0))
        strat = str(cell.get("sampling_strategy", "full_census"))
        arm = str(cell.get("run_arm", "simulation"))
        if is_inclusion_sampling_strategy(strat) and arm != "simulation":
            errors.append(f"cells[{i}] inclusion strategy requires simulation arm")
        pv = str(cell.get("prompt_variant_id", "primary"))
        if pv != "primary" and (strat != "full_census" or arm != "simulation"):
            errors.append(f"cells[{i}] paraphrase requires full_census simulation arm")
        for k, v in inv.items():
            if k in cell and cell.get(k) != v:
                errors.append(f"cells[{i}] overrides invariant {k}")
    return errors


def expand_matrix(doc: dict[str, Any], *, repo_root: Path) -> tuple[list[MatrixRunSpec], list[str]]:
    errors = validate_matrix_doc(doc, repo_root=repo_root)
    if errors:
        return [], errors
    matrix_id = str(doc["matrix_id"])
    sha = matrix_canonical_sha256(doc)
    reps: list[int] = [int(x) for x in doc["replicate_ids"]]
    inv = dict(doc.get("invariants") or {})
    cases = dict(doc.get("cases") or {})
    default_profile = str(doc.get("model_profile_id", "anthropic_sonnet_5_5"))
    tenure_draw_id = str(doc.get("tenure_draw_id", ""))
    out: list[MatrixRunSpec] = []
    for cell in doc.get("cells") or []:
        case = cases[str(cell["case"])]
        horizon = int(case["horizon"])
        scenario_id = str(case["scenario_id"])
        net_raw = case.get("network_csv_path")
        net_path = None
        if net_raw:
            p = Path(str(net_raw))
            net_path = str(p if p.is_absolute() else (repo_root / p))
        agent_limit = int(case.get("agent_limit", 19))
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
        pricing = "priced"
        if profile.startswith("openai") or "openai" in profile:
            pricing = "unpriced"
        if strat == HYBRID_STRATEGY:
            pricing = "priced"
        for rid in reps_sel:
            out.append(
                MatrixRunSpec(
                    cell_id=str(cell["cell_id"]),
                    replicate_id=rid,
                    scenario_id=scenario_id,
                    total_rounds=horizon,
                    run_arm=arm,
                    sampling_strategy=strat,
                    inclusion_size=inc_size,
                    prompt_variant_id=pv,
                    model_profile_id=profile,
                    network_csv_path=str(net_path) if net_path else None,
                    agent_limit=agent_limit,
                    invariants=inv,
                    matrix_id=matrix_id,
                    matrix_sha256=sha,
                    tenure_draw_id=tenure_draw_id,
                    activity_windows_sha256=None,
                    pricing_status=pricing,
                )
            )
    return out, []


def load_matrix(path: Path) -> dict[str, Any]:
    return _load_mapping(path)


def inclusion_draws_for_matrix(
    *,
    doc: dict[str, Any],
    repo_root: Path,
    personas_loader,
) -> list[dict[str, Any]]:
    """Offline draw audit for inclusion cells (personas_loader: scenario_id -> personas list)."""
    runs, errs = expand_matrix(doc, repo_root=repo_root)
    if errs:
        raise ValueError("; ".join(errs))
    draws: list[dict[str, Any]] = []
    for run in runs:
        if not is_inclusion_sampling_strategy(run.sampling_strategy):
            continue
        personas = personas_loader(run.scenario_id)
        pool_ids = tuple(f"{p.persona_id}_{i:03d}" for i, p in enumerate(personas[: run.agent_limit]))
        edges = None
        if run.network_csv_path:
            from senna_backend.simulation.network import parse_network_csv

            text = Path(run.network_csv_path).read_text(encoding="utf-8")
            parsed = parse_network_csv(text, known_agent_ids=frozenset(pool_ids))
            edges = list(parsed.edges)
        draw = draw_inclusion(
            strategy=run.sampling_strategy,
            personas=list(personas[: run.agent_limit]),
            pool_agent_ids=pool_ids,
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