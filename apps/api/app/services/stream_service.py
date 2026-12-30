from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event import RunEvent


class StreamService:
    async def append_event(
        self,
        session: AsyncSession,
        run_id,
        *,
        category: str,
        name: str,
        message: str,
        payload: dict,
        max_retries: int = 5,
    ) -> RunEvent:
        last_error: IntegrityError | None = None
        for _ in range(max_retries):
            result = await session.execute(
                select(func.max(RunEvent.sequence)).where(RunEvent.run_id == run_id)
            )
            next_sequence = (result.scalar_one_or_none() or 0) + 1
            event = RunEvent(
                run_id=run_id,
                sequence=next_sequence,
                category=category,
                name=name,
                message=message,
                payload=payload,
            )
            try:
                async with session.begin_nested():
                    session.add(event)
                    await session.flush()
                return event
            except IntegrityError as exc:
                last_error = exc
        raise RuntimeError(f"failed to allocate unique event sequence for run {run_id}") from last_error

    async def list_events(self, session: AsyncSession, run_id):
        result = await session.execute(
            select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.sequence.asc())
        )
        return list(result.scalars().all())

    async def list_events_after(
        self,
        session: AsyncSession,
        run_id,
        after_sequence: int = 0,
        limit: int = 200,
    ):
        result = await session.execute(
            select(RunEvent)
            .where(RunEvent.run_id == run_id, RunEvent.sequence > after_sequence)
            .order_by(RunEvent.sequence.asc())
            .limit(limit)
        )
        return list(result.scalars().all())


stream_service = StreamService()
