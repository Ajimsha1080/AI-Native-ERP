"""
General ledger: automatic postings, period close and financial statements.

Sales, purchasing and inventory call post() inside their own transaction, so a business
record and its journal entry are saved together or not at all. Posted entries are never
changed; a mistake is corrected with a reversal.

Each tenant has one system account per role and currency. Amounts in different currencies
are never added together. Accounts are created on first use.
"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from packages.database.models.erp.accounting import Account, AccountType, EntryStatus, JournalEntry, JournalLine
from packages.database.models.organization import Organization
from packages.erp.validation import ErpValidationError

CASH, RECEIVABLE, INVENTORY, PAYABLE = "cash", "receivable", "inventory", "payable"
GRNI, PURCHASE_TAX, PURCHASE_PRICE_DIFF = "goods_received_not_invoiced", "purchase_tax", "purchase_price_diff"
OPERATING_EXPENSE = "operating_expense"
SALES_TAX, REVENUE, COST_OF_SALES, STOCK_CHANGES = "sales_tax", "revenue", "cost_of_sales", "stock_changes"

SYSTEM_ACCOUNTS: Dict[str, Tuple[str, str, AccountType]] = {
    CASH: ("1000", "Cash and bank", AccountType.ASSET),
    RECEIVABLE: ("1100", "Accounts receivable", AccountType.ASSET),
    INVENTORY: ("1200", "Inventory", AccountType.ASSET),
    PURCHASE_TAX: ("1300", "Input tax receivable", AccountType.ASSET),
    PAYABLE: ("2000", "Accounts payable", AccountType.LIABILITY),
    GRNI: ("2100", "Goods received not invoiced", AccountType.LIABILITY),
    SALES_TAX: ("2200", "Sales tax payable", AccountType.LIABILITY),
    REVENUE: ("4000", "Sales revenue", AccountType.REVENUE),
    COST_OF_SALES: ("5000", "Cost of goods sold", AccountType.EXPENSE),
    STOCK_CHANGES: ("5100", "Inventory adjustments", AccountType.EXPENSE),
    PURCHASE_PRICE_DIFF: ("5200", "Purchase price variance", AccountType.EXPENSE),
    OPERATING_EXPENSE: ("5300", "Operating expenses", AccountType.EXPENSE),
}
DEBIT_TYPES = (AccountType.ASSET, AccountType.EXPENSE)
ZERO = Decimal("0")

# role of the system account, debit, credit
Line = Tuple[str, Decimal, Decimal]


def money(value: Decimal) -> Decimal:
    """Round to cents, half up."""
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


async def require_open_period(session: AsyncSession, organization_id: UUID, entry_date: date) -> None:
    """Raise when the books of this date are closed. Waits for a close that is in progress."""
    closed = (
        await session.execute(
            select(Organization.books_closed_through)
            .where(Organization.id == organization_id)
            .with_for_update(read=True)
        )
    ).scalar_one_or_none()
    if closed is not None and entry_date <= closed:
        raise ErpValidationError(f"The books are closed through {closed.isoformat()}. Use a later date.")


async def system_account(session: AsyncSession, organization_id: UUID, role: str, currency: str) -> Account:
    """The tenant's account for this role and currency; created when it does not exist yet."""
    query = select(Account).where(
        Account.organization_id == organization_id,
        Account.system_role == role,
        Account.currency == currency,
        Account.is_deleted.is_(False),
    )
    account = (await session.execute(query)).scalar_one_or_none()
    if account is not None:
        return account

    code, name, account_type = SYSTEM_ACCOUNTS[role]
    used = set((await session.execute(select(Account.code).where(Account.organization_id == organization_id))).scalars())
    candidates = [code, f"{code}-{currency}"] if currency == "USD" else [f"{code}-{currency}"]
    candidates += [f"{code}-{currency}-{n}" for n in range(2, 100)]
    account = Account(
        organization_id=organization_id,
        code=next(c for c in candidates if c not in used),
        name=name if currency == "USD" else f"{name} ({currency})",
        account_type=account_type,
        currency=currency,
        system_role=role,
    )
    try:
        async with session.begin_nested():
            session.add(account)
    except IntegrityError:
        # Another request created it at the same moment
        return (await session.execute(query)).scalar_one()
    return account


async def post(
    session: AsyncSession,
    organization_id: UUID,
    *,
    entry_date: date,
    description: str,
    reference: str,
    currency: str,
    lines: Iterable[Line],
    created_by_id: Optional[UUID] = None,
) -> Optional[JournalEntry]:
    """Add a posted entry. Does not commit. Returns None when every amount is zero."""
    await require_open_period(session, organization_id, entry_date)
    rounded = [(role, money(debit), money(credit)) for role, debit, credit in lines]
    rounded = [line for line in rounded if line[1] or line[2]]
    if not rounded:
        return None
    if sum(line[1] for line in rounded) != sum(line[2] for line in rounded):
        raise ErpValidationError(f"The ledger entry for {reference} does not balance.")
    entry = JournalEntry(
        organization_id=organization_id,
        entry_date=entry_date,
        description=description,
        reference=reference,
        status=EntryStatus.POSTED,
        created_by_id=created_by_id,
    )
    entry.lines = [
        JournalLine(
            organization_id=organization_id,
            account_id=(await system_account(session, organization_id, role, currency)).id,
            debit=debit,
            credit=credit,
        )
        for role, debit, credit in rounded
    ]
    session.add(entry)
    await session.flush()
    return entry


async def reverse(
    session: AsyncSession, organization_id: UUID, entry_id: UUID, entry_date: date, created_by_id: Optional[UUID] = None
) -> JournalEntry:
    """Cancel a posted entry with an opposite one. Does not commit."""
    await require_open_period(session, organization_id, entry_date)
    entry = (
        await session.execute(
            select(JournalEntry)
            .options(selectinload(JournalEntry.lines))
            .where(JournalEntry.id == entry_id, JournalEntry.organization_id == organization_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if entry is None:
        raise ValueError(f"Journal entry {entry_id} not found")
    if entry.status != EntryStatus.POSTED:
        raise ErpValidationError("Only a posted entry can be reversed.")
    if entry.reversal_of_id is not None:
        raise ErpValidationError("This entry is itself a reversal.")
    already = await session.execute(select(JournalEntry.id).where(JournalEntry.reversal_of_id == entry.id))
    if already.first():
        raise ErpValidationError("This entry is already reversed.")
    reversal = JournalEntry(
        organization_id=organization_id,
        entry_date=entry_date,
        description=f"Reversal: {entry.description}",
        reference=entry.reference,
        status=EntryStatus.POSTED,
        created_by_id=created_by_id,
        reversal_of_id=entry.id,
    )
    reversal.lines = [
        JournalLine(
            organization_id=organization_id,
            account_id=line.account_id,
            debit=line.credit,
            credit=line.debit,
            description=line.description,
        )
        for line in entry.lines
    ]
    session.add(reversal)
    await session.flush()
    return reversal


async def post_stock_change(
    session: AsyncSession,
    organization_id: UUID,
    *,
    value: Decimal,
    reference: str,
    description: str,
    created_by_id: Optional[UUID] = None,
    currency: str = "USD",
) -> None:
    """Post a manual stock change; `value` is negative when stock was removed."""
    increase, decrease = max(value, ZERO), max(-value, ZERO)
    await post(
        session,
        organization_id,
        entry_date=date.today(),
        description=description,
        reference=reference,
        currency=currency,
        lines=[(INVENTORY, increase, decrease), (STOCK_CHANGES, decrease, increase)],
        created_by_id=created_by_id,
    )


async def close_books(session: AsyncSession, organization_id: UUID, through: Optional[date]) -> Optional[date]:
    """Lock all dates up to and including `through`; None opens everything. Does not commit."""
    organization = (
        await session.execute(select(Organization).where(Organization.id == organization_id).with_for_update())
    ).scalar_one()
    if through is not None:
        if through >= date.today():
            raise ErpValidationError("Only past days can be closed.")
        drafts = (
            await session.execute(
                select(func.count(JournalEntry.id)).where(
                    JournalEntry.organization_id == organization_id,
                    JournalEntry.status == EntryStatus.DRAFT,
                    JournalEntry.entry_date <= through,
                )
            )
        ).scalar_one()
        if drafts:
            raise ErpValidationError(f"{drafts} journal entries up to {through.isoformat()} are still drafts.")
    organization.books_closed_through = through
    await session.flush()
    return through


async def _balances(
    session: AsyncSession, organization_id: UUID, start: Optional[date], end: date
) -> List[Tuple[Account, Decimal, Decimal]]:
    query = (
        select(Account, func.sum(JournalLine.debit), func.sum(JournalLine.credit))
        .join(JournalLine, JournalLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(
            JournalEntry.organization_id == organization_id,
            JournalEntry.status == EntryStatus.POSTED,
            JournalEntry.entry_date <= end,
        )
        .group_by(Account.id)
        .order_by(Account.currency, Account.code)
    )
    if start is not None:
        query = query.where(JournalEntry.entry_date >= start)
    return [(account, debit, credit) for account, debit, credit in (await session.execute(query)).all()]


def _row(account: Account, amount: Decimal) -> Dict[str, Any]:
    return {"account_id": account.id, "code": account.code, "name": account.name, "amount": amount}


async def trial_balance(session: AsyncSession, organization_id: UUID, as_of: date) -> List[Dict[str, Any]]:
    """Closing balance of every account, one table per currency."""
    tables: Dict[str, Dict[str, Any]] = {}
    for account, debit, credit in await _balances(session, organization_id, None, as_of):
        table = tables.setdefault(
            account.currency, {"currency": account.currency, "accounts": [], "total_debit": ZERO, "total_credit": ZERO}
        )
        net = debit - credit
        row = {
            "account_id": account.id, "code": account.code, "name": account.name,
            "account_type": account.account_type.value, "debit": max(net, ZERO), "credit": max(-net, ZERO),
        }
        table["accounts"].append(row)
        table["total_debit"] += row["debit"]
        table["total_credit"] += row["credit"]
    return list(tables.values())


async def income_statement(
    session: AsyncSession, organization_id: UUID, start: date, end: date
) -> List[Dict[str, Any]]:
    """Revenue, expenses and net income of a period, one table per currency."""
    if start > end:
        raise ErpValidationError("The start date is after the end date.")
    tables: Dict[str, Dict[str, Any]] = {}
    for account, debit, credit in await _balances(session, organization_id, start, end):
        if account.account_type not in (AccountType.REVENUE, AccountType.EXPENSE):
            continue
        table = tables.setdefault(
            account.currency,
            {"currency": account.currency, "revenue": [], "expenses": [], "total_revenue": ZERO, "total_expenses": ZERO},
        )
        if account.account_type == AccountType.REVENUE:
            table["revenue"].append(_row(account, credit - debit))
            table["total_revenue"] += credit - debit
        else:
            table["expenses"].append(_row(account, debit - credit))
            table["total_expenses"] += debit - credit
    for table in tables.values():
        table["net_income"] = table["total_revenue"] - table["total_expenses"]
    return list(tables.values())


async def balance_sheet(session: AsyncSession, organization_id: UUID, as_of: date) -> List[Dict[str, Any]]:
    """
    Assets, liabilities and equity, one table per currency. Income that has not been moved to an
    equity account is shown as accumulated earnings, so both sides are always equal.
    """
    names = {AccountType.ASSET: "assets", AccountType.LIABILITY: "liabilities", AccountType.EQUITY: "equity"}
    tables: Dict[str, Dict[str, Any]] = {}
    for account, debit, credit in await _balances(session, organization_id, None, as_of):
        table = tables.setdefault(
            account.currency,
            {
                "currency": account.currency, "assets": [], "liabilities": [], "equity": [],
                "accumulated_earnings": ZERO, "total_assets": ZERO, "total_liabilities": ZERO, "total_equity": ZERO,
            },
        )
        section = names.get(account.account_type)
        if section is None:
            table["accumulated_earnings"] += credit - debit
            table["total_equity"] += credit - debit
            continue
        amount = debit - credit if account.account_type in DEBIT_TYPES else credit - debit
        table[section].append(_row(account, amount))
        table[f"total_{section}"] += amount
    return list(tables.values())
