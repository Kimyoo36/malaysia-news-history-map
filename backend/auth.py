"""Authentication helpers (PBKDF2-HMAC-SHA256 password hashing & demo stakeholder accounts)."""
import hashlib
import hmac
import re
import secrets
from typing import Optional

from sqlalchemy import select

from backend.config import ADMIN_PASSWORD
from backend.db import get_session, init_db
from backend.models import User

DEMO_USER_NAME = "Demo Citizen"
DEMO_USER_EMAIL = "user@malaysiamap.my"
DEMO_USER_PASSWORD = "demo1234"

DEMO_ADMIN_NAME = "Demo Admin"
DEMO_ADMIN_EMAIL = "admin@malaysiamap.my"
DEMO_ADMIN_PASSWORD = ADMIN_PASSWORD or "malaysia2026"

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PBKDF2_ITERS = 120_000


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def is_valid_email(email: str) -> bool:
    return bool(_EMAIL_RE.match(normalize_email(email)))


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        _PBKDF2_ITERS,
    ).hex()
    return f"pbkdf2_sha256${_PBKDF2_ITERS}${salt}${dk}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not password or not stored_hash:
        return False
    try:
        scheme, iters_s, salt, expected = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iters = int(iters_s)
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("utf-8"),
            iters,
        ).hex()
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


def serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role,
        "is_demo": bool(user.is_demo),
    }


def ensure_demo_accounts() -> None:
    """Idempotently ensure both stakeholder demo accounts (Public User + Admin) exist."""
    init_db()
    with get_session() as session:
        # 1. Public / Citizen Demo Stakeholder
        demo_user = session.execute(
            select(User).where(User.email == DEMO_USER_EMAIL)
        ).scalar_one_or_none()
        if not demo_user:
            session.add(User(
                full_name=DEMO_USER_NAME,
                email=DEMO_USER_EMAIL,
                password_hash=hash_password(DEMO_USER_PASSWORD),
                role="user",
                is_demo=True,
            ))

        # 2. Admin / Owner Demo Stakeholder (synced with ADMIN_PASSWORD)
        admin_pw = ADMIN_PASSWORD or DEMO_ADMIN_PASSWORD
        demo_admin = session.execute(
            select(User).where(User.email == DEMO_ADMIN_EMAIL)
        ).scalar_one_or_none()
        if not demo_admin:
            session.add(User(
                full_name=DEMO_ADMIN_NAME,
                email=DEMO_ADMIN_EMAIL,
                password_hash=hash_password(admin_pw),
                role="admin",
                is_demo=True,
            ))
        elif not verify_password(admin_pw, demo_admin.password_hash):
            demo_admin.password_hash = hash_password(admin_pw)
            demo_admin.role = "admin"


def authenticate_user(email: str, password: str, required_role: Optional[str] = None) -> Optional[User]:
    norm = normalize_email(email)
    if not norm or not password:
        return None
    with get_session() as session:
        user = session.execute(select(User).where(User.email == norm)).scalar_one_or_none()
        if not user:
            return None
        if required_role and user.role != required_role:
            return None
        if not verify_password(password, user.password_hash):
            return None
        session.expunge(user)
        return user
