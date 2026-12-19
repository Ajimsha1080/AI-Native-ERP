"""Tests for Items 27, 28, and 29: bank reconciliation, FX conversion, budgets vs actuals, fixed assets."""

from datetime import date
from decimal import Decimal

from packages.erp.bank_reconciliation import parse_bank_csv
from packages.erp.budgets_assets import BudgetLine, FixedAsset, budget_vs_actuals
from packages.erp.fx import FXRateTable


def test_item27_bank_reconciliation_csv_auto_manual_undo():
    csv_data = (
        "date,description,amount,currency,reference\n"
        "2026-06-01,Wire from Acme,500.00,USD,REF1\n"
        "2026-06-02,Mystery deposit,123.45,USD,REF2\n"
    )
    sess = parse_bank_csv(csv_data, organization_id="org-1")
    payments = [
        {"id": "p1", "amount": Decimal("500.00"), "currency": "USD", "payment_date": "2026-06-01"},
        {"id": "p2", "amount": Decimal("123.45"), "currency": "USD", "payment_date": "2026-06-20"},
    ]
    assert sess.auto_match(payments, max_days_diff=3) == 1
    assert sess.summary() == {"total": 2, "matched": 1, "unmatched": 1}

    unmatched_line = next(l for l in sess.lines if not l.matched_payment_id)
    sess.manual_match(unmatched_line.id, "p2")
    assert sess.summary() == {"total": 2, "matched": 2, "unmatched": 0}

    sess.undo_match(unmatched_line.id)
    assert sess.summary() == {"total": 2, "matched": 1, "unmatched": 1}


def test_item28_fx_conversion_and_realised_gain_loss():
    fx = FXRateTable(base_currency="USD")
    d1, d2 = date(2026, 6, 1), date(2026, 6, 30)
    fx.set_rate(d1, "EUR", "USD", Decimal("1.10"))
    fx.set_rate(d2, "EUR", "USD", Decimal("1.15"))

    assert fx.convert(Decimal("1000.00"), "EUR", "USD", d1) == Decimal("1100.00")
    assert fx.convert(Decimal("1000.00"), "EUR", "USD", d2) == Decimal("1150.00")
    # Settled at higher rate -> realised FX gain of +50.00 USD
    assert fx.realised_fx_gain_loss(Decimal("1000.00"), "EUR", d1, d2) == Decimal("50.00")
    # Reverse direction -> realised FX loss of -50.00 USD
    assert fx.realised_fx_gain_loss(Decimal("1000.00"), "EUR", d2, d1) == Decimal("-50.00")


def test_item29_budgets_vs_actuals_and_fixed_assets():
    report = budget_vs_actuals(
        [
            BudgetLine("5000", "2026-Q1", "USD", Decimal("1000.00")),
            BudgetLine("5100", "2026-Q1", "EUR", Decimal("500.00")),
        ],
        {
            ("5000", "2026-Q1", "USD"): Decimal("1200.00"),
            ("5100", "2026-Q1", "EUR"): Decimal("400.00"),
        },
    )
    assert report[0]["variance"] == "200.00"
    assert report[0]["over_budget"] is True
    assert report[1]["variance"] == "-100.00"
    assert report[1]["over_budget"] is False

    asset = FixedAsset("CNC Machine", date(2026, 1, 1), Decimal("1000.00"), Decimal("100.00"), 12, "USD")
    sched = asset.straight_line_schedule()
    assert len(sched) == 12
    assert Decimal(sched[-1]["accumulated_depreciation"]) == Decimal("900.00")
    assert Decimal(sched[-1]["net_book_value"]) == Decimal("100.00")
