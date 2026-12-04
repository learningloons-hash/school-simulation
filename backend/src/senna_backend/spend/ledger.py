"""Append-only spend ledger (separate SQLite file, integer micro-USD)."""

from __future__ import annotations

import os
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from senna_backend.config import Settings, get_settings

MICRO_PER_USD = 1_000_000
ABS_CEILING_SGD = 2100.0
DEFAULT_WORKING_SGD = 1400.0
MAX_RESERVE_RELEASE_SGD = 700.0

_APPEND_ONLY_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS budget_config_no_update
BEFORE UPDATE ON budget_config
BEGIN
  SELECT RAISE(ABORT, 'append-only');
END;
CREATE TRIGGER IF NOT EXISTS budget_config_no_delete
BEFORE DELETE ON budget_config
BEGIN
  SELECT RAISE(ABORT, 'append-only');
END;
CREATE TRIGGER IF NOT EXISTS spend_events_no_update
BEFORE UPDATE ON spend_events
BEGIN
  SELECT RAISE(ABORT, 'append-only');
END;
CREATE TRIGGER IF NOT EXISTS spend_events_no_delete
BEFORE DELETE ON spend_events
BEGIN
  SELECT RAISE(ABORT, 'append-only');
END;
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def micro_to_usd(micro: int) -> float:
    return round(micro / MICRO_PER_USD, 6)


def usd_to_micro(usd: float) -> int:
    return int(round(usd * MICRO_PER_USD))


def floor_micro_usd_from_sgd(sgd: float, fx_sgd_per_usd: float) -> int:
    if fx_sgd_per_usd <= 0:
        return 0
    return int((sgd / fx_sgd_per_usd) * MICRO_PER_USD // 1)


def ceil_micro_usd(usd: float) -> int:
    import math

    if usd <= 0:
        return 0
    return int(math.ceil(usd * MICRO_PER_USD - 1e-12))


def default_ledger_path(settings: Settings | None = None) -> str:
    settings = settings or get_settings()
    env = os.environ.get("SENNA_SPEND_LEDGER_PATH", "").strip()
    if env:
        return env
    base = Path(settings.sqlite_path).resolve().parent
    return str(base / "spend_ledger.sqlite")


@dataclass(frozen=True)
class BudgetConfig:
    id: int
    ceiling_sgd: float
    working_envelope_sgd: float
    reserve_released_sgd: float
    fx_sgd_per_usd: float | None
    fx_note: str | None
    run_overrun_margin: float


class SpendLedger:
    """Synchronous SQLite access (gates use BEGIN IMMEDIATE across processes)."""

    def __init__(self, path: str) -> None:
        self.path = path

    def file_exists_initialized(self) -> bool:
        if not Path(self.path).is_file():
            return False
        conn = sqlite3.connect(self.path)
        try:
            cur = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='budget_config';"
            )
            return cur.fetchone() is not None
        finally:
            conn.close()

    def init_schema(self, *, changed_by: str = "init", reason: str = "init") -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path)
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS budget_config (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  created_at_utc TEXT NOT NULL,
                  changed_by TEXT NOT NULL,
                  reason TEXT NOT NULL,
                  ceiling_sgd REAL NOT NULL,
                  working_envelope_sgd REAL NOT NULL,
                  reserve_released_sgd REAL NOT NULL DEFAULT 0,
                  fx_sgd_per_usd REAL,
                  fx_note TEXT,
                  run_overrun_margin REAL NOT NULL DEFAULT 1.0
                );
                CREATE TABLE IF NOT EXISTS spend_labels (
                  label TEXT PRIMARY KEY,
                  kind TEXT NOT NULL,
                  purpose TEXT NOT NULL,
                  label_cap_sgd REAL,
                  created_at_utc TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS spend_events (
                  event_id TEXT PRIMARY KEY,
                  ts_utc TEXT NOT NULL,
                  kind TEXT NOT NULL,
                  study_label TEXT,
                  simulation_id TEXT,
                  experiment_id TEXT,
                  run_arm TEXT,
                  provider TEXT,
                  pricing_key TEXT,
                  model_id TEXT,
                  call_site TEXT,
                  price_map_date TEXT,
                  input_tokens INTEGER,
                  output_tokens INTEGER,
                  usd_micro INTEGER NOT NULL DEFAULT 0,
                  fx_used REAL,
                  counts_against_ceiling INTEGER NOT NULL DEFAULT 1,
                  flags TEXT,
                  note TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_spend_events_sim ON spend_events(simulation_id);
                CREATE INDEX IF NOT EXISTS idx_spend_events_label ON spend_events(study_label);
                """
            )
            conn.executescript(_APPEND_ONLY_TRIGGERS)
            cur = conn.execute("SELECT COUNT(*) FROM budget_config;")
            if int(cur.fetchone()[0]) == 0:
                conn.execute(
                    """
                    INSERT INTO budget_config (
                      created_at_utc, changed_by, reason,
                      ceiling_sgd, working_envelope_sgd, reserve_released_sgd,
                      fx_sgd_per_usd, fx_note, run_overrun_margin
                    ) VALUES (?, ?, ?, ?, ?, 0, NULL, NULL, 1.0);
                    """,
                    (utc_now_iso(), changed_by, reason, ABS_CEILING_SGD, DEFAULT_WORKING_SGD),
                )
            conn.commit()
        finally:
            conn.close()

    def latest_budget(self) -> BudgetConfig | None:
        if not self.file_exists_initialized():
            return None
        conn = sqlite3.connect(self.path)
        try:
            cur = conn.execute(
                """
                SELECT id, ceiling_sgd, working_envelope_sgd, reserve_released_sgd,
                       fx_sgd_per_usd, fx_note, run_overrun_margin
                FROM budget_config ORDER BY id DESC LIMIT 1;
                """
            )
            row = cur.fetchone()
            if row is None:
                return None
            fx = row[4]
            return BudgetConfig(
                id=int(row[0]),
                ceiling_sgd=float(row[1]),
                working_envelope_sgd=float(row[2]),
                reserve_released_sgd=float(row[3]),
                fx_sgd_per_usd=float(fx) if fx is not None else None,
                fx_note=str(row[5]) if row[5] is not None else None,
                run_overrun_margin=float(row[6]),
            )
        finally:
            conn.close()

    def label_registered(self, label: str) -> bool:
        if not self.file_exists_initialized():
            return False
        conn = sqlite3.connect(self.path)
        try:
            cur = conn.execute("SELECT 1 FROM spend_labels WHERE label = ?;", (label,))
            return cur.fetchone() is not None
        finally:
            conn.close()

    def get_label_cap_sgd(self, label: str) -> float | None:
        if not self.file_exists_initialized():
            return None
        conn = sqlite3.connect(self.path)
        try:
            cur = conn.execute("SELECT label_cap_sgd FROM spend_labels WHERE label = ?;", (label,))
            row = cur.fetchone()
            if row is None or row[0] is None:
                return None
            return float(row[0])
        finally:
            conn.close()

    def _open_reservations(self, conn: sqlite3.Connection) -> dict[str, int]:
        """simulation_id -> open reserve micro (max(reserve, actual_so_far))."""
        cur = conn.execute(
            """
            SELECT simulation_id, kind, usd_micro FROM spend_events
            WHERE simulation_id IS NOT NULL AND kind IN ('reserve', 'release', 'actual');
            """
        )
        reserved: dict[str, int] = {}
        released: set[str] = set()
        actual_by_sim: dict[str, int] = {}
        for sim_id, kind, micro in cur.fetchall():
            sid = str(sim_id)
            if kind == "reserve":
                reserved[sid] = int(micro)
            elif kind == "release":
                released.add(sid)
            elif kind == "actual":
                actual_by_sim[sid] = actual_by_sim.get(sid, 0) + int(micro)
        open_map: dict[str, int] = {}
        for sid, res_micro in reserved.items():
            if sid in released:
                continue
            actual_so_far = actual_by_sim.get(sid, 0)
            open_map[sid] = max(res_micro, actual_so_far)
        return open_map

    def derived_totals(self) -> dict[str, Any]:
        budget = self.latest_budget()
        if budget is None:
            return {"initialized": False}
        conn = sqlite3.connect(self.path)
        try:
            fx = budget.fx_sgd_per_usd
            cap_sgd = min(ABS_CEILING_SGD, budget.working_envelope_sgd + budget.reserve_released_sgd)
            if fx is None or fx <= 0:
                cap_usd_micro = 0
                abs_cap_usd_micro = 0
            else:
                cap_usd_micro = floor_micro_usd_from_sgd(cap_sgd, fx)
                abs_cap_usd_micro = floor_micro_usd_from_sgd(ABS_CEILING_SGD, fx)

            cur = conn.execute(
                """
                SELECT COALESCE(SUM(usd_micro), 0) FROM spend_events
                WHERE kind IN ('actual', 'adjust') AND counts_against_ceiling = 1;
                """
            )
            spent_micro = int(cur.fetchone()[0])
            adjust_counted_micro = 0
            adjust_uncounted_micro = 0
            cur_adj = conn.execute(
                "SELECT usd_micro, counts_against_ceiling FROM spend_events WHERE kind = 'adjust';"
            )
            for adj_micro, counts in cur_adj.fetchall():
                if int(counts) == 1:
                    adjust_counted_micro += int(adj_micro)
                else:
                    adjust_uncounted_micro += int(adj_micro)
            open_map = self._open_reservations(conn)
            open_micro = sum(open_map.values())
            remaining_micro = cap_usd_micro - spent_micro - open_micro

            label_totals: dict[str, dict[str, int]] = {}
            cur = conn.execute(
                """
                SELECT study_label, kind, usd_micro, counts_against_ceiling, simulation_id
                FROM spend_events WHERE study_label IS NOT NULL;
                """
            )
            for lbl, kind, micro, counts, sim_id in cur.fetchall():
                label = str(lbl)
                bucket = label_totals.setdefault(label, {"spent": 0, "open": 0})
                if kind in ("actual", "adjust") and int(counts) == 1:
                    bucket["spent"] += int(micro)
            for sid, om in open_map.items():
                cur2 = conn.execute(
                    "SELECT study_label FROM spend_events WHERE simulation_id = ? AND kind = 'reserve' LIMIT 1;",
                    (sid,),
                )
                row = cur2.fetchone()
                if row and row[0]:
                    label = str(row[0])
                    bucket = label_totals.setdefault(label, {"spent": 0, "open": 0})
                    bucket["open"] += int(om)

            return {
                "initialized": True,
                "budget": budget,
                "cap_sgd_effective": cap_sgd,
                "cap_usd": micro_to_usd(cap_usd_micro),
                "cap_usd_micro": cap_usd_micro,
                "abs_cap_usd": micro_to_usd(abs_cap_usd_micro),
                "abs_cap_usd_micro": abs_cap_usd_micro,
                "spent_usd": micro_to_usd(spent_micro),
                "spent_usd_micro": spent_micro,
                "open_usd": micro_to_usd(open_micro),
                "open_usd_micro": open_micro,
                "remaining_usd": micro_to_usd(remaining_micro),
                "remaining_usd_micro": remaining_micro,
                "adjust_counted_usd": micro_to_usd(adjust_counted_micro),
                "adjust_uncounted_usd": micro_to_usd(adjust_uncounted_micro),
                "label_totals": {
                    k: {
                        "spent_usd": micro_to_usd(v["spent"]),
                        "open_usd": micro_to_usd(v["open"]),
                    }
                    for k, v in label_totals.items()
                },
            }
        finally:
            conn.close()

    def append_event(
        self,
        conn: sqlite3.Connection,
        *,
        kind: str,
        study_label: str | None = None,
        simulation_id: str | None = None,
        experiment_id: str | None = None,
        run_arm: str | None = None,
        provider: str | None = None,
        pricing_key: str | None = None,
        model_id: str | None = None,
        call_site: str | None = None,
        price_map_date: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        usd_micro: int = 0,
        fx_used: float | None = None,
        counts_against_ceiling: int = 1,
        flags: str | None = None,
        note: str | None = None,
    ) -> str:
        event_id = uuid.uuid4().hex
        conn.execute(
            """
            INSERT INTO spend_events (
              event_id, ts_utc, kind, study_label, simulation_id, experiment_id, run_arm,
              provider, pricing_key, model_id, call_site, price_map_date,
              input_tokens, output_tokens, usd_micro, fx_used, counts_against_ceiling, flags, note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                event_id,
                utc_now_iso(),
                kind,
                study_label,
                simulation_id,
                experiment_id,
                run_arm,
                provider,
                pricing_key,
                model_id,
                call_site,
                price_map_date,
                input_tokens,
                output_tokens,
                usd_micro,
                fx_used,
                counts_against_ceiling,
                flags,
                note,
            ),
        )
        return event_id

    def try_reserve_batch(
        self,
        *,
        runs: list[dict[str, Any]],
        bypass_codes: frozenset[str] | None = None,
    ) -> tuple[bool, dict[str, Any], list[dict[str, str]]]:
        """
        Atomic check-and-reserve for one or more runs.
        Each run dict: simulation_id (optional pre-assign), study_label, run_arm, experiment_id,
        reserve_usd_micro, preflight_estimate_usd, price_keys, ...
        """
        bypass_codes = bypass_codes or frozenset()
        reasons: list[dict[str, str]] = []
        budget = self.latest_budget()
        if budget is None or not self.file_exists_initialized():
            reasons.append(
                {"code": "ledger_unavailable", "message": "Spend ledger is missing or not initialised."}
            )
            seen_precheck: set[str] = {r["code"] for r in reasons}
            for run in runs:
                for er in run.get("_precheck_reasons") or []:
                    if er["code"] not in seen_precheck:
                        seen_precheck.add(er["code"])
                        reasons.append(er)
            return False, {}, reasons

        totals = self.derived_totals()
        fx_raw = budget.fx_sgd_per_usd
        fx: float | None = float(fx_raw) if fx_raw is not None else None
        request_reserve = sum(int(r["reserve_usd_micro"]) for r in runs)

        conn = sqlite3.connect(self.path, timeout=30.0)
        try:
            conn.execute("BEGIN IMMEDIATE;")
            # Re-read under lock
            spent_cur = conn.execute(
                """
                SELECT COALESCE(SUM(usd_micro), 0) FROM spend_events
                WHERE kind IN ('actual', 'adjust') AND counts_against_ceiling = 1;
                """
            )
            spent_micro = int(spent_cur.fetchone()[0])
            open_map = self._open_reservations(conn)
            open_micro = sum(open_map.values())
            cap_usd_micro = int(totals.get("cap_usd_micro") or 0)
            abs_cap_usd_micro = int(totals.get("abs_cap_usd_micro") or 0)
            remaining_before = cap_usd_micro - spent_micro - open_micro

            verdict_base = {
                "allowed": False,
                "request_reserve_usd": micro_to_usd(request_reserve),
                "request_reserve_usd_micro": request_reserve,
                "remaining_usd_before": micro_to_usd(remaining_before),
                "remaining_usd_after": micro_to_usd(remaining_before - request_reserve),
                "cap_usd_effective": micro_to_usd(cap_usd_micro),
                "cap_sgd_effective": totals.get("cap_sgd_effective"),
                "fx_sgd_per_usd": fx,
                "run_overrun_margin": budget.run_overrun_margin,
            }

            if fx is None:
                reasons.append(
                    {"code": "fx_not_pinned", "message": "FX rate is not pinned on the spend ledger."}
                )

            study_label = runs[0].get("study_label") if runs else None
            if study_label:
                if not self.label_registered(str(study_label)):
                    reasons.append(
                        {
                            "code": "study_label_unregistered",
                            "message": f"Study label {study_label!r} is not registered on the ledger.",
                        }
                    )

            if spent_micro + open_micro + request_reserve > cap_usd_micro:
                reasons.append(
                    {
                        "code": "cap_exceeded",
                        "message": (
                            f"Reserve {micro_to_usd(request_reserve):.6f} USD would exceed "
                            f"effective cap (remaining {micro_to_usd(remaining_before):.6f} USD)."
                        ),
                    }
                )
            if spent_micro + open_micro + request_reserve > abs_cap_usd_micro:
                reasons.append(
                    {
                        "code": "absolute_ceiling_exceeded",
                        "message": "Request would exceed the absolute S$2,100 ceiling.",
                    }
                )

            batch_cap_sgd = runs[0].get("spend_cap_sgd") if runs else None
            if (
                batch_cap_sgd is not None
                and fx is not None
                and fx > 0
                and "batch_cap_exceeded" not in bypass_codes
            ):
                cap_micro = floor_micro_usd_from_sgd(float(batch_cap_sgd), fx)
                reserve_to_check = request_reserve if len(runs) > 1 else int(runs[0]["reserve_usd_micro"])
                if reserve_to_check > cap_micro:
                    reasons.append(
                        {
                            "code": "batch_cap_exceeded",
                            "message": (
                                f"Per-request cap S${float(batch_cap_sgd):.2f} is below "
                                f"reserve {micro_to_usd(int(reserve_to_check)):.6f} USD."
                            ),
                        }
                    )

            label_batch_add: dict[str, int] = {}
            for run in runs:
                lbl = run.get("study_label")
                if lbl:
                    label_batch_add[str(lbl)] = label_batch_add.get(str(lbl), 0) + int(
                        run["reserve_usd_micro"]
                    )
            if "label_cap_exceeded" not in bypass_codes and fx is not None and fx > 0:
                for lbl, batch_add in label_batch_add.items():
                    label_cap = self.get_label_cap_sgd(lbl)
                    if label_cap is None:
                        continue
                    label_cap_micro = floor_micro_usd_from_sgd(label_cap, fx)
                    label_spent = 0
                    label_open = 0
                    for lname, vals in totals.get("label_totals", {}).items():
                        if lname == lbl:
                            label_spent = usd_to_micro(float(vals["spent_usd"]))
                            label_open = usd_to_micro(float(vals["open_usd"]))
                    if label_spent + label_open + batch_add > label_cap_micro:
                        reasons.append(
                            {
                                "code": "label_cap_exceeded",
                                "message": f"Label {lbl!r} cap would be exceeded.",
                            }
                        )

            # Gate reasons from caller (Q1/Q2/Q10/Q14) merged before this call
            seen_reason_codes = {r["code"] for r in reasons}
            for run in runs:
                for er in run.get("_precheck_reasons") or []:
                    if er["code"] not in seen_reason_codes:
                        seen_reason_codes.add(er["code"])
                        reasons.append(er)

            if reasons:
                refusal_codes = ",".join(r["code"] for r in reasons)
                self.append_event(
                    conn,
                    kind="refusal",
                    study_label=str(study_label) if study_label else None,
                    usd_micro=0,
                    fx_used=fx,
                    note=refusal_codes[:500],
                )
                conn.commit()
                verdict_base["allowed"] = False
                return False, verdict_base, reasons

            reserve_ids: dict[str, str] = {}
            for run in runs:
                sim_id = run.get("simulation_id") or uuid.uuid4().hex
                run["simulation_id"] = sim_id
                eid = self.append_event(
                    conn,
                    kind="reserve",
                    study_label=str(run.get("study_label")) if run.get("study_label") else None,
                    simulation_id=sim_id,
                    experiment_id=run.get("experiment_id"),
                    run_arm=run.get("run_arm"),
                    usd_micro=int(run["reserve_usd_micro"]),
                    fx_used=fx,
                    note="preflight reserve",
                )
                reserve_ids[sim_id] = eid
            conn.commit()
            verdict_base["allowed"] = True
            verdict_base["reserve_event_ids"] = reserve_ids
            return True, verdict_base, []
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def release_reservation(self, simulation_id: str, *, note: str = "release") -> str | None:
        conn = sqlite3.connect(self.path)
        try:
            open_map = self._open_reservations(conn)
            if simulation_id not in open_map:
                return None
            conn.execute("BEGIN IMMEDIATE;")
            open_map = self._open_reservations(conn)
            if simulation_id not in open_map:
                conn.commit()
                return None
            cur = conn.execute(
                "SELECT study_label, experiment_id, run_arm, usd_micro FROM spend_events "
                "WHERE simulation_id = ? AND kind = 'reserve' ORDER BY ts_utc DESC LIMIT 1;",
                (simulation_id,),
            )
            row = cur.fetchone()
            fx = self.latest_budget()
            fx_used = fx.fx_sgd_per_usd if fx else None
            eid = self.append_event(
                conn,
                kind="release",
                study_label=row[0] if row else None,
                simulation_id=simulation_id,
                experiment_id=row[1] if row else None,
                run_arm=row[2] if row else None,
                usd_micro=int(row[3]) if row and row[3] is not None else 0,
                fx_used=fx_used,
                note=note,
            )
            conn.commit()
            return eid
        finally:
            conn.close()

    def sum_actual_for_simulation(self, simulation_id: str) -> int:
        conn = sqlite3.connect(self.path)
        try:
            cur = conn.execute(
                """
                SELECT COALESCE(SUM(usd_micro), 0) FROM spend_events
                WHERE simulation_id = ? AND kind = 'actual';
                """,
                (simulation_id,),
            )
            return int(cur.fetchone()[0])
        finally:
            conn.close()

    def event_count_for_label(self, study_label: str) -> int:
        conn = sqlite3.connect(self.path)
        try:
            cur = conn.execute(
                "SELECT COUNT(*) FROM spend_events WHERE study_label = ?;",
                (study_label,),
            )
            return int(cur.fetchone()[0])
        finally:
            conn.close()