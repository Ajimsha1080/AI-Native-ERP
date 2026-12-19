"""
FastAPI authentication and authorization dependencies.

Provides:
  - get_current_user:  decode JWT bearer token, return UserTokenPayload
  - require_role:      dependency factory that enforces RBAC
  - CurrentUser:       Annotated type alias for injection into routes

Role hierarchy (highest to lowest):
  owner > admin > manager > viewer

`require_role("manager", "admin", "owner")` means the endpoint is
accessible to manager, admin, or owner — i.e., NOT viewer.
"""

from typing import Annotated, FrozenSet, Optional, Tuple
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWTError as JWTError
from pydantic import BaseModel
from sqlalchemy import select

from packages.auth.tokens import decode_token, TokenPayload

# Role ordering for hierarchy checks (index = rank, higher = more privileged)
ROLE_HIERARCHY = ["viewer", "manager", "admin", "owner"]

INACTIVE_ORG_STATUSES = {"suspended", "archived"}

_bearer = HTTPBearer(auto_error=False)
_optional_bearer = HTTPBearer(auto_error=False)


class UserTokenPayload(BaseModel):
    """
    Decoded, validated user identity extracted from the JWT.

    Available in every authenticated route via the `CurrentUser` dependency.
    """
    user_id: UUID
    org_id: UUID
    role: str
    email: str = ""
    department: str = ""

    @property
    def readable_departments(self) -> FrozenSet[str]:
        """Departments whose knowledge documents this member may read."""
        from packages.rag.access import readable_departments

        return readable_departments(self.role, self.department)

    @property
    def id(self) -> UUID:
        return self.user_id

    @property
    def organization_id(self) -> UUID:
        return self.org_id


async def get_current_user(
    request: Request,
    credentials: Annotated[Optional[HTTPAuthorizationCredentials], Depends(_bearer)] = None,
) -> UserTokenPayload:
    """
    FastAPI dependency: decode Bearer JWT and return user identity.

    The token must:
      - Be a valid HS256 JWT signed with SECRET_KEY
      - Not be expired
      - Have token_type == "access"

    Args:
        credentials: Bearer token from the Authorization header.

    Returns:
        UserTokenPayload with user_id, org_id, role.

    Raises:
        HTTPException 401: If the token is missing, expired, or invalid.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    token = credentials.credentials if credentials else request.cookies.get("access_token")
    if not token:
        raise credentials_exception
    try:
        payload: TokenPayload = decode_token(token)
    except JWTError:
        raise credentials_exception

    if payload.token_type != "access":
        raise credentials_exception

    if not payload.sub or not payload.org_id:
        raise credentials_exception

    from packages.auth.tokens import TokenBlacklist
    is_revoked = await TokenBlacklist.is_blacklisted_async(payload.jti)
    if not is_revoked and token:
        is_revoked = await TokenBlacklist.is_blacklisted_async(token)
    if is_revoked:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked or blacklisted.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user_uuid = UUID(payload.sub)
        org_uuid = UUID(payload.org_id)
    except ValueError:
        raise credentials_exception

    # The database decides who the caller is now. A token is only a claim made up to
    # access_token_expire_minutes ago, so a deactivated, removed or demoted user must
    # not keep the access that was written into it. Database errors propagate (fail closed).
    role, email, department = await _load_active_member(user_uuid, org_uuid)

    return UserTokenPayload(user_id=user_uuid, org_id=org_uuid, role=role, email=email, department=department)


async def _load_active_member(user_id: UUID, org_id: UUID) -> Tuple[str, str, str]:
    """Return (role, email, department) for an active member of an active organization, or raise 401."""
    from packages.database.core import AsyncSessionLocal
    from packages.database.models import Organization, User
    from packages.database.models.user import OrganizationMember
    from packages.database.tenant_context import set_tenant_context

    def unauthorized(detail: str) -> HTTPException:
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
            headers={"WWW-Authenticate": "Bearer"},
        )

    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, org_id)
        row = (
            await session.execute(
                select(User.is_active, User.email, User.department, OrganizationMember.role, Organization.status)
                .join(
                    OrganizationMember,
                    (OrganizationMember.user_id == User.id)
                    & (OrganizationMember.organization_id == org_id),
                )
                .join(Organization, Organization.id == org_id)
                .where(User.id == user_id, User.organization_id == org_id)
            )
        ).first()

    if row is None:
        raise unauthorized("User is no longer a member of this organization.")
    is_active, email, department, role, org_status = row
    if not is_active:
        raise unauthorized("User account is deactivated.")
    if str(getattr(org_status, "value", org_status) or "active").lower() in INACTIVE_ORG_STATUSES:
        raise unauthorized("This organization is suspended.")
    return role, email, department or ""


def require_role(*allowed_roles: str):
    """
    Dependency factory: enforce RBAC by checking the user's role.

    Usage:
        @router.post("/admin-only")
        async def admin_endpoint(
            _: Annotated[None, Depends(require_role("admin", "owner"))],
            current_user: CurrentUser,
        ):
            ...

    Args:
        *allowed_roles: Role slugs that are permitted to access the endpoint.
                        An empty list means "any authenticated user is allowed".

    Returns:
        A FastAPI dependency that raises 403 if the user's role is not permitted.

    Notes:
        Role hierarchy is respected implicitly — pass the minimum required roles
        explicitly (e.g., "manager", "admin", "owner" for manager-level access).
    """
    async def _check_role(current_user: Annotated[UserTokenPayload, Depends(get_current_user)]) -> UserTokenPayload:
        if allowed_roles and current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{current_user.role}' is not permitted. Required: {list(allowed_roles)}",
            )
        return current_user

    return _check_role


def require_min_role(min_role: str):
    """
    Dependency factory: enforce minimum role level using the role hierarchy.

    require_min_role("manager") → accepts manager, admin, owner but not viewer.

    Args:
        min_role: The minimum role slug required.

    Returns:
        A FastAPI dependency that raises 403 if the user's rank is too low.
    """
    min_rank = ROLE_HIERARCHY.index(min_role) if min_role in ROLE_HIERARCHY else 0

    async def _check_min_role(current_user: Annotated[UserTokenPayload, Depends(get_current_user)]) -> UserTokenPayload:
        user_rank = ROLE_HIERARCHY.index(current_user.role) if current_user.role in ROLE_HIERARCHY else -1
        if user_rank < min_rank:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Minimum role '{min_role}' required; you have '{current_user.role}'",
            )
        return current_user

    return _check_min_role


# Annotated type alias — inject this into any route handler that needs the user
CurrentUser = Annotated[UserTokenPayload, Depends(get_current_user)]


async def get_optional_current_user(
    credentials: Annotated[Optional[HTTPAuthorizationCredentials], Depends(_optional_bearer)],
) -> Optional[UserTokenPayload]:
    """
    FastAPI dependency: decode Bearer JWT if present; return None if missing or invalid.
    Allows public or demo access while respecting authenticated tenant identity if token supplied.
    """
    if not credentials or not credentials.credentials:
        return None
    try:
        return await get_current_user(credentials)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            return None
        raise


OptionalCurrentUser = Annotated[Optional[UserTokenPayload], Depends(get_optional_current_user)]
