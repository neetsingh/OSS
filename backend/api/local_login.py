"""Local sign-in and revocable JWT sessions."""

import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from backend.core.session import api_session
from backend.core.auth import AuthContext, get_auth_context, issue_token

log = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["local login"])
hasher = PasswordHasher()
dummy_hash = hasher.hash(secrets.token_urlsafe(32))


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=1024)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    currentPassword: str = Field(min_length=1, max_length=1024)
    newPassword: str = Field(min_length=1, max_length=1024)


@router.post("/login")
def login(credentials: LoginRequest, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if len(credentials.password.encode("utf-8")) > 1024:
        raise HTTPException(status_code=401, detail="Invalid credentials")

    token = None
    with api_session() as db:
        user = db.execute(text("""
            SELECT user_id, username, password_hash, role_key, is_admin, is_active, must_change_password,
                   failed_login_attempts, locked_until
            FROM oss.user_account WHERE lower(username) = lower(:username) FOR UPDATE
        """), {"username": credentials.username}).mappings().one_or_none()
        try:
            verified = hasher.verify(user["password_hash"] if user else dummy_hash, credentials.password)
        except VerifyMismatchError:
            verified = False
        except (InvalidHashError, VerificationError) as exc:
            log.error("Stored password hash could not be verified")
            raise HTTPException(status_code=503, detail="Sign-in unavailable") from exc
        now = datetime.now(timezone.utc)
        locked = bool(user and user["locked_until"] and user["locked_until"] > now)
        if user and user["is_active"] and verified and not locked:
            expires_at = (now + timedelta(hours=8)).replace(microsecond=0)
            token = issue_token(user["user_id"], secrets.token_urlsafe(32), now, expires_at)
            db.execute(text("""
                DELETE FROM oss.user_session WHERE user_id = :user_id AND expires_at <= now()
            """), {"user_id": user["user_id"]})
            db.execute(text("""
                UPDATE oss.user_account SET failed_login_attempts = 0, locked_until = NULL
                WHERE user_id = :user_id
            """), {"user_id": user["user_id"]})
            db.execute(text("""
                INSERT INTO oss.user_session (session_hash, user_id, expires_at)
                VALUES (:session_hash, :user_id, :expires_at)
            """), {"session_hash": hashlib.sha256(token.encode("ascii")).digest(),
                   "user_id": user["user_id"], "expires_at": expires_at})
        elif user and not locked:
            db.execute(text("""
                UPDATE oss.user_account SET
                    failed_login_attempts = failed_login_attempts + 1,
                    locked_until = CASE WHEN failed_login_attempts + 1 >= 5
                        THEN now() + interval '15 minutes' ELSE NULL END
                WHERE user_id = :user_id
            """), {"user_id": user["user_id"]})
    if token is None:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    role_key = user["role_key"] or ("admin" if user["is_admin"] else "readonly")
    with api_session() as db:
        perms = sorted(db.execute(text("""
            SELECT permission_key FROM oss.role_permission WHERE role_key = :role_key
        """), {"role_key": role_key}).scalars().all())
    return {
        "token": token,
        "username": user["username"],
        "role": role_key,
        "permissions": perms,
        "isAdmin": user["is_admin"],
        "mustChangePassword": bool(user["must_change_password"]),
        "expiresAt": expires_at,
    }


@router.get("/session")
def session(response: Response, ctx: AuthContext = Depends(get_auth_context)):
    response.headers["Cache-Control"] = "no-store"
    return {
        "username": ctx.username,
        "role": ctx.role,
        "permissions": sorted(ctx.permissions),
        "isAdmin": ctx.is_admin,
        "mustChangePassword": ctx.must_change_password,
        "expiresAt": ctx.expires_at,
    }


@router.get("/permissions")
def permissions_catalog(ctx: AuthContext = Depends(get_auth_context)):
    """Return the permission metadata catalog and role-to-permission mappings."""
    with api_session() as db:
        roles = [dict(r) for r in db.execute(text(
            "SELECT role_key, label, description FROM oss.role ORDER BY role_key"
        )).mappings()]
        perms = [dict(p) for p in db.execute(text(
            "SELECT permission_key, label, category, description FROM oss.permission ORDER BY category, permission_key"
        )).mappings()]
        mappings = db.execute(text(
            "SELECT role_key, permission_key FROM oss.role_permission ORDER BY role_key, permission_key"
        )).all()
    by_role: dict[str, list[str]] = {}
    for role_key, perm_key in mappings:
        by_role.setdefault(role_key, []).append(perm_key)
    return {
        "currentRole": ctx.role,
        "currentPermissions": sorted(ctx.permissions),
        "roles": [{**r, "permissions": by_role.get(r["role_key"], [])} for r in roles],
        "permissions": perms,
    }


@router.post("/change-password")
def change_password(payload: ChangePasswordRequest, response: Response, ctx: AuthContext = Depends(get_auth_context)):
    response.headers["Cache-Control"] = "no-store"
    if len(payload.newPassword.encode("utf-8")) > 1024:
        raise HTTPException(status_code=400, detail="Password is too long.")
    if payload.newPassword == payload.currentPassword:
        raise HTTPException(status_code=400, detail="New password must be different from your current password.")
    with api_session() as db:
        user = db.execute(text("""
            SELECT user_id, password_hash FROM oss.user_account WHERE user_id = :user_id FOR UPDATE
        """), {"user_id": ctx.user_id}).mappings().one_or_none()
        if user is None:
            raise HTTPException(status_code=404, detail="Account not found.")
        try:
            verified = hasher.verify(user["password_hash"], payload.currentPassword)
        except VerifyMismatchError:
            verified = False
        except (InvalidHashError, VerificationError) as exc:
            log.error("Stored password hash could not be verified")
            raise HTTPException(status_code=503, detail="Password update unavailable") from exc
        if not verified:
            raise HTTPException(status_code=400, detail="Current password is incorrect.")
        db.execute(text("""
            UPDATE oss.user_account
            SET password_hash = :password_hash, must_change_password = false, updated_at = now()
            WHERE user_id = :user_id
        """), {"password_hash": hasher.hash(payload.newPassword), "user_id": ctx.user_id})
    return {"username": ctx.username, "mustChangePassword": False}


@router.post("/logout", status_code=204)
def logout(ctx: AuthContext = Depends(get_auth_context)):
    with api_session() as db:
        db.execute(text("DELETE FROM oss.user_session WHERE session_hash = :session_hash"), {"session_hash": ctx.session_hash})
