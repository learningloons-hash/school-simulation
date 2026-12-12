#!/usr/bin/env python3
"""CLI for M-anchors fixture-hygiene freeze gate."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from senna_backend.freeze.fixture_hygiene import HygieneInputError, check_fixture  # noqa: E402


def _parse_source_text_args(values: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if not values:
        return out
    for item in values:
        if "=" not in item:
            raise ValueError("each --source-text must be KEY=PATH")
        key, path_s = item.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError("empty source key in --source-text")
        path = Path(path_s)
        if not path.is_file():
            raise FileNotFoundError(path)
        out[key] = path.read_text(encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check fixture hygiene (M-anchors freeze gate).")
    parser.add_argument("--fixture", required=True, help="Fixture YAML path")
    parser.add_argument("--provenance", required=True, help="Provenance sidecar YAML path")
    parser.add_argument(
        "--source-text",
        action="append",
        default=[],
        help="Source extract KEY=PATH (repeatable)",
    )
    parser.add_argument("--contamination-list", help="Contamination list YAML path")
    parser.add_argument("--network-csv", help="Network CSV path (identity-free check)")
    parser.add_argument("--roster-csv", help="Roster overlay path (presence only)")
    parser.add_argument("--population-csv", help="Population overlay path (presence only)")
    parser.add_argument("--freeze", action="store_true", help="Strict freeze mode")
    parser.add_argument("-o", "--output", help="Write report JSON to path (default: stdout)")
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        return 2

    fixture = Path(args.fixture)
    provenance = Path(args.provenance)
    if not fixture.is_file():
        print("fixture file not found", file=sys.stderr)
        return 2
    if not provenance.is_file():
        print("provenance file not found", file=sys.stderr)
        return 2

    source_texts: dict[str, str] | None = None
    source_text_paths: dict[str, Path] | None = None
    if args.source_text:
        try:
            source_texts = {}
            source_text_paths = {}
            for item in args.source_text:
                if "=" not in item:
                    raise ValueError("KEY=PATH")
                key, path_s = item.split("=", 1)
                key = key.strip()
                path = Path(path_s)
                if not key or not path.is_file():
                    raise FileNotFoundError(path)
                source_text_paths[key] = path
                source_texts[key] = path.read_text(encoding="utf-8")
        except (ValueError, FileNotFoundError):
            print("invalid --source-text", file=sys.stderr)
            return 2

    try:
        report = check_fixture(
            fixture,
            provenance,
            source_texts=source_texts,
            source_text_paths=source_text_paths,
            contamination_list=args.contamination_list,
            network_csv=args.network_csv,
            roster_csv=args.roster_csv,
            population_csv=args.population_csv,
            freeze=bool(args.freeze),
        )
    except HygieneInputError:
        print("input error", file=sys.stderr)
        return 2

    payload = report.to_json()
    if args.output:
        Path(args.output).write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())