"""
Security middleware.

Provides security-related middleware for the application.
"""

import hmac
import uuid
import logging
from typing import Optional, Set
from fastapi import Request, Response, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from starlette.middleware.base import BaseHTTPMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
import jwt
from jwt import PyJWTError as JWTError

from packages.config import get_settings
from packages.database import get_db
from packages.auth.dependencies import get_current_user, UserTokenPayload
from packages.auth.tokens import TokenBlacklist
from packages.security.rates import rate_limiter

settings = get_settings()
logger = logging.getLogger("security")


class TokenBlacklistStore:
    """Distributed or in-memory token blacklist store delegating to TokenBlacklist."""
    @classmethod
    def is_blacklisted(cls, token: str) -> bool:
        return TokenBlacklist.is_blacklisted(token)

    @classmethod
    def add(cls, token: str, ttl_seconds: int = 86400) -> None:
        TokenBlacklist.blacklist(token, ttl_seconds=ttl_seconds)

    @classmethod
    def remove(cls, token: str) -> None:
        pass

    @classmethod
    def blacklist_token(cls, token: str, ttl_seconds: int = 86400) -> None:
        cls.add(token, ttl_seconds=ttl_seconds)


token_blacklist_store = TokenBlacklistStore()


class SecurityMiddleware(BaseHTTPMiddleware):
    """Production Security Middleware for HTTP header hardening and token validation."""

    def __init__(self, app=None):
        """Initialize security middleware."""
        if app is not None:
            super().__init__(app)
        self.blacklist_store = token_blacklist_store

    async def dispatch(self, request: Request, call_next):
        """Process request through security middleware."""
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = request_id
        
        # 1. Rate limiting, before any work is done for the request
        rate_limit = await rate_limiter.check(request)
        if rate_limit and not rate_limit.allowed:
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Too many requests. Please try again later."},
                headers={**rate_limit.headers(), "X-Request-ID": request_id},
            )

        # Token revocation is checked by get_current_user, for every authenticated route.

        # 1b. CSRF protection for cookie-authenticated state-changing requests
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            has_bearer = request.headers.get("Authorization", "").startswith("Bearer ")
            has_access_cookie = bool(request.cookies.get("access_token"))
            if has_access_cookie and not has_bearer:
                csrf_cookie = request.cookies.get("csrf_token", "")
                csrf_header = request.headers.get("X-CSRF-Token", "")
                if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
                    return JSONResponse(
                        status_code=status.HTTP_403_FORBIDDEN,
                        content={"detail": "CSRF validation failed"},
                        headers={"X-Request-ID": request_id},
                    )

        # 2. Process downstream request
        response = await call_next(request)

        # 3. Inject strict security headers
        response.headers["X-Request-ID"] = request_id
        if rate_limit:
            for name, value in rate_limit.headers().items():
                response.headers[name] = value
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            "connect-src 'self'; "
            "frame-ancestors 'none';"
        )
        if settings.environment == "production":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains; preload"

        return response

    def is_token_blacklisted(self, token: str) -> bool:
        """Check if token is blacklisted."""
        return TokenBlacklistStore.is_blacklisted(token)

    def blacklist_token(self, token: str) -> None:
        """Add token to blacklist."""
        TokenBlacklistStore.add(token)

    def remove_from_blacklist(self, token: str) -> None:
        """Remove token from blacklist."""
        TokenBlacklistStore.remove(token)


# Global security middleware instance
security_middleware = SecurityMiddleware()


def get_security_middleware() -> SecurityMiddleware:
    """Get security middleware instance.

    Returns:
        SecurityMiddleware: Security middleware instance
    """
    return security_middleware


async def verify_token_middleware(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer())
) -> dict:
    """Verify token middleware.

    Args:
        request: FastAPI request
        credentials: JWT token credentials

    Returns:
        dict: Token data

    Raises:
        HTTPException: If token is invalid
    """
    token = credentials.credentials
    
    # Check if token is blacklisted
    if security_middleware.is_token_blacklisted(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been invalidated"
        )

    # Verify token
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.algorithm]
        )
        return payload
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token"
        )


async def require_tenant_middleware(
    request: Request,
    current_user: UserTokenPayload = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Require tenant-aware middleware."""
    tenant_id = request.headers.get("X-Tenant-ID") or str(current_user.org_id)
    if tenant_id and tenant_id != str(current_user.org_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User does not have access to the specified tenant"
        )
    return {"tenant_id": tenant_id, "organization_id": current_user.org_id}


class APIKeyAuth:
    """API key authentication handler."""

    def __init__(self, api_key_header: str = "X-API-Key"):
        """Initialize API key auth.

        Args:
            api_key_header: API key header name
        """
        self.api_key_header = api_key_header
        self.valid_api_keys = set()

    def add_api_key(self, api_key: str) -> None:
        """Add valid API key.

        Args:
            api_key: API key
        """
        self.valid_api_keys.add(api_key)

    async def __call__(self, request: Request) -> str:
        """Verify API key.

        Args:
            request: FastAPI request

        Returns:
            str: API key

        Raises:
            HTTPException: If API key is invalid
        """
        api_key = request.headers.get(self.api_key_header)
        if not api_key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="API key is missing"
            )
        
        if api_key not in self.valid_api_keys:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key"
            )
        
        return api_key


# Global API key auth instance
api_key_auth = APIKeyAuth()


def get_api_key_auth() -> APIKeyAuth:
    """Get API key auth instance.

    Returns:
        APIKeyAuth: API key auth instance
    """
    return api_key_auth
