"""
Business-rule checks shared by the ERP repositories.

PostgreSQL evaluates foreign keys without Row-Level Security, so a foreign key alone would
accept the id of another tenant's record. References are therefore checked with an ordinary
query, which RLS does filter.
"""

from decimal import Decimal, InvalidOperation
from typing import Any, Iterable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


class ErpValidationError(Exception):
    """The request is well-formed but breaks a business rule. The API returns it as a 422."""


def to_uuid(value: Any, label: str) -> UUID:
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except ValueError:
        raise ErpValidationError(f"{label} '{value}' is not a valid id.") from None


def to_amount(value: Any, label: str, *, allow_zero: bool = False) -> Decimal:
    """Parse a finite, non-negative number; zero only when allowed."""
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise ErpValidationError(f"{label} must be a number.") from None
    if not amount.is_finite() or amount < 0 or (amount == 0 and not allow_zero):
        raise ErpValidationError(f"{label} must be {'zero or more' if allow_zero else 'greater than zero'}.")
    return amount


async def require_in_tenant(
    session: AsyncSession, model: Any, organization_id: UUID, ids: Iterable[Any], label: str
) -> None:
    """Raise unless every id is an existing, non-deleted record of this organization."""
    wanted = {to_uuid(value, label) for value in ids}
    if not wanted:
        return
    query = select(model.id).where(model.id.in_(wanted), model.organization_id == organization_id)
    if hasattr(model, "is_deleted"):
        query = query.where(model.is_deleted == False)  # noqa: E712
    missing = wanted - set((await session.execute(query)).scalars())
    if missing:
        raise ErpValidationError(f"{label} not found: {', '.join(sorted(map(str, missing)))}")
