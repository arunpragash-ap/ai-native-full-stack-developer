from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import Unauthorized
from app.core.permissions import PERMISSIONS, has_permission
from app.core.security import create_token, csrf_for_session, verify_password
from app.core.tenancy import ACCESS_COOKIE, Principal, get_principal, require_same_origin
from app.models import Organization, User

router = APIRouter(prefix="/api/auth", tags=["auth"])

# login/logout set or clear the session cookie: same Origin rule as cookie-authenticated writes.
same_origin = [Depends(require_same_origin)]


class LoginIn(BaseModel):
    email: EmailStr
    password: str


def _user_out(user: User, org: Organization | None) -> dict:
    return {
        "id": str(user.id),
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "org": {"id": str(org.id), "name": org.name, "slug": org.slug} if org else None,
        "permissions": sorted(p for p in PERMISSIONS if has_permission(user.role, p)),
    }


@router.post("/login", dependencies=same_origin)
def login(body: LoginIn, response: Response, db: Session = Depends(get_db)):
    user = db.execute(select(User).where(User.email == body.email.lower())).scalar_one_or_none()
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        raise Unauthorized("Invalid email or password")
    token, sid = create_token(user.id, user.org_id, user.role)
    csrf = csrf_for_session(sid)
    s = get_settings()
    max_age = s.jwt_ttl_minutes * 60
    response.set_cookie(ACCESS_COOKIE, token, httponly=True, secure=s.cookie_secure, samesite="lax",
                        max_age=max_age, path="/")
    response.set_cookie("csrf_token", csrf, httponly=False, secure=s.cookie_secure, samesite="lax",
                        max_age=max_age, path="/")
    org = db.get(Organization, user.org_id) if user.org_id else None
    # access_token is returned for scripts/tests (Bearer). Browsers rely on the httpOnly cookie.
    return {"user": _user_out(user, org), "csrf_token": csrf, "access_token": token}


@router.post("/logout", dependencies=same_origin)
def logout(response: Response):
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie("csrf_token", path="/")
    return {"ok": True}


@router.get("/me")
def me(principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    user = principal.user
    org = db.get(Organization, user.org_id) if user.org_id else None
    return _user_out(user, org)
