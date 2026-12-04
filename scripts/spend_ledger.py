#!/usr/bin/env python3
"""M5 spend ledger CLI (Mark-only writes; no HTTP mutation)."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from senna_backend.config import get_settings
from senna_backend.spend.ledger import (
    ABS_CEILING_SGD,
    MAX_RESERVE_RELEASE_SGD,
    SpendLedger,
    default_ledger_path,
    micro_to_usd,
    utc_now_iso,
    usd_to_micro,
)


def _ledger(path: str | None) -> SpendLedger:
    settings = get_settings()
    return SpendLedger(path or default_ledger_path(settings))


def cmd_init(args: argparse.Namespace) -> int:
    ledger = _ledger(args.ledger)
    ledger.init_schema(changed_by="spend_ledger_cli", reason="init")
    print(f"initialised ledger at {ledger.path}")
    return 0


def cmd_set_fx(args: argparse.Namespace) -> int:
    ledger = _ledger(args.ledger)
    conn = sqlite3.connect(ledger.path)
    try:
        conn.execute("BEGIN IMMEDIATE;")
        row = conn.execute(
            "SELECT ceiling_sgd, working_envelope_sgd, reserve_released_sgd, run_overrun_margin "
            "FROM budget_config ORDER BY id DESC LIMIT 1;"
        ).fetchone()
        if row is None:
            print("ledger not initialised", file=sys.stderr)
            return 1
        conn.execute(
            """
            INSERT INTO budget_config (
              created_at_utc, changed_by, reason,
              ceiling_sgd, working_envelope_sgd, reserve_released_sgd,
              fx_sgd_per_usd, fx_note, run_overrun_margin
            ) VALUES (?, 'cli', ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                utc_now_iso(),
                "set-fx",
                row[0],
                row[1],
                row[2],
                float(args.rate),
                args.note,
                row[3],
            ),
        )
        conn.commit()
    finally:
        conn.close()
    print(f"pinned fx_sgd_per_usd={args.rate}")
    return 0


def cmd_set_budget(args: argparse.Namespace) -> int:
    ledger = _ledger(args.ledger)
    conn = sqlite3.connect(ledger.path)
    try:
        cur = conn.execute(
            "SELECT ceiling_sgd, working_envelope_sgd, reserve_released_sgd, fx_sgd_per_usd, fx_note, run_overrun_margin "
            "FROM budget_config ORDER BY id DESC LIMIT 1;"
        )
        row = cur.fetchone()
        if row is None:
            print("ledger not initialised", file=sys.stderr)
            return 1
        ceiling = float(row[0])
        working = float(args.working_sgd) if args.working_sgd is not None else float(row[1])
        released = float(row[2]) if args.release_reserve_sgd is None else float(args.release_reserve_sgd)
        margin = float(args.margin) if args.margin is not None else float(row[5])
        if ceiling > ABS_CEILING_SGD + 1e-6:
            print("ceiling above 2100 refused", file=sys.stderr)
            return 1
        if released > MAX_RESERVE_RELEASE_SGD + 1e-6:
            print("reserve release above 700 refused", file=sys.stderr)
            return 1
        if args.release_reserve_sgd is not None and not (args.amendment_ref or "").strip():
            print("--amendment-ref required for reserve release", file=sys.stderr)
            return 1
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            """
            INSERT INTO budget_config (
              created_at_utc, changed_by, reason,
              ceiling_sgd, working_envelope_sgd, reserve_released_sgd,
              fx_sgd_per_usd, fx_note, run_overrun_margin
            ) VALUES (?, 'cli', ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                utc_now_iso(),
                args.amendment_ref or "set-budget",
                ABS_CEILING_SGD,
                working,
                released,
                row[3],
                row[4],
                margin,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    print("budget row appended")
    return 0


def cmd_register_label(args: argparse.Namespace) -> int:
    ledger = _ledger(args.ledger)
    conn = sqlite3.connect(ledger.path)
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO spend_labels (label, kind, purpose, label_cap_sgd, created_at_utc)
            VALUES (?, ?, ?, ?, ?);
            """,
            (
                args.label,
                args.kind,
                args.purpose,
                float(args.cap_sgd) if args.cap_sgd is not None else None,
                utc_now_iso(),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    print(f"registered label {args.label!r}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    ledger = _ledger(args.ledger)
    totals = ledger.derived_totals()
    print(json.dumps(totals, default=str, indent=2))
    return 0


def cmd_adjust(args: argparse.Namespace) -> int:
    ledger = _ledger(args.ledger)
    budget = ledger.latest_budget()
    fx = budget.fx_sgd_per_usd if budget else None
    micro = usd_to_micro(float(args.usd))
    conn = sqlite3.connect(ledger.path)
    try:
        ledger.append_event(
            conn,
            kind="adjust",
            study_label=args.label,
            usd_micro=micro,
            fx_used=fx,
            counts_against_ceiling=0 if args.no_count else 1,
            note=args.reason,
        )
        conn.commit()
    finally:
        conn.close()
    print(f"adjust {micro_to_usd(micro)} USD")
    return 0


def cmd_reconcile_open(args: argparse.Namespace) -> int:
    ledger = _ledger(args.ledger)
    eid = ledger.release_reservation(args.simulation_id, note=args.reason)
    if eid is None:
        print("no open reservation", file=sys.stderr)
        return 1
    print(f"released reservation event_id={eid}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    ledger = _ledger(args.ledger)
    conn = sqlite3.connect(ledger.path)
    try:
        events = [
            dict(zip([c[0] for c in conn.execute("SELECT * FROM spend_events LIMIT 0;").description or []], row))
            for row in conn.execute("SELECT * FROM spend_events ORDER BY ts_utc;")
        ]
    finally:
        conn.close()
    out = Path(args.out or "spend_ledger_export.json")
    if out.suffix.lower() != ".json":
        out = out.with_suffix(".json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"events": events}, indent=2), encoding="utf-8")
    print(f"wrote {out}")
    csv_path = out.with_suffix(".csv")
    if events:
        import csv

        fieldnames = list(events[0].keys())
        with csv_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(events)
    else:
        csv_path.write_text("", encoding="utf-8")
    print(f"wrote {csv_path}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Senna M5 spend ledger")
    p.add_argument("--ledger", default=None, help="Override SENNA_SPEND_LEDGER_PATH")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init").set_defaults(func=cmd_init)

    fx = sub.add_parser("set-fx")
    fx.add_argument("--rate", type=float, required=True)
    fx.add_argument("--note", required=True)
    fx.set_defaults(func=cmd_set_fx)

    bud = sub.add_parser("set-budget")
    bud.add_argument("--working-sgd", type=float)
    bud.add_argument("--release-reserve-sgd", type=float)
    bud.add_argument("--amendment-ref")
    bud.add_argument("--margin", type=float)
    bud.set_defaults(func=cmd_set_budget)

    reg = sub.add_parser("register-label")
    reg.add_argument("--label", required=True)
    reg.add_argument("--kind", required=True)
    reg.add_argument("--purpose", required=True)
    reg.add_argument("--cap-sgd", type=float)
    reg.set_defaults(func=cmd_register_label)

    sub.add_parser("status").set_defaults(func=cmd_status)

    adj = sub.add_parser("adjust")
    adj.add_argument("--usd", type=float, required=True)
    adj.add_argument("--label", required=True)
    adj.add_argument("--reason", required=True)
    adj.add_argument("--no-count", action="store_true")
    adj.set_defaults(func=cmd_adjust)

    rec = sub.add_parser("reconcile-open")
    rec.add_argument("--simulation-id", required=True)
    rec.add_argument("--reason", required=True)
    rec.set_defaults(func=cmd_reconcile_open)

    exp = sub.add_parser("export")
    exp.add_argument("--out")
    exp.set_defaults(func=cmd_export)

    args = p.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())