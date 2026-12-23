"""Watch the spend gate refuse, then allow, a paid video job. No network, no real spend.

Run: python demo_gate.py
"""
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from cga.config import load_settings  # noqa: E402
from cga.costs import (Estimator, Ledger, PriceConfirmations, PriceTable,  # noqa: E402
                       SpendGate, approve_up_to, usd)
from cga.errors import SpendError  # noqa: E402

prices = PriceTable.load(ROOT / "config" / "prices.yaml")
ad = Estimator(prices).video("veo-3.1-lite-generate-001", clips=4, seconds_per_clip=8,
                             resolution="720p", audio=False)

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    ledger = Ledger(tmp / "ledger.jsonl")
    confirmed = PriceConfirmations(tmp / "confirmed.json")

    def attempt(label, fail=False, **env):
        gate = SpendGate(load_settings(root=ROOT, env=env), confirmed, ledger,
                         confirm=approve_up_to(Decimal("1.00")))
        try:
            with gate.spend(ad, run_id="demo", description="video ad"):
                if fail:
                    raise RuntimeError("provider failed")
            result = "allowed"
        except SpendError as exc:
            result = f"refused ({type(exc).__name__})"
        except RuntimeError:
            result = "failed, counted at full cost"
        print(f"{label:<38} {result:<34} counted so far: {usd(ledger.spent_this_month())}")

    paid = {"CGA_MODE": "paid", "CGA_BUDGET_MONTHLY_USD": "2.50"}
    print(f"Job: {ad.lines[0].description} = {usd(ad.total)}\n")
    attempt("1. free mode")
    attempt("2. paid mode, price not checked", **paid)
    confirmed.confirm(ad.paid_skus[0], ledger.today())
    attempt("3. price checked, no monthly budget", CGA_MODE="paid")
    attempt("4. budget approved", **paid)
    attempt("5. provider fails mid-job", fail=True, **paid)
    attempt("6. next job would pass the cap", **paid)
