from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db_session
from app.models.approval import Approval
from app.models.audit import AuditLog, Job
from app.models.run import TaskRun
from app.schemas.approvals import ApprovalDecisionRequest
from app.services.stream_service import stream_service


router = APIRouter(tags=["approvals"])

_TERMINAL_RUN_STATUSES = {"completed", "failed", "canceled"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _check_approver_role(actor_role: str | None) -> str:
    role = (actor_role or "operator").lower()
    if role == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Viewer 角色仅有只读权限，无法执行审批操作",
        )
    if role not in {"admin", "operator"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"未授权的角色: {role}",
        )
    return role


async def _load_owned_approval(
    session: AsyncSession,
    task_id: UUID,
    run_id: UUID,
    approval_id: UUID,
) -> tuple[TaskRun, Approval]:
    run_res = await session.execute(
        select(TaskRun).where(TaskRun.id == run_id, TaskRun.task_id == task_id)
    )
    run = run_res.scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")

    approval_res = await session.execute(
        select(Approval).where(Approval.id == approval_id, Approval.run_id == run_id)
    )
    approval = approval_res.scalar_one_or_none()
    if approval is None:
        raise HTTPException(status_code=404, detail="approval not found for this task/run")
    return run, approval


def _is_expired(approval: Approval) -> bool:
    if approval.expires_at is None:
        return False
    expires_at = approval.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at < _utcnow()


async def _build_idempotent_approval_response(
    session: AsyncSession,
    run: TaskRun,
    approval: Approval,
    unique_key: str,
) -> dict:
    job_res = await session.execute(select(Job).where(Job.unique_key == unique_key))
    job = job_res.scalar_one_or_none()
    job_status = job.status if job is not None else None
    scheduled = (
        run.status not in _TERMINAL_RUN_STATUSES
        and job is not None
        and job.status == "queued"
    )
    return {
        "id": str(approval.id),
        "run_id": str(approval.run_id),
        "step_id": approval.step_id,
        "call_id": str(approval.call_id) if approval.call_id else None,
        "payload_digest": approval.payload_digest,
        "status": approval.status,
        "decision": approval.decision,
        "run_status": run.status,
        "job_status": job_status,
        "scheduled": scheduled,
        "job_key": unique_key,
    }


@router.post("/tasks/{task_id}/runs/{run_id}/approve", status_code=status.HTTP_202_ACCEPTED)
async def approve_step(
    task_id: UUID,
    run_id: UUID,
    payload: ApprovalDecisionRequest,
    x_actor_id: str | None = Header(default="local-operator", alias="X-Actor-Id"),
    x_actor_role: str | None = Header(default="operator", alias="X-Actor-Role"),
    session: AsyncSession = Depends(get_db_session),
):
    """Single-authority approval: validate ownership/expiry, audit, and enqueue ONE durable Job."""
    _check_approver_role(x_actor_role)
    run, approval = await _load_owned_approval(session, task_id, run_id, payload.approval_id)

    unique_key = f"resume:{approval.call_id or approval.id}"
    if approval.status == "approved":
        return await _build_idempotent_approval_response(session, run, approval, unique_key)
    if run.status in _TERMINAL_RUN_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"运行已处于终态 {run.status}，无法再审批执行",
        )
    if approval.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"审批记录已处于 {approval.status} 状态，不能变更为 approved",
        )
    if _is_expired(approval):
        now = _utcnow()
        exp_res = await session.execute(
            update(Approval)
            .where(Approval.id == approval.id, Approval.status == "pending")
            .values(status="expired", resolved_at=now)
        )
        if (exp_res.rowcount or 0) == 1:
            run.status = "failed"
            run.completed_at = now
            await session.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="审批已过期，无法执行原操作",
        )

    now = _utcnow()
    upd_res = await session.execute(
        update(Approval)
        .where(Approval.id == approval.id, Approval.status == "pending")
        .values(
            status="approved",
            decision="approved",
            comment=payload.comment,
            resolved_at=now,
        )
    )
    if (upd_res.rowcount or 0) != 1:
        await session.rollback()
        fresh_run, fresh_approval = await _load_owned_approval(session, task_id, run_id, payload.approval_id)
        if fresh_approval.status == "approved":
            return await _build_idempotent_approval_response(session, fresh_run, fresh_approval, unique_key)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"审批记录已被并发更新为 {fresh_approval.status} 状态",
        )

    await session.refresh(approval)

    existing_job = await session.execute(select(Job).where(Job.unique_key == unique_key))
    if existing_job.scalar_one_or_none() is None:
        session.add(
            Job(
                unique_key=unique_key,
                job_type="resume_call",
                run_id=run.id,
                payload={
                    "task_id": str(task_id),
                    "run_id": str(run_id),
                    "approval_id": str(approval.id),
                    "step_id": approval.step_id,
                    "call_id": str(approval.call_id) if approval.call_id else None,
                    "payload_digest": approval.payload_digest,
                },
                status="queued",
            )
        )

    session.add(
        AuditLog(
            task_id=task_id,
            run_id=run_id,
            step_id=approval.step_id,
            call_id=approval.call_id,
            actor_type="user",
            actor_id=x_actor_id or "local-operator",
            tool_name="approval_gate",
            raw_command=f"approve:{approval.step_id}",
            args_summary={
                "comment": payload.comment or "",
                "payload_digest": approval.payload_digest,
            },
            risk_level="high",
            approval_id=approval.id,
            approved_by=x_actor_id or "local-operator",
            decision="approved",
            status="completed",
        )
    )

    await stream_service.append_event(
        session,
        run.id,
        category="approval",
        name="approval_approved",
        message=f"审批已通过（{x_actor_id}），已入队等待 Engine Worker 唯一执行",
        payload={
            "approval_id": str(approval.id),
            "step_id": approval.step_id,
            "call_id": str(approval.call_id) if approval.call_id else None,
            "job_key": unique_key,
        },
    )
    await session.commit()

    return {
        "id": str(approval.id),
        "run_id": str(approval.run_id),
        "step_id": approval.step_id,
        "call_id": str(approval.call_id) if approval.call_id else None,
        "payload_digest": approval.payload_digest,
        "status": approval.status,
        "decision": approval.decision,
        "comment": approval.comment,
        "run_status": run.status,
        "job_status": "queued",
        "scheduled": True,
        "job_key": unique_key,
    }


@router.post("/tasks/{task_id}/runs/{run_id}/reject")
async def reject_step(
    task_id: UUID,
    run_id: UUID,
    payload: ApprovalDecisionRequest,
    x_actor_id: str | None = Header(default="local-operator", alias="X-Actor-Id"),
    x_actor_role: str | None = Header(default="operator", alias="X-Actor-Role"),
    session: AsyncSession = Depends(get_db_session),
):
    _check_approver_role(x_actor_role)
    run, approval = await _load_owned_approval(session, task_id, run_id, payload.approval_id)

    if approval.status == "rejected":
        return {
            "id": str(approval.id),
            "run_id": str(approval.run_id),
            "step_id": approval.step_id,
            "status": approval.status,
            "decision": approval.decision,
            "comment": approval.comment,
        }
    if approval.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"审批记录已处于 {approval.status} 状态，不能变更为 rejected",
        )

    now = _utcnow()
    upd_res = await session.execute(
        update(Approval)
        .where(Approval.id == approval.id, Approval.status == "pending")
        .values(
            status="rejected",
            decision="rejected",
            comment=payload.comment,
            resolved_at=now,
        )
    )
    if (upd_res.rowcount or 0) != 1:
        await session.rollback()
        _, fresh_approval = await _load_owned_approval(session, task_id, run_id, payload.approval_id)
        if fresh_approval.status == "rejected":
            return {
                "id": str(fresh_approval.id),
                "run_id": str(fresh_approval.run_id),
                "step_id": fresh_approval.step_id,
                "status": fresh_approval.status,
                "decision": fresh_approval.decision,
                "comment": fresh_approval.comment,
            }
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"审批记录已被并发更新为 {fresh_approval.status} 状态",
        )

    await session.refresh(approval)
    run.status = "failed"
    run.completed_at = now

    session.add(
        AuditLog(
            task_id=task_id,
            run_id=run_id,
            step_id=approval.step_id,
            call_id=approval.call_id,
            actor_type="user",
            actor_id=x_actor_id or "local-operator",
            tool_name="approval_gate",
            raw_command=f"reject:{approval.step_id}",
            args_summary={"comment": payload.comment or ""},
            risk_level="high",
            approval_id=approval.id,
            approved_by=x_actor_id or "local-operator",
            decision="rejected",
            status="blocked",
        )
    )

    await stream_service.append_event(
        session,
        run.id,
        category="approval",
        name="approval_rejected",
        message=f"审批已拒绝（{x_actor_id}），任务已终止",
        payload={"approval_id": str(approval.id), "step_id": approval.step_id, "comment": payload.comment},
    )
    await session.commit()

    return {
        "id": str(approval.id),
        "run_id": str(approval.run_id),
        "step_id": approval.step_id,
        "status": approval.status,
        "decision": approval.decision,
        "comment": approval.comment,
    }
