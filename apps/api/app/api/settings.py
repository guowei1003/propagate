from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db_session
from app.harness.hooks import DEFAULT_SENSITIVE_RULES, evaluate_pre_tool_use
from app.models.audit import AuditLog
from app.models.settings import SystemSetting


router = APIRouter(prefix="/settings", tags=["settings"])

_WRITABLE_SECTIONS = {"ui", "skills", "circuit_breakers", "sandbox", "model_tiers"}


class HookTestRequest(BaseModel):
    tool_name: str = "sandbox_shell"
    command: str
    allowed_tools: list[str] | None = None


class SettingUpdateRequest(BaseModel):
    value: dict[str, Any]


def _default_payload() -> dict[str, Any]:
    settings = get_settings()
    return {
        "default_provider": settings.default_provider,
        "default_model": settings.default_model,
        "model_tiers": {
            "reasoning": settings.model_tier_reasoning,
            "coding": settings.model_tier_coding,
            "fast": settings.model_tier_fast,
        },
        "sandbox": {
            "python_image": settings.sandbox_python_image,
            "qa_image": settings.sandbox_qa_image,
            "cpu_limit": settings.default_sandbox_cpu_limit,
            "memory_limit_mb": settings.default_sandbox_memory_limit_mb,
            "step_timeout_sec": settings.default_step_timeout_sec,
        },
        "skills": {
            "similarity_threshold": settings.skills_similarity_threshold,
            "max_fix_attempts": settings.skill_max_fix_attempts,
        },
        "circuit_breakers": {
            "max_step_retries": settings.max_step_retries,
            "max_run_replans": settings.max_run_replans,
        },
        "ui": {
            "theme": "system",
            "density": "comfortable",
            "default_locale": "en",
        },
        "sensitive_rules": [rule.model_dump() for rule in DEFAULT_SENSITIVE_RULES],
    }


@router.get("")
async def get_system_settings(session: AsyncSession = Depends(get_db_session)):
    payload = _default_payload()
    rows = (await session.execute(select(SystemSetting))).scalars().all()
    for row in rows:
        if row.key in payload and isinstance(payload[row.key], dict) and isinstance(row.value, dict):
            payload[row.key] = {**payload[row.key], **row.value}
        else:
            payload[row.key] = row.value
    return payload


@router.put("/{section}")
async def update_system_setting(
    section: str,
    body: SettingUpdateRequest,
    x_actor_id: str | None = Header(default="local-operator", alias="X-Actor-Id"),
    x_actor_role: str | None = Header(default="operator", alias="X-Actor-Role"),
    session: AsyncSession = Depends(get_db_session),
):
    if section not in _WRITABLE_SECTIONS:
        raise HTTPException(status_code=400, detail=f"不支持修改的配置分组: {section}")
    role = (x_actor_role or "operator").lower()
    if role == "viewer":
        raise HTTPException(status_code=403, detail="Viewer 角色仅有只读权限")

    existing = await session.get(SystemSetting, section)
    now = datetime.now(timezone.utc)
    if existing is None:
        existing = SystemSetting(
            key=section,
            value=dict(body.value),
            updated_by=x_actor_id or "local-operator",
            updated_at=now,
        )
        session.add(existing)
    else:
        merged = dict(existing.value or {})
        merged.update(body.value)
        existing.value = merged
        existing.updated_by = x_actor_id or "local-operator"
        existing.updated_at = now

    session.add(
        AuditLog(
            actor_type="user",
            actor_id=x_actor_id or "local-operator",
            tool_name="settings_update",
            raw_command=f"update_setting:{section}",
            args_summary={"section": section, "keys": sorted(body.value.keys())},
            risk_level="medium",
            decision="auto",
            status="completed",
        )
    )
    await session.commit()
    return {
        "section": existing.key,
        "value": existing.value,
        "updated_by": existing.updated_by,
        "updated_at": existing.updated_at.isoformat(),
    }


@router.post("/test-hook")
async def test_hook_rule(payload: HookTestRequest):
    if not payload.command.strip():
        raise HTTPException(status_code=400, detail="command 不能为空")
    decision = evaluate_pre_tool_use(
        tool_name=payload.tool_name,
        raw_command=payload.command,
        allowed_tools=payload.allowed_tools,
    )
    return decision.model_dump()
