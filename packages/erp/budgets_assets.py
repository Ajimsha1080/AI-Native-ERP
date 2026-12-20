"""
Budgets vs actuals variance analysis and fixed assets straight-line depreciation.

All money math uses exact Decimal arithmetic.
"""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List


def _add_months(d: date, months: int) -> date:
    total = (d.year * 12 + (d.month - 1)) + months
    year, month = divmod(total, 12)
    month += 1
    day = min(d.day, monthrange(year, month)[1])
    return date(year, month, day)


def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class BudgetLine:
    account_code: str
    period: str  # e.g. "2026-Q1"
    currency: str
    budgeted: Decimal


def budget_vs_actuals(
    budgets: List[BudgetLine],
    actuals: Dict[tuple, Decimal],  # (account_code, period, currency) -> Decimal
) -> List[Dict]:
    """Compare budgeted amounts against actuals per (account_code, period, currency)."""
    report: List[Dict] = []
    for b in budgets:
        key = (b.account_code, b.period, b.currency.upper())
        actual = _q2(Decimal(str(actuals.get(key, Decimal("0")))))
        budgeted = _q2(Decimal(str(b.budgeted)))
        variance = _q2(actual - budgeted)
        utilization_pct = float((actual / budgeted * 100).quantize(Decimal("0.1"))) if budgeted > 0 else 0.0
        report.append({
            "account_code": b.account_code,
            "period": b.period,
            "currency": b.currency.upper(),
            "budgeted": str(budgeted),
            "actual": str(actual),
            "variance": str(variance),
            "utilization_pct": utilization_pct,
            "over_budget": actual > budgeted,
        })
    return report


@dataclass
class FixedAsset:
    name: str
    purchase_date: date
    cost: Decimal
    salvage_value: Decimal
    useful_life_months: int
    currency: str = "USD"

    def __post_init__(self) -> None:
        self.cost = Decimal(str(self.cost))
        self.salvage_value = Decimal(str(self.salvage_value))
        if self.cost < 0 or self.salvage_value < 0 or self.salvage_value > self.cost:
            raise ValueError("Salvage value must be between 0 and asset cost.")
        if self.useful_life_months <= 0:
            raise ValueError("Useful life must be at least 1 month.")

    def straight_line_schedule(self) -> List[Dict]:
        """Return monthly straight-line depreciation schedule capped at depreciable base."""
        depreciable = _q2(self.cost - self.salvage_value)
        monthly = _q2(depreciable / Decimal(self.useful_life_months))
        accumulated = Decimal("0.00")
        schedule: List[Dict] = []
        for month in range(1, self.useful_life_months + 1):
            if month == self.useful_life_months:
                charge = _q2(depreciable - accumulated)
            else:
                charge = min(monthly, _q2(depreciable - accumulated))
            accumulated = _q2(accumulated + charge)
            book_value = _q2(self.cost - accumulated)
            schedule.append({
                "month": month,
                "date": _add_months(self.purchase_date, month - 1).isoformat(),
                "depreciation": str(charge),
                "accumulated_depreciation": str(accumulated),
                "net_book_value": str(book_value),
                "currency": self.currency.upper(),
            })
        return schedule
