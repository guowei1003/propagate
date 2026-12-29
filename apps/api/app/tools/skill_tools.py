from __future__ import annotations

from app.skills.creator import skill_creator
from app.skills.registry import skill_registry


def search_skill(query: str, top_k: int = 3, threshold: float | None = None) -> dict:
    """Search the self-evolving skill repository for reusable atomic skills."""
    hits = skill_registry.search_skills(query=query, top_k=top_k, threshold=threshold)
    best_hit = hits[0] if hits else None
    return {
        "query": query,
        "matched": bool(best_hit and best_hit.matched),
        "best_score": best_hit.score if best_hit else 0.0,
        "hits": [hit.model_dump() for hit in hits],
        "recommendation": (
            f"命中技能 `{best_hit.skill.skill_id}`，可直接复用。"
            if best_hit and best_hit.matched
            else "未命中高相似度技能，建议调用 create_skill 编写并验证新技能。"
        ),
    }


async def create_skill(
    skill_id: str,
    skill_md: str,
    tool_code: str,
    test_code: str,
    allow_unverified_when_no_docker: bool = False,
) -> dict:
    """Validate, sandbox-test, and register a new reusable skill."""
    result = await skill_creator.create_and_register(
        skill_id=skill_id,
        skill_md=skill_md,
        tool_code=tool_code,
        test_code=test_code,
        allow_unverified_when_no_docker=allow_unverified_when_no_docker,
    )
    return result.model_dump()
