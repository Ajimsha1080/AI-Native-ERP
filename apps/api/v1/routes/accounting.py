"""
Accounting REST API routes.
"""

from datetime import date
from typing import Annotated, List, Optional
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, status, Query

from sqlalchemy import select

from packages.database.tenant_context import TenantDB
from packages.auth.dependencies import CurrentUser, UserTokenPayload, require_min_role, require_role
from packages.database.models.organization import Organization
from packages.erp.services.accounting_service import AccountingService
from packages.erp.repositories.accounting_repo import JournalImbalanceError
from packages.database.models.erp.accounting import AccountType, EntryStatus
from packages.schemas.erp import (
    AccountCreate, AccountResponse,
    JournalEntryCreate, JournalEntryResponse,
    BalanceSheet, CloseBooksRequest, IncomeStatement, ReverseEntryRequest, TrialBalance,
)
from packages.agents.approval_service import direct_approval_limit
from packages.database.models import AuditEvent, AuditEventType
from packages.erp import ledger

Manager = Annotated[UserTokenPayload, Depends(require_min_role("manager"))]
Admin = Annotated[UserTokenPayload, Depends(require_min_role("admin"))]

router = APIRouter(prefix="/accounting", tags=["Accounting"])


@router.post("/accounts", response_model=AccountResponse, status_code=status.HTTP_201_CREATED)
async def create_account(
    body: AccountCreate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = AccountingService(db)
    return await service.create_account(
        organization_id=current_user.org_id,
        code=body.code,
        name=body.name,
        account_type=body.account_type,
        currency=body.currency,
        description=body.description,
        parent_id=body.parent_id,
    )


@router.get("/accounts", response_model=List[AccountResponse])
async def list_accounts(
    current_user: CurrentUser,
    db: TenantDB,
    account_type: Optional[AccountType] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
):
    service = AccountingService(db)
    return await service.list_accounts(current_user.org_id, account_type=account_type, page=page, page_size=page_size)


@router.post("/journal-entries", response_model=JournalEntryResponse, status_code=status.HTTP_201_CREATED)
async def create_journal_entry(
    body: JournalEntryCreate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = AccountingService(db)
    return await service.create_journal_entry(
        organization_id=current_user.org_id,
        entry_date=body.entry_date,
        description=body.description,
        lines=[l.model_dump() for l in body.lines],
        reference=body.reference,
        created_by_id=current_user.user_id,
    )


@router.post("/journal-entries/{entry_id}/post", response_model=JournalEntryResponse)
async def post_journal_entry(
    entry_id: UUID,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = AccountingService(db)
    try:
        return await service.post_journal_entry(
            entry_id, current_user.user_id, await direct_approval_limit(db, current_user.org_id)
        )
    except JournalImbalanceError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/journal-entries/{entry_id}/reverse", response_model=JournalEntryResponse, status_code=201)
async def reverse_journal_entry(entry_id: UUID, body: ReverseEntryRequest, current_user: Manager, db: TenantDB):
    """Cancel a posted entry with an opposite one. Posted entries are never changed."""
    try:
        entry = await ledger.reverse(db, current_user.org_id, entry_id, body.entry_date, current_user.user_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    await db.commit()
    return entry


@router.post("/close")
async def close_books(body: CloseBooksRequest, current_user: Admin, db: TenantDB):
    """Lock the books up to a day, so that nothing can be posted there any more. Only an owner can reopen them."""
    current = (
        await db.execute(select(Organization.books_closed_through).where(Organization.id == current_user.org_id))
    ).scalar_one()
    if current is not None and (body.through is None or body.through < current) and current_user.role != "owner":
        raise HTTPException(status_code=403, detail="Only an owner can reopen a closed period.")
    through = await ledger.close_books(db, current_user.org_id, body.through)
    db.add(
        AuditEvent(
            organization_id=current_user.org_id,
            user_id=current_user.user_id,
            user_email=current_user.email,
            user_role=current_user.role,
            event_type=AuditEventType.CONFIGURATION_CHANGE,
            event_name="Accounting period changed",
            description=f"Books closed through {through}" if through else "All accounting periods opened",
            result="success",
        )
    )
    await db.commit()
    return {"books_closed_through": through}


@router.get("/trial-balance", response_model=List[TrialBalance])
async def trial_balance(current_user: CurrentUser, db: TenantDB, as_of: Optional[date] = None):
    """Balance of every account, one table per currency."""
    return await ledger.trial_balance(db, current_user.org_id, as_of or date.today())


@router.get("/income-statement", response_model=List[IncomeStatement])
async def income_statement(
    current_user: CurrentUser,
    db: TenantDB,
    start: Optional[date] = Query(None, description="Default: first day of this year"),
    end: Optional[date] = None,
):
    """Revenue, expenses and net income, one table per currency."""
    end = end or date.today()
    return await ledger.income_statement(db, current_user.org_id, start or end.replace(month=1, day=1), end)


@router.get("/balance-sheet", response_model=List[BalanceSheet])
async def balance_sheet(current_user: CurrentUser, db: TenantDB, as_of: Optional[date] = None):
    """Assets, liabilities and equity, one table per currency."""
    return await ledger.balance_sheet(db, current_user.org_id, as_of or date.today())


@router.get("/journal-entries", response_model=List[JournalEntryResponse])
async def list_journal_entries(
    current_user: CurrentUser,
    db: TenantDB,
    status: Optional[EntryStatus] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    service = AccountingService(db)
    return await service.list_journal_entries(current_user.org_id, status=status, page=page, page_size=page_size)


# ── Item 27: Bank Reconciliation (CSV) ──────────────────────────────────────

import hashlib
import re
from calendar import monthrange
from decimal import Decimal
from pydantic import BaseModel, Field
from sqlalchemy import func
from packages.database.models.erp.accounting import (
    Account,
    AccountType,
    BankStatementLineRecord,
    Budget,
    FXRate,
    FixedAssetRecord,
    JournalEntry,
    JournalLine,
)
from packages.database.models.erp.sales import Invoice, Payment
from packages.erp.bank_reconciliation import parse_bank_csv
from packages.erp.budgets_assets import BudgetLine, FixedAsset, budget_vs_actuals
from packages.erp.fx import FXRateTable


_PERIOD_YEAR = re.compile(r"^(\d{4})$")
_PERIOD_QUARTER = re.compile(r"^(\d{4})-Q([1-4])$")
_PERIOD_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def _parse_period_bounds(period: str) -> tuple[date, date]:
    p = (period or "").strip()
    m = _PERIOD_YEAR.match(p)
    if m:
        y = int(m.group(1))
        return date(y, 1, 1), date(y, 12, 31)
    m = _PERIOD_QUARTER.match(p)
    if m:
        y, q = int(m.group(1)), int(m.group(2))
        sm = (q - 1) * 3 + 1
        em = sm + 2
        return date(y, sm, 1), date(y, em, monthrange(y, em)[1])
    m = _PERIOD_MONTH.match(p)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        return date(y, mo, 1), date(y, mo, monthrange(y, mo)[1])
    raise HTTPException(
        status_code=422,
        detail=f"Invalid period '{period}'. Use YYYY, YYYY-Qn (Q1-Q4), or YYYY-MM.",
    )


def _line_dedup_key(statement_date: date, description: str, amount: Decimal, currency: str, reference: str, occ: int) -> str:
    raw = f"{statement_date.isoformat()}|{description}|{amount:.2f}|{currency.upper()}|{reference}|#{occ}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class BankCSVUploadRequest(BaseModel):
    csv_text: str = Field(..., min_length=1, max_length=2_000_000)
    default_currency: str = Field("USD", min_length=3, max_length=3)
    auto_match: bool = True


class ManualMatchRequest(BaseModel):
    payment_id: UUID


@router.post("/bank-statements/upload", status_code=status.HTTP_201_CREATED)
async def upload_bank_statement_csv(body: BankCSVUploadRequest, current_user: Manager, db: TenantDB):
    try:
        sess = parse_bank_csv(body.csv_text, str(current_user.org_id), default_currency=body.default_currency)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Compute occurrence-aware dedup keys so re-uploading the same file adds 0 rows,
    # while two genuine identical lines within one file are both preserved.
    counts: dict[tuple, int] = {}
    keyed_lines: list[tuple[str, object]] = []
    for l in sess.lines:
        fp = (l.statement_date, l.description, l.amount, l.currency.upper(), l.reference or "")
        occ = counts.get(fp, 0)
        counts[fp] = occ + 1
        keyed_lines.append((_line_dedup_key(l.statement_date, l.description, l.amount, l.currency, l.reference or "", occ), l))

    candidate_keys = [k for k, _ in keyed_lines]
    existing_keys = set(
        (
            await db.execute(
                select(BankStatementLineRecord.dedup_key).where(
                    BankStatementLineRecord.organization_id == current_user.org_id,
                    BankStatementLineRecord.dedup_key.in_(candidate_keys),
                )
            )
        ).scalars().all()
    ) if candidate_keys else set()

    new_keyed = [(k, l) for k, l in keyed_lines if k not in existing_keys]
    sess.lines = [l for _, l in new_keyed]

    matched = 0
    if body.auto_match and sess.lines:
        already_matched = set(
            (
                await db.execute(
                    select(BankStatementLineRecord.matched_payment_id).where(
                        BankStatementLineRecord.organization_id == current_user.org_id,
                        BankStatementLineRecord.matched_payment_id.isnot(None),
                    )
                )
            ).scalars().all()
        )
        rows = (
            await db.execute(
                select(Payment.id, Payment.amount, Payment.payment_date, Invoice.currency)
                .join(Invoice, Invoice.id == Payment.invoice_id)
                .where(Payment.organization_id == current_user.org_id)
            )
        ).all()
        payments = [
            {"id": str(pid), "amount": amt, "payment_date": pdate, "currency": curr or "USD"}
            for pid, amt, pdate, curr in rows
            if pid not in already_matched
        ]
        matched = sess.auto_match(payments)

    records = []
    for k, l in new_keyed:
        rec = BankStatementLineRecord(
            organization_id=current_user.org_id,
            statement_date=l.statement_date,
            description=l.description,
            amount=l.amount,
            currency=l.currency,
            reference=l.reference or None,
            matched_payment_id=UUID(l.matched_payment_id) if l.matched_payment_id else None,
            match_type=l.match_type,
            dedup_key=k,
        )
        db.add(rec)
        records.append(rec)
    await db.commit()
    return {
        "imported": len(records),
        "auto_matched": matched,
        "lines": [
            {
                "id": str(r.id),
                "statement_date": r.statement_date.isoformat(),
                "description": r.description,
                "amount": str(r.amount),
                "currency": r.currency,
                "reference": r.reference,
                "matched_payment_id": str(r.matched_payment_id) if r.matched_payment_id else None,
                "match_type": r.match_type,
            }
            for r in records
        ],
    }


@router.get("/bank-statements")
async def list_bank_statement_lines(current_user: CurrentUser, db: TenantDB):
    rows = (
        await db.execute(
            select(BankStatementLineRecord)
            .where(BankStatementLineRecord.organization_id == current_user.org_id)
            .order_by(BankStatementLineRecord.statement_date.desc())
            .limit(200)
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "statement_date": r.statement_date.isoformat(),
            "description": r.description,
            "amount": str(r.amount),
            "currency": r.currency,
            "reference": r.reference,
            "matched_payment_id": str(r.matched_payment_id) if r.matched_payment_id else None,
            "match_type": r.match_type,
        }
        for r in rows
    ]


@router.get("/bank-statements/{line_id}/candidates")
async def list_bank_line_candidates(line_id: UUID, current_user: CurrentUser, db: TenantDB):
    """Return unmatched payments with the exact same amount and currency as the bank line."""
    from packages.database.models.erp.sales import Customer

    rec = (
        await db.execute(
            select(BankStatementLineRecord).where(
                BankStatementLineRecord.id == line_id,
                BankStatementLineRecord.organization_id == current_user.org_id,
            )
        )
    ).scalar_one_or_none()
    if rec is None:
        raise HTTPException(status_code=404, detail="Bank statement line not found.")
    if rec.amount <= 0:
        return []
    matched_ids = set(
        (
            await db.execute(
                select(BankStatementLineRecord.matched_payment_id).where(
                    BankStatementLineRecord.organization_id == current_user.org_id,
                    BankStatementLineRecord.matched_payment_id.isnot(None),
                )
            )
        ).scalars().all()
    )
    rows = (
        await db.execute(
            select(Payment, Invoice.invoice_number, Invoice.currency, Customer.name)
            .join(Invoice, Invoice.id == Payment.invoice_id)
            .outerjoin(Customer, Customer.id == Invoice.customer_id)
            .where(
                Payment.organization_id == current_user.org_id,
                Payment.amount == rec.amount,
                Invoice.currency == rec.currency,
            )
            .order_by(Payment.payment_date.desc())
        )
    ).all()
    return [
        {
            "payment_id": str(pay.id),
            "customer_name": cust_name or "—",
            "invoice_number": inv_num or "—",
            "payment_date": pay.payment_date.isoformat() if pay.payment_date else None,
            "amount": str(pay.amount),
            "currency": (curr or "USD").upper(),
        }
        for pay, inv_num, curr, cust_name in rows
        if pay.id not in matched_ids
    ]


@router.post("/bank-statements/{line_id}/match")
async def manual_match_bank_line(line_id: UUID, body: ManualMatchRequest, current_user: Manager, db: TenantDB):
    rec = (
        await db.execute(
            select(BankStatementLineRecord).where(
                BankStatementLineRecord.id == line_id,
                BankStatementLineRecord.organization_id == current_user.org_id,
            )
        )
    ).scalar_one_or_none()
    if rec is None:
        raise HTTPException(status_code=404, detail="Bank statement line not found.")
    if rec.amount <= 0:
        raise HTTPException(status_code=422, detail="Money-out bank lines cannot be matched to customer payments.")
    pay_row = (
        await db.execute(
            select(Payment, Invoice.currency)
            .join(Invoice, Invoice.id == Payment.invoice_id)
            .where(Payment.id == body.payment_id, Payment.organization_id == current_user.org_id)
        )
    ).first()
    if pay_row is None:
        raise HTTPException(status_code=404, detail="Payment not found.")
    pay, inv_currency = pay_row
    pay_curr = (inv_currency or "USD").upper()
    if pay_curr != (rec.currency or "USD").upper():
        raise HTTPException(
            status_code=422,
            detail=f"Currency mismatch: bank line is {rec.currency}, payment is {pay_curr}.",
        )
    if Decimal(str(pay.amount)) != Decimal(str(rec.amount)):
        raise HTTPException(
            status_code=422,
            detail=f"Amount mismatch: bank line is {rec.amount}, payment is {pay.amount}.",
        )
    conflict = (
        await db.execute(
            select(BankStatementLineRecord.id).where(
                BankStatementLineRecord.organization_id == current_user.org_id,
                BankStatementLineRecord.matched_payment_id == pay.id,
                BankStatementLineRecord.id != rec.id,
            )
        )
    ).scalar_one_or_none()
    if conflict is not None:
        raise HTTPException(status_code=409, detail="This payment is already matched to another bank statement line.")
    rec.matched_payment_id = pay.id
    rec.match_type = "manual"
    await db.commit()
    return {"id": str(rec.id), "matched_payment_id": str(pay.id), "match_type": "manual"}


@router.post("/bank-statements/{line_id}/undo")
async def undo_bank_line_match(line_id: UUID, current_user: Manager, db: TenantDB):
    rec = (
        await db.execute(
            select(BankStatementLineRecord).where(
                BankStatementLineRecord.id == line_id,
                BankStatementLineRecord.organization_id == current_user.org_id,
            )
        )
    ).scalar_one_or_none()
    if rec is None:
        raise HTTPException(status_code=404, detail="Bank statement line not found.")
    rec.matched_payment_id = None
    rec.match_type = None
    await db.commit()
    return {"id": str(rec.id), "matched_payment_id": None, "match_type": None}


# ── Item 28: Currency Conversion (Daily FX Rates) ───────────────────────────

class FXRateUpsertRequest(BaseModel):
    rate_date: date
    from_currency: str = Field(..., min_length=3, max_length=3)
    to_currency: str = Field(..., min_length=3, max_length=3)
    rate: Decimal = Field(..., gt=0)


@router.post("/fx-rates", status_code=status.HTTP_201_CREATED)
async def upsert_fx_rate(body: FXRateUpsertRequest, current_user: Manager, db: TenantDB):
    fc, tc = body.from_currency.upper(), body.to_currency.upper()
    existing = (
        await db.execute(
            select(FXRate).where(
                FXRate.organization_id == current_user.org_id,
                FXRate.rate_date == body.rate_date,
                FXRate.from_currency == fc,
                FXRate.to_currency == tc,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.rate = body.rate
        rec = existing
    else:
        rec = FXRate(
            organization_id=current_user.org_id,
            rate_date=body.rate_date,
            from_currency=fc,
            to_currency=tc,
            rate=body.rate,
        )
        db.add(rec)
    await db.commit()
    return {
        "id": str(rec.id),
        "rate_date": rec.rate_date.isoformat(),
        "from_currency": rec.from_currency,
        "to_currency": rec.to_currency,
        "rate": str(rec.rate),
    }


@router.get("/fx-rates")
async def list_fx_rates(current_user: CurrentUser, db: TenantDB):
    rows = (
        await db.execute(
            select(FXRate)
            .where(FXRate.organization_id == current_user.org_id)
            .order_by(FXRate.rate_date.desc())
            .limit(200)
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "rate_date": r.rate_date.isoformat(),
            "from_currency": r.from_currency,
            "to_currency": r.to_currency,
            "rate": str(r.rate),
        }
        for r in rows
    ]


@router.get("/fx-rates/convert")
async def convert_currency(
    amount: Decimal,
    from_currency: str,
    to_currency: str,
    rate_date: date,
    current_user: CurrentUser,
    db: TenantDB,
):
    rows = (
        await db.execute(
            select(FXRate).where(
                FXRate.organization_id == current_user.org_id,
                FXRate.rate_date == rate_date,
            )
        )
    ).scalars().all()
    table = FXRateTable(base_currency=to_currency.upper())
    for r in rows:
        table.set_rate(r.rate_date, r.from_currency, r.to_currency, r.rate)
    try:
        converted = table.convert(amount, from_currency, to_currency, rate_date)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "amount": str(amount),
        "from_currency": from_currency.upper(),
        "to_currency": to_currency.upper(),
        "rate_date": rate_date.isoformat(),
        "converted_amount": str(converted),
    }


# ── Item 29: Budgets vs Actuals & Fixed Assets ──────────────────────────────

class BudgetUpsertRequest(BaseModel):
    account_code: str = Field(..., min_length=1, max_length=20)
    period: str = Field(..., min_length=4, max_length=20)
    currency: str = Field("USD", min_length=3, max_length=3)
    amount: Decimal = Field(..., ge=0)


class FixedAssetCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    purchase_date: date
    cost: Decimal = Field(..., ge=0)
    salvage_value: Decimal = Field(Decimal("0"), ge=0)
    useful_life_months: int = Field(..., ge=1, le=600)
    currency: str = Field("USD", min_length=3, max_length=3)


@router.post("/budgets", status_code=status.HTTP_201_CREATED)
async def upsert_budget(body: BudgetUpsertRequest, current_user: Manager, db: TenantDB):
    _parse_period_bounds(body.period)
    acct = (
        await db.execute(
            select(Account.id).where(
                Account.organization_id == current_user.org_id,
                Account.code == body.account_code,
            )
        )
    ).scalar_one_or_none()
    if acct is None:
        raise HTTPException(status_code=422, detail=f"Unknown account code '{body.account_code}'.")
    curr = body.currency.upper()
    existing = (
        await db.execute(
            select(Budget).where(
                Budget.organization_id == current_user.org_id,
                Budget.account_code == body.account_code,
                Budget.period == body.period,
                Budget.currency == curr,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.amount = body.amount
        rec = existing
    else:
        rec = Budget(
            organization_id=current_user.org_id,
            account_code=body.account_code,
            period=body.period,
            currency=curr,
            amount=body.amount,
        )
        db.add(rec)
    await db.commit()
    return {
        "id": str(rec.id),
        "account_code": rec.account_code,
        "period": rec.period,
        "currency": rec.currency,
        "amount": str(rec.amount),
    }


@router.delete("/budgets/{budget_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_budget(budget_id: UUID, current_user: Manager, db: TenantDB):
    rec = (
        await db.execute(
            select(Budget).where(Budget.id == budget_id, Budget.organization_id == current_user.org_id)
        )
    ).scalar_one_or_none()
    if rec is None:
        raise HTTPException(status_code=404, detail="Budget not found.")
    await db.delete(rec)
    await db.commit()


@router.get("/budgets/variance")
async def get_budget_variance(current_user: CurrentUser, db: TenantDB, period: Optional[str] = None):
    if period:
        _parse_period_bounds(period)
    q = select(Budget).where(Budget.organization_id == current_user.org_id)
    if period:
        q = q.where(Budget.period == period)
    budget_rows = (await db.execute(q)).scalars().all()
    if not budget_rows:
        return []

    actuals: dict[tuple, Decimal] = {}
    invalid_periods: set[str] = set()
    unique_periods = {b.period for b in budget_rows}
    for p in unique_periods:
        try:
            start_d, end_d = _parse_period_bounds(p)
        except HTTPException:
            invalid_periods.add(p)
            continue
        actual_rows = (
            await db.execute(
                select(
                    Account.code,
                    Account.account_type,
                    Account.currency,
                    func.coalesce(func.sum(JournalLine.debit - JournalLine.credit), 0),
                )
                .join(JournalLine, JournalLine.account_id == Account.id)
                .join(JournalEntry, JournalLine.entry_id == JournalEntry.id)
                .where(
                    Account.organization_id == current_user.org_id,
                    JournalEntry.status == EntryStatus.POSTED,
                    JournalEntry.entry_date >= start_d,
                    JournalEntry.entry_date <= end_d,
                )
                .group_by(Account.code, Account.account_type, Account.currency)
            )
        ).all()
        for code, acct_type, curr, net_dr_minus_cr in actual_rows:
            net = Decimal(str(net_dr_minus_cr or 0))
            if acct_type in (AccountType.ASSET, AccountType.EXPENSE):
                val = net
            else:
                val = -net  # credit-normal: revenue, liability, equity
            actuals[(code, p, (curr or "USD").upper())] = val

    lines = [BudgetLine(b.account_code, b.period, b.currency, b.amount) for b in budget_rows]
    report = budget_vs_actuals(lines, actuals)
    for b, row in zip(budget_rows, report):
        row["id"] = str(b.id)
        if b.period in invalid_periods:
            row["invalid_period"] = True
            row["warning"] = "Invalid period format. Use YYYY, YYYY-Qn, or YYYY-MM."
        else:
            row["invalid_period"] = False
    return report


@router.post("/fixed-assets", status_code=status.HTTP_201_CREATED)
async def create_fixed_asset(body: FixedAssetCreateRequest, current_user: Manager, db: TenantDB):
    if body.salvage_value > body.cost:
        raise HTTPException(status_code=422, detail="Salvage value cannot exceed asset cost.")
    rec = FixedAssetRecord(
        organization_id=current_user.org_id,
        name=body.name,
        purchase_date=body.purchase_date,
        cost=body.cost,
        salvage_value=body.salvage_value,
        useful_life_months=body.useful_life_months,
        currency=body.currency.upper(),
    )
    db.add(rec)
    await db.commit()
    return {
        "id": str(rec.id),
        "name": rec.name,
        "purchase_date": rec.purchase_date.isoformat(),
        "cost": str(rec.cost),
        "salvage_value": str(rec.salvage_value),
        "useful_life_months": rec.useful_life_months,
        "currency": rec.currency,
    }


@router.get("/fixed-assets")
async def list_fixed_assets(current_user: CurrentUser, db: TenantDB):
    rows = (
        await db.execute(
            select(FixedAssetRecord)
            .where(FixedAssetRecord.organization_id == current_user.org_id)
            .order_by(FixedAssetRecord.purchase_date.desc())
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "name": r.name,
            "purchase_date": r.purchase_date.isoformat(),
            "cost": str(r.cost),
            "salvage_value": str(r.salvage_value),
            "useful_life_months": r.useful_life_months,
            "currency": r.currency,
        }
        for r in rows
    ]


@router.get("/fixed-assets/{asset_id}/schedule")
async def get_fixed_asset_schedule(asset_id: UUID, current_user: CurrentUser, db: TenantDB):
    rec = (
        await db.execute(
            select(FixedAssetRecord).where(
                FixedAssetRecord.id == asset_id,
                FixedAssetRecord.organization_id == current_user.org_id,
            )
        )
    ).scalar_one_or_none()
    if rec is None:
        raise HTTPException(status_code=404, detail="Fixed asset not found.")
    asset = FixedAsset(
        name=rec.name,
        purchase_date=rec.purchase_date,
        cost=rec.cost,
        salvage_value=rec.salvage_value,
        useful_life_months=rec.useful_life_months,
        currency=rec.currency,
    )
    return {"asset_id": str(rec.id), "name": rec.name, "schedule": asset.straight_line_schedule()}
