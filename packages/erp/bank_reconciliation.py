"""
Bank reconciliation from CSV statements.

Supports CSV parsing, automatic matching against ERP payments/ledger cash lines
(exact Decimal amount + date window), manual match, and undo.
"""

import csv
import io
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional
from uuid import uuid4


@dataclass
class BankStatementLine:
    id: str
    statement_date: date
    description: str
    amount: Decimal
    currency: str
    reference: str = ""
    matched_payment_id: Optional[str] = None
    match_type: Optional[str] = None  # "auto" | "manual"


@dataclass
class ReconciliationSession:
    organization_id: str
    lines: List[BankStatementLine] = field(default_factory=list)
    used_payment_ids: Dict[str, str] = field(default_factory=dict)  # payment_id -> line_id

    def auto_match(self, payments: List[Dict], max_days_diff: int = 3) -> int:
        """Auto-match unmatched statement lines to payments by currency, exact amount, and date proximity."""
        matched_count = 0
        for line in self.lines:
            if line.matched_payment_id:
                continue
            for pay in payments:
                pid = str(pay["id"])
                if pid in self.used_payment_ids:
                    continue
                if str(pay.get("currency", "USD")).upper() != line.currency:
                    continue
                # Money out (negative bank statement lines) must NEVER match incoming customer payments.
                if line.amount <= 0 or Decimal(str(pay["amount"])) != line.amount:
                    continue
                pay_date = pay["payment_date"]
                if isinstance(pay_date, str):
                    pay_date = date.fromisoformat(pay_date)
                if abs((line.statement_date - pay_date).days) <= max_days_diff:
                    line.matched_payment_id = pid
                    line.match_type = "auto"
                    self.used_payment_ids[pid] = line.id
                    matched_count += 1
                    break
        return matched_count

    def manual_match(self, line_id: str, payment_id: str) -> BankStatementLine:
        if payment_id in self.used_payment_ids:
            raise ValueError(f"Payment {payment_id} is already matched.")
        line = next((l for l in self.lines if l.id == line_id), None)
        if line is None:
            raise ValueError(f"Statement line {line_id} not found.")
        if line.matched_payment_id:
            self.used_payment_ids.pop(line.matched_payment_id, None)
        line.matched_payment_id = payment_id
        line.match_type = "manual"
        self.used_payment_ids[payment_id] = line_id
        return line

    def undo_match(self, line_id: str) -> BankStatementLine:
        line = next((l for l in self.lines if l.id == line_id), None)
        if line is None:
            raise ValueError(f"Statement line {line_id} not found.")
        if line.matched_payment_id:
            self.used_payment_ids.pop(line.matched_payment_id, None)
            line.matched_payment_id = None
            line.match_type = None
        return line

    def summary(self) -> Dict[str, int]:
        matched = sum(1 for l in self.lines if l.matched_payment_id)
        return {"total": len(self.lines), "matched": matched, "unmatched": len(self.lines) - matched}


def parse_bank_csv(csv_text: str, organization_id: str, default_currency: str = "USD") -> ReconciliationSession:
    """Parse CSV columns: date, description, amount [, currency] [, reference]."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    lines: List[BankStatementLine] = []
    for row_num, row in enumerate(reader, 1):
        norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        raw_date = norm.get("date") or norm.get("statement_date")
        raw_amt = norm.get("amount")
        if not raw_date or not raw_amt:
            raise ValueError(f"Row {row_num}: 'date' and 'amount' columns are required.")
        try:
            amt = Decimal(raw_amt.replace(",", ""))
        except InvalidOperation as exc:
            raise ValueError(f"Row {row_num}: invalid amount '{raw_amt}'.") from exc
        lines.append(
            BankStatementLine(
                id=str(uuid4()),
                statement_date=date.fromisoformat(raw_date),
                description=norm.get("description", ""),
                amount=amt,
                currency=(norm.get("currency") or default_currency).upper()[:3],
                reference=norm.get("reference", ""),
            )
        )
    return ReconciliationSession(organization_id=organization_id, lines=lines)
