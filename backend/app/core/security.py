import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt

from app.core.config import get_settings

ALGO = "HS256"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=10)).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


def create_token(user_id: uuid.UUID, org_id: uuid.UUID | None, role: str) -> tuple[str, str]:
    """Return (jwt, session_id). The session id binds the CSRF token to this login."""
    s = get_settings()
    sid = secrets.token_urlsafe(16)
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "org_id": str(org_id) if org_id else None,
        "role": role,
        "sid": sid,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=s.jwt_ttl_minutes)).timestamp()),
    }
    return jwt.encode(payload, s.jwt_secret, algorithm=ALGO), sid


def decode_token(token: str) -> dict:
    return jwt.decode(token, get_settings().jwt_secret, algorithms=[ALGO])


def csrf_for_session(sid: str) -> str:
    """Signed CSRF token bound to the session id (HMAC). Stateless to verify."""
    key = hashlib.sha256(("csrf:" + get_settings().jwt_secret).encode()).digest()
    return hmac.new(key, sid.encode(), hashlib.sha256).hexdigest()


def csrf_valid(sid: str, token: str | None) -> bool:
    return bool(token) and hmac.compare_digest(csrf_for_session(sid), token)
