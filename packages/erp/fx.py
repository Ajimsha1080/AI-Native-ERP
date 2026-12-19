"""
Currency conversion helpers using exact Decimal math.

Supports stored daily FX rates, base currency conversion, and realised FX gain/loss.
"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Tuple


def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class FXRateTable:
    """Daily FX rate store keyed by (rate_date, from_currency, to_currency)."""

    def __init__(self, base_currency: str = "USD"):
        self.base_currency = base_currency.upper()
        self._rates: Dict[Tuple[date, str, str], Decimal] = {}

    def set_rate(self, rate_date: date, from_currency: str, to_currency: str, rate: Decimal) -> None:
        rate = Decimal(str(rate))
        if rate <= 0:
            raise ValueError("FX rate must be positive.")
        fc, tc = from_currency.upper(), to_currency.upper()
        self._rates[(rate_date, fc, tc)] = rate

    def get_rate(self, rate_date: date, from_currency: str, to_currency: str) -> Decimal:
        fc, tc = from_currency.upper(), to_currency.upper()
        if fc == tc:
            return Decimal("1")
        if (rate_date, fc, tc) in self._rates:
            return self._rates[(rate_date, fc, tc)]
        if (rate_date, tc, fc) in self._rates:
            return (Decimal("1") / self._rates[(rate_date, tc, fc)]).quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_UP
            )
        raise KeyError(f"No FX rate stored for {fc}->{tc} on {rate_date.isoformat()}.")

    def convert(self, amount: Decimal, from_currency: str, to_currency: str, rate_date: date) -> Decimal:
        return _q2(Decimal(str(amount)) * self.get_rate(rate_date, from_currency, to_currency))

    def realised_fx_gain_loss(
        self,
        foreign_amount: Decimal,
        currency: str,
        booking_date: date,
        settlement_date: date,
    ) -> Decimal:
        """
        Realised FX gain (+) or loss (-) in base currency when settling a foreign receivable:
        settled_base - booked_base.
        """
        booked = self.convert(foreign_amount, currency, self.base_currency, booking_date)
        settled = self.convert(foreign_amount, currency, self.base_currency, settlement_date)
        return _q2(settled - booked)
