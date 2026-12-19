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
