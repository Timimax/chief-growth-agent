"""The spend gate: the only door through which paid work may pass.

Every provider call that can cost money runs inside `SpendGate.spend(...)`.
The gate enforces, in order:

  1. mode      free mode refuses all paid work
  2. opt-in    premium SKUs need allow_premium on top of everything else
  3. prices    each paid SKU must be freshly confirmed against the console
  4. caps      per-run, daily and monthly limits
  5. confirm   a human (or an explicit pre-approved amount) says yes
  6. log       approval, start and outcome are written to the ledger

Work that costs nothing skips 1 to 5 but is still logged, so the ledger shows
what the free tier produced as well as what was paid for.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Callable, Iterator

from ..config import Settings
from ..errors import (
    BudgetExceeded,
    ConfirmationDeclined,
    PaidStepBlocked,
    SpendError,
    StalePriceError,
)
from ..logging_setup import get_logger
from .estimator import Estimate, usd
from .ledger import Ledger, new_op_id
from .prices import PriceConfirmations

log = get_logger("gate")


@dataclass(frozen=True)
class BudgetStatus:
    spent_run: Decimal
    spent_today: Decimal
    spent_month: Decimal
    cap_run: Decimal
    cap_day: Decimal
    cap_month: Decimal

    def describe(self) -> str:
        return (
            f"this run {usd(self.spent_run)} of {usd(self.cap_run)}, "
            f"today {usd(self.spent_today)} of {usd(self.cap_day)}, "
            f"this month {usd(self.spent_month)} of {usd(self.cap_month)}"
        )


ConfirmFn = Callable[[Estimate, BudgetStatus], bool]


def approve_up_to(limit: Decimal) -> ConfirmFn:
    """Non-interactive confirmation: approve only if the estimate is within a
    pre-agreed amount. Used by scripts and, later, by the agent's confirmation tool."""

    def _confirm(estimate: Estimate, _status: BudgetStatus) -> bool:
        return estimate.total <= limit

    return _confirm


@dataclass
class Spend:
    """Handle yielded by SpendGate.spend. Callers check `dry_run` before calling
    the provider, and may record the real cost when the provider reports one."""

    op_id: str
    estimate: Estimate
    dry_run: bool = False
    actual_usd: Decimal | None = None
    note: str = ""

    def set_actual(self, amount: Decimal, note: str = "") -> None:
        if amount < 0:
            raise ValueError("actual cost cannot be negative")
        self.actual_usd = amount
        if note:
            self.note = note


class SpendGate:
    def __init__(
        self,
        settings: Settings,
        confirmations: PriceConfirmations,
        ledger: Ledger,
        confirm: ConfirmFn | None = None,
        brand: str = "",
    ):
        self.settings = settings
        self.confirmations = confirmations
        self.ledger = ledger
        self.confirm = confirm
        self.brand = brand or settings.brand

    # ---- inspection (no side effects) --------------------------------------
    def budget_status(self, run_id: str) -> BudgetStatus:
        return BudgetStatus(
            spent_run=self.ledger.spent(run_id=run_id),
            spent_today=self.ledger.spent_today(),
            spent_month=self.ledger.spent_this_month(),
            cap_run=self.settings.budget_per_run_usd,
            cap_day=self.settings.budget_daily_usd,
            cap_month=self.settings.budget_monthly_usd,
        )

    def blockers(self, estimate: Estimate, run_id: str, allow_premium: bool = False) -> list[SpendError]:
        """Every reason this estimate could not run right now, in gate order.
        Confirmation is not included: that is asked, not predicted."""
        if estimate.is_free:
            return []
        problems: list[SpendError] = []
        s = self.settings

        if not s.paid_enabled:
            problems.append(
                PaidStepBlocked(
                    f"Free mode is on (CGA_MODE=free). This step costs {usd(estimate.total)}. "
                    f"Set CGA_MODE=paid in .env once a budget is approved."
                )
            )
        if estimate.premium and not allow_premium:
            premium = ", ".join(sorted({l.sku for l in estimate.lines if l.premium}))
            problems.append(
                PaidStepBlocked(
                    f"{premium} is a premium tier and needs an explicit opt-in "
                    f"(--allow-premium) for this run."
                )
            )

        today = self.ledger.today()
        stale = [
            sku for sku in estimate.paid_skus
            if not self.confirmations.is_fresh(sku, today, s.max_price_age_days)
        ]
        if stale:
                        problems.append(
                StalePriceError(
                    f"Price not confirmed against the billing console in the last "
                    f"{s.max_price_age_days} days for: {', '.join(stale)}. "
                    f"Check the live price and model ID, then record it with PriceConfirmations.confirm()."
                )
            )

        status = self.budget_status(run_id)
        for label, spent, cap, env_key in (
            ("per-run", status.spent_run, status.cap_run, "CGA_BUDGET_PER_RUN_USD"),
            ("daily", status.spent_today, status.cap_day, "CGA_BUDGET_DAILY_USD"),
            ("monthly", status.spent_month, status.cap_month, "CGA_BUDGET_MONTHLY_USD"),
        ):
            if spent + estimate.total > cap:
                if cap == 0:
                    detail = f"The {label} cap is $0, so no paid work is allowed. Set {env_key}."
                else:
                    detail = (
                        f"{usd(estimate.total)} on top of {usd(spent)} already spent would pass "
                        f"the {label} cap of {usd(cap)} ({env_key})."
                    )
                problems.append(BudgetExceeded(detail))
        return problems

    # ---- the gate ----------------------------------------------------------
    def authorize(
        self,
        estimate: Estimate,
        *,
        run_id: str,
        description: str,
        allow_premium: bool = False,
        dry_run: bool = False,
    ) -> Spend:
        op_id = new_op_id()
        common = dict(op_id=op_id, run_id=run_id, brand=self.brand, estimate=estimate,
                      description=description)

        if estimate.is_free:
            return Spend(op_id=op_id, estimate=estimate, dry_run=dry_run)

        problems = self.blockers(estimate, run_id, allow_premium)

        if dry_run:
            note = "would run" if not problems else "would be blocked: " + " | ".join(
                str(p) for p in problems
            )
            self.ledger.record("dry_run", note=note, **common)
            return Spend(op_id=op_id, estimate=estimate, dry_run=True, note=note)

        if problems:
            self.ledger.record("blocked", note=str(problems[0]), **common)
            raise problems[0]

        status = self.budget_status(run_id)
        approved = False
        if self.confirm is not None:
            try:
                approved = bool(self.confirm(estimate, status))
            except (EOFError, KeyboardInterrupt):
                approved = False
        if not approved:
            reason = "no confirmation available" if self.confirm is None else "not confirmed"
            self.ledger.record("declined", note=reason, **common)
            raise ConfirmationDeclined(
                f"{usd(estimate.total)} for {description} was not confirmed ({reason}). "
                f"Nothing was spent."
            )

        self.ledger.record("approved", note=status.describe(), **common)
        return Spend(op_id=op_id, estimate=estimate)

    @contextmanager
    def spend(
        self,
        estimate: Estimate,
        *,
        run_id: str,
        description: str,
        allow_premium: bool = False,
        dry_run: bool = False,
    ) -> Iterator[Spend]:
        """Run a step under the gate.

            with gate.spend(estimate, run_id=run_id, description="...") as spend:
                if not spend.dry_run:
                    result = provider.call(...)

        If the body raises, the step is logged as failed and charged at the full
        estimate unless `spend.set_actual()` was called first.
        """
        handle = self.authorize(
            estimate, run_id=run_id, description=description,
            allow_premium=allow_premium, dry_run=dry_run,
        )
        common = dict(op_id=handle.op_id, run_id=run_id, brand=self.brand, estimate=estimate,
                      description=description)

        if handle.dry_run:
            yield handle
            return

        if estimate.is_free:
            try:
                yield handle
            except BaseException as exc:
                self.ledger.record("failed", actual_usd=Decimal(0),
                                   note=f"{type(exc).__name__}: {exc}"[:300], **common)
                raise
            notes = [line.note for line in estimate.lines if line.note]
            self.ledger.record("free", actual_usd=Decimal(0),
                               note=handle.note or "; ".join(notes), **common)
            return

        self.ledger.record("started", **common)
        try:
            yield handle
        except BaseException as exc:
            assumed = "" if handle.actual_usd is not None else " (charged at full estimate)"
            self.ledger.record(
                "failed", actual_usd=handle.actual_usd,
                note=f"{type(exc).__name__}: {exc}"[:300] + assumed, **common,
            )
            log.error("Paid step failed: %s (%s)", description, exc)
            raise
        self.ledger.record("succeeded", actual_usd=handle.actual_usd, note=handle.note, **common)
