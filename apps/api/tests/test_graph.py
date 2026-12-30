import pytest

from app.harness.graph import GraphRuntimeHooks, build_task_graph


@pytest.mark.asyncio
async def test_graph_retries_then_completes():
    attempts = {"count": 0}

    async def execute_step(state):
        attempts["count"] += 1
        ok = attempts["count"] >= 2
        return {"last_step_result": {"status": "completed" if ok else "failed"}}

    async def supervisor_review(state):
        if state["last_step_result"]["status"] == "failed":
            return {"status": "retry", "retry_count": state.get("retry_count", 0) + 1}
        return {"status": "completed"}

    graph = build_task_graph(
        hooks=GraphRuntimeHooks(
            execute_step=execute_step,
            supervisor_review=supervisor_review,
        )
    )
    final_state = await graph.ainvoke({"retry_count": 0, "max_retries": 3, "status": "running"})
    assert attempts["count"] == 2
    assert final_state["status"] == "completed"


@pytest.mark.asyncio
async def test_graph_circuit_breaker_stops_infinite_retries():
    attempts = {"count": 0}

    async def execute_step(state):
        attempts["count"] += 1
        return {"last_step_result": {"status": "failed"}}

    async def supervisor_review(state):
        return {"status": "retry", "retry_count": state.get("retry_count", 0) + 1}

    graph = build_task_graph(
        hooks=GraphRuntimeHooks(
            execute_step=execute_step,
            supervisor_review=supervisor_review,
        )
    )
    final_state = await graph.ainvoke({"retry_count": 0, "max_retries": 2, "status": "running"})
    assert attempts["count"] == 2
    assert final_state["retry_count"] == 2


@pytest.mark.asyncio
async def test_graph_pauses_at_approval_gate():
    executed = {"called": False}

    async def approval_gate(state):
        return {"pending_approval": True, "status": "waiting_approval"}

    async def execute_step(state):
        executed["called"] = True
        return {}

    graph = build_task_graph(
        hooks=GraphRuntimeHooks(
            approval_gate=approval_gate,
            execute_step=execute_step,
        )
    )
    final_state = await graph.ainvoke({"status": "running"})
    assert final_state["status"] == "waiting_approval"
    assert executed["called"] is False
