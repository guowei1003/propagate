from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.skills.creator import SkillCreationResult, skill_creator
from app.skills.registry import SkillRecord, SkillSearchHit, skill_registry


router = APIRouter(prefix="/skills", tags=["skills"])


class SkillSearchRequest(BaseModel):
    query: str
    top_k: int = Field(default=3, ge=1, le=20)
    threshold: float | None = Field(default=None, ge=0.0, le=1.0)


class SkillCreateRequest(BaseModel):
    skill_id: str
    skill_md: str
    tool_code: str
    test_code: str = ""
    run_sandbox_tests: bool = True
    allow_unverified_when_no_docker: bool = False
    auto_repair: bool = False
    repair_provider: str | None = None


class SkillSearchResponse(BaseModel):
    query: str
    matched: bool
    best_score: float
    hits: list[SkillSearchHit]
    recommendation: str


@router.get("", response_model=list[SkillRecord])
async def list_skills(q: str | None = Query(default=None, description="按关键词筛选技能")):
    records = skill_registry.list_skills()
    if not q or not q.strip():
        return records
    needle = q.strip().lower()
    return [
        record
        for record in records
        if needle in record.metadata.skill_id.lower()
        or needle in record.metadata.name.lower()
        or needle in record.metadata.description.lower()
        or any(needle in tag.lower() for tag in record.metadata.tags)
    ]


@router.post("/search", response_model=SkillSearchResponse)
async def search_skills(payload: SkillSearchRequest):
    hits = skill_registry.search_skills(
        query=payload.query,
        top_k=payload.top_k,
        threshold=payload.threshold,
    )
    best = hits[0] if hits else None
    matched = bool(best and best.matched)
    return SkillSearchResponse(
        query=payload.query,
        matched=matched,
        best_score=best.score if best else 0.0,
        hits=hits,
        recommendation=(
            f"已命中可复用技能「{best.skill.name}」，建议直接调用。"
            if matched and best
            else "暂未命中高相似度技能，建议通过技能生成器创建并通过沙盒自测后入库。"
        ),
    )


@router.post("/create", response_model=SkillCreationResult, status_code=201)
async def create_skill(payload: SkillCreateRequest):
    from app.skills.creator import build_provider_repair_fn

    repair_fn = build_provider_repair_fn(payload.repair_provider) if payload.auto_repair else None
    return await skill_creator.create_and_register(
        skill_id=payload.skill_id,
        skill_md=payload.skill_md,
        tool_code=payload.tool_code,
        test_code=payload.test_code,
        repair_fn=repair_fn,
        run_sandbox_tests=payload.run_sandbox_tests,
        allow_unverified_when_no_docker=payload.allow_unverified_when_no_docker,
    )


@router.get("/{skill_id}", response_model=SkillRecord)
async def get_skill(skill_id: str):
    record = skill_registry.get_skill(skill_id)
    if record is None:
        raise HTTPException(status_code=404, detail="技能不存在")
    return record


@router.delete("/{skill_id}")
async def delete_skill(skill_id: str):
    deleted = skill_registry.delete_skill(skill_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="技能不存在")
    return {"deleted": True, "skill_id": skill_id}
