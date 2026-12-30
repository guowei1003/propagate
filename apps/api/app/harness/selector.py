from __future__ import annotations

from dataclasses import dataclass, field

from app.harness.contracts import AgentSpec, CapabilityRequirement
from app.harness.registry import list_agents


MANDATORY_AGENT_IDS = ["supervisor", "verifier", "reporter"]
FALLBACK_AGENT_IDS = ["researcher", "planner", "supervisor", "verifier", "reporter"]


@dataclass
class SelectionResult:
    agents: list[AgentSpec]
    warnings: list[str]
    uncovered_requirements: list[CapabilityRequirement] = field(default_factory=list)


def infer_capability_requirements(
    goal: str,
    constraints: list[str],
    deliverables: list[str],
) -> list[CapabilityRequirement]:
    text = " ".join([goal, *constraints, *deliverables]).lower()
    requirements = [
        CapabilityRequirement(tags=["planning", "verification"], rationale="所有任务都需要计划与验证"),
    ]
    if any(token in text for token in ["api", "http", "webhook", "endpoint"]):
        requirements.append(
            CapabilityRequirement(tags=["http", "api-integration"], rationale="任务涉及 API 调用")
        )
    if any(token in text for token in ["python", "script", "sdk"]):
        requirements.append(
            CapabilityRequirement(tags=["python", "sandbox-execution"], rationale="任务涉及 Python 脚本")
        )
    if any(token in text for token in ["shell", "bash", "command", "cli"]):
        requirements.append(
            CapabilityRequirement(tags=["shell", "sandbox-execution"], rationale="任务涉及 shell 命令")
        )
    if any(token in text for token in ["research", "investigate", "analyze", "调研", "分析"]):
        requirements.append(
            CapabilityRequirement(tags=["research", "fact-gathering"], rationale="任务需要事实整理")
        )
    if any(token in text for token in ["ui", "ux", "官网", "landing page", "tailwind", "设计"]):
        requirements.append(
            CapabilityRequirement(tags=["ui", "design", "tailwind"], rationale="任务涉及界面设计与视觉规范")
        )
    if any(token in text for token in ["frontend", "html", "react", "前端", "网页", "官网"]):
        requirements.append(
            CapabilityRequirement(tags=["frontend", "html", "web"], rationale="任务涉及前端页面开发")
        )
    if any(token in text for token in ["playwright", "e2e", "截图", "白屏", "qa"]):
        requirements.append(
            CapabilityRequirement(tags=["qa", "playwright", "browser"], rationale="任务需要浏览器级自动化质检")
        )
    if any(token in text for token in ["audit", "xss", "安全审计", "审计"]):
        requirements.append(
            CapabilityRequirement(tags=["security", "audit"], rationale="任务需要安全性与需求审计")
        )
    if any(token in text for token in ["seo", "meta", "sitemap"]):
        requirements.append(
            CapabilityRequirement(tags=["seo", "meta"], rationale="任务需要 SEO 元信息优化")
        )
    return requirements


def _covers(agent: AgentSpec, requirement: CapabilityRequirement) -> bool:
    agent_caps = set(agent.capabilities)
    return set(requirement.tags).issubset(agent_caps) or any(tag in agent_caps for tag in requirement.tags)


def select_agents_for_task(
    goal: str,
    constraints: list[str],
    deliverables: list[str],
    planned_step_kinds: list[str] | None = None,
) -> SelectionResult:
    requirements = infer_capability_requirements(goal, constraints, deliverables)
    registry = list_agents()
    chosen: dict[str, AgentSpec] = {}
    warnings: list[str] = []
    uncovered: list[CapabilityRequirement] = []

    for requirement in requirements:
        candidates = [agent for agent in registry if _covers(agent, requirement)]
        if not candidates:
            warnings.append(f"静态注册表未覆盖能力 {requirement.tags}，将由动态角色工厂按需生成")
            uncovered.append(requirement)
            continue
        candidates.sort(key=lambda agent: (len(agent.capabilities), agent.id))
        chosen[candidates[0].id] = candidates[0]

    if not chosen:
        for agent in registry:
            if agent.id in FALLBACK_AGENT_IDS:
                chosen[agent.id] = agent

    for agent_id in MANDATORY_AGENT_IDS:
        chosen[agent_id] = next(agent for agent in registry if agent.id == agent_id)

    if planned_step_kinds:
        if any(kind == "sandbox_python" for kind in planned_step_kinds):
            chosen["python_executor"] = next(agent for agent in registry if agent.id == "python_executor")
        if any(kind == "sandbox_shell" for kind in planned_step_kinds):
            chosen["shell_executor"] = next(agent for agent in registry if agent.id == "shell_executor")

    if "http" in " ".join(goal.lower().split()):
        chosen.setdefault("api_operator", next(agent for agent in registry if agent.id == "api_operator"))

    if "researcher" not in chosen:
        chosen["researcher"] = next(agent for agent in registry if agent.id == "researcher")

    return SelectionResult(
        agents=list(chosen.values()),
        warnings=warnings,
        uncovered_requirements=uncovered,
    )
