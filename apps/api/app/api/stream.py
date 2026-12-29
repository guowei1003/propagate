from __future__ import annotations

import asyncio
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app.db import SessionLocal, get_db_session
from app.services.run_service import run_service
from app.services.stream_service import stream_service


router = APIRouter(tags=["stream"])


@router.get("/tasks/{task_id}/runs/{run_id}/events")
async def get_run_events(
    task_id: UUID,
    run_id: UUID,
    after_sequence: int = 0,
    limit: int = 200,
    session: AsyncSession = Depends(get_db_session),
):
    run = await run_service.get_run(session, task_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    if after_sequence > 0:
        events = await stream_service.list_events_after(session, run.id, after_sequence, limit=limit)
    else:
        events = await stream_service.list_events(session, run.id)
    return [
        {
            "id": item.id,
            "run_id": item.run_id,
            "sequence": item.sequence,
            "category": item.category,
            "name": item.name,
            "message": item.message,
            "payload": item.payload,
            "created_at": item.created_at.isoformat(),
        }
        for item in events
    ]


@router.get("/tasks/{task_id}/runs/{run_id}/stream")
async def stream_run_events(
    task_id: UUID,
    run_id: UUID,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    session: AsyncSession = Depends(get_db_session),
):
    run = await run_service.get_run(session, task_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")

    try:
        initial_cursor = int(last_event_id) if last_event_id is not None else 0
    except ValueError:
        initial_cursor = 0

    async def event_generator():
        cursor = initial_cursor
        while True:
            async with SessionLocal() as poll_session:
                latest_run = await run_service.get_run(poll_session, task_id, run_id)
                events = await stream_service.list_events_after(poll_session, run.id, after_sequence=cursor)
            for event in events:
                cursor = event.sequence
                yield {
                    "id": str(event.sequence),
                    "event": event.name,
                    "data": {
                        "sequence": event.sequence,
                        "category": event.category,
                        "message": event.message,
                        "payload": event.payload,
                    },
                }
            if latest_run and latest_run.status in {"completed", "failed", "canceled", "needs_reconciliation"} and not events:
                break
            await asyncio.sleep(0.5)

    return EventSourceResponse(event_generator())
