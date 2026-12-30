from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import SessionLocal, init_db
from app.harness.hooks import redact_sensitive_text
from app.models.audit import AuditLog, Job, ToolCall
from app.models.run import TaskRun
from app.services.run_service import run_service
from app.services.stream_service import stream_service

logger = logging.getLogger("propagate.engine")

_TERMINAL_RUN_STATUSES = {"completed", "failed", "canceled"}


def _utcnow() -> datetime:
    return datetime.now(UTC)


class EngineWorker:
    """Durable PostgreSQL/SQLite job worker with heartbeat leases and generation fencing."""

    def __init__(self, worker_id: str | None = None, lease_seconds: int = 120) -> None:
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}"
        self.lease_seconds = lease_seconds
        self._stop = asyncio.Event()

    def request_stop(self) -> None:
        self._stop.set()

    async def _stop_run(
        self, session: AsyncSession, run_id: UUID, job_id: UUID, *, uncertain: bool
    ) -> None:
        status = "needs_reconciliation" if uncertain else "failed"
        task_id = await session.scalar(
            update(TaskRun)
            .where(TaskRun.id == run_id, TaskRun.status.not_in(_TERMINAL_RUN_STATUSES))
            .values(status=status, completed_at=None if uncertain else _utcnow())
            .returning(TaskRun.task_id)
        )
        if task_id is None:
            return
        payload = {"job_id": str(job_id), "status": status}
        session.add(AuditLog(
            task_id=task_id, run_id=run_id, actor_type="system", actor_id=self.worker_id,
            tool_name="job_recovery", decision="auto", status=status, args_summary=payload,
        ))
        await stream_service.append_event(
            session, run_id, category="run", name=status, payload=payload,
            message="作业执行结果不确定，请人工核对" if uncertain else "作业重试次数已耗尽",
        )

    async def claim_next_job(self, session: AsyncSession) -> Job | None:
        now = _utcnow()
        stmt = (
            select(Job)
            .where(
                or_(
                    (Job.status == "queued") & (Job.attempts < Job.max_attempts),
                    (Job.status == "running") & (Job.lease_expires_at <= now),
                ),
            )
            .order_by(Job.created_at.asc())
            .limit(1)
        )
        bind = session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)

        result = await session.execute(stmt)
        job = result.scalar_one_or_none()
        if job is None:
            return None

        if job.status == "running":
            # After a process loss we cannot prove that the external action never ran.
            expired = await session.execute(
                update(Job)
                .where(Job.id == job.id, Job.status == "running", Job.lease_expires_at <= now)
                .values(status="failed", lease_expires_at=None, last_error="lease expired")
                .execution_options(synchronize_session=False)
            )
            if expired.rowcount == 1 and job.run_id is not None:
                await self._stop_run(session, job.run_id, job.id, uncertain=True)
            await session.commit()
            return None

        job.status = "running"
        job.owner_id = self.worker_id
        job.generation += 1
        job.attempts += 1
        job.lease_expires_at = now + timedelta(seconds=self.lease_seconds)
        await session.commit()
        return job

    async def renew_lease(self, job_id: UUID, expected_generation: int) -> bool:
        async with SessionLocal() as hb_session:
            result = await hb_session.execute(
                update(Job)
                .where(
                    Job.id == job_id,
                    Job.owner_id == self.worker_id,
                    Job.generation == expected_generation,
                    Job.status == "running",
                    Job.lease_expires_at > _utcnow(),
                )
                .values(lease_expires_at=_utcnow() + timedelta(seconds=self.lease_seconds))
            )
            await hb_session.commit()
            return (result.rowcount or 0) == 1

    async def _is_owner(
        self, session: AsyncSession, job_id: UUID, expected_generation: int
    ) -> bool:
        fresh = await session.get(Job, job_id, populate_existing=True)
        return (
            fresh is not None
            and fresh.owner_id == self.worker_id
            and fresh.generation == expected_generation
            and fresh.status == "running"
        )

    async def _heartbeat_loop(
        self,
        job_id: UUID,
        expected_generation: int,
        execution_task: asyncio.Task,
    ) -> None:
        interval = max(1.0, self.lease_seconds / 3.0)
        while not execution_task.done():
            await asyncio.sleep(interval)
            if execution_task.done():
                return
            try:
                still_owner = await self.renew_lease(job_id, expected_generation)
            except Exception:
                logger.exception("Heartbeat failed for job %s", job_id)
                still_owner = False
            if not still_owner:
                logger.warning(
                    "Lost lease for job %s (gen=%s), cancelling execution",
                    job_id,
                    expected_generation,
                )
                execution_task.cancel()
                return

    async def process_job(self, session: AsyncSession, job: Job) -> None:
        claimed_generation = job.generation
        if not await self._is_owner(session, job.id, claimed_generation):
            logger.warning("Skipping stale job %s before execution", job.id)
            return

        # Capture scalars before rollback expires ORM attributes. Only the current
        # lease may commit run changes and the corresponding job result together.
        job_id, run_id = job.id, job.run_id
        exhausted = job.attempts >= job.max_attempts
        session.info.pop("external_write_started", None)

        async def finish(status: str, error: str | None = None) -> bool:
            result = await session.execute(
                update(Job)
                .where(
                    Job.id == job_id,
                    Job.owner_id == self.worker_id,
                    Job.generation == claimed_generation,
                    Job.status == "running",
                    Job.lease_expires_at > _utcnow(),
                )
                .values(status=status, lease_expires_at=None, last_error=error)
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                await session.rollback()
                return False
            return True

        async def _execute() -> str:
            if run_id is None or str(run_id) != job.payload.get("run_id"):
                raise ValueError("Job has no matching run")
            run = await session.get(TaskRun, run_id)
            if run is None or run.status in _TERMINAL_RUN_STATUSES | {"needs_reconciliation"}:
                return "canceled"
            task_id = UUID(str(job.payload["task_id"]))
            if run.task_id != task_id:
                raise ValueError("Job task mismatch")
            if job.job_type == "resume_call":
                raw_approval_id = job.payload.get("approval_id")
                if run.status != "waiting_approval" or not raw_approval_id:
                    return "canceled"
                raw_call_id = job.payload.get("call_id")
                await run_service.resume_run(
                    session,
                    task_id,
                    run_id,
                    target_approval_id=UUID(str(raw_approval_id)) if raw_approval_id else None,
                    target_step_id=job.payload.get("step_id"),
                    target_call_id=UUID(str(raw_call_id)) if raw_call_id else None,
                    target_digest=job.payload.get("payload_digest"),
                )
            elif job.job_type in {"start_run", "replan_run"}:
                expected = "queued" if job.job_type == "start_run" else "needs_replan"
                if run.status != expected:
                    raise ValueError(f"Unexpected state {run.status} for {job.job_type}")
                run = await run_service.get_run(session, task_id, run_id)
                if run is None or run.task is None:
                    raise ValueError("Missing task for job")
                await run_service.start_run(session, run.task, run)
            else:
                raise ValueError(f"Unsupported job type: {job.job_type}")
            return "completed"

        exec_task = asyncio.create_task(_execute())
        heartbeat = asyncio.create_task(self._heartbeat_loop(job.id, claimed_generation, exec_task))
        try:
            outcome = await exec_task
            if await finish(outcome):
                await session.commit()
        except asyncio.CancelledError:
            logger.warning("Execution cancelled for job %s (lease lost or shutdown)", job_id)
            await session.rollback()
            if asyncio.current_task().cancelling():
                raise
        except Exception as exc:
            logger.exception("Job %s failed", job_id)
            # Never commit partially flushed planning/step changes in the retry transaction.
            await session.rollback()
            uncertain = session.info.get("external_write_started", False)
            if not uncertain and run_id is not None:
                uncertain = await session.scalar(
                    select(ToolCall.id).where(
                        ToolCall.run_id == run_id, ToolCall.status == "running"
                    ).limit(1)
                ) is not None
            terminal = uncertain or exhausted
            if await finish("failed" if terminal else "queued", redact_sensitive_text(str(exc))):
                if terminal and run_id is not None:
                    await self._stop_run(session, run_id, job_id, uncertain=uncertain)
                await session.commit()
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat

    async def expire_overdue_approvals(self, session: AsyncSession) -> int:
        from app.services.approval_service import approval_service

        return await approval_service.expire_overdue_approvals(session)

    async def run_forever(self, poll_interval_sec: float | None = None) -> None:
        await init_db()
        interval = poll_interval_sec or (get_settings().poll_interval_ms / 1000.0)
        logger.info("Engine worker %s started (poll=%.2fs)", self.worker_id, interval)
        while not self._stop.is_set():
            async with SessionLocal() as session:
                await self.expire_overdue_approvals(session)
                job = await self.claim_next_job(session)
                if job is not None:
                    await self.process_job(session, job)
                    continue
            await asyncio.sleep(interval)


async def main() -> None:
    worker = EngineWorker()
    await worker.run_forever()


if __name__ == "__main__":
    asyncio.run(main())
