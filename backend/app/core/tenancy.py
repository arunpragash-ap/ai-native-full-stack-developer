"""Authentication, tenant context and permission dependencies.

FastAPI is the only auth owner. The JWT arrives in the httpOnly `access_token` cookie (browser)
or an `Authorization: Bearer` header (scripts/tests). Cookie-authenticated writes must carry a
session-bound CSRF token in `X-CSRF-Token` and come from an allowed Origin.
"""

import uuid
from dataclasses import dataclass

import jwt
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import Forbidden, NotFound, Unauthorized
from app.core.permissions import has_permission
from app.core.security import csrf_valid, decode_token
from app.models import AuditLog, Organization, Role, User

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
ACCESS_COOKIE = "access_token"
CSRF_HEADER = "x-csrf-token"


@dataclass(frozen=True)
class TenantContext:
    user_id: uuid.UUID
    role: str
    org_id: uuid.UUID  # effective org for this request
    acting_as_super_admin: bool = False

    @property
    def is_agent(self) -> bool:
        return self.role == Role.AGENT


@dataclass(frozen=True)
class Principal:
    user: User
    claims: dict
    via_cookie: bool


def _authenticate(request: Request, db: Session) -> Principal:
    token = None
    via_cookie = False
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    elif request.cookies.get(ACCESS_COOKIE):
        token = request.cookies[ACCESS_COOKIE]
        via_cookie = True
    if not token:
        raise Unauthorized("Not authenticated")
    try:
        claims = decode_token(token)
    except jwt.PyJWTError as exc:
        raise Unauthorized("Invalid or expired token") from exc
    user = db.get(User, uuid.UUID(claims["sub"]))
    if not user or not user.is_active or user.role != claims.get("role"):
        raise Unauthorized("User inactive or changed")

    if via_cookie and request.method not in SAFE_METHODS:
        check_same_origin(request)
        if not csrf_valid(claims.get("sid", ""), request.headers.get(CSRF_HEADER)):
            raise Forbidden("Missing or invalid CSRF token", code="csrf_failed")
    return Principal(user=user, claims=claims, via_cookie=via_cookie)


def check_same_origin(request: Request) -> None:
    """Reject browser requests from other sites.

    Used for cookie-authenticated writes and for login/logout, which set or clear the session
    cookie and so must not be triggerable cross-site (login CSRF, forced logout). Non-browser
    clients send neither header and are allowed; they get no cookie-based ambient authority.
    """
    origin = request.headers.get("origin")
    if origin is not None and origin not in get_settings().origins:
        raise Forbidden("Origin not allowed", code="csrf_failed")
    if origin is None and request.headers.get("sec-fetch-site") == "cross-site":
        raise Forbidden("Cross-site request not allowed", code="csrf_failed")


def require_same_origin(request: Request) -> None:
    check_same_origin(request)


def get_principal(request: Request, db: Session = Depends(get_db)) -> Principal:
    return _authenticate(request, db)


def get_ctx(request: Request, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)
            ) -> TenantContext:
    user = principal.user
    if user.role == Role.SUPER_ADMIN:
        header = request.headers.get("x-org-id")
        if not header:
            raise Forbidden("Super admin must select an organization (X-Org-Id)", code="org_required")
        try:
            org_id = uuid.UUID(header)
        except ValueError as exc:
            raise NotFound("Organization not found") from exc
        if not db.get(Organization, org_id):
            raise NotFound("Organization not found")
        if request.method not in SAFE_METHODS:
            db.add(AuditLog(org_id=org_id, user_id=user.id, action="super_admin_write",
                            details={"path": request.url.path, "method": request.method}))
            db.commit()
        return TenantContext(user_id=user.id, role=user.role, org_id=org_id, acting_as_super_admin=True)
    if user.org_id is None:
        raise Forbidden("User has no organization")
    return TenantContext(user_id=user.id, role=user.role, org_id=user.org_id)


def require(permission: str):
    def _dep(ctx: TenantContext = Depends(get_ctx)) -> TenantContext:
        if not has_permission(ctx.role, permission):
            raise Forbidden(f"Missing permission {permission}")
        return ctx

    return _dep


def require_platform(permission: str):
    """For platform-level routes that are not scoped to one org (e.g. listing orgs)."""

    def _dep(principal: Principal = Depends(get_principal)) -> Principal:
        if not has_permission(principal.user.role, permission):
            raise Forbidden(f"Missing permission {permission}")
        return principal

    return _dep
