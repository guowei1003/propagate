from __future__ import annotations

import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from pydantic import BaseModel, Field

from app.config import get_settings
from app.harness.hooks import redact_sensitive_text
from app.sandbox.docker_runner import DockerRunner
from app.skills.registry import SkillRecord, SkillRegistry, skill_registry
from app.skills.safety import check_skill_safety


RepairFn = Callable[[str, str, str], Awaitable[tuple[str, str]]]


class SkillRepairOutput(BaseModel):
    tool_code: str
    test_code: str


def build_provider_repair_fn(provider_name: str | None = None) -> RepairFn | None:
    """Build a live model-backed repair callback for SkillCreator.

    Returns None when running with the mock provider or no real provider is requested.
    """
    settings = get_settings()
    name = (provider_name or settings.default_provider or "mock").lower()
    if name == "mock":
        return None

    from app.providers.base import ProviderContext
    from app.providers.litellm_provider import LiteLLMProvider, resolve_model_for_tier
    from app.providers.openai_responses import OpenAIResponsesProvider

    if name == "openai":
        provider = OpenAIResponsesProvider()
        model = settings.default_model
    elif name == "litellm":
        provider = LiteLLMProvider()
        model = resolve_model_for_tier("coding", settings.default_model)
    else:
        return None

    context = ProviderContext(provider=name, model=model, temperature=0.1, max_tokens=4000)

    async def _repair(current_tool: str, current_test: str, diagnostics: str) -> tuple[str, str]:
        prompt = (
            "请根据以下安全检查或 pytest 报错信息修复技能代码与测试代码。"
            "必须保留 `run(...)` 入口函数并避免危险系统调用。\n"
            f"报错信息:\n{diagnostics}\n\n"
            f"当前 tool.py:\n```python\n{current_tool}\n```\n\n"
            f"当前 test_tool.py:\n```python\n{current_test}\n```"
        )
        repaired = await provider.complete_structured(prompt, context, SkillRepairOutput)
        return repaired.tool_code, repaired.test_code

    return _repair


class SkillCreationResult(BaseModel):
    created: bool
    verified: bool
    status: str  # "registered" | "rejected_safety" | "failed_tests" | "sandbox_unavailable"
    attempts: int
    skill: SkillRecord | None = None
    issues: list[str] = Field(default_factory=list)
    test_output: str = ""
    message: str = ""


class SkillCreator:
    """Implements the closed-loop rule: Validate -> Sandbox pytest -> Repair (max_attempts) -> Register."""

    def __init__(
        self,
        registry: SkillRegistry | None = None,
        runner: DockerRunner | None = None,
    ) -> None:
        self.registry = registry or skill_registry
        self.runner = runner or DockerRunner()

    async def create_and_register(
        self,
        skill_id: str,
        skill_md: str,
        tool_code: str,
        test_code: str,
        *,
        repair_fn: RepairFn | None = None,
        run_sandbox_tests: bool = True,
        allow_unverified_when_no_docker: bool = False,
        timeout_sec: int = 60,
    ) -> SkillCreationResult:
        settings = get_settings()
        max_attempts = max(1, settings.skill_max_fix_attempts)

        current_tool = tool_code
        current_test = test_code
        last_output = ""
        last_issues: list[str] = []

        for attempt in range(1, max_attempts + 1):
            # Step 1: Static safety gate on every attempt
            safety = check_skill_safety(current_tool, current_test)
            if not safety.passed:
                last_issues = safety.issues
                if repair_fn is not None and attempt < max_attempts:
                    diagnostics = redact_sensitive_text("\n".join(safety.issues))
                    current_tool, current_test = await repair_fn(current_tool, current_test, diagnostics)
                    continue
                return SkillCreationResult(
                    created=False,
                    verified=False,
                    status="rejected_safety",
                    attempts=attempt,
                    issues=safety.issues,
                    message="技能未通过静态安全检查，已阻止入库以避免污染技能库。",
                )

            # Step 2: Sandbox pytest verification
            if not (run_sandbox_tests and current_test.strip()):
                record = self.registry.register_skill(
                    skill_id=skill_id,
                    skill_md=skill_md,
                    tool_code=current_tool,
                    test_code=current_test,
                    verified=False,
                )
                return SkillCreationResult(
                    created=True,
                    verified=False,
                    status="registered",
                    attempts=attempt,
                    skill=record,
                    message="技能已通过静态安全检查并入库（未执行沙盒测试）。",
                )

            with tempfile.TemporaryDirectory(prefix=f"skill_{skill_id}_") as tmp_dir:
                workdir = Path(tmp_dir)
                (workdir / "tool.py").write_text(current_tool, encoding="utf-8")
                (workdir / "test_tool.py").write_text(current_test, encoding="utf-8")
                sandbox_result = await self.runner.run(
                    workspace=workdir,
                    command=["pytest", "-q", "/workspace/test_tool.py"],
                    timeout_sec=timeout_sec,
                )

            last_output = redact_sensitive_text(
                f"{sandbox_result.get('stdout', '')}\n{sandbox_result.get('stderr', '')}".strip()
            )
            if sandbox_result.get("status") == "completed":
                record = self.registry.register_skill(
                    skill_id=skill_id,
                    skill_md=skill_md,
                    tool_code=current_tool,
                    test_code=current_test,
                    verified=True,
                )
                return SkillCreationResult(
                    created=True,
                    verified=True,
                    status="registered",
                    attempts=attempt,
                    skill=record,
                    test_output=last_output,
                    message="技能已通过静态安全检查与沙盒 pytest 验证并成功入库。",
                )

            if "docker command not available" in sandbox_result.get("summary", ""):
                if allow_unverified_when_no_docker:
                    record = self.registry.register_skill(
                        skill_id=skill_id,
                        skill_md=skill_md,
                        tool_code=current_tool,
                        test_code=current_test,
                        verified=False,
                    )
                    return SkillCreationResult(
                        created=True,
                        verified=False,
                        status="registered",
                        attempts=attempt,
                        skill=record,
                        test_output=last_output,
                        message="当前无 Docker，已按显式配置以未验证状态入库。",
                    )
                return SkillCreationResult(
                    created=False,
                    verified=False,
                    status="sandbox_unavailable",
                    attempts=attempt,
                    issues=["当前环境未检测到 Docker，无法完成沙盒 pytest 验证"],
                    test_output=last_output,
                    message="安全检查已通过，但当前环境无可用 Docker 沙盒，技能未入库。",
                )

            # Code/test failure -> repair loop if callback provided and budget remains
            last_issues = ["沙盒单元测试未通过"]
            if repair_fn is not None and attempt < max_attempts:
                current_tool, current_test = await repair_fn(current_tool, current_test, last_output)
                continue

            return SkillCreationResult(
                created=False,
                verified=False,
                status="failed_tests",
                attempts=attempt,
                issues=last_issues,
                test_output=last_output,
                message=f"技能在 {attempt} 轮验证/修复后仍未通过，已隔离且不污染公共技能库。",
            )

        return SkillCreationResult(
            created=False,
            verified=False,
            status="failed_tests",
            attempts=max_attempts,
            issues=last_issues,
            test_output=last_output,
            message="技能已达到最大修复轮次，已隔离且不污染公共技能库。",
        )


skill_creator = SkillCreator()
