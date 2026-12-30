import pytest

from app.harness.agent_factory import build_dynamic_agent_from_requirement, synthesize_missing_agents
from app.harness.contracts import CapabilityRequirement, MissionBrief
from app.harness.selector import select_agents_for_task


def test_selector_flags_uncovered_web_and_qa_capabilities():
    result = select_agents_for_task(
        goal="做一个响应式个人简介官网并做 Playwright 截图与安全审计",
        constraints=[],
        deliverables=["官网源码", "QA 报告"],
    )
    uncovered_tags = {tag for req in result.uncovered_requirements for tag in req.tags}
    assert "ui" in uncovered_tags or "frontend" in uncovered_tags
    assert "playwright" in uncovered_tags
    assert "audit" in uncovered_tags


def test_build_dynamic_agent_matches_known_templates():
    req = CapabilityRequirement(tags=["ui", "design", "tailwind"], rationale="需要界面规范")
    spec = build_dynamic_agent_from_requirement(req, "构建品牌官网")
    assert spec.is_dynamic is True
    assert spec.id == "ui_designer"
    assert "构建品牌官网" in spec.system_prompt
    assert "search_skill" in spec.allowed_tools


@pytest.mark.asyncio
async def test_synthesize_missing_agents_deduplicates_existing():
    mission = MissionBrief(
        goal="做一个响应式官网并做 SEO 优化",
        success_criteria=["页面正常渲染"],
        constraints=[],
        deliverables=["index.html"],
        risk_level="medium",
        approval_mode="auto",
    )
    uncovered = [
        CapabilityRequirement(tags=["ui", "design"], rationale="UI 设计"),
        CapabilityRequirement(tags=["seo", "meta"], rationale="SEO 优化"),
    ]
    agents = await synthesize_missing_agents(mission, uncovered, existing_ids={"ui_designer"})
    ids = [agent.id for agent in agents]
    assert "ui_designer" not in ids
    assert "seo_specialist" in ids
