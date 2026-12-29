from datetime import UTC, datetime, timedelta

import pytest
from app.db import SessionLocal
from app.engine.worker import EngineWorker
from app.harness.gateway import tool_gateway
from app.models.audit import Job
from app.models.run import RunStep, TaskRun
from app.models.task import Task
from app.services.run_service import run_service
from sqlalchemy import event, select, update

pytestmark = pytest.mark.asyncio
TASK = {"title": "调研任务", "goal": "调研项目结构并生成一份总结报告", "approval_mode": "step"}


async def create(client):
    task = (await client.post('/api/v1/tasks', json=TASK)).json()
    return f"/api/v1/tasks/{task['id']}/runs/{task['latest_run_id']}"


async def tick():
    worker = EngineWorker()
    async with SessionLocal() as session:
        job = await worker.claim_next_job(session)
        assert job is not None
        await worker.process_job(session, job)
    async with SessionLocal() as session:
        return (await session.scalars(select(Job).order_by(Job.created_at.desc()))).first()


@pytest.mark.parametrize(
    'resolution,expected',
    [('mark_completed', 'completed'), ('mark_failed', 'failed'), ('requeue', 'queued')],
)
async def test_reconcile(client, resolution, expected):
    path = await create(client)
    await tick()
    async with SessionLocal() as session:
        await session.execute(update(TaskRun).values(status='needs_reconciliation'))
        await session.commit()
    invalid = await client.post(path + '/reconcile', json={'resolution': 'unknown'})
    assert invalid.status_code == 422
    body = {'resolution': resolution, 'comment': 'reviewed'}
    res = await client.post(path + '/reconcile', json=body)
    assert res.status_code == 200 and res.json()['status'] == expected
    assert (await client.post(path + '/reconcile', json=body)).status_code == 409
    if resolution == 'requeue':
        assert (await tick()).status == 'completed'


async def test_replan_retains_only_current_steps_in_detail(client):
    path = await create(client)
    await tick()
    original = (await client.get(path)).json()
    await client.post(path + '/reject', json={'approval_id': original['approvals'][0]['id']})
    assert (await client.post(path + '/replan', json={})).status_code == 200
    assert (await client.post(path + '/replan', json={})).status_code == 409
    assert (await tick()).status == 'completed'
    current = (await client.get(path)).json()
    assert current['plan_version'] == original['plan_version'] + 1
    assert [s['step_id'] for s in current['steps']] == [s['step_id'] for s in original['steps']]
    assert current['status'] == 'waiting_approval'
    async with SessionLocal() as session:
        steps = (await session.scalars(select(RunStep))).all()
        assert len(steps) == 2 * len(original['steps'])


async def test_worker_retries_from_committed_state(client, monkeypatch):
    path = await create(client)

    async def fail(session, task, run):
        run.status = 'running'
        await session.flush()
        raise RuntimeError('transient planning failure')

    with monkeypatch.context() as patch:
        patch.setattr(run_service, 'start_run', fail)
        assert (await tick()).status == 'queued'
    assert (await client.get(path)).json()['status'] == 'queued'
    assert (await tick()).status == 'completed'
    assert (await client.get(path)).json()['status'] == 'waiting_approval'


async def test_enqueue_failure_rolls_back_task(client):
    def fail(*args):
        raise RuntimeError('queue unavailable')

    event.listen(Job, 'before_insert', fail)
    try:
        with pytest.raises(RuntimeError, match='queue unavailable'):
            await create(client)
    finally:
        event.remove(Job, 'before_insert', fail)
    async with SessionLocal() as session:
        assert await session.scalar(select(Task.id)) is None
        assert await session.scalar(select(TaskRun.id)) is None


async def test_stale_worker_cannot_commit_steps(client, monkeypatch):
    path = await create(client)
    original = run_service.start_run

    async def lose_lease(session, task, run):
        await original(session, task, run)
        await session.execute(update(Job).values(generation=Job.generation + 1))

    monkeypatch.setattr(run_service, 'start_run', lose_lease)
    assert (await tick()).status == 'running'
    run = (await client.get(path)).json()
    assert run['status'] == 'queued' and not run['steps']


async def test_expired_last_attempt_needs_review(client):
    path = await create(client)
    async with SessionLocal() as session:
        await session.execute(update(Job).values(
            status='running', attempts=Job.max_attempts,
            lease_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        ))
        await session.commit()
        assert await EngineWorker().claim_next_job(session) is None
    assert (await client.get(path)).json()['status'] == 'needs_reconciliation'


async def test_uncertain_write_is_not_replayed(client, monkeypatch):
    path = await create(client)
    calls = []

    async def fail_after_write():
        calls.append('attempted')
        raise TimeoutError('outcome unknown')

    async def execute(session, task, run):
        await tool_gateway.execute_call(
            session, task_id=task.id, run_id=run.id, step_id='test', actor_id='test',
            is_dynamic_agent=False, tool_name='sandbox_shell', raw_command='echo test',
            args={'command': 'echo test'}, executor=fail_after_write,
        )

    monkeypatch.setattr(run_service, 'start_run', execute)
    assert (await tick()).status == 'failed'
    assert (await client.get(path)).json()['status'] == 'needs_reconciliation'
    assert calls == ['attempted']


async def test_retry_budget_exhaustion_fails_run(client, monkeypatch):
    path = await create(client)

    async def fail(*args):
        raise RuntimeError('transient failure')

    monkeypatch.setattr(run_service, 'start_run', fail)
    for expected in ['queued', 'queued', 'failed']:
        assert (await tick()).status == expected
    assert (await client.get(path)).json()['status'] == 'failed'
