from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db_session
from app.harness.hooks import redact_sensitive_text
from app.models.approval import Approval
from app.models.audit import AuditLog, Job
from app.models.run import TaskRun
from app.schemas.runs import ReconcileRunRequest, RunActionRequest, RunDetailResponse, RunSummaryResponse
from app.services.auth_service import ActorContext, require_roles
from app.schemas.tasks import TaskCreateRequest, TaskDetailResponse, TaskSummaryResponse
from app.services.run_service import run_service
from app.services.task_service import task_service


router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("", response_model=list[TaskSummaryResponse])
async def list_tasks(session: AsyncSession = Depends(get_db_session)):
    tasks = await task_service.list_tasks(session)
    return [
        TaskSummaryResponse(
            id=task.id,
            title=task.title,
            goal=task.goal,
            approval_mode=task.approval_mode,
            latest_run_id=task.latest_run_id,
            created_at=task.created_at,
            updated_at=task.updated_at,
        )
        for task in tasks
    ]


@router.post("", response_model=TaskDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_task(payload: TaskCreateRequest, session: AsyncSession = Depends(get_db_session)):
    task = await task_service.create_task(session, payload)
    latest_run = await run_service.get_run(session, task.id, task.latest_run_id)
    if latest_run is None:
        raise HTTPException(status_code=500, detail="latest run not created")
    # Control plane enqueues a durable start_run Job; EngineWorker is the single execution entry point.
    session.add(
        Job(
            unique_key=f"start:{latest_run.id}",
            job_type="start_run",
            run_id=latest_run.id,
            payload={
                "task_id": str(task.id),
                "run_id": str(latest_run.id),
            },
            status="queued",
        )
    )
    await session.commit()
    return TaskDetailResponse(
        id=task.id,
        title=task.title,
        goal=task.goal,
        approval_mode=task.approval_mode,
        latest_run_id=task.latest_run_id,
        created_at=task.created_at,
        updated_at=task.updated_at,
        latest_run={
            "id": str(latest_run.id),
            "status": latest_run.status,
            "thread_id": latest_run.thread_id,
        },
    )


@router.get("/{task_id}", response_model=TaskDetailResponse)
async def get_task(task_id: UUID, session: AsyncSession = Depends(get_db_session)):
    task = await task_service.get_task(session, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="task not found")
    latest_run = task.runs[0] if task.runs else None
    return TaskDetailResponse(
        id=task.id,
        title=task.title,
        goal=task.goal,
        approval_mode=task.approval_mode,
        latest_run_id=task.latest_run_id,
        created_at=task.created_at,
        updated_at=task.updated_at,
        latest_run=(
            {
                "id": str(latest_run.id),
                "status": latest_run.status,
                "thread_id": latest_run.thread_id,
            }
            if latest_run
            else None
        ),
    )


@router.get("/{task_id}/runs/{run_id}", response_model=RunDetailResponse)
async def get_run(task_id: UUID, run_id: UUID, session: AsyncSession = Depends(get_db_session)):
    run = await run_service.get_run(session, task_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return RunDetailResponse(
        id=run.id,
        task_id=run.task_id,
        status=run.status,
        thread_id=run.thread_id,
        created_at=run.created_at,
        updated_at=run.updated_at,
        started_at=run.started_at,
        completed_at=run.completed_at,
        plan_version=run.plan_version,
        mission=run.mission,
        selected_agents=run.selected_agents,
        execution_plan=run.execution_plan,
        verification_summary=run.verification_summary,
        warnings=run.warnings,
        interrupt_payload=run.interrupt_payload,
        steps=[
            {
                "id": step.id,
                "step_id": step.step_id,
                "position": step.position,
                "title": step.title,
                "kind": step.kind,
                "assigned_agent_id": step.assigned_agent_id,
                "status": step.status,
                "attempts": step.attempts,
                "approval_required": step.approval_required,
                "expected_artifacts": step.expected_artifacts,
                "dependencies": step.dependencies,
                "result": step.result,
            }
            for step in run.active_steps
        ],
        approvals=[
            {
                "id": approval.id,
                "run_id": approval.run_id,
                "step_id": approval.step_id,
                "reason": approval.reason,
                "status": approval.status,
                "decision": approval.decision,
                "comment": approval.comment,
                "requested_at": approval.requested_at,
                "resolved_at": approval.resolved_at,
            }
            for approval in run.approvals
        ],
        artifacts=[
            {
                "id": artifact.id,
                "run_id": artifact.run_id,
                "step_id": artifact.step_id,
                "name": artifact.name,
                "artifact_type": artifact.artifact_type,
                "mime_type": artifact.mime_type,
                "storage_path": artifact.storage_path,
                "sha256": artifact.sha256,
                "details": artifact.details,
                "created_at": artifact.created_at,
            }
            for artifact in run.artifacts
        ],
    )


@router.post("/{task_id}/runs/{run_id}/resume", response_model=RunSummaryResponse)
async def resume_run(task_id: UUID, run_id: UUID, session: AsyncSession = Depends(get_db_session)):
    """Read-only compatibility endpoint; execution advances only via approval jobs."""
    run = await run_service.get_run(session, task_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return RunSummaryResponse(
        id=run.id,
        task_id=run.task_id,
        status=run.status,
        thread_id=run.thread_id,
        created_at=run.created_at,
        updated_at=run.updated_at,
        started_at=run.started_at,
        completed_at=run.completed_at,
    )


@router.post("/{task_id}/runs/{run_id}/cancel", response_model=RunSummaryResponse)
async def cancel_run(
    task_id: UUID,
    run_id: UUID,
    payload: RunActionRequest | None = None,
    session: AsyncSession = Depends(get_db_session),
):
    _ = payload
    run = await run_service.cancel_run(session, task_id, run_id)
    return RunSummaryResponse(
        id=run.id,
        task_id=run.task_id,
        status=run.status,
        thread_id=run.thread_id,
        created_at=run.created_at,
        updated_at=run.updated_at,
        started_at=run.started_at,
        completed_at=run.completed_at,
    )


async def _lock_idle_run(session: AsyncSession, task_id: UUID, run_id: UUID) -> TaskRun:
    run = await session.scalar(
        select(TaskRun).where(TaskRun.id == run_id, TaskRun.task_id == task_id).with_for_update()
    )
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    active = await session.scalar(
        select(Job.id).where(Job.run_id == run_id, Job.status.in_(["queued", "running"])).limit(1)
    )
    if active is not None:
        raise HTTPException(status_code=409, detail="运行已有待处理或执行中的作业")
    return run


@router.post("/{task_id}/runs/{run_id}/replan", response_model=RunSummaryResponse)
async def replan_run(
    task_id: UUID,
    run_id: UUID,
    payload: RunActionRequest,
    session: AsyncSession = Depends(get_db_session),
):
    from uuid import uuid4

    run = await _lock_idle_run(session, task_id, run_id)
    if run.status not in {"failed", "needs_replan"}:
        raise HTTPException(status_code=409, detail=f"当前状态 {run.status} 不支持重新规划")
    pending = await session.scalar(
        select(Approval.id).where(Approval.run_id == run_id, Approval.status == "pending").limit(1)
    )
    if pending is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="存在未完成的待审批项，无法直接重新规划",
        )
    run.status = "needs_replan"
    run.completed_at = None
    session.add(
        Job(
            unique_key=f"replan:{run.id}:{uuid4()}",
            job_type="replan_run",
            run_id=run.id,
            payload={"task_id": str(task_id), "run_id": str(run_id)},
            status="queued",
        )
    )
    await session.commit()
    return RunSummaryResponse(
        id=run.id,
        task_id=run.task_id,
        status=run.status,
        thread_id=run.thread_id,
        created_at=run.created_at,
        updated_at=run.updated_at,
        started_at=run.started_at,
        completed_at=run.completed_at,
    )


@router.post("/{task_id}/runs/{run_id}/reconcile", response_model=RunSummaryResponse)
async def reconcile_run(
    task_id: UUID,
    run_id: UUID,
    payload: ReconcileRunRequest,
    actor: ActorContext = Depends(require_roles("admin", "operator")),
    session: AsyncSession = Depends(get_db_session),
):
    """Resolve a needs_reconciliation run after operator inspects uncertain external side effects."""
    from datetime import datetime, timezone
    from uuid import uuid4

    run = await _lock_idle_run(session, task_id, run_id)
    if run.status != "needs_reconciliation":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"当前运行状态为 {run.status}，仅 needs_reconciliation 可执行人工核对",
        )

    resolution = payload.resolution
    now = datetime.now(timezone.utc)
    await session.execute(
        update(Approval).where(Approval.run_id == run_id, Approval.status == "pending")
        .values(status="canceled", resolved_at=now)
    )
    if resolution == "mark_completed":
        run.status = "completed"
        run.completed_at = now
    elif resolution == "requeue":
        run.status = "queued"
        run.completed_at = None
        session.add(
            Job(
                unique_key=f"reconcile:{run.id}:{uuid4()}",
                job_type="start_run",
                run_id=run.id,
                payload={"task_id": str(task_id), "run_id": str(run_id)},
                status="queued",
            )
        )
    else:
        run.status = "failed"
        run.completed_at = now

    session.add(
        AuditLog(
            task_id=task_id,
            run_id=run_id,
            actor_type="user",
            actor_id=actor.actor_id,
            tool_name="reconciliation_gate",
            raw_command=f"reconcile:{resolution}",
            args_summary={"resolution": resolution, "comment": redact_sensitive_text(payload.comment or "")},
            risk_level="high",
            decision="approved",
            status="completed",
        )
    )
    await session.commit()
    return RunSummaryResponse(
        id=run.id,
        task_id=run.task_id,
        status=run.status,
        thread_id=run.thread_id,
        created_at=run.created_at,
        updated_at=run.updated_at,
        started_at=run.started_at,
        completed_at=run.completed_at,
    )
