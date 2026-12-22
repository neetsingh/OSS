"""JWT authentication backed by revocable PostgreSQL sessions."""

import hashlib
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Header, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text

from backend.core.session import api_session

ISSUER = "oss"
AUDIENCE = "oss-api"
bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthContext:
    user_id: UUID
    username: str
    is_admin: bool
    partner_ids: frozenset[UUID]
    expires_at: datetime
    session_hash: bytes
    must_change_password: bool = False
    role: str = "readonly"
    permissions: frozenset[str] = frozenset()


def _load_secret(env_var: str, file_env_var: str, error_message: str) -> str:
    secret = os.getenv(env_var, "")
    path = os.getenv(file_env_var)
    if path:
        secret_path = Path(path)
        if not secret_path.is_file():
            raise RuntimeError(f"{error_message} (invalid secret file: {path})")
        secret = secret_path.read_text(encoding="utf-8").strip()
    if len(secret.encode("utf-8")) < 32:
        raise RuntimeError(error_message)
    return secret


def signing_key() -> str:
    return _load_secret(
        "OSS_JWT_SECRET",
        "OSS_JWT_SECRET_FILE",
        "Configure a randomly generated JWT signing key of at least 32 bytes",
    )


def issue_token(user_id: UUID, session_id: str, now: datetime, expires_at: datetime) -> str:
    return jwt.encode({
        "sub": str(user_id), "jti": session_id, "iss": ISSUER, "aud": AUDIENCE,
        "iat": now, "nbf": now, "exp": expires_at,
    }, signing_key(), algorithm="HS256")


def invalid_session() -> HTTPException:
    return HTTPException(status_code=401, detail="Invalid or expired session",
                         headers={"WWW-Authenticate": "Bearer"})


def get_auth_context(credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)]) -> AuthContext:
    if credentials is None:
        raise invalid_session()
    token = credentials.credentials
    try:
        claims = jwt.decode(token, signing_key(), algorithms=["HS256"], audience=AUDIENCE, issuer=ISSUER,
                            options={"require": ["sub", "jti", "iss", "aud", "iat", "nbf", "exp"]})
        user_id = UUID(claims["sub"])
        if not isinstance(claims["jti"], str) or not claims["jti"]:
            raise ValueError("Invalid session identifier")
        session_hash = hashlib.sha256(token.encode("ascii")).digest()
    except (jwt.InvalidTokenError, ValueError, TypeError, UnicodeEncodeError) as exc:
        raise invalid_session() from exc

    with api_session() as db:
        user = db.execute(text("""
            SELECT u.username, u.is_admin, u.role_key, u.must_change_password, s.expires_at FROM oss.user_session s
            JOIN oss.user_account u ON u.user_id = s.user_id
            WHERE s.session_hash = :session_hash AND s.user_id = :user_id
                AND s.expires_at > now() AND u.is_active
        """), {"session_hash": session_hash, "user_id": user_id}).mappings().one_or_none()
        if user is None:
            raise invalid_session()
        partners = db.execute(text("""
            SELECT partner_id FROM oss.user_partner_membership WHERE user_id = :user_id
        """), {"user_id": user_id}).scalars().all()
        role_key = user["role_key"] or ("admin" if user["is_admin"] else "readonly")
        perms = db.execute(text("""
            SELECT permission_key FROM oss.role_permission WHERE role_key = :role_key
        """), {"role_key": role_key}).scalars().all()
    return AuthContext(
        user_id, user["username"], user["is_admin"], frozenset(partners),
        user["expires_at"], session_hash, bool(user["must_change_password"]),
        role_key, frozenset(perms),
    )


def require_admin(ctx: AuthContext = Depends(get_auth_context)) -> AuthContext:
    if not ctx.is_admin:
        raise HTTPException(status_code=403, detail="Administrator access required")
    return ctx


def require_permission(permission_key: str):
    """Dependency enforcing that the authenticated user's role grants permission_key."""
    def _check(ctx: AuthContext = Depends(get_auth_context)) -> AuthContext:
        if permission_key not in ctx.permissions:
            raise HTTPException(status_code=403, detail=f"Permission '{permission_key}' required")
        return ctx
    return _check


def require_partner_scope(partner_id: UUID, ctx: AuthContext) -> None:
    if not ctx.is_admin and partner_id not in ctx.partner_ids:
        raise HTTPException(status_code=403, detail="Partner access forbidden")
