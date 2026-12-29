from __future__ import annotations

import math
import re
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from app.config import get_settings


BUILTIN_SKILLS_DIR = Path(__file__).resolve().parent / "builtin"


class SkillMetadata(BaseModel):
    skill_id: str
    name: str
    description: str
    tags: list[str] = Field(default_factory=list)
    triggers: list[str] = Field(default_factory=list)
    version: str = "1.0.0"
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)
    verified: bool = False
    source: str = "user"


class SkillRecord(BaseModel):
    metadata: SkillMetadata
    skill_md: str
    path: str
    has_tests: bool = False


class SkillSearchHit(BaseModel):
    skill: SkillMetadata
    score: float
    matched: bool


def _tokenize(text: str) -> list[str]:
    lowered = text.lower()
    latin = re.findall(r"[a-z0-9_]+", lowered)
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", lowered)
    cjk_bigrams = [cjk_chars[i] + cjk_chars[i + 1] for i in range(len(cjk_chars) - 1)]
    return latin + cjk_chars + cjk_bigrams


def _cosine_similarity(query: str, document: str) -> float:
    q_counts = Counter(_tokenize(query))
    d_counts = Counter(_tokenize(document))
    if not q_counts or not d_counts:
        return 0.0
    common = set(q_counts) & set(d_counts)
    dot = sum(q_counts[tok] * d_counts[tok] for tok in common)
    norm_q = math.sqrt(sum(v * v for v in q_counts.values()))
    norm_d = math.sqrt(sum(v * v for v in d_counts.values()))
    if norm_q == 0.0 or norm_d == 0.0:
        return 0.0
    return round(dot / (norm_q * norm_d), 4)


def parse_skill_markdown(skill_id: str, markdown: str, fallback_source: str = "user") -> SkillMetadata:
    text = markdown.lstrip()
    frontmatter: dict[str, Any] = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            parsed = yaml.safe_load(parts[1]) or {}
            if isinstance(parsed, dict):
                frontmatter = parsed
            body = parts[2].strip()

    description = str(frontmatter.get("description") or "").strip()
    if not description:
        first_line = next((line.strip("# ").strip() for line in body.splitlines() if line.strip()), "")
        description = first_line or skill_id

    return SkillMetadata(
        skill_id=str(frontmatter.get("skill_id") or skill_id),
        name=str(frontmatter.get("name") or skill_id),
        description=description,
        tags=[str(tag) for tag in (frontmatter.get("tags") or [])],
        triggers=[str(t) for t in (frontmatter.get("triggers") or [])],
        version=str(frontmatter.get("version") or "1.0.0"),
        input_schema=frontmatter.get("input_schema") if isinstance(frontmatter.get("input_schema"), dict) else {},
        output_schema=frontmatter.get("output_schema") if isinstance(frontmatter.get("output_schema"), dict) else {},
        verified=bool(frontmatter.get("verified", False)),
        source=str(frontmatter.get("source") or fallback_source),
    )


class SkillRegistry:
    """Manages reusable atomic skills on disk with optional ChromaDB vector search."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self._explicit_dir = base_dir
        self._chroma_collection: Any = None
        self._chroma_attempted = False

    @property
    def base_dir(self) -> Path:
        path = self._explicit_dir or get_settings().skills_dir
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _ensure_builtins(self) -> None:
        if not BUILTIN_SKILLS_DIR.exists():
            return
        for skill_dir in sorted(BUILTIN_SKILLS_DIR.iterdir()):
            if not skill_dir.is_dir():
                continue
            target = self.base_dir / skill_dir.name
            if not target.exists():
                shutil.copytree(skill_dir, target)

    def _get_chroma_collection(self):
        if self._chroma_attempted:
            return self._chroma_collection
        self._chroma_attempted = True
        try:
            import chromadb

            client = chromadb.PersistentClient(path=str(self.base_dir / ".chromadb"))
            self._chroma_collection = client.get_or_create_collection(
                name="propagate_skills",
                metadata={"hnsw:space": "cosine"},
            )
        except Exception:
            self._chroma_collection = None
        return self._chroma_collection

    def _index_skill(self, record: SkillRecord) -> None:
        collection = self._get_chroma_collection()
        if collection is None:
            return
        doc_text = self._searchable_text(record.metadata, record.skill_md)
        try:
            collection.upsert(
                ids=[record.metadata.skill_id],
                documents=[doc_text],
                metadatas=[
                    {
                        "name": record.metadata.name,
                        "tags": ",".join(record.metadata.tags),
                        "verified": record.metadata.verified,
                    }
                ],
            )
        except Exception:
            pass

    @staticmethod
    def _searchable_text(meta: SkillMetadata, skill_md: str) -> str:
        return " ".join([meta.skill_id, meta.name, meta.description, *meta.tags, *meta.triggers, skill_md])

    def list_skills(self) -> list[SkillRecord]:
        self._ensure_builtins()
        records: list[SkillRecord] = []
        for skill_dir in sorted(self.base_dir.iterdir()):
            if not skill_dir.is_dir() or skill_dir.name.startswith("."):
                continue
            skill_md_path = skill_dir / "SKILL.md"
            if not skill_md_path.exists():
                continue
            markdown = skill_md_path.read_text(encoding="utf-8")
            metadata = parse_skill_markdown(skill_dir.name, markdown)
            records.append(
                SkillRecord(
                    metadata=metadata,
                    skill_md=markdown,
                    path=str(skill_dir),
                    has_tests=(skill_dir / "test_tool.py").exists(),
                )
            )
        return records

    def get_skill(self, skill_id: str) -> SkillRecord | None:
        self._ensure_builtins()
        skill_dir = self.base_dir / skill_id
        skill_md_path = skill_dir / "SKILL.md"
        if not skill_md_path.exists():
            return None
        markdown = skill_md_path.read_text(encoding="utf-8")
        return SkillRecord(
            metadata=parse_skill_markdown(skill_id, markdown),
            skill_md=markdown,
            path=str(skill_dir),
            has_tests=(skill_dir / "test_tool.py").exists(),
        )

    def register_skill(
        self,
        skill_id: str,
        skill_md: str,
        tool_code: str,
        test_code: str = "",
        verified: bool = False,
    ) -> SkillRecord:
        safe_id = re.sub(r"[^a-z0-9_-]+", "_", skill_id.lower()).strip("_")
        if not safe_id:
            raise ValueError("skill_id 不能为空")

        skill_dir = self.base_dir / safe_id
        skill_dir.mkdir(parents=True, exist_ok=True)
        meta = parse_skill_markdown(safe_id, skill_md)
        meta.skill_id = safe_id
        meta.verified = verified

        # Ensure frontmatter records verified status cleanly
        updated_md = skill_md
        if not skill_md.lstrip().startswith("---"):
            header = yaml.safe_dump(
                {
                    "skill_id": meta.skill_id,
                    "name": meta.name,
                    "description": meta.description,
                    "tags": meta.tags,
                    "triggers": meta.triggers,
                    "version": meta.version,
                    "verified": verified,
                    "source": meta.source,
                },
                allow_unicode=True,
                sort_keys=False,
            ).strip()
            updated_md = f"---\n{header}\n---\n\n{skill_md.strip()}\n"

        (skill_dir / "SKILL.md").write_text(updated_md, encoding="utf-8")
        (skill_dir / "tool.py").write_text(tool_code, encoding="utf-8")
        if test_code.strip():
            (skill_dir / "test_tool.py").write_text(test_code, encoding="utf-8")

        record = SkillRecord(
            metadata=parse_skill_markdown(safe_id, updated_md),
            skill_md=updated_md,
            path=str(skill_dir),
            has_tests=bool(test_code.strip()),
        )
        self._index_skill(record)
        return record

    def delete_skill(self, skill_id: str) -> bool:
        skill_dir = self.base_dir / skill_id
        if not skill_dir.exists() or not skill_dir.is_dir():
            return False
        shutil.rmtree(skill_dir)
        collection = self._get_chroma_collection()
        if collection is not None:
            try:
                collection.delete(ids=[skill_id])
            except Exception:
                pass
        return True

    def search_skills(
        self,
        query: str,
        top_k: int = 3,
        threshold: float | None = None,
    ) -> list[SkillSearchHit]:
        eff_threshold = (
            threshold if threshold is not None else get_settings().skills_similarity_threshold
        )
        records = self.list_skills()
        if not records or not query.strip():
            return []

        collection = self._get_chroma_collection()
        if collection is not None:
            try:
                for record in records:
                    self._index_skill(record)
                result = collection.query(query_texts=[query], n_results=min(top_k, len(records)))
                ids = (result.get("ids") or [[]])[0]
                distances = (result.get("distances") or [[]])[0]
                by_id = {rec.metadata.skill_id: rec.metadata for rec in records}
                hits: list[SkillSearchHit] = []
                for skill_id, dist in zip(ids, distances):
                    if skill_id not in by_id:
                        continue
                    score = round(max(0.0, 1.0 - float(dist)), 4)
                    hits.append(
                        SkillSearchHit(
                            skill=by_id[skill_id],
                            score=score,
                            matched=score >= eff_threshold,
                        )
                    )
                if hits:
                    return hits
            except Exception:
                pass

        scored: list[SkillSearchHit] = []
        for record in records:
            score = _cosine_similarity(query, self._searchable_text(record.metadata, record.skill_md))
            scored.append(
                SkillSearchHit(
                    skill=record.metadata,
                    score=score,
                    matched=score >= eff_threshold,
                )
            )
        scored.sort(key=lambda item: item.score, reverse=True)
        return scored[:top_k]


skill_registry = SkillRegistry()
