from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.engine.worker import EngineWorker
from app.harness.gateway import tool_gateway
from app.models.approval import Approval
from app.models.audit import Job
from app.models.run import TaskRun


async def _drain_worker(worker_id: str = "test-worker") -> None:
    worker = EngineWorker(worker_id=worker_id)
    async with SessionLocal() as session:
        job = await worker.claim_next_job(session)
        if job is not None:
            await worker.process_job(session, job)


def test_engine_worker_initializes_identity_and_lease():
    worker = EngineWorker(worker_id="engine-test-1", lease_seconds=30)
    assert worker.worker_id == "engine-test-1"
    assert worker.lease_seconds == 30


@pytest.mark.asyncio
async def test_canceled_run_is_never_resumed_by_worker(client):
    create_response = await client.post(
        "/api/v1/tasks",
        json={
            "title": "审批后取消测试",
            "goal": "调用外部 API 并检查响应",
            "constraints": ["仅允许白名单域名"],
            "deliverables": ["报告"],
            "approval_mode": "step",
        },
    )
    assert create_response.status_code == 201
    task = create_response.json()
    task_id = task["id"]
    run_id = task["latest_run"]["id"]
    run_uuid = UUID(run_id)
    assert task["latest_run"]["status"] == "queued"

    # Worker runs start_run job first so it pauses at waiting_approval
    await _drain_worker("test-worker")

    run_res = await client.get(f"/api/v1/tasks/{task_id}/runs/{run_id}")
    assert run_res.status_code == 200
    run_data = run_res.json()
    assert run_data["status"] == "waiting_approval"
    approval_id = run_data["approvals"][0]["id"]

    approve_res = await client.post(
        f"/api/v1/tasks/{task_id}/runs/{run_id}/approve",
        json={"approval_id": approval_id},
    )
    assert approve_res.status_code == 202

    cancel_res = await client.post(f"/api/v1/tasks/{task_id}/runs/{run_id}/cancel")
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "canceled"

    # Worker attempts to claim/process any job after cancel
    await _drain_worker("test-worker")

    after_res = await client.get(f"/api/v1/tasks/{task_id}/runs/{run_id}")
    assert after_res.status_code == 200
    assert after_res.json()["status"] == "canceled"

    # Repeat approve after cancel must report actual canceled state and scheduled=False
    repeat_res = await client.post(
        f"/api/v1/tasks/{task_id}/runs/{run_id}/approve",
        json={"approval_id": approval_id},
    )
    assert repeat_res.status_code == 202
    repeat_data = repeat_res.json()
    assert repeat_data["scheduled"] is False
    assert repeat_data["run_status"] == "canceled"
    assert repeat_data["job_status"] == "canceled"

    async with SessionLocal() as session:
        jobs = (await session.execute(select(Job).where(Job.run_id == run_uuid))).scalars().all()
        assert len(jobs) == 2
        by_type = {j.job_type: j.status for j in jobs}
        assert by_type["start_run"] == "completed"
        assert by_type["resume_call"] == "canceled"


@pytest.mark.asyncio
async def test_gateway_rejects_sensitive_call_without_matching_digest(client):
    create_response = await client.post(
        "/api/v1/tasks",
        json={
            "title": "摘要绑定校验测试",
            "goal": "测试工具调用摘要强校验",
            "constraints": [],
            "deliverables": [],
            "approval_mode": "step",
        },
    )
    assert create_response.status_code == 201
    task = create_response.json()
    task_uuid = UUID(task["id"])
    run_uuid = UUID(task["latest_run"]["id"])

    executed = False

    async def _boom_exec():
        nonlocal executed
        executed = True
        return {"status": "completed", "summary": "should not run"}

    async with SessionLocal() as session:
        res_no_digest = await tool_gateway.execute_call(
            session,
            task_id=task_uuid,
            run_id=run_uuid,
            step_id="step_1",
            actor_id="test_agent",
            is_dynamic_agent=False,
            tool_name="sandbox_shell",
            raw_command="rm -rf /tmp/demo_dir",
            args={"command": "rm -rf /tmp/demo_dir"},
            executor=_boom_exec,
            approved_call=True,
            approved_digest=None,
        )
        assert res_no_digest.status == "waiting_approval"
        assert executed is False

        res_wrong_digest = await tool_gateway.execute_call(
            session,
            task_id=task_uuid,
            run_id=run_uuid,
            step_id="step_1",
            actor_id="test_agent",
            is_dynamic_agent=False,
            tool_name="sandbox_shell",
            raw_command="rm -rf /tmp/demo_dir",
            args={"command": "rm -rf /tmp/demo_dir"},
            executor=_boom_exec,
            approved_call=True,
            approved_digest="0" * 64,
        )
        assert res_wrong_digest.status == "waiting_approval"
        assert executed is False
        await session.commit()


@pytest.mark.asyncio
async def test_invalid_approval_mode_returns_422_without_db_residue(client):
    res = await client.post(
        "/api/v1/tasks",
        json={
            "title": "非法审批模式测试",
            "goal": "测试输入校验",
            "constraints": [],
            "deliverables": [],
            "approval_mode": "manual",
        },
    )
    assert res.status_code == 422

    async with SessionLocal() as session:
        runs = (await session.execute(select(TaskRun))).scalars().all()
        assert len(runs) == 0


@pytest.mark.asyncio
async def test_resume_without_approval_does_not_advance_or_create_extra_approvals(client):
    create_res = await client.post(
        "/api/v1/tasks",
        json={
            "title": "未审批恢复拦截测试",
            "goal": "调用外部 API 并检查响应",
            "constraints": ["仅允许白名单域名"],
            "deliverables": ["报告"],
            "approval_mode": "step",
        },
    )
    assert create_res.status_code == 201
    task = create_res.json()
    task_id = task["id"]
    run_id = task["latest_run"]["id"]

    await _drain_worker("test-worker")

    for _ in range(5):
        resume_res = await client.post(f"/api/v1/tasks/{task_id}/runs/{run_id}/resume")
        assert resume_res.status_code == 200
        assert resume_res.json()["status"] == "waiting_approval"

    replan_res = await client.post(
        f"/api/v1/tasks/{task_id}/runs/{run_id}/replan",
        json={},
    )
    assert replan_res.status_code == 409

    run_res = await client.get(f"/api/v1/tasks/{task_id}/runs/{run_id}")
    assert run_res.status_code == 200
    approvals = run_res.json()["approvals"]
    assert len(approvals) == 1
    assert approvals[0]["status"] == "pending"


@pytest.mark.asyncio
async def test_active_approval_expiry_fails_run_and_cancels_jobs(client):
    create_res = await client.post(
        "/api/v1/tasks",
        json={
            "title": "审批主动过期测试",
            "goal": "调用外部 API 并检查响应",
            "constraints": ["仅允许白名单域名"],
            "deliverables": ["报告"],
            "approval_mode": "step",
        },
    )
    assert create_res.status_code == 201
    task = create_res.json()
    task_id = task["id"]
    run_id = task["latest_run"]["id"]
    run_uuid = UUID(run_id)

    await _drain_worker("test-worker")

    # Backdate approval expiry to simulate overdue pending approval
    async with SessionLocal() as session:
        approval = (
            await session.execute(select(Approval).where(Approval.run_id == run_uuid))
        ).scalar_one()
        approval.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        await session.commit()

    worker = EngineWorker(worker_id="expiry-worker")
    async with SessionLocal() as session:
        expired_count = await worker.expire_overdue_approvals(session)
        assert expired_count == 1

    after_res = await client.get(f"/api/v1/tasks/{task_id}/runs/{run_id}")
    assert after_res.status_code == 200
    assert after_res.json()["status"] == "failed"
    assert after_res.json()["approvals"][0]["status"] == "expired"
