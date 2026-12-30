from __future__ import annotations

import json
from typing import Any

from app.config import get_settings
from app.harness.contracts import ExecutionPlan, MissionBrief, StepAssessment, VerificationResult
from app.providers.base import BaseProvider, HarnessProvider, ProviderContext, ProviderResponse


def resolve_model_for_tier(model_tier: str | None, fallback_model: str | None = None) -> str:
    """Resolve model name based on AgentSpec.model_tier for cost/reasoning routing."""
    settings = get_settings()
    tier = (model_tier or "").lower()
    if tier == "reasoning":
        return settings.model_tier_reasoning or fallback_model or settings.default_model
    if tier == "coding":
        return settings.model_tier_coding or fallback_model or settings.default_model
    if tier == "fast":
        return settings.model_tier_fast or fallback_model or settings.default_model
    return fallback_model or settings.default_model


class LiteLLMProvider(BaseProvider, HarnessProvider):
    """Multi-vendor LLM provider backed by LiteLLM with model_tier routing.

    Install optional dependency with: `uv sync --extra litellm`.
    """

    def __init__(self) -> None:
        self.settings = get_settings()

    def _import_acompletion(self):
        try:
            from litellm import acompletion
        except ImportError as exc:
            raise RuntimeError(
                "LiteLLM 未安装，请运行 `pip install 'propagate-agent-harness[litellm]'` 或切换其他 provider。"
            ) from exc
        return acompletion

    def _call_kwargs(self, context: ProviderContext, model_tier: str | None = None) -> dict[str, Any]:
        model = context.model or resolve_model_for_tier(model_tier)
        kwargs: dict[str, Any] = {
            "model": model,
            "temperature": context.temperature,
            "max_tokens": context.max_tokens,
        }
        if self.settings.litellm_api_key:
            kwargs["api_key"] = self.settings.litellm_api_key
        if self.settings.litellm_base_url:
            kwargs["api_base"] = self.settings.litellm_base_url
        return kwargs

    async def complete_text(self, prompt: str, context: ProviderContext) -> ProviderResponse:
        acompletion = self._import_acompletion()
        kwargs = self._call_kwargs(context)
        response = await acompletion(
            messages=[{"role": "user", "content": prompt}],
            **kwargs,
        )
        content = response.choices[0].message.content or ""
        return ProviderResponse(
            content=content,
            metadata={"provider": "litellm", "model": kwargs["model"]},
        )

    async def complete_structured(self, prompt: str, context: ProviderContext, schema: type):
        acompletion = self._import_acompletion()
        kwargs = self._call_kwargs(context)
        schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        response = await acompletion(
            messages=[
                {
                    "role": "system",
                    "content": f"只输出符合以下 JSON Schema 的合法 JSON，不要附加任何解释：\n{schema_json}",
                },
                {"role": "user", "content": prompt},
            ],
            response_format={"type": "json_object"},
            **kwargs,
        )
        raw = response.choices[0].message.content or "{}"
        return schema.model_validate_json(raw)

    async def build_mission(self, task_input: dict[str, Any], context: ProviderContext) -> MissionBrief:
        prompt = (
            "将以下任务整理成 MissionBrief，必须保留目标、约束、交付物、风险等级和审批模式。"
            f"\n任务: {task_input}"
        )
        return await self.complete_structured(prompt, context, MissionBrief)

    async def build_plan(
        self,
        mission: MissionBrief,
        selected_agents: list[dict[str, Any]],
        context: ProviderContext,
    ) -> ExecutionPlan:
        prompt = (
            "基于 mission 与已选择的 agents 生成 ExecutionPlan，必须只使用给定 agent_id。"
            f"\nMission: {mission.model_dump_json()}"
            f"\nAgents: {selected_agents}"
        )
        return await self.complete_structured(prompt, context, ExecutionPlan)

    async def assess_step(
        self,
        mission: MissionBrief,
        step: dict[str, Any],
        result: dict[str, Any],
        context: ProviderContext,
    ) -> StepAssessment:
        prompt = (
            "基于任务 mission、步骤定义与执行结果，输出 StepAssessment。"
            f"\nMission: {mission.model_dump_json()}"
            f"\nStep: {step}"
            f"\nResult: {result}"
        )
        return await self.complete_structured(prompt, context, StepAssessment)

    async def verify(
        self,
        mission: MissionBrief,
        step: dict[str, Any] | None,
        result: dict[str, Any],
        context: ProviderContext,
    ) -> VerificationResult:
        prompt = (
            "根据 success criteria 验证结果，输出 VerificationResult。"
            f"\nMission: {mission.model_dump_json()}"
            f"\nStep: {step}"
            f"\nResult: {result}"
        )
        return await self.complete_structured(prompt, context, VerificationResult)
