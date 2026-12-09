"""Staff authentication: scrypt password hashes, short-lived HS256 JWTs, role checks.

Tokens carry the user id, role and a token_version; every request re-reads the user, so deactivating
an account or changing its password ends its sessions immediately.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, Header, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.staff.models import ROLES, StaffUser

log = logging.getLogger(__name__)

_N, _R, _P = 2**14, 8, 1
MIN_PASSWORD = 10
DEV_SECRET = "dev-only-secret"
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s]{2,}$")
# Verified against when the email is unknown, so timing does not reveal which accounts exist.
_DUMMY_HASH: str | None = None


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    b = base64.b64encode
    return f"scrypt${_N}${_R}${_P}${b(salt).decode()}${b(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        expected = base64.b64decode(dk)
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


def password_problem(password: str) -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"password must be at least {MIN_PASSWORD} characters"
    if len(password) > 200:
        return "password is too long"
    return None


def normalize_email(email: str) -> str:
    return email.strip().lower()


def role_at_least(role: str, minimum: str) -> bool:
    return role in ROLES and ROLES.index(role) >= ROLES.index(minimum)


# ---------------------------------------------------------------- tokens

def signing_secret() -> str:
    s = get_settings()
    secret = s.jwt_secret
    if s.app_env == "production" and (secret == DEV_SECRET or len(secret) < 32):
        raise HTTPException(503, {"code": "auth_not_configured",
                                  "message_ar": "تسجيل دخول الموظفين غير مُعدّ على الخادم.",
                                  "message_en": "Staff login is not configured on the server."})
    return secret


def issue_token(user: StaffUser, now: datetime | None = None) -> tuple[str, datetime]:
    now = now or datetime.now(timezone.utc)
    exp = now + timedelta(minutes=get_settings().jwt_ttl_minutes)
    claims = {"sub": str(user.id), "role": user.role, "tv": user.token_version,
              "iat": int(now.timestamp()), "exp": int(exp.timestamp()), "jti": uuid.uuid4().hex,
              "aud": "tax-mirror-staff"}
    return jwt.encode(claims, signing_secret(), algorithm="HS256"), exp


def _unauthorized(detail: str = "not authenticated") -> HTTPException:
    return HTTPException(401, detail, headers={"WWW-Authenticate": "Bearer"})


def user_from_token(db: Session, token: str) -> StaffUser:
    try:
        claims = jwt.decode(token, signing_secret(), algorithms=["HS256"], audience="tax-mirror-staff",
                            options={"require": ["exp", "sub", "aud"]})
        user_id = int(claims["sub"])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise _unauthorized("invalid or expired token") from None
    user = db.get(StaffUser, user_id)
    if user is None or not user.active or claims.get("tv") != user.token_version:
        raise _unauthorized("invalid or expired token")
    return user


def bearer(authorization: str | None) -> str | None:
    if authorization and authorization[:7].lower() == "bearer ":
        return authorization[7:].strip() or None
    return None


def current_user(authorization: str | None = Header(None), db: Session = Depends(get_db)) -> StaffUser:
    token = bearer(authorization)
    if not token:
        raise _unauthorized()
    return user_from_token(db, token)


def require_role(minimum: str):
    def dep(user: StaffUser = Depends(current_user)) -> StaffUser:
        if not role_at_least(user.role, minimum):
            raise HTTPException(403, "insufficient role")
        return user
    return dep


def authenticate(db: Session, email: str, password: str) -> StaffUser | None:
    global _DUMMY_HASH
    user = db.scalar(select(StaffUser).where(StaffUser.email == normalize_email(email)))
    if user is None:
        _DUMMY_HASH = _DUMMY_HASH or hash_password(uuid.uuid4().hex)
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, user.password_hash) or not user.active:
        return None
    return user


# ---------------------------------------------------------------- seed

def seed_admin(db: Session) -> StaffUser | None:
    """Create the admin from ADMIN_EMAIL / ADMIN_PASSWORD if no account has that email. Never overwrites."""
    s = get_settings()
    if not s.admin_password:
        return None
    email = normalize_email(s.admin_email)
    problem = password_problem(s.admin_password)
    if problem or not EMAIL_RE.match(email):
        log.error("admin not seeded: %s", problem or "invalid ADMIN_EMAIL")
        return None
    if db.scalar(select(func.count()).select_from(StaffUser).where(StaffUser.email == email)):
        return None
    user = StaffUser(email=email, display_name="Admin", password_hash=hash_password(s.admin_password),
                     role="admin", active=True)
    db.add(user)
    db.commit()
    log.info("seeded admin account")
    return user
