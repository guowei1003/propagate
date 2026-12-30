from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db_session
from app.models.auth import User, UserSession


VALID_ROLES = {"admin", "operator", "viewer"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}:{digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt_hex, expected_hex = stored_hash.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
    except ValueError:
        return False
    actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return hmac.compare_digest(actual, expected)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class ActorContext:
    actor_id: str
    username: str
    display_name: str
    role: str
    user_id: UUID | None = None
    authenticated: bool = False


async def create_session(session: AsyncSession, user: User) -> tuple[str, UserSession]:
    settings = get_settings()
    raw_token = secrets.token_urlsafe(32)
    expires_at = _utcnow() + timedelta(hours=max(1, settings.session_ttl_hours))
    record = UserSession(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        expires_at=expires_at,
    )
    session.add(record)
    await session.flush()
    return raw_token, record


async def revoke_token(session: AsyncSession, raw_token: str) -> bool:
    res = await session.execute(
        update(UserSession)
        .where(
            UserSession.token_hash == hash_token(raw_token),
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=_utcnow())
    )
    await session.commit()
    return (res.rowcount or 0) > 0


async def revoke_all_user_sessions(session: AsyncSession, user_id: UUID) -> None:
    await session.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=_utcnow())
    )


async def get_user_by_token(session: AsyncSession, raw_token: str) -> User | None:
    res = await session.execute(
        select(UserSession).where(
            UserSession.token_hash == hash_token(raw_token),
            UserSession.revoked_at.is_(None),
        )
    )
    sess = res.scalar_one_or_none()
    if sess is None:
        return None
    expires_at = sess.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < _utcnow():
        return None
    user = await session.get(User, sess.user_id)
    if user is None or not user.is_active:
        return None
    return user


async def get_current_actor(
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    x_actor_role: str | None = Header(default=None, alias="X-Actor-Role"),
    session: AsyncSession = Depends(get_db_session),
) -> ActorContext:
    settings = get_settings()
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        user = await get_user_by_token(session, token)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="登录会话无效或已过期",
            )
        return ActorContext(
            actor_id=user.username,
            username=user.username,
            display_name=user.display_name,
            role=user.role,
            user_id=user.id,
            authenticated=True,
        )

    if settings.auth_required:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="需要登录认证后访问",
        )

    role = (x_actor_role or "operator").lower()
    if role not in VALID_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"未授权的角色: {role}",
        )
    actor_id = x_actor_id or "local-operator"
    return ActorContext(
        actor_id=actor_id,
        username=actor_id,
        display_name=actor_id,
        role=role,
        user_id=None,
        authenticated=False,
    )


def require_roles(*allowed_roles: str):
    allowed = {r.lower() for r in allowed_roles}

    async def _checker(actor: ActorContext = Depends(get_current_actor)) -> ActorContext:
        if actor.role.lower() not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"角色 {actor.role} 无权执行此操作",
            )
        return actor

    return _checker
