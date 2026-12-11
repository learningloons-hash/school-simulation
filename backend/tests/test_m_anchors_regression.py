"""M-anchors non-regression and data rule: spec v3 §7 T28 (guards, pass on main), T29, T30."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys

import pytest

from test_m_anchors_support import (
    BACKEND_DIR,
    EXAMPLES,
    FIX,
    GOLDEN_PROMPT,
    PROTECTED_BLOBS,
    PROTECTED_DIRS,
    REPO_ROOT,
    SRC,
    TESTS_DIR,
    Case,
    check,
    denylist,
    gate,
    git_blob_sha,
    golden_system_prompt_text,
    patch_demographics_off,
    protected_rel_paths_on_disk,
    run_dir,
    token_hits,
)
from test_m4_support import block_non_loopback_sockets

# ---------------------------------------------------------------------------
# T28: nothing outside the gate changed (guards: PASS on main)
# ---------------------------------------------------------------------------


def _golden() -> dict:
    assert PROTECTED_BLOBS.is_file(), "T28 golden missing"
    return json.loads(PROTECTED_BLOBS.read_text(encoding="utf-8"))


def test_T28_protected_files_unchanged():
    blobs = _golden()["blobs"]
    assert len(blobs) >= 60
    changed = sorted(rel for rel, sha in blobs.items() if not (REPO_ROOT / rel).is_file() or git_blob_sha((REPO_ROOT / rel).read_bytes()) != sha)
    assert not changed, f"protected files differ from main @ 00e2dff: {changed}"


def test_T28_no_files_added_or_removed_in_protected_dirs():
    recorded = set(_golden()["blobs"])
    on_disk = set(protected_rel_paths_on_disk())
    assert on_disk == recorded, {"added": sorted(on_disk - recorded), "removed": sorted(recorded - on_disk)}


_FREEZE_IMPORT = re.compile(r"^\s*(?:from|import)\s+[\w.]*\bfreeze\b", re.M)


def test_T28_protected_code_does_not_name_the_gate():
    offenders = []
    for rel in protected_rel_paths_on_disk():
        if not rel.endswith(".py"):
            continue
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        if "senna_backend.freeze" in text or "fixture_hygiene" in text or _FREEZE_IMPORT.search(text):
            offenders.append(rel)
    assert not offenders, offenders


def test_T28_export_version_17():
    from senna_backend.export_bundle import EXPORT_VERSION

    assert EXPORT_VERSION == "17"


def test_T28_capabilities_export_version_17(monkeypatch, tmp_path):
    from test_m_sampling_support import api_client, apply_ms_env

    apply_ms_env(monkeypatch, tmp_path)
    with api_client() as client:
        r = client.get("/capabilities")
    assert r.status_code == 200, r.text[:300]
    assert r.json().get("export_version") == "17"


def test_T28_golden_system_prompt_bytes():
    built = golden_system_prompt_text().encode("utf-8")
    golden = GOLDEN_PROMPT.read_bytes().replace(b"\r\n", b"\n")  # core.autocrlf may add CR on checkout
    assert built == golden
    assert hashlib.sha256(built).hexdigest() == _golden()["golden_system_prompt_sha256"]


# ---------------------------------------------------------------------------
# T29: offline, no LLM client import
# ---------------------------------------------------------------------------


def test_T29_no_network(tmp_path, monkeypatch):
    attempts = block_non_loopback_sockets(monkeypatch)
    patch_demographics_off(monkeypatch)
    r1 = check(tmp_path, Case())
    r2 = check(tmp_path, Case(), freeze=True)
    assert r1.code == 0 and r2.code == 0, (r1.summary(), r2.summary())
    assert attempts == [], attempts


_PROBE = r"""
import json, sys
import senna_backend.simulation.likert  # baseline (spec T29)
base = set(sys.modules)
from senna_backend.freeze import fixture_hygiene as g
g.check_fixture(sys.argv[1], sys.argv[2])
new = sorted(set(sys.modules) - base)
print(json.dumps(new))
"""


def test_T29_no_llm_client_imported(tmp_path):
    gate()
    d = run_dir(tmp_path)
    paths = Case().write(d)
    env = dict(os.environ)
    env.update({"LLM_PROVIDER": "lmstudio", "ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": "", "OPENROUTER_API_KEY": ""})
    p = subprocess.run(
        [sys.executable, "-c", _PROBE, str(paths.fixture), str(paths.sidecar)],
        cwd=str(BACKEND_DIR), env=env, capture_output=True, text=True, timeout=120,
    )
    assert p.returncode == 0, p.stderr[-1500:]
    new = json.loads(p.stdout.strip().splitlines()[-1])
    bad = [m for m in new if m.split(".")[0] in ("anthropic", "openai", "httpx") or m.startswith("senna_backend.llm") or m == "senna_backend.simulation.orchestrator"]
    assert not bad, bad


_BANNED_IMPORT = re.compile(
    r"^\s*(?:from\s+(?:senna_backend\.llm|senna_backend\.simulation\.orchestrator|\.\.llm|\.\.simulation\.orchestrator)\b"
    r"|import\s+(?:senna_backend\.llm|senna_backend\.simulation\.orchestrator)\b"
    r"|from\s+senna_backend\.simulation\s+import\s+[^\n]*\borchestrator\b"
    r"|from\s+senna_backend\s+import\s+[^\n]*\bllm\b)",
    re.M,
)


def test_T29_freeze_package_imports_no_llm_or_orchestrator():
    gate()
    files = sorted((SRC / "freeze").glob("*.py"))
    assert files, "senna_backend/freeze/*.py missing"
    offenders = [f.name for f in files if _BANNED_IMPORT.search(f.read_text(encoding="utf-8"))]
    assert not offenders, offenders


# ---------------------------------------------------------------------------
# T30: synthetic text only (hashed token denylist)
# ---------------------------------------------------------------------------


def test_T30_denylist_loaded():
    assert len(denylist()) >= 1


def test_T30_builder_demo_set_is_synthetic():
    files = sorted(EXAMPLES.glob("m_anchors_demo_*"))
    if not files:
        pytest.fail("M-anchors module not built: docs/examples/m_anchors_demo_* missing")
    deny = denylist()
    hits = {f.name: token_hits(f.read_text(encoding="utf-8"), deny) for f in files}
    assert all(v == 0 for v in hits.values()), {k: v for k, v in hits.items() if v}


def test_T30_own_fixtures_are_synthetic():
    deny = denylist()
    files = [p for p in sorted(FIX.rglob("*")) if p.is_file() and p.name != "token_denylist.sha256"]
    files += sorted(TESTS_DIR.glob("test_m_anchors_*.py"))
    assert len(files) >= 8
    hits = {p.name: token_hits(p.read_text(encoding="utf-8"), deny) for p in files}
    assert all(v == 0 for v in hits.values()), {k: v for k, v in hits.items() if v}
