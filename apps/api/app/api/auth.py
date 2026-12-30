from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db_session
from app.models.audit import AuditLog
from app.models.auth import User
from app.services.auth_service import (
    ActorContext,
    create_session,
    get_current_actor,
    hash_password,
    require_roles,
    revoke_all_user_sessions,
    revoke_token,
    verify_password,
)


router = APIRouter(tags=["auth", "users"])


class BootstrapAdminRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    display_name: str | None = None


class LoginRequest(BaseModel):
    username: str
    password: str


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    display_name: str | None = None
    role: Literal["admin", "operator", "viewer"] = "operator"


class UserUpdateRequest(BaseModel):
    display_name: str | None = None
    role: Literal["admin", "operator", "viewer"] | None = None
    is_active: bool | None = None


def _serialize_user(user: User) -> dict:
    return {
        "id": str(user.id),
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": user.is_active,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "updated_at": user.updated_at.isoformat() if user.updated_at else None,
    }


@router.post("/auth/bootstrap", status_code=status.HTTP_201_CREATED)
async def bootstrap_admin(
    payload: BootstrapAdminRequest,
    session: AsyncSession = Depends(get_db_session),
):
    count = (await session.execute(select(func.count(User.id)))).scalar_one()
    if count > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="系统已初始化管理员账号，请使用登录接口",
        )
    user = User(
        username=payload.username.strip(),
        display_name=(payload.display_name or payload.username).strip(),
        role="admin",
        password_hash=hash_password(payload.password),
        is_active=True,
    )
    session.add(user)
    await session.flush()
    token, sess = await create_session(session, user)
    session.add(
        AuditLog(
            actor_type="user",
            actor_id=user.username,
            tool_name="auth_bootstrap",
            raw_command=f"bootstrap:{user.username}",
            risk_level="high",
            decision="auto",
            status="completed",
        )
    )
    await session.commit()
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": sess.expires_at.isoformat(),
        "user": _serialize_user(user),
    }


@router.post("/auth/login")
async def login(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_db_session),
):
    res = await session.execute(select(User).where(User.username == payload.username.strip()))
    user = res.scalar_one_or_none()
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )
    token, sess = await create_session(session, user)
    session.add(
        AuditLog(
            actor_type="user",
            actor_id=user.username,
            tool_name="auth_login",
            raw_command=f"login:{user.username}",
            risk_level="low",
            decision="auto",
            status="completed",
        )
    )
    await session.commit()
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": sess.expires_at.isoformat(),
        "user": _serialize_user(user),
    }


@router.post("/auth/logout")
async def logout(
    authorization: str | None = Header(default=None, alias="Authorization"),
    session: AsyncSession = Depends(get_db_session),
):
    if authorization and authorization.lower().startswith("bearer "):
        await revoke_token(session, authorization[7:].strip())
    return {"logged_out": True}


@router.get("/auth/me")
async def get_me(actor: ActorContext = Depends(get_current_actor)):
    return {
        "actor_id": actor.actor_id,
        "username": actor.username,
        "display_name": actor.display_name,
        "role": actor.role,
        "authenticated": actor.authenticated,
    }


@router.get("/users")
async def list_users(
    actor: ActorContext = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
):
    _ = actor
    users = (await session.execute(select(User).order_by(User.created_at.asc()))).scalars().all()
    return [_serialize_user(u) for u in users]


@router.post("/users", status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreateRequest,
    actor: ActorContext = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
):
    existing = await session.execute(select(User).where(User.username == payload.username.strip()))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="用户名已存在")
    user = User(
        username=payload.username.strip(),
        display_name=(payload.display_name or payload.username).strip(),
        role=payload.role,
        password_hash=hash_password(payload.password),
        is_active=True,
    )
    session.add(user)
    session.add(
        AuditLog(
            actor_type="user",
            actor_id=actor.actor_id,
            tool_name="user_management",
            raw_command=f"create_user:{user.username}",
            args_summary={"role": user.role},
            risk_level="medium",
            decision="auto",
            status="completed",
        )
    )
    await session.commit()
    await session.refresh(user)
    return _serialize_user(user)


@router.patch("/users/{user_id}")
async def update_user(
    user_id: UUID,
    payload: UserUpdateRequest,
    actor: ActorContext = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
):
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if payload.display_name is not None:
        user.display_name = payload.display_name.strip()
    if payload.role is not None:
        user.role = payload.role
    if payload.is_active is not None:
        user.is_active = payload.is_active
        if not payload.is_active:
            await revoke_all_user_sessions(session, user.id)
    session.add(
        AuditLog(
            actor_type="user",
            actor_id=actor.actor_id,
            tool_name="user_management",
            raw_command=f"update_user:{user.username}",
            args_summary={
                "role": user.role,
                "is_active": user.is_active,
            },
            risk_level="medium",
            decision="auto",
            status="completed",
        )
    )
    await session.commit()
    await session.refresh(user)
    return _serialize_user(user)
