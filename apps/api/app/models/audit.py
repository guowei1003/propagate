from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON, Uuid

from app.db import Base
from app.models.task import utcnow


class ToolCall(Base):
    """Mutable state record for a single tool invocation within a run step."""

    __tablename__ = "tool_calls"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("task_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    step_id: Mapped[str] = mapped_column(String(128), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    side_effect_class: Mapped[str] = mapped_column(String(32), default="read_only", nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(128), nullable=False)
    normalized_args: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    policy_version: Mapped[str] = mapped_column(String(32), default="1.0.0", nullable=False)
    matched_rule_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    risk_level: Mapped[str] = mapped_column(String(32), default="low", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AuditLog(Base):
    """Append-only immutable audit trail for tool invocations, approvals, and config changes."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_run_created", "run_id", "created_at"),
        Index("ix_audit_logs_risk_decision", "risk_level", "decision"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    step_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)  # user | agent | system
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    is_dynamic_agent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_command: Mapped[str] = mapped_column(Text, default="", nullable=False)
    args_summary: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    matched_rule_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    risk_level: Mapped[str] = mapped_column(String(32), default="low", nullable=False)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)  # auto | approved | rejected | blocked | requested
    status: Mapped[str] = mapped_column(String(32), nullable=False)  # waiting_approval | running | completed | failed | blocked
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stdout_preview: Mapped[str] = mapped_column(Text, default="", nullable=False)
    stderr_preview: Mapped[str] = mapped_column(Text, default="", nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Job(Base):
    """Durable PostgreSQL-backed job queue entry consumed by the engine worker."""

    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_status_available", "status", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    unique_key: Mapped[str] = mapped_column(String(256), unique=True, nullable=False)
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)  # run_start | resume_call | skill_index
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    owner_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    generation: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
