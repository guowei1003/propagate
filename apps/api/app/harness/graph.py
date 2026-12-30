from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph


class HarnessGraphState(TypedDict, total=False):
    task_id: str
    run_id: str
    user_goal: str
    workspace_path: str
    mission: dict[str, Any]
    selected_agents: list[dict[str, Any]]
    dynamic_agents: list[dict[str, Any]]
    plan: dict[str, Any]
    steps: list[dict[str, Any]]
    current_step_index: int
    artifacts: dict[str, str]
    feedback_logs: list[str]
    qa_passed: bool
    audit_passed: bool
    retry_count: int
    max_retries: int
    replan_count: int
    max_replans: int
    pending_approval: bool
    last_step_result: dict[str, Any]
    last_assessment: dict[str, Any]
    status: str
    error: str


NodeCallback = Callable[[HarnessGraphState], Awaitable[dict[str, Any]]]


@dataclass
class GraphRuntimeHooks:
    intake: NodeCallback | None = None
    select_agents: NodeCallback | None = None
    compile_plan: NodeCallback | None = None
    approval_gate: NodeCallback | None = None
    dispatch_step: NodeCallback | None = None
    execute_step: NodeCallback | None = None
    verify_step: NodeCallback | None = None
    supervisor_review: NodeCallback | None = None
    replan: NodeCallback | None = None
    finalize: NodeCallback | None = None


def _wrap(callback: NodeCallback | None, default_fn: Callable[[HarnessGraphState], dict[str, Any]]):
    async def _node(state: HarnessGraphState) -> dict[str, Any]:
        if callback is not None:
            return await callback(state)
        return default_fn(state)

    return _node


def build_task_graph(
    hooks: GraphRuntimeHooks | None = None,
    checkpointer: Any = None,
):
    hooks = hooks or GraphRuntimeHooks()
    graph = StateGraph(HarnessGraphState)

    graph.add_node(
        "intake_node",
        _wrap(hooks.intake, lambda state: {"status": state.get("status", "intake_complete")}),
    )
    graph.add_node(
        "agent_selection_node",
        _wrap(hooks.select_agents, lambda state: state),
    )
    graph.add_node(
        "plan_compile_node",
        _wrap(hooks.compile_plan, lambda state: state),
    )
    graph.add_node(
        "approval_gate_node",
        _wrap(hooks.approval_gate, lambda state: state),
    )
    graph.add_node(
        "step_dispatch_node",
        _wrap(hooks.dispatch_step, lambda state: state),
    )
    graph.add_node(
        "step_execute_node",
        _wrap(hooks.execute_step, lambda state: state),
    )
    graph.add_node(
        "step_verify_node",
        _wrap(hooks.verify_step, lambda state: state),
    )
    graph.add_node(
        "supervisor_review_node",
        _wrap(hooks.supervisor_review, lambda state: state),
    )
    graph.add_node(
        "replan_node",
        _wrap(hooks.replan, lambda state: state),
    )
    graph.add_node(
        "finalize_node",
        _wrap(hooks.finalize, lambda state: {"status": state.get("status") or "completed"}),
    )

    graph.add_edge(START, "intake_node")
    graph.add_edge("intake_node", "agent_selection_node")
    graph.add_edge("agent_selection_node", "plan_compile_node")
    graph.add_edge("plan_compile_node", "approval_gate_node")

    def route_after_approval(state: HarnessGraphState) -> str:
        if state.get("pending_approval") or state.get("status") == "waiting_approval":
            return END
        if state.get("status") in {"completed", "failed", "canceled"}:
            return "finalize_node"
        return "step_dispatch_node"

    graph.add_conditional_edges(
        "approval_gate_node",
        route_after_approval,
        {
            END: END,
            "finalize_node": "finalize_node",
            "step_dispatch_node": "step_dispatch_node",
        },
    )

    def route_after_dispatch(state: HarnessGraphState) -> str:
        if state.get("pending_approval") or state.get("status") == "waiting_approval":
            return END
        if state.get("status") in {"completed", "failed", "canceled"}:
            return "finalize_node"
        return "step_execute_node"

    graph.add_conditional_edges(
        "step_dispatch_node",
        route_after_dispatch,
        {
            END: END,
            "finalize_node": "finalize_node",
            "step_execute_node": "step_execute_node",
        },
    )

    graph.add_edge("step_execute_node", "step_verify_node")
    graph.add_edge("step_verify_node", "supervisor_review_node")
    graph.add_edge("replan_node", "approval_gate_node")

    def route_after_supervisor(state: HarnessGraphState) -> str:
        status = state.get("status")
        if status == "retry":
            if state.get("retry_count", 0) < state.get("max_retries", 2):
                return "step_execute_node"
            return "finalize_node"
        if status == "needs_replan":
            if state.get("replan_count", 0) < state.get("max_replans", 3):
                return "replan_node"
            return "finalize_node"
        if status in {"completed", "failed", "canceled", "halted"}:
            return "finalize_node"
        if state.get("pending_approval") or status == "waiting_approval":
            return END
        return "step_dispatch_node"

    graph.add_conditional_edges(
        "supervisor_review_node",
        route_after_supervisor,
        {
            "step_execute_node": "step_execute_node",
            "replan_node": "replan_node",
            "finalize_node": "finalize_node",
            "step_dispatch_node": "step_dispatch_node",
            END: END,
        },
    )
    graph.add_edge("finalize_node", END)
    return graph.compile(checkpointer=checkpointer)
