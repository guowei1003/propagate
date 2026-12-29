from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.approval import Approval


DEFAULT_APPROVAL_TTL_MINUTES = 60


class ApprovalService:
    async def request_approval(
        self,
        session: AsyncSession,
        run_id,
        step_id: str,
        reason: str,
        *,
        call_id: UUID | None = None,
        payload_digest: str | None = None,
        ttl_minutes: int = DEFAULT_APPROVAL_TTL_MINUTES,
    ) -> Approval:
        now = datetime.now(timezone.utc)
        approval = Approval(
            run_id=run_id,
            step_id=step_id,
            call_id=call_id,
            payload_digest=payload_digest,
            reason=reason,
            status="pending",
            expires_at=now + timedelta(minutes=ttl_minutes),
        )
        session.add(approval)
        await session.flush()
        return approval

    async def approve_step(self, session: AsyncSession, approval_id: UUID, comment: str | None = None) -> Approval:
        approval = await session.get(Approval, approval_id)
        if approval is None:
            raise ValueError("approval not found")
        approval.status = "approved"
        approval.decision = "approve"
        approval.comment = comment
        approval.resolved_at = datetime.now(timezone.utc)
        await session.flush()
        return approval

    async def reject_step(self, session: AsyncSession, approval_id: UUID, comment: str | None = None) -> Approval:
        approval = await session.get(Approval, approval_id)
        if approval is None:
            raise ValueError("approval not found")
        approval.status = "rejected"
        approval.decision = "reject"
        approval.comment = comment
        approval.resolved_at = datetime.now(timezone.utc)
        await session.flush()
        return approval

    async def list_for_run(self, session: AsyncSession, run_id) -> list[Approval]:
        result = await session.execute(
            select(Approval).where(Approval.run_id == run_id).order_by(Approval.requested_at.asc())
        )
        return list(result.scalars().all())

    async def expire_overdue_approvals(
        self,
        session: AsyncSession,
        now: datetime | None = None,
    ) -> int:
        """Actively expire overdue pending approvals, fail runs, cancel jobs, and audit."""
        from sqlalchemy import update

        from app.models.audit import AuditLog, Job
        from app.models.run import TaskRun
        from app.services.stream_service import stream_service

        current = now or datetime.now(timezone.utc)
        res = await session.execute(
            select(Approval).where(
                Approval.status == "pending",
                Approval.expires_at.is_not(None),
                Approval.expires_at < current,
            )
        )
        overdue = list(res.scalars().all())
        expired_count = 0
        for approval in overdue:
            upd = await session.execute(
                update(Approval)
                .where(Approval.id == approval.id, Approval.status == "pending")
                .values(status="expired", resolved_at=current)
            )
            if (upd.rowcount or 0) != 1:
                continue
            expired_count += 1

            run = await session.get(TaskRun, approval.run_id)
            task_id = run.task_id if run is not None else None
            if run is not None and run.status not in {"completed", "failed", "canceled"}:
                run.status = "failed"
                run.completed_at = current

            await session.execute(
                update(Job)
                .where(Job.run_id == approval.run_id, Job.status.in_(["queued", "running"]))
                .values(status="canceled", lease_expires_at=None, last_error="approval expired")
            )

            if task_id is not None:
                session.add(
                    AuditLog(
                        task_id=task_id,
                        run_id=approval.run_id,
                        step_id=approval.step_id,
                        call_id=approval.call_id,
                        actor_type="system",
                        actor_id="approval-expiry-sweeper",
                        tool_name="approval_gate",
                        raw_command=f"expire:{approval.step_id}",
                        args_summary={"approval_id": str(approval.id)},
                        risk_level="medium",
                        approval_id=approval.id,
                        decision="expired",
                        status="failed",
                    )
                )
            await stream_service.append_event(
                session,
                approval.run_id,
                category="approval",
                name="approval_expired",
                message=f"审批已超时失效（步骤 {approval.step_id}），运行已终止并取消相关作业",
                payload={"approval_id": str(approval.id), "step_id": approval.step_id},
            )
        if expired_count:
            await session.commit()
        return expired_count


approval_service = ApprovalService()
