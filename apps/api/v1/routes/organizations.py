"""Organization routes with tenant isolation and RBAC."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select
from typing import List, Optional
from uuid import UUID

from packages.database.models import AuditEvent, AuditEventType, Organization, Workspace, BusinessUnit, Team, User
from packages.database.tenant_context import TenantDB, get_tenant_db
from packages.auth.dependencies import CurrentUser, UserTokenPayload, get_current_user, require_min_role
from ..schemas.user import UserResponse, UserRoleResponse
from ..schemas.base import PaginatedResponse
from ..schemas.organization import OrganizationResponse, OrganizationUpdate, WorkspaceResponse, BusinessUnitResponse, TeamResponse

router = APIRouter(prefix="/organizations", tags=["Organizations"])


@router.get("", response_model=List[OrganizationResponse])
async def list_organizations(
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """List current user's organization."""
    if current_user.organization_id:
        result = await db.execute(
            select(Organization).where(Organization.id == current_user.organization_id)
        )
        organizations = result.scalars().all()
    else:
        organizations = []
    return organizations


@router.get("/{organization_id}", response_model=OrganizationResponse)
async def get_organization(
    organization_id: str,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """Get organization by ID."""
    try:
        org_uuid = UUID(organization_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid organization UUID")

    if current_user.organization_id and org_uuid != current_user.organization_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied to this organization"
        )

    result = await db.execute(
        select(Organization).where(Organization.id == org_uuid)
    )
    organization = result.scalar_one_or_none()

    if not organization:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )

    return organization


@router.patch("/{organization_id}", response_model=OrganizationResponse)
async def update_organization(
    organization_id: UUID,
    body: OrganizationUpdate,
    db: TenantDB,
    current_user: UserTokenPayload = Depends(require_min_role("admin")),
):
    """Change the name or contact email (admin or above)."""
    if organization_id != current_user.org_id:
        raise HTTPException(status_code=404, detail="Organization not found")
    organization = (await db.execute(select(Organization).where(Organization.id == organization_id))).scalar_one()
    changes = body.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(organization, field, value)
    db.add(
        AuditEvent(
            organization_id=organization_id,
            user_id=current_user.user_id,
            user_email=current_user.email,
            user_role=current_user.role,
            event_type=AuditEventType.CONFIGURATION_CHANGE,
            event_name="Organization updated",
            description=f"Changed: {', '.join(sorted(changes)) or 'nothing'}",
            result="success",
        )
    )
    await db.commit()
    await db.refresh(organization)
    return organization


@router.get("/{organization_id}/workspaces", response_model=List[WorkspaceResponse])
async def get_organization_workspaces(
    organization_id: str,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """Get organization workspaces."""
    try:
        org_uuid = UUID(organization_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid organization UUID")

    if current_user.organization_id and org_uuid != current_user.organization_id:
        raise HTTPException(status_code=403, detail="Access denied to this organization")

    result = await db.execute(
        select(Workspace).where(Workspace.organization_id == org_uuid)
    )
    return result.scalars().all()


@router.get("/{organization_id}/business-units", response_model=List[BusinessUnitResponse])
async def get_organization_business_units(
    organization_id: str,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """Get organization business units."""
    try:
        org_uuid = UUID(organization_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid organization UUID")

    if current_user.organization_id and org_uuid != current_user.organization_id:
        raise HTTPException(status_code=403, detail="Access denied to this organization")

    result = await db.execute(
        select(BusinessUnit).where(BusinessUnit.organization_id == org_uuid)
    )
    return result.scalars().all()


@router.get("/{organization_id}/teams", response_model=List[TeamResponse])
async def get_organization_teams(
    organization_id: str,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """Get organization teams."""
    try:
        org_uuid = UUID(organization_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid organization UUID")

    if current_user.organization_id and org_uuid != current_user.organization_id:
        raise HTTPException(status_code=403, detail="Access denied to this organization")

    result = await db.execute(
        select(Team).where(Team.organization_id == org_uuid)
    )
    return result.scalars().all()


@router.get("/{organization_id}/users", response_model=PaginatedResponse[UserResponse])
async def get_organization_users(
    organization_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_tenant_db),
    current_user: UserTokenPayload = Depends(get_current_user)
):
    """Get organization users."""
    try:
        org_uuid = UUID(organization_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid organization UUID")

    if current_user.organization_id and org_uuid != current_user.organization_id:
        raise HTTPException(status_code=403, detail="Access denied to this organization")

    query = select(User).where(User.organization_id == org_uuid)
    total = (
        await db.execute(select(func.count(User.id)).where(User.organization_id == org_uuid))
    ).scalar_one()

    offset = (page - 1) * page_size
    query = query.offset(offset).limit(page_size)

    result = await db.execute(query)
    users = result.scalars().all()

    return {
        "items": users,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size if page_size > 0 else 1
    }


# ------------------------------------------------------------------------------
# GDPR Tenant Export & Deletion Endpoints
# ------------------------------------------------------------------------------

@router.get("/{organization_id}/export")
async def export_organization_data(
    organization_id: str,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_min_role("admin")),
):
    """GDPR Article 20: Export full tenant data schema for compliance and data portability."""
    try:
        org_uuid = UUID(organization_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid organization UUID")

    if current_user.org_id and org_uuid != current_user.org_id:
        raise HTTPException(status_code=403, detail="Access denied to this organization")

    from .compliance import build_tenant_export_payload
    return await build_tenant_export_payload(db, org_uuid, current_user.user_id)


@router.delete("/{organization_id}", status_code=status.HTTP_200_OK)
async def delete_organization(
    organization_id: str,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_min_role("owner")),
):
    """GDPR / Tenant Offboarding: close the organization and schedule erasure. Owner only."""
    try:
        org_uuid = UUID(organization_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid organization UUID")

    if current_user.org_id and org_uuid != current_user.org_id:
        raise HTTPException(status_code=403, detail="Access denied to this organization")

    from .compliance import close_organization_workspace
    return await close_organization_workspace(db, org_uuid, current_user)
