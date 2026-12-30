from __future__ import annotations

import re

from app.harness.contracts import AgentSpec, CapabilityRequirement, MissionBrief
from app.providers.base import BaseProvider, ProviderContext


_ROLE_TEMPLATES: list[tuple[set[str], dict]] = [
    (
        {"ui", "design", "ux", "tailwind", "css", "website"},
        {
            "id": "ui_designer",
            "name": "UI 设计师",
            "role": "ui_designer",
            "intro": "负责页面信息架构、视觉风格与响应式 UI 规范",
            "system_prompt": (
                "你是一名资深 UI/UX 设计师。请根据任务目标产出清晰的布局结构、配色、"
                "排版和组件规范，确保页面美观、易读且适配移动端。"
            ),
            "allowed_tools": ["workspace_files", "search_skill", "artifact_store"],
            "allowed_step_kinds": ["analysis", "report"],
            "model_tier": "reasoning",
        },
    ),
    (
        {"frontend", "html", "react", "web", "page", "landing"},
        {
            "id": "frontend_dev",
            "name": "前端研发工程师",
            "role": "frontend_dev",
            "intro": "负责根据 UI 规范实现可运行的页面代码与交互逻辑",
            "system_prompt": (
                "你是一名严谨的前端研发工程师。请优先检索并复用技能库中的原子技能；"
                "编写语义化、无 Console 报错且可构建的代码。"
            ),
            "allowed_tools": [
                "workspace_files",
                "sandbox_shell",
                "search_skill",
                "create_skill",
                "artifact_store",
            ],
            "allowed_step_kinds": ["sandbox_shell", "analysis"],
            "model_tier": "coding",
        },
    ),
    (
        {"qa", "e2e", "playwright", "browser", "screenshot"},
        {
            "id": "qa_engineer",
            "name": "QA 自动化测试工程师",
            "role": "qa_engineer",
            "intro": "负责在沙盒内使用 Playwright 检查页面渲染、交互和控制台错误",
            "system_prompt": (
                "你是一名 QA 自动化测试工程师。请运行构建检查与 Playwright 冒烟测试，"
                "明确列出白屏、报错或失效元素，并在失败时给出可执行的修复建议。"
            ),
            "allowed_tools": ["workspace_files", "sandbox_shell", "search_skill", "artifact_store"],
            "allowed_step_kinds": ["qa_playwright", "verification", "sandbox_shell"],
            "model_tier": "fast",
        },
    ),
    (
        {"security", "audit", "compliance", "xss", "secret"},
        {
            "id": "security_auditor",
            "name": "安全审计工程师",
            "role": "security_auditor",
            "intro": "负责检查产物安全性、密钥泄漏与需求契合度",
            "system_prompt": (
                "你是一名安全与质量审计工程师。请核查硬编码密钥、XSS/注入风险及需求遗漏，"
                "未通过时必须返回具体问题位置与整改要求。"
            ),
            "allowed_tools": ["workspace_files", "search_skill", "artifact_store"],
            "allowed_step_kinds": ["verification", "analysis"],
            "model_tier": "reasoning",
        },
    ),
    (
        {"seo", "meta", "sitemap", "content"},
        {
            "id": "seo_specialist",
            "name": "SEO 优化专员",
            "role": "seo_specialist",
            "intro": "负责 Meta 标签、结构化数据与可访问性优化",
            "system_prompt": (
                "你是一名 SEO 与可访问性优化专员。请补齐标题、描述、Open Graph 标签及语义化结构。"
            ),
            "allowed_tools": ["workspace_files", "search_skill", "create_skill", "artifact_store"],
            "allowed_step_kinds": ["analysis", "sandbox_python"],
            "model_tier": "fast",
        },
    ),
]


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", value.lower()).strip("_")
    return slug or "dynamic_specialist"


def build_dynamic_agent_from_requirement(
    requirement: CapabilityRequirement,
    goal: str,
) -> AgentSpec:
    tags_lower = {tag.lower() for tag in requirement.tags}
    for keywords, template in _ROLE_TEMPLATES:
        if tags_lower & keywords:
            return AgentSpec(
                id=template["id"],
                name=template["name"],
                role=template["role"],
                intro=template["intro"],
                system_prompt=f"{template['system_prompt']}\n当前任务背景：{goal}",
                is_dynamic=True,
                capabilities=list(dict.fromkeys([*requirement.tags, *sorted(keywords & tags_lower)])),
                allowed_tools=template["allowed_tools"],
                allowed_step_kinds=template["allowed_step_kinds"],
                requires_approval_for=["high_risk_write"],
                max_turns=3,
                model_tier=template["model_tier"],
            )

    primary_tag = _slugify(requirement.tags[0] if requirement.tags else "specialist")
    return AgentSpec(
        id=f"dynamic_{primary_tag}",
        name=f"动态专家 ({primary_tag})",
        role=f"dynamic_{primary_tag}",
        intro=requirement.rationale or f"围绕能力 {', '.join(requirement.tags)} 动态生成的执行角色",
        system_prompt=(
            f"你是针对任务临时生成的专业智能体，负责处理能力标签：{', '.join(requirement.tags)}。"
            f"\n职责说明：{requirement.rationale}"
            f"\n任务目标：{goal}"
            "\n优先通过 search_skill 复用已有技能；若无合适技能且能力可复用，再触发 create_skill。"
        ),
        is_dynamic=True,
        capabilities=list(requirement.tags),
        allowed_tools=[
            "workspace_files",
            "sandbox_python",
            "sandbox_shell",
            "search_skill",
            "create_skill",
            "artifact_store",
        ],
        allowed_step_kinds=["analysis", "sandbox_python", "sandbox_shell", "verification"],
        requires_approval_for=["high_risk_write"],
        max_turns=3,
        model_tier="coding",
    )


async def synthesize_missing_agents(
    mission: MissionBrief,
    uncovered_requirements: list[CapabilityRequirement],
    existing_ids: set[str],
    provider: BaseProvider | None = None,
    context: ProviderContext | None = None,
) -> list[AgentSpec]:
    """Synthesize dynamic AgentSpecs for capabilities missing from the static registry."""
    synthesized: list[AgentSpec] = []
    seen_ids = set(existing_ids)

    for requirement in uncovered_requirements:
        spec: AgentSpec | None = None
        if provider is not None and context is not None and context.provider != "mock":
            prompt = (
                "根据以下未被静态注册表覆盖的能力需求，生成一个精简、职责明确的 AgentSpec JSON。"
                "\n必须设置 is_dynamic=true，并给出清晰的 system_prompt。"
                f"\n任务目标：{mission.goal}"
                f"\n能力需求：{requirement.model_dump_json()}"
            )
            try:
                spec = await provider.complete_structured(prompt, context, AgentSpec)
                spec.is_dynamic = True
            except Exception:
                spec = None

        if spec is None:
            spec = build_dynamic_agent_from_requirement(requirement, mission.goal)

        if spec.id in seen_ids:
            continue
        seen_ids.add(spec.id)
        synthesized.append(spec)

    return synthesized
