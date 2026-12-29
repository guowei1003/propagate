from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.harness.agent_factory import synthesize_missing_agents
from app.harness.compiler import compile_execution_plan
from app.harness.contracts import MissionBrief
from app.harness.gateway import tool_gateway
from app.harness.graph import GraphRuntimeHooks, HarnessGraphState, build_task_graph
from app.harness.memory import remember
from app.harness.policies import step_requires_approval
from app.harness.role_schema import enforce_least_privilege
from app.harness.selector import select_agents_for_task
from app.harness.supervisor import evaluate_step
from app.models.approval import Approval
from app.models.artifact import Artifact
from app.models.audit import AuditLog, Job
from app.models.profile import Profile
from app.models.run import RunStep, TaskRun
from sqlalchemy import update
from app.providers.base import ProviderContext
from app.providers.litellm_provider import LiteLLMProvider
from app.providers.mock import MockProvider
from app.providers.openai_responses import OpenAIResponsesProvider
from app.sandbox.docker_runner import DockerRunner
from app.sandbox.workspace import create_workspace
from app.services.approval_service import approval_service
from app.services.stream_service import stream_service
from app.tools.http_allowlist import call_allowlisted_url
from app.tools.sandbox_python import run_python_script
from app.tools.sandbox_shell import run_shell_commands
from app.tools.skill_tools import search_skill


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


_DEFAULT_AUTHORIZED_TOOLS = [
    "workspace_files",
    "workspace_read",
    "workspace_write",
    "sandbox_python",
    "sandbox_shell",
    "http_allowlist",
    "qa_playwright",
    "search_skill",
    "create_skill",
    "artifact_store",
]


class RunService:
    def __init__(self) -> None:
        self._mock = MockProvider()
        self._openai: OpenAIResponsesProvider | None = None
        self._litellm: LiteLLMProvider | None = None
        self._docker_runner = DockerRunner()

    def _provider_for(self, provider_name: str):
        if provider_name == "openai":
            if self._openai is None:
                self._openai = OpenAIResponsesProvider()
            return self._openai
        if provider_name == "litellm":
            if self._litellm is None:
                self._litellm = LiteLLMProvider()
            return self._litellm
        return self._mock

    async def get_run(self, session: AsyncSession, task_id: UUID, run_id: UUID) -> TaskRun | None:
        result = await session.execute(
            select(TaskRun)
            .options(
                selectinload(TaskRun.task),
                selectinload(TaskRun.steps),
                selectinload(TaskRun.events),
                selectinload(TaskRun.approvals),
                selectinload(TaskRun.artifacts),
            )
            .where(TaskRun.id == run_id, TaskRun.task_id == task_id)
        )
        return result.scalar_one_or_none()

    async def start_run(self, session: AsyncSession, task, run: TaskRun) -> TaskRun:
        settings = get_settings()
        profile = await self._resolve_profile(session, run.profile_id)
        provider_name = profile.model_provider if profile else "mock"
        context = ProviderContext(
            provider=provider_name,
            model=(profile.model_name if profile else settings.default_model),
            temperature=(profile.temperature if profile else 0.1),
            max_tokens=(profile.max_tokens if profile else 4000),
        )
        provider = self._provider_for(provider_name)
        workspace_path = create_workspace(str(run.id))

        run.status = "running"
        run.started_at = utcnow()
        run.completed_at = None
        run.verification_summary = None
        await stream_service.append_event(
            session,
            run.id,
            category="run",
            name="run_started",
            message="任务运行开始（LangGraph 状态机 + ToolGateway 已启动）",
            payload={"task_id": str(task.id), "workspace_path": str(workspace_path)},
        )

        holder: dict = {"mission": None, "selected_agents_raw": [], "active_step": None}

        async def intake_hook(state: HarnessGraphState) -> dict:
            mission = await provider.build_mission(
                {
                    "goal": task.goal,
                    "constraints": task.constraints,
                    "deliverables": task.deliverables,
                    "approval_mode": task.approval_mode,
                },
                context,
            )
            holder["mission"] = mission
            run.mission = mission.model_dump()
            run.memory = remember(run.memory, "mission", mission.model_dump())

            skill_lookup = search_skill(task.goal, top_k=3)
            run.memory = remember(run.memory, "skill_hits", skill_lookup)
            await stream_service.append_event(
                session,
                run.id,
                category="skills",
                name="skills_searched",
                message=skill_lookup["recommendation"],
                payload=skill_lookup,
            )
            return {"mission": mission.model_dump(), "status": "intake_complete"}

        async def select_agents_hook(state: HarnessGraphState) -> dict:
            mission: MissionBrief = holder["mission"]
            selection = select_agents_for_task(task.goal, mission.constraints, mission.deliverables)
            selected_models = list(selection.agents)
            dynamic_models = []

            if selection.uncovered_requirements:
                existing_ids = {agent.id for agent in selected_models}
                dynamic_models = await synthesize_missing_agents(
                    mission=mission,
                    uncovered_requirements=selection.uncovered_requirements,
                    existing_ids=existing_ids,
                    provider=provider,
                    context=context,
                )
                for agent in dynamic_models:
                    allowed, _ = enforce_least_privilege(agent.allowed_tools, _DEFAULT_AUTHORIZED_TOOLS)
                    agent.allowed_tools = allowed
                selected_models.extend(dynamic_models)
                if dynamic_models:
                    await stream_service.append_event(
                        session,
                        run.id,
                        category="planner",
                        name="agents_synthesized",
                        message=f"动态角色工厂已生成 {len(dynamic_models)} 个临时角色（已做最小权限裁剪）",
                        payload={"dynamic_agents": [agent.model_dump() for agent in dynamic_models]},
                    )

            run.warnings = selection.warnings
            selected_agents = [agent.model_dump() for agent in selected_models]
            holder["selected_agents_raw"] = selected_agents
            run.selected_agents = selected_agents
            await stream_service.append_event(
                session,
                run.id,
                category="planner",
                name="agents_selected",
                message="已完成任务智能体选配",
                payload={
                    "agents": selected_agents,
                    "dynamic_count": len(dynamic_models),
                    "warnings": selection.warnings,
                },
            )
            return {
                "selected_agents": selected_agents,
                "dynamic_agents": [agent.model_dump() for agent in dynamic_models],
            }

        async def compile_plan_hook(state: HarnessGraphState) -> dict:
            mission: MissionBrief = holder["mission"]
            selected_agents = holder["selected_agents_raw"]
            plan = await compile_execution_plan(mission, selected_agents, provider, context)
            run.selected_agents = [agent.model_dump() for agent in plan.selected_agents]
            version = run.plan_version + 1
            run.execution_plan = plan.model_dump()
            run.memory = remember(run.memory, "current_plan", plan.model_dump())
            await stream_service.append_event(
                session,
                run.id,
                category="planner",
                name="plan_compiled",
                message="执行计划已生成",
                payload={
                    "plan_version": version,
                    "steps": [step.model_dump() for step in plan.steps],
                    "selected_agents": run.selected_agents,
                },
            )

            for position, step in enumerate(plan.steps):
                approval_required = step_requires_approval(
                    step,
                    mission,
                    {
                        "requires_human_approval_for_high_risk": profile.requires_human_approval_for_high_risk,
                    }
                    if profile
                    else None,
                )
                run_step = RunStep(
                    plan_version=version,
                    run_id=run.id,
                    step_id=step.id,
                    position=position,
                    title=step.title,
                    kind=step.kind,
                    assigned_agent_id=step.assigned_agent_id,
                    instructions=step.instructions,
                    approval_required=approval_required,
                    max_retries=step.max_retries,
                    timeout_sec=step.timeout_sec,
                    dependencies=step.depends_on,
                    expected_artifacts=step.expected_artifacts,
                    status="pending",
                )
                session.add(run_step)
            await session.flush()
            await session.refresh(run, ["steps", "approvals", "artifacts"])
            return {"plan": plan.model_dump(), "current_step_index": 0, "status": "running"}

        async def approval_gate_hook(state: HarnessGraphState) -> dict:
            pending_step = self._next_pending_step(run)
            if pending_step is None:
                return {"pending_approval": False, "status": "completed"}
            if pending_step.approval_required:
                await self._request_step_approval(session, run, pending_step)
                return {"pending_approval": True, "status": "waiting_approval"}
            return {"pending_approval": False, "status": "running"}

        async def dispatch_step_hook(state: HarnessGraphState) -> dict:
            step = self._next_pending_step(run)
            if step is None:
                holder["active_step"] = None
                return {"pending_approval": False, "status": "completed"}
            if step.approval_required:
                await self._request_step_approval(session, run, step)
                return {"pending_approval": True, "status": "waiting_approval"}
            holder["active_step"] = step
            return {"pending_approval": False, "current_step_index": step.position, "status": "running"}

        async def execute_step_hook(state: HarnessGraphState) -> dict:
            step: RunStep | None = holder["active_step"]
            if step is None:
                return {"status": "completed"}
            payload = await self._run_step_action(
                session, run, step, profile, workspace_path, provider_name=provider_name
            )
            if payload.get("status") == "waiting_approval":
                step.status = "waiting_approval"
                run.status = "waiting_approval"
                return {"last_step_result": payload, "pending_approval": True, "status": "waiting_approval"}
            return {"last_step_result": payload, "status": "running"}

        async def verify_step_hook(state: HarnessGraphState) -> dict:
            step: RunStep | None = holder["active_step"]
            payload = state.get("last_step_result") or {}
            if step is None:
                return {"qa_passed": True}
            return {"qa_passed": payload.get("status") != "failed"}

        async def supervisor_review_hook(state: HarnessGraphState) -> dict:
            if state.get("pending_approval") or state.get("status") == "waiting_approval":
                return {"pending_approval": True, "status": "waiting_approval"}
            step: RunStep | None = holder["active_step"]
            if step is None:
                return {"status": "completed"}
            mission: MissionBrief = holder["mission"]
            payload = state.get("last_step_result") or {}
            return await self._assess_and_update_step(
                session, run, step, mission, payload, provider, context, state
            )

        async def replan_hook(state: HarnessGraphState) -> dict:
            replan_count = state.get("replan_count", 0) + 1
            feedback = list(state.get("feedback_logs") or [])
            await stream_service.append_event(
                session,
                run.id,
                category="planner",
                name="replan_triggered",
                message=f"触发第 {replan_count} 次重规划",
                payload={"replan_count": replan_count, "feedback_logs": feedback},
            )
            return {"replan_count": replan_count, "status": "failed"}

        async def finalize_hook(state: HarnessGraphState) -> dict:
            mission: MissionBrief = holder["mission"]
            await self._finalize_run(
                session,
                run,
                mission,
                provider,
                context,
                forced_status=state.get("status"),
                feedback_logs=state.get("feedback_logs"),
            )
            return {"status": run.status}

        compiled_graph = build_task_graph(
            hooks=GraphRuntimeHooks(
                intake=intake_hook,
                select_agents=select_agents_hook,
                compile_plan=compile_plan_hook,
                approval_gate=approval_gate_hook,
                dispatch_step=dispatch_step_hook,
                execute_step=execute_step_hook,
                verify_step=verify_step_hook,
                supervisor_review=supervisor_review_hook,
                replan=replan_hook,
                finalize=finalize_hook,
            )
        )

        initial_state: HarnessGraphState = {
            "task_id": str(task.id),
            "run_id": str(run.id),
            "user_goal": task.goal,
            "workspace_path": str(workspace_path),
            "artifacts": {},
            "feedback_logs": [],
            "qa_passed": False,
            "audit_passed": False,
            "retry_count": 0,
            "max_retries": settings.max_step_retries,
            "replan_count": 0,
            "max_replans": settings.max_run_replans,
            "pending_approval": False,
            "status": "running",
        }

        await compiled_graph.ainvoke(initial_state)
        await session.flush()
        return run

    @staticmethod
    def _next_pending_step(run: TaskRun) -> RunStep | None:
        for step in sorted(run.active_steps, key=lambda item: item.position):
            if step.status == "pending":
                return step
        return None

    async def _request_step_approval(self, session: AsyncSession, run: TaskRun, step: RunStep) -> None:
        # Enforce invariant: at most ONE pending approval per run
        if any(a.status == "pending" for a in run.approvals):
            run.status = "waiting_approval"
            return
        await approval_service.request_approval(
            session,
            run.id,
            step.step_id,
            f"步骤 {step.title} 需要人工审批后继续",
        )
        step.status = "waiting_approval"
        run.status = "waiting_approval"
        await stream_service.append_event(
            session,
            run.id,
            category="approval",
            name="approval_requested",
            message=f"{step.title} 等待审批",
            payload={"step_id": step.step_id},
        )

    async def _resolve_profile(self, session: AsyncSession, profile_id) -> Profile | None:
        if profile_id is None:
            return None
        return await session.get(Profile, profile_id)

    async def _run_step_action(
        self,
        session: AsyncSession,
        run: TaskRun,
        step: RunStep,
        profile,
        workspace_path,
        *,
        provider_name: str = "mock",
        approved_call: bool = False,
        approved_call_id: UUID | None = None,
        approved_digest: str | None = None,
    ) -> dict:
        step.status = "running"
        step.attempts += 1
        await stream_service.append_event(
            session,
            run.id,
            category="step",
            name="step_started",
            message=f"开始执行步骤 {step.title}",
            payload={"step_id": step.step_id, "kind": step.kind, "attempt": step.attempts},
        )

        is_dynamic = step.assigned_agent_id.startswith("dyn_")
        assigned_spec = next(
            (
                a
                for a in (run.selected_agents or [])
                if a.get("agent_id") == step.assigned_agent_id or a.get("id") == step.assigned_agent_id
            ),
            None,
        )
        allowed_tools = (
            list(assigned_spec.get("allowed_tools"))
            if isinstance(assigned_spec, dict) and isinstance(assigned_spec.get("allowed_tools"), list)
            else None
        )

        if step.kind == "sandbox_python":
            script = (
                "print('propagate mock python step')"
                if provider_name == "mock"
                else (step.instructions or "")
            )
            gateway_result = await tool_gateway.execute_call(
                session,
                task_id=run.task_id,
                run_id=run.id,
                step_id=step.step_id,
                actor_id=step.assigned_agent_id,
                is_dynamic_agent=is_dynamic,
                tool_name="sandbox_python",
                raw_command=script,
                args={"script": script, "timeout_sec": step.timeout_sec},
                executor=lambda: run_python_script(str(run.id), script, step.timeout_sec),
                allowed_tools=allowed_tools,
                approved_call=approved_call,
                approved_call_id=approved_call_id,
                approved_digest=approved_digest,
            )
            payload = gateway_result.payload
        elif step.kind == "sandbox_shell":
            command = (
                "echo propagate mock shell step"
                if provider_name == "mock"
                else (step.instructions or "")
            )
            gateway_result = await tool_gateway.execute_call(
                session,
                task_id=run.task_id,
                run_id=run.id,
                step_id=step.step_id,
                actor_id=step.assigned_agent_id,
                is_dynamic_agent=is_dynamic,
                tool_name="sandbox_shell",
                raw_command=command,
                args={"command": command, "timeout_sec": step.timeout_sec},
                executor=lambda: run_shell_commands(str(run.id), command, step.timeout_sec),
                allowed_tools=allowed_tools,
                approved_call=approved_call,
                approved_call_id=approved_call_id,
                approved_digest=approved_digest,
            )
            payload = gateway_result.payload
        elif step.kind == "qa_playwright":
            gateway_result = await tool_gateway.execute_call(
                session,
                task_id=run.task_id,
                run_id=run.id,
                step_id=step.step_id,
                actor_id=step.assigned_agent_id,
                is_dynamic_agent=is_dynamic,
                tool_name="qa_playwright",
                raw_command="playwright qa_check.py",
                args={"workspace": str(workspace_path), "timeout_sec": step.timeout_sec},
                executor=lambda: self._docker_runner.run_qa_check(
                    workspace=workspace_path,
                    timeout_sec=step.timeout_sec,
                ),
                allowed_tools=allowed_tools,
                approved_call=approved_call,
                approved_call_id=approved_call_id,
                approved_digest=approved_digest,
            )
            payload = gateway_result.payload
        elif step.kind == "http":
            allowed_domains = profile.http_allowlist_domains if profile else []
            allowed_methods = profile.http_allowlist_methods if profile else ["GET", "POST"]
            target_url = f"https://{allowed_domains[0]}" if allowed_domains else "https://example.com"
            method = allowed_methods[0] if allowed_methods else "GET"
            gateway_result = await tool_gateway.execute_call(
                session,
                task_id=run.task_id,
                run_id=run.id,
                step_id=step.step_id,
                actor_id=step.assigned_agent_id,
                is_dynamic_agent=is_dynamic,
                tool_name="http_allowlist",
                raw_command=f"{method} {target_url}",
                args={"url": target_url, "method": method},
                executor=lambda: call_allowlisted_url(
                    target_url,
                    method,
                    allowed_domains=allowed_domains,
                    allowed_methods=allowed_methods,
                ),
                allowed_tools=allowed_tools,
                approved_call=approved_call,
                approved_call_id=approved_call_id,
                approved_digest=approved_digest,
            )
            payload = gateway_result.payload
        else:
            payload = {
                "status": "completed",
                "summary": f"{step.kind} step completed",
                "artifacts": [],
            }

        payload["attempts"] = step.attempts
        step.result = payload
        await self._record_artifacts(session, run.id, step.step_id, payload)
        return payload

    async def _assess_and_update_step(
        self,
        session: AsyncSession,
        run: TaskRun,
        step: RunStep,
        mission: MissionBrief,
        payload: dict,
        provider,
        context: ProviderContext,
        state: HarnessGraphState,
    ) -> dict:
        assessment = await evaluate_step(
            mission,
            {
                "step_id": step.step_id,
                "max_retries": step.max_retries,
                "approval_required": step.approval_required,
            },
            payload,
            provider,
            context,
        )

        feedback_logs = list(state.get("feedback_logs") or [])
        retry_count = state.get("retry_count", 0)
        next_status = "running"

        if assessment.status == "advance":
            step.status = "completed"
        elif assessment.status == "retry" and step.attempts <= step.max_retries:
            step.status = "pending"
            retry_count += 1
            feedback_logs.append(f"[{step.step_id}] 第 {step.attempts} 次失败，重试原因：{assessment.reason}")
            next_status = "retry"
        elif assessment.status == "replan":
            step.status = "failed"
            run.status = "needs_replan"
            feedback_logs.append(f"[{step.step_id}] 触发重规划：{assessment.reason}")
            next_status = "needs_replan"
        else:
            step.status = "failed"
            run.status = "failed"
            feedback_logs.append(f"[{step.step_id}] 熔断终止：{assessment.reason}")
            next_status = "failed"

        await stream_service.append_event(
            session,
            run.id,
            category="step",
            name="step_finished",
            message=f"步骤 {step.title} 执行结束",
            payload={
                "step_id": step.step_id,
                "result": payload,
                "assessment": assessment.model_dump(),
            },
        )
        return {
            "status": next_status,
            "retry_count": retry_count,
            "feedback_logs": feedback_logs,
            "last_assessment": assessment.model_dump(),
        }

    async def _execute_pending_steps(
        self,
        session,
        run,
        mission,
        provider,
        context,
        profile,
        *,
        target_approval_id: UUID | None = None,
        target_step_id: str | None = None,
        target_call_id: UUID | None = None,
        target_digest: str | None = None,
    ):
        workspace_path = create_workspace(str(run.id))
        feedback_logs: list[str] = []
        while True:
            if run.status in {"canceled", "completed", "failed"}:
                break
            step = self._next_pending_step(run)
            if step is None:
                break
            if step.approval_required:
                await self._request_step_approval(session, run, step)
                break
            use_target = (
                target_step_id is not None
                and step.step_id == target_step_id
                and target_call_id is not None
                and target_digest is not None
            )
            if use_target:
                approved_call = True
                approved_call_id = target_call_id
                approved_digest = target_digest
            else:
                approved_call = False
                approved_call_id = None
                approved_digest = None
            payload = await self._run_step_action(
                session,
                run,
                step,
                profile,
                workspace_path,
                provider_name=context.provider,
                approved_call=approved_call,
                approved_call_id=approved_call_id,
                approved_digest=approved_digest,
            )
            if payload.get("status") == "waiting_approval":
                step.status = "waiting_approval"
                run.status = "waiting_approval"
                break
            outcome = await self._assess_and_update_step(
                session,
                run,
                step,
                mission,
                payload,
                provider,
                context,
                {"feedback_logs": feedback_logs, "retry_count": 0},
            )
            feedback_logs = outcome["feedback_logs"]
            if outcome["status"] in {"failed", "needs_replan"}:
                break

        if run.status not in {"canceled", "failed", "waiting_approval"} and all(
            step.status in {"completed", "skipped"} for step in run.active_steps
        ):
            await self._finalize_run(session, run, mission, provider, context, feedback_logs=feedback_logs)

    async def _finalize_run(
        self,
        session,
        run: TaskRun,
        mission: MissionBrief,
        provider,
        context: ProviderContext,
        forced_status: str | None = None,
        feedback_logs: list[str] | None = None,
    ):
        failed_steps = [step for step in run.active_steps if step.status == "failed"]
        has_failure = bool(failed_steps) or forced_status in {"failed", "canceled", "halted"}
        verification = await provider.verify(
            mission,
            None,
            {
                "status": "failed" if has_failure else "completed",
                "summary": (
                    "; ".join(feedback_logs)
                    if has_failure and feedback_logs
                    else "run completed"
                ),
                "artifacts": [artifact.name for artifact in run.artifacts],
            },
            context,
        )
        run.verification_summary = verification.model_dump()
        if forced_status == "canceled" or run.status == "canceled":
            run.status = "canceled"
        else:
            run.status = "completed" if (verification.passed and not has_failure) else "failed"
        run.completed_at = utcnow()
        await stream_service.append_event(
            session,
            run.id,
            category="run",
            name="run_finished",
            message="任务运行结束" if run.status == "completed" else "任务已触发失败/熔断，等待人工诊断",
            payload={
                "status": run.status,
                "verification": verification.model_dump(),
                "feedback_logs": feedback_logs or [],
            },
        )

    async def _record_artifacts(self, session: AsyncSession, run_id, step_id: str, result: dict) -> None:
        import hashlib

        artifact_names = result.get("artifacts", [])
        workspace_path = create_workspace(str(run_id))
        for name in artifact_names:
            file_path = workspace_path / name
            exists = file_path.exists() and file_path.is_file()
            if exists:
                digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
                details = {"source": "tool_gateway", "call_id": result.get("call_id")}
            else:
                digest = ""
                details = {
                    "source": "tool_gateway",
                    "call_id": result.get("call_id"),
                    "missing": True,
                }
            artifact = Artifact(
                run_id=run_id,
                step_id=step_id,
                name=name,
                artifact_type="generated",
                mime_type="text/plain",
                storage_path=f"{run_id}/{name}",
                sha256=digest,
                details=details,
            )
            session.add(artifact)

    async def resume_run(
        self,
        session: AsyncSession,
        task_id: UUID,
        run_id: UUID,
        *,
        target_approval_id: UUID | None = None,
        target_step_id: str | None = None,
        target_call_id: UUID | None = None,
        target_digest: str | None = None,
    ) -> TaskRun:
        run = await self.get_run(session, task_id, run_id)
        if run is None:
            raise ValueError("run not found")
        # Never resume terminal runs (prevents canceled jobs from resurrecting a run)
        if run.status in {"canceled", "completed", "failed"}:
            await stream_service.append_event(
                session,
                run.id,
                category="run",
                name="resume_ignored_terminal",
                message=f"运行已处于终态 {run.status}，拒绝恢复执行",
                payload={"status": run.status},
            )
            return run
        # Never resume while any approval is still pending
        if any(a.status == "pending" for a in run.approvals):
            run.status = "waiting_approval"
            return run
        unblocked_any = False
        for approval in run.approvals:
            if approval.status != "approved":
                continue
            if target_approval_id is not None and approval.id != target_approval_id:
                continue
            for step in run.active_steps:
                if step.step_id == approval.step_id and step.status == "waiting_approval":
                    step.status = "pending"
                    step.approval_required = False
                    unblocked_any = True
        if run.status == "waiting_approval" and not unblocked_any:
            return run
        run.status = "running"
        profile = await self._resolve_profile(session, run.profile_id)
        provider_name = profile.model_provider if profile else "mock"
        context = ProviderContext(
            provider=provider_name,
            model=(profile.model_name if profile else "gpt-4.1-mini"),
            temperature=(profile.temperature if profile else 0.1),
            max_tokens=(profile.max_tokens if profile else 4000),
        )
        provider = self._provider_for(provider_name)

        await self._execute_pending_steps(
            session,
            run,
            MissionBrief.model_validate(run.mission),
            provider,
            context,
            profile,
            target_approval_id=target_approval_id,
            target_step_id=target_step_id,
            target_call_id=target_call_id,
            target_digest=target_digest,
        )
        await session.flush()
        return run

    async def cancel_run(self, session: AsyncSession, task_id: UUID, run_id: UUID) -> TaskRun:
        run = await self.get_run(session, task_id, run_id)
        if run is None:
            raise ValueError("run not found")
        now = utcnow()
        run.status = "canceled"
        run.canceled_at = now

        # Invalidate pending approvals and queued/running jobs in the same transaction
        await session.execute(
            update(Approval)
            .where(Approval.run_id == run.id, Approval.status == "pending")
            .values(status="canceled", resolved_at=now)
        )
        await session.execute(
            update(Job)
            .where(Job.run_id == run.id, Job.status.in_(["queued", "running"]))
            .values(status="canceled", lease_expires_at=None, last_error="run canceled")
        )
        session.add(
            AuditLog(
                task_id=task_id,
                run_id=run_id,
                actor_type="user",
                actor_id="local-operator",
                tool_name="run_lifecycle",
                raw_command=f"cancel:{run_id}",
                risk_level="medium",
                decision="auto",
                status="canceled",
            )
        )
        await stream_service.append_event(
            session,
            run.id,
            category="run",
            name="run_canceled",
            message="任务运行已取消，待审批项与未执行作业已同步失效",
            payload={},
        )
        await session.commit()
        return run


run_service = RunService()
