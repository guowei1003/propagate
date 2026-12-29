import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.engine.worker import EngineWorker
from app.models.audit import Job


@pytest.mark.asyncio
async def test_task_creation_and_run_detail(client):
    create_response = await client.post(
        "/api/v1/tasks",
        json={
            "title": "调研并输出总结",
            "goal": "调研项目结构并生成一份总结报告",
            "constraints": ["不要访问未授权域名"],
            "deliverables": ["总结报告", "执行日志"],
            "approval_mode": "high_risk",
        },
    )
    assert create_response.status_code == 201
    task_payload = create_response.json()
    assert task_payload["latest_run_id"] is not None
    assert task_payload["latest_run"]["status"] == "queued"

    run_id = task_payload["latest_run"]["id"]

    # Control plane must enqueue a durable start_run Job rather than executing inline
    async with SessionLocal() as session:
        jobs = (await session.execute(select(Job))).scalars().all()
        assert len(jobs) == 1
        assert jobs[0].job_type == "start_run"
        assert jobs[0].status == "queued"

    # EngineWorker executes the queued start_run Job
    worker = EngineWorker(worker_id="test-task-api-worker")
    async with SessionLocal() as session:
        job = await worker.claim_next_job(session)
        assert job is not None
        await worker.process_job(session, job)

    run_response = await client.get(f"/api/v1/tasks/{task_payload['id']}/runs/{run_id}")
    assert run_response.status_code == 200
    run_payload = run_response.json()
    assert run_payload["mission"] is not None
    assert len(run_payload["steps"]) >= 3
