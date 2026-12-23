"""Cost core: prices, estimates, ledger arithmetic and every rule of the gate."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from cga.costs import (
    Estimator,
    Ledger,
    PriceConfirmations,
    PriceTable,
    SpendGate,
    approve_up_to,
    usd,
)
from cga.errors import (
    BudgetExceeded,
    ConfirmationDeclined,
    PaidStepBlocked,
    StalePriceError,
    UnknownPriceError,
)
from conftest import make_settings

LITE = "veo-3.1-lite-generate-001"
FAST = "veo-3.1-fast-generate-001"
STANDARD = "veo-3.1-generate-001"


@pytest.fixture
def prices(settings):
    return PriceTable.load(settings.prices_file)


@pytest.fixture
def est(prices):
    return Estimator(prices)


# ---- estimator -------------------------------------------------------------

def test_default_video_ad_costs_ninety_six_cents(est):
    e = est.video(LITE, clips=4, seconds_per_clip=8, resolution="720p", audio=False)
    assert e.total == Decimal("0.96")
    assert not e.premium and e.paid_skus == (f"video:{LITE}",)


def test_video_tiers_match_the_assessment_table(est):
    assert est.video(LITE, 4, 8, "720p", True).total == Decimal("1.60")
    assert est.video(FAST, 4, 8, "720p", True).total == Decimal("3.20")
    assert est.video(STANDARD, 4, 8, "720p", False).total == Decimal("6.40")
    standard = est.video(STANDARD, 4, 8, "720p", True)
    assert standard.total == Decimal("12.80") and standard.premium


def test_video_rejects_unsupported_duration_and_resolution(est):
    with pytest.raises(UnknownPriceError):
        est.video(LITE, 1, 10, "720p", False)
    with pytest.raises(UnknownPriceError):
        est.video(LITE, 1, 8, "4k", False)
    with pytest.raises(UnknownPriceError):
        est.video("veo-3.0-generate-001", 1, 8, "720p", False)  # retired, not priced


def test_image_and_storyboard(est):
    assert est.image("gemini-3.1-flash-image", 1, "1K").total == Decimal("0.067")
    assert est.image("gemini-3.1-flash-image", 4, "1K").total == Decimal("0.268")
    with pytest.raises(UnknownPriceError):
        est.image("gemini-3.1-flash-image", 1, "8K")


def test_tts_free_allowance(est):
    assert est.tts(450).is_free
    over = est.tts(100_000, chars_used_this_month=950_000)  # 50k billable
    assert over.total == Decimal("1.5")


def test_text_free_tier_is_zero_but_records_paid_equivalent(est):
    free = est.text("gemini-3.8-flash", 2000, 4000, free_tier=True)
    assert free.is_free and "would be" in free.lines[0].note
    paid = est.text("gemini-3.8-flash", 2000, 4000, free_tier=False)
    assert paid.total == Decimal("0.0165")


def test_combine_and_format(est):
    both = est.combine(
        "video ad",
        est.image("gemini-3.1-flash-image", 4, "1K"),
        est.video(LITE, 4, 8, "720p", False),
    )
    assert both.total == Decimal("1.228") and len(both.lines) == 2
    assert usd(both.total) == "$1.23"
    assert usd(Decimal("0")) == "$0.00" and usd(Decimal("0.0034")) == "$0.0034"
    assert usd(Decimal("1234.5")) == "$1,234.50"


# ---- gate ------------------------------------------------------------------

def build_gate(project, clock, confirm=None, **env):
    settings = make_settings(project, **env)
    ledger = Ledger(settings.ledger_file, tz=settings.timezone, now=clock)
    confirmations = PriceConfirmations(settings.price_confirmations_file)
    return SpendGate(settings, confirmations, ledger, confirm=confirm), ledger, confirmations


PAID = {"CGA_MODE": "paid", "CGA_BUDGET_MONTHLY_USD": "20"}
yes = lambda estimate, status: True  # noqa: E731
no = lambda estimate, status: False  # noqa: E731


def lite_ad(est):
    return est.video(LITE, 4, 8, "720p", False)


def test_free_mode_blocks_paid_work_and_logs_it(project, clock, est):
    gate, ledger, _ = build_gate(project, clock, confirm=yes)
    with pytest.raises(PaidStepBlocked):
        with gate.spend(lite_ad(est), run_id="r1", description="ad"):
            pytest.fail("the body must not run")
    assert [e.event for e in ledger.entries()] == ["blocked"]
    assert ledger.spent_this_month() == 0


def test_unconfirmed_price_blocks_even_in_paid_mode(project, clock, est):
    gate, _, _ = build_gate(project, clock, confirm=yes, **PAID)
    with pytest.raises(StalePriceError) as err:
        gate.authorize(lite_ad(est), run_id="r1", description="ad")
    assert f"video:{LITE}" in str(err.value)


def test_confirmation_expires(project, clock, est):
    gate, ledger, confirmations = build_gate(project, clock, confirm=yes, **PAID)
    confirmations.confirm(f"video:{LITE}", ledger.today())
    gate.authorize(lite_ad(est), run_id="r1", description="ad")  # fresh: allowed
    clock.now += timedelta(days=31)
    with pytest.raises(StalePriceError):
        gate.authorize(lite_ad(est), run_id="r2", description="ad")


def test_monthly_cap_of_zero_blocks(project, clock, est):
    gate, ledger, confirmations = build_gate(project, clock, confirm=yes, CGA_MODE="paid")
    confirmations.confirm(f"video:{LITE}", ledger.today())
    with pytest.raises(BudgetExceeded) as err:
        gate.authorize(lite_ad(est), run_id="r1", description="ad")
    assert "CGA_BUDGET_MONTHLY_USD" in str(err.value)


def test_no_confirmation_means_no_spend(project, clock, est):
    for confirm in (None, no):
        gate, ledger, confirmations = build_gate(project, clock, confirm=confirm, **PAID)
        confirmations.confirm(f"video:{LITE}", ledger.today())
        with pytest.raises(ConfirmationDeclined):
            with gate.spend(lite_ad(est), run_id="r1", description="ad"):
                pytest.fail("the body must not run")
        assert ledger.spent_this_month() == 0
        assert ledger.entries()[-1].event == "declined"


def test_successful_paid_run_is_logged_and_counted(project, clock, est):
    gate, ledger, confirmations = build_gate(project, clock, confirm=yes, **PAID)
    confirmations.confirm(f"video:{LITE}", ledger.today())
    with gate.spend(lite_ad(est), run_id="r1", description="ad") as spend:
        assert not spend.dry_run
    assert [e.event for e in ledger.entries()] == ["approved", "started", "succeeded"]
    assert ledger.spent(run_id="r1") == Decimal("0.96")
    assert ledger.spent_today() == Decimal("0.96")


def test_failed_run_is_charged_at_full_estimate(project, clock, est):
    gate, ledger, confirmations = build_gate(project, clock, confirm=yes, **PAID)
    confirmations.confirm(f"video:{LITE}", ledger.today())
    with pytest.raises(RuntimeError):
        with gate.spend(lite_ad(est), run_id="r1", description="ad"):
            raise RuntimeError("provider exploded")
    op = ledger.operations()[0]
    assert op.status == "failed" and op.charged_usd == Decimal("0.96") and op.assumed
    assert "full estimate" in op.note


def test_actual_cost_overrides_the_estimate(project, clock, est):
    gate, ledger, confirmations = build_gate(project, clock, confirm=yes, **PAID)
    confirmations.confirm(f"video:{LITE}", ledger.today())
    with gate.spend(lite_ad(est), run_id="r1", description="ad") as spend:
        spend.set_actual(Decimal("0.72"), "3 of 4 clips billed")
    op = ledger.operations()[0]
    assert op.charged_usd == Decimal("0.72") and not op.assumed


def test_crash_after_start_still_counts_against_caps(project, clock, est):
    gate, ledger, confirmations = build_gate(project, clock, confirm=yes, **PAID)
    confirmations.confirm(f"video:{LITE}", ledger.today())
    handle = gate.authorize(lite_ad(est), run_id="r1", description="ad")
    ledger.record("started", op_id=handle.op_id, run_id="r1", brand="b",
                  estimate=handle.estimate, description="ad")
    # No terminal event: the process died. The money is assumed spent.
    assert ledger.spent_this_month() == Decimal("0.96")


def test_per_run_and_daily_caps_accumulate(project, clock, est):
    env = dict(PAID, CGA_BUDGET_PER_RUN_USD="2.00", CGA_BUDGET_DAILY_USD="2.50")
    gate, ledger, confirmations = build_gate(project, clock, confirm=yes, **env)
    confirmations.confirm(f"video:{LITE}", ledger.today())

    for _ in range(2):  # 0.96 + 0.96 = 1.92, inside the 2.00 run cap
        with gate.spend(lite_ad(est), run_id="r1", description="ad"):
            pass
    with pytest.raises(BudgetExceeded) as err:
        gate.authorize(lite_ad(est), run_id="r1", description="ad")
    assert "per-run" in str(err.value)

    with pytest.raises(BudgetExceeded) as err:  # new run, but the day is nearly spent
        gate.authorize(lite_ad(est), run_id="r2", description="ad")
    assert "daily" in str(err.value)

    clock.now += timedelta(days=1)  # tomorrow the daily cap resets
    gate.authorize(lite_ad(est), run_id="r2", description="ad")


def test_premium_needs_explicit_opt_in(project, clock, est):
    env = dict(PAID, CGA_BUDGET_PER_RUN_USD="20", CGA_BUDGET_DAILY_USD="20")
    gate, ledger, confirmations = build_gate(project, clock, confirm=yes, **env)
    confirmations.confirm(f"video:{STANDARD}", ledger.today())
    standard = est.video(STANDARD, 4, 8, "720p", True)
    with pytest.raises(PaidStepBlocked) as err:
        gate.authorize(standard, run_id="r1", description="ad")
    assert "premium" in str(err.value)
    gate.authorize(standard, run_id="r1", description="ad", allow_premium=True)


def test_approve_up_to_is_a_hard_ceiling(project, clock, est):
    gate, ledger, confirmations = build_gate(
        project, clock, confirm=approve_up_to(Decimal("0.50")), **PAID
    )
    confirmations.confirm(f"video:{LITE}", ledger.today())
    with pytest.raises(ConfirmationDeclined):
        gate.authorize(lite_ad(est), run_id="r1", description="ad")


def test_dry_run_spends_nothing_and_reports_blockers(project, clock, est):
    gate, ledger, _ = build_gate(project, clock, confirm=yes)  # free mode, nothing confirmed
    with gate.spend(lite_ad(est), run_id="r1", description="ad", dry_run=True) as spend:
        assert spend.dry_run and "would be blocked" in spend.note
    assert [e.event for e in ledger.entries()] == ["dry_run"]
    assert ledger.spent_this_month() == 0


def test_free_work_passes_in_free_mode_and_is_logged(project, clock, est):
    gate, ledger, _ = build_gate(project, clock)  # no confirm function at all
    free = est.text("gemini-3.8-flash", 1500, 3000, free_tier=True)
    with gate.spend(free, run_id="r1", description="week plan") as spend:
        assert not spend.dry_run
    entry = ledger.entries()[0]
    assert entry.event == "free" and "would be" in entry.note
    assert ledger.spent_this_month() == 0


def test_blockers_lists_every_problem_at_once(project, clock, est):
    gate, _, _ = build_gate(project, clock)
    kinds = {type(p) for p in gate.blockers(est.video(STANDARD, 4, 8, "720p", True), "r1")}
    assert kinds == {PaidStepBlocked, StalePriceError, BudgetExceeded}


# ---- ledger ----------------------------------------------------------------

def test_ledger_survives_a_damaged_line_and_exports_csv(project, clock, est, tmp_path):
    gate, ledger, confirmations = build_gate(project, clock, confirm=yes, **PAID)
    confirmations.confirm(f"video:{LITE}", ledger.today())
    with gate.spend(lite_ad(est), run_id="r1", description="ad"):
        pass
    with ledger.path.open("a", encoding="utf-8") as handle:
        handle.write("{not json\n")
    assert ledger.spent_this_month() == Decimal("0.96")  # damaged line skipped, spend kept

    out = tmp_path / "spend.csv"
    assert ledger.export_csv(out) == 1
    text = out.read_text(encoding="utf-8-sig")
    assert "charged_usd" in text and "0.9600" in text and "succeeded" in text


def test_daily_boundary_uses_the_brand_timezone(project, clock, est):
    # 23:30 UTC on the 17th is already 00:30 on the 18th in Lagos.
    clock.now = clock.now.replace(hour=23, minute=30)
    gate, ledger, confirmations = build_gate(project, clock, confirm=yes, **PAID)
    confirmations.confirm(f"video:{LITE}", ledger.today())
    with gate.spend(lite_ad(est), run_id="r1", description="ad"):
        pass
    assert ledger.today().day == 18
    assert ledger.spent(day=ledger.today()) == Decimal("0.96")
