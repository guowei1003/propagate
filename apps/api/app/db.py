from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()
engine: AsyncEngine = create_async_engine(settings.database_url, echo=settings.sql_echo)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_db_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


def _ensure_approval_columns(sync_conn) -> None:
    """Apply safe additive column and index migrations for pre-existing databases."""
    inspector = inspect(sync_conn)
    if not inspector.has_table("approvals"):
        return
    existing = {col["name"] for col in inspector.get_columns("approvals")}
    dialect = sync_conn.dialect.name
    if "call_id" not in existing:
        col_type = "UUID" if dialect == "postgresql" else "CHAR(32)"
        sync_conn.execute(text(f"ALTER TABLE approvals ADD COLUMN call_id {col_type}"))
    if "payload_digest" not in existing:
        sync_conn.execute(text("ALTER TABLE approvals ADD COLUMN payload_digest VARCHAR(128)"))
    if "expires_at" not in existing:
        col_type = "TIMESTAMP WITH TIME ZONE" if dialect == "postgresql" else "DATETIME"
        sync_conn.execute(text(f"ALTER TABLE approvals ADD COLUMN expires_at {col_type}"))
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("approvals")}
    if "ix_approvals_call_id" not in existing_indexes:
        sync_conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_approvals_call_id ON approvals (call_id)")
        )


def _ensure_plan_versions(sync_conn) -> None:
    inspector = inspect(sync_conn)
    if not inspector.has_table("run_steps"):
        return
    if "plan_version" not in {col["name"] for col in inspector.get_columns("run_steps")}:
        sync_conn.execute(text("ALTER TABLE run_steps ADD COLUMN plan_version INTEGER"))
    sync_conn.execute(text(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_run_plan_step ON run_steps (run_id, plan_version, step_id)"
    ))


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_approval_columns)
        await conn.run_sync(_ensure_plan_versions)
