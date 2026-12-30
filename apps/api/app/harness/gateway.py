from __future__ import annotations

import hashlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.harness.hooks import (
    POLICY_VERSION,
    HookDecision,
    compute_payload_digest,
    evaluate_pre_tool_use,
    redact_sensitive_text,
)
from app.models.approval import Approval
from app.models.audit import AuditLog, ToolCall
from app.services.approval_service import approval_service


ExecutorFn = Callable[[], Awaitable[dict[str, Any]]]


@dataclass
class GatewayResult:
    status: str  # "completed" | "failed" | "waiting_approval" | "blocked"
    call_id: UUID
    payload: dict[str, Any]
    decision: HookDecision
    approval: Approval | None = None


def compute_content_sha256(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8", errors="replace")).hexdigest()


class ToolGateway:
    """Single governed entry point for every tool invocation (PreToolUse -> Execute -> PostToolUse)."""

    async def execute_call(
        self,
        session: AsyncSession,
        *,
        task_id: UUID,
        run_id: UUID,
        step_id: str,
        actor_id: str,
        is_dynamic_agent: bool,
        tool_name: str,
        raw_command: str,
        args: dict[str, Any],
        executor: ExecutorFn,
        allowed_tools: list[str] | None = None,
        approved_call: bool = False,
        approved_call_id: UUID | None = None,
        approved_digest: str | None = None,
        revoked_role: bool = False,
        revoked_skill: bool = False,
    ) -> GatewayResult:
        digest = compute_payload_digest(tool_name, args)
        decision = evaluate_pre_tool_use(
            tool_name=tool_name,
            raw_command=raw_command,
            allowed_tools=allowed_tools,
            revoked_role=revoked_role,
            revoked_skill=revoked_skill,
        )

        # Verify approval binding: sensitive calls REQUIRE an exact matching payload_digest
        approval_valid = bool(
            approved_call and approved_digest is not None and approved_digest == digest
        )

        # Reuse existing ToolCall when resuming an approved invocation and verify full ownership
        call: ToolCall | None = None
        if approval_valid and approved_call_id is not None:
            candidate = await session.get(ToolCall, approved_call_id)
            if (
                candidate is not None
                and candidate.task_id == task_id
                and candidate.run_id == run_id
                and candidate.step_id == step_id
                and candidate.payload_digest == digest
            ):
                call = candidate
                if call.status == "completed" and call.result is not None:
                    return GatewayResult(
                        status="completed",
                        call_id=call.id,
                        payload=dict(call.result),
                        decision=decision,
                    )
            else:
                # Ownership or digest mismatch: refuse to reuse and force re-approval
                approval_valid = False

        if call is None:
            call = ToolCall(
                task_id=task_id,
                run_id=run_id,
                step_id=step_id,
                tool_name=tool_name,
                side_effect_class=decision.side_effect_class,
                payload_digest=digest,
                normalized_args={"command": decision.redacted_command, **args},
                policy_version=POLICY_VERSION,
                matched_rule_id=decision.matched_rule_id,
                risk_level=decision.risk_level,
                status="pending",
            )
            session.add(call)
            await session.flush()

        # 1. Hard block (unauthorized tool, revoked role/skill, network_exec, etc.)
        if decision.action == "block":
            call.status = "blocked"
            call.result = {"status": "blocked", "summary": decision.reason}
            session.add(
                AuditLog(
                    task_id=task_id,
                    run_id=run_id,
                    step_id=step_id,
                    call_id=call.id,
                    actor_type="agent",
                    actor_id=actor_id,
                    is_dynamic_agent=is_dynamic_agent,
                    tool_name=tool_name,
                    raw_command=decision.redacted_command,
                    args_summary={"payload_digest": digest},
                    matched_rule_id=decision.matched_rule_id,
                    risk_level=decision.risk_level,
                    decision="blocked",
                    status="blocked",
                    stderr_preview=decision.reason,
                )
            )
            await session.flush()
            return GatewayResult(
                status="blocked",
                call_id=call.id,
                payload={
                    "status": "failed",
                    "summary": decision.reason,
                    "blocked": True,
                    "matched_rule_id": decision.matched_rule_id,
                    "artifacts": [],
                },
                decision=decision,
            )

        # 2. Sensitive command requires human confirmation bound to this call_id + digest
        if decision.action == "require_approval" and not approval_valid:
            reason_prefix = (
                "审批后调用参数已变更，需要重新确认"
                if (approved_call and approved_digest is not None and approved_digest != digest)
                else f"敏感操作需要确认（{decision.matched_rule_id}）"
            )
            approval = await approval_service.request_approval(
                session,
                run_id,
                step_id,
                f"{reason_prefix}：{decision.redacted_command}",
                call_id=call.id,
                payload_digest=digest,
            )
            call.status = "waiting_approval"
            session.add(
                AuditLog(
                    task_id=task_id,
                    run_id=run_id,
                    step_id=step_id,
                    call_id=call.id,
                    actor_type="agent",
                    actor_id=actor_id,
                    is_dynamic_agent=is_dynamic_agent,
                    tool_name=tool_name,
                    raw_command=decision.redacted_command,
                    args_summary={"payload_digest": digest},
                    matched_rule_id=decision.matched_rule_id,
                    risk_level=decision.risk_level,
                    approval_id=approval.id,
                    decision="requested",
                    status="waiting_approval",
                )
            )
            await session.flush()
            return GatewayResult(
                status="waiting_approval",
                call_id=call.id,
                payload={
                    "status": "waiting_approval",
                    "summary": decision.reason,
                    "matched_rule_id": decision.matched_rule_id,
                    "call_id": str(call.id),
                    "payload_digest": digest,
                    "artifacts": [],
                },
                decision=decision,
                approval=approval,
            )

        # 3. Allowed (or valid digest-matched approval) -> execute and record PostToolUse audit
        call.status = "running"
        session.add(
            AuditLog(
                task_id=task_id,
                run_id=run_id,
                step_id=step_id,
                call_id=call.id,
                actor_type="agent",
                actor_id=actor_id,
                is_dynamic_agent=is_dynamic_agent,
                tool_name=tool_name,
                raw_command=decision.redacted_command,
                args_summary={"payload_digest": digest},
                matched_rule_id=decision.matched_rule_id,
                risk_level=decision.risk_level,
                decision="approved" if approval_valid else "auto",
                status="running",
            )
        )
        await session.flush()

        started = time.monotonic()
        try:
            if decision.side_effect_class == "non_idempotent_write":
                # Survive a session rollback so the worker won't replay uncertain effects.
                session.info["external_write_started"] = True
            raw_result = await executor()
        except Exception as exc:
            if decision.side_effect_class == "non_idempotent_write":
                # A timeout/transport error does not prove that the write failed.
                raise
            duration_ms = int((time.monotonic() - started) * 1000)
            err_text = redact_sensitive_text(str(exc))
            call.status = "failed"
            call.result = {"status": "failed", "summary": err_text}
            session.add(
                AuditLog(
                    task_id=task_id,
                    run_id=run_id,
                    step_id=step_id,
                    call_id=call.id,
                    actor_type="agent",
                    actor_id=actor_id,
                    is_dynamic_agent=is_dynamic_agent,
                    tool_name=tool_name,
                    raw_command=decision.redacted_command,
                    args_summary={"payload_digest": digest},
                    matched_rule_id=decision.matched_rule_id,
                    risk_level=decision.risk_level,
                    decision="approved" if approval_valid else "auto",
                    status="failed",
                    stderr_preview=err_text,
                    duration_ms=duration_ms,
                )
            )
            await session.flush()
            return GatewayResult(
                status="failed",
                call_id=call.id,
                payload={"status": "failed", "summary": err_text, "artifacts": []},
                decision=decision,
            )

        duration_ms = int((time.monotonic() - started) * 1000)
        payload = dict(raw_result.payload) if hasattr(raw_result, "payload") else dict(raw_result)
        final_status = str(getattr(raw_result, "status", payload.get("status", "completed")))
        summary = str(getattr(raw_result, "summary", payload.get("summary", final_status)))
        stdout_text = redact_sensitive_text(str(payload.get("stdout", "")))
        stderr_text = redact_sensitive_text(str(payload.get("stderr", "")))
        exit_code = payload.get("exit_code")

        payload["status"] = final_status
        payload["summary"] = summary
        payload["artifacts"] = list(getattr(raw_result, "artifacts", payload.get("artifacts", [])))
        payload["call_id"] = str(call.id)
        payload["payload_digest"] = digest

        call.status = "completed" if final_status == "completed" else "failed"
        call.result = payload

        session.add(
            AuditLog(
                task_id=task_id,
                run_id=run_id,
                step_id=step_id,
                call_id=call.id,
                actor_type="agent",
                actor_id=actor_id,
                is_dynamic_agent=is_dynamic_agent,
                tool_name=tool_name,
                raw_command=decision.redacted_command,
                args_summary={"payload_digest": digest},
                matched_rule_id=decision.matched_rule_id,
                risk_level=decision.risk_level,
                decision="approved" if approval_valid else "auto",
                status=call.status,
                exit_code=exit_code if isinstance(exit_code, int) else None,
                stdout_preview=stdout_text,
                stderr_preview=stderr_text,
                duration_ms=duration_ms,
            )
        )
        await session.flush()

        return GatewayResult(
            status=call.status,
            call_id=call.id,
            payload=payload,
            decision=decision,
        )


tool_gateway = ToolGateway()
