from __future__ import annotations

import csv
import io
import json
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db_session
from app.models.audit import AuditLog


router = APIRouter(prefix="/audit-logs", tags=["audit"])


def _serialize(item: AuditLog) -> dict:
    return {
        "id": str(item.id),
        "task_id": str(item.task_id) if item.task_id else None,
        "run_id": str(item.run_id) if item.run_id else None,
        "step_id": item.step_id,
        "call_id": str(item.call_id) if item.call_id else None,
        "actor_type": item.actor_type,
        "actor_id": item.actor_id,
        "is_dynamic_agent": item.is_dynamic_agent,
        "tool_name": item.tool_name,
        "raw_command": item.raw_command,
        "args_summary": item.args_summary,
        "matched_rule_id": item.matched_rule_id,
        "risk_level": item.risk_level,
        "approval_id": str(item.approval_id) if item.approval_id else None,
        "approved_by": item.approved_by,
        "decision": item.decision,
        "status": item.status,
        "exit_code": item.exit_code,
        "stdout_preview": item.stdout_preview,
        "stderr_preview": item.stderr_preview,
        "duration_ms": item.duration_ms,
        "created_at": item.created_at.isoformat() if item.created_at else None,
    }


@router.get("")
async def list_audit_logs(
    task_id: UUID | None = Query(default=None),
    run_id: UUID | None = Query(default=None),
    tool_name: str | None = Query(default=None),
    risk_level: str | None = Query(default=None),
    decision: str | None = Query(default=None),
    q: str | None = Query(default=None, description="按命令或规则关键词筛选"),
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_db_session),
):
    stmt = select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit)
    if task_id:
        stmt = stmt.where(AuditLog.task_id == task_id)
    if run_id:
        stmt = stmt.where(AuditLog.run_id == run_id)
    if tool_name:
        stmt = stmt.where(AuditLog.tool_name == tool_name)
    if risk_level:
        stmt = stmt.where(AuditLog.risk_level == risk_level)
    if decision:
        stmt = stmt.where(AuditLog.decision == decision)

    rows = list((await session.execute(stmt)).scalars().all())
    if q and q.strip():
        needle = q.strip().lower()
        rows = [
            row
            for row in rows
            if needle in (row.raw_command or "").lower()
            or needle in (row.matched_rule_id or "").lower()
            or needle in (row.actor_id or "").lower()
        ]
    return [_serialize(row) for row in rows]


@router.get("/export")
async def export_audit_logs(
    fmt: str = Query(default="csv", alias="format", pattern="^(csv|json)$"),
    session: AsyncSession = Depends(get_db_session),
):
    rows = list(
        (await session.execute(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(1000)))
        .scalars()
        .all()
    )
    data = [_serialize(row) for row in rows]

    if fmt == "json":
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        return StreamingResponse(
            io.BytesIO(payload.encode("utf-8")),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="audit-logs.json"'},
        )

    buffer = io.StringIO()
    fieldnames = [
        "id",
        "created_at",
        "task_id",
        "run_id",
        "step_id",
        "actor_type",
        "actor_id",
        "tool_name",
        "raw_command",
        "matched_rule_id",
        "risk_level",
        "approved_by",
        "decision",
        "status",
        "exit_code",
        "duration_ms",
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for row in data:
        writer.writerow({key: row.get(key) for key in fieldnames})
    return StreamingResponse(
        io.BytesIO(buffer.getvalue().encode("utf-8")),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="audit-logs.csv"'},
    )
