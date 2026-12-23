"""Spend ledger: an append-only record of every estimate, approval and outcome.

One JSON object per line in data/ledger.jsonl. Nothing is ever rewritten, so the
file is a faithful history you can hand to whoever signs off the budget.

How an operation is charged:
  succeeded          -> the actual cost if recorded, else the estimate
  failed             -> the actual cost if recorded, else the FULL estimate.
                        Providers do not promise refunds for failed generations,
                        so the cautious assumption is that the money is gone.
  started, no result -> the full estimate (a crash mid-call still bills)
  anything else      -> nothing (blocked, declined, dry run, free work)
"""

from __future__ import annotations

import csv
import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from ..logging_setup import get_logger, redact
from .estimator import Estimate

log = get_logger("ledger")

EVENTS = ("free", "blocked", "declined", "dry_run", "approved", "started", "succeeded", "failed")
CHARGED_STATES = ("started", "succeeded", "failed")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_op_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass(frozen=True)
class LedgerEntry:
    ts: datetime
    op_id: str
    event: str
    run_id: str
    brand: str
    operation: str
    description: str
    estimated_usd: Decimal
    actual_usd: Decimal | None = None
    skus: tuple[str, ...] = ()
    note: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(
            {
                "ts": self.ts.astimezone(timezone.utc).isoformat(timespec="seconds"),
                "op_id": self.op_id,
                "event": self.event,
                "run_id": self.run_id,
                "brand": self.brand,
                "operation": self.operation,
                "description": self.description,
                "estimated_usd": str(self.estimated_usd),
                "actual_usd": None if self.actual_usd is None else str(self.actual_usd),
                "skus": list(self.skus),
                "note": redact(self.note),
                "details": self.details,
            },
            ensure_ascii=False,
        )

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "LedgerEntry":
        actual = raw.get("actual_usd")
        return cls(
            ts=datetime.fromisoformat(raw["ts"]),
            op_id=raw["op_id"],
            event=raw["event"],
            run_id=raw.get("run_id", ""),
            brand=raw.get("brand", ""),
            operation=raw.get("operation", ""),
            description=raw.get("description", ""),
            estimated_usd=Decimal(raw.get("estimated_usd", "0")),
            actual_usd=None if actual is None else Decimal(actual),
            skus=tuple(raw.get("skus", [])),
            note=raw.get("note", ""),
            details=raw.get("details") or {},
        )


@dataclass(frozen=True)
class OperationSummary:
    """One operation, folded from its events."""

    op_id: str
    run_id: str
    brand: str
    operation: str
    description: str
    status: str
    estimated_usd: Decimal
    charged_usd: Decimal
    at: datetime  # when it started (or when its last event was written)
    note: str
    assumed: bool  # True when the charge is an assumption, not a recorded actual


class Ledger:
    def __init__(self, path: Path, tz: str = "UTC", now: Callable[[], datetime] = utc_now):
        self.path = path
        self.tz = ZoneInfo(tz)
        self._now = now

    # ---- writing ---------------------------------------------------------
    def record(
        self,
        event: str,
        *,
        op_id: str,
        run_id: str,
        brand: str,
        estimate: Estimate,
        description: str,
        actual_usd: Decimal | None = None,
        note: str = "",
        details: dict[str, Any] | None = None,
    ) -> LedgerEntry:
        if event not in EVENTS:
            raise ValueError(f"unknown ledger event {event!r}")
        entry = LedgerEntry(
            ts=self._now(),
            op_id=op_id,
            event=event,
            run_id=run_id,
            brand=brand,
            operation=estimate.operation,
            description=description,
            estimated_usd=estimate.total,
            actual_usd=actual_usd,
            skus=tuple(line.sku for line in estimate.lines if line.sku),
            note=note,
            details=details or {},
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(entry.to_json() + "\n")
        log.info(
            "%s %s %s est=%s actual=%s %s",
            event, estimate.operation, op_id, estimate.total, actual_usd, description,
        )
        return entry

    # ---- reading ---------------------------------------------------------
    def entries(self) -> list[LedgerEntry]:
        if not self.path.is_file():
            return []
        out: list[LedgerEntry] = []
        with self.path.open("r", encoding="utf-8") as handle:
            for number, line in enumerate(handle, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(LedgerEntry.from_dict(json.loads(line)))
                except (json.JSONDecodeError, KeyError, ValueError, ArithmeticError) as exc:
                    # A damaged line must never hide spend silently: say so loudly.
                    log.error("Ledger line %d in %s is unreadable: %s", number, self.path, exc)
        return out

    def operations(self) -> list[OperationSummary]:
        grouped: dict[str, list[LedgerEntry]] = {}
        for entry in self.entries():
            grouped.setdefault(entry.op_id, []).append(entry)

        summaries: list[OperationSummary] = []
        for op_id, events in grouped.items():
            last = events[-1]
            started = next((e for e in events if e.event == "started"), None)
            terminal = next((e for e in reversed(events) if e.event in ("succeeded", "failed")), None)

            if terminal is not None:
                status = terminal.event
                recorded = terminal.actual_usd
                charged = recorded if recorded is not None else terminal.estimated_usd
                assumed = recorded is None
            elif started is not None:
                status = "started"
                charged, assumed = started.estimated_usd, True
            else:
                status = last.event
                charged, assumed = Decimal(0), False

            summaries.append(
                OperationSummary(
                    op_id=op_id,
                    run_id=last.run_id,
                    brand=last.brand,
                    operation=last.operation,
                    description=last.description,
                    status=status,
                    estimated_usd=last.estimated_usd,
                    charged_usd=charged,
                    at=(started or last).ts,
                    note=last.note,
                    assumed=assumed and charged > 0,
                )
            )
        summaries.sort(key=lambda s: s.at)
        return summaries

    # ---- totals ----------------------------------------------------------
    def _local_date(self, moment: datetime) -> date:
        return moment.astimezone(self.tz).date()

    def spent(
        self,
        *,
        run_id: str | None = None,
        day: date | None = None,
        month: tuple[int, int] | None = None,
        brand: str | None = None,
    ) -> Decimal:
        total = Decimal(0)
        for op in self.operations():
            if op.status not in CHARGED_STATES:
                continue
            if run_id is not None and op.run_id != run_id:
                continue
            if brand is not None and op.brand != brand:
                continue
            local = self._local_date(op.at)
            if day is not None and local != day:
                continue
            if month is not None and (local.year, local.month) != month:
                continue
            total += op.charged_usd
        return total

    def today(self) -> date:
        return self._local_date(self._now())

    def spent_today(self) -> Decimal:
        return self.spent(day=self.today())

    def spent_this_month(self) -> Decimal:
        today = self.today()
        return self.spent(month=(today.year, today.month))

    # ---- export ----------------------------------------------------------
    def export_csv(self, path: Path) -> int:
        """Write one row per operation. Returns the number of rows."""
        ops = self.operations()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8-sig", newline="") as handle:  # BOM so Excel reads UTF-8
            writer = csv.writer(handle)
            writer.writerow(
                ["when_local", "run_id", "brand", "operation", "description", "status",
                 "estimated_usd", "charged_usd", "charge_is_assumed", "note", "op_id"]
            )
            for op in ops:
                writer.writerow(
                    [
                        op.at.astimezone(self.tz).strftime("%Y-%m-%d %H:%M"),
                        op.run_id, op.brand, op.operation, op.description, op.status,
                        f"{op.estimated_usd:.4f}", f"{op.charged_usd:.4f}",
                        "yes" if op.assumed else "no", op.note, op.op_id,
                    ]
                )
        return len(ops)
