from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


RoleStatus = Literal["draft", "reviewed", "published", "deprecated", "revoked"]


class RolePackageManifest(BaseModel):
    """Strict ROLE.yaml governance contract for static and dynamic roles."""

    id: str
    name: str
    version: str = "1.0.0"
    status: RoleStatus = "draft"
    is_dynamic: bool = True
    model_tier: Literal["reasoning", "coding", "fast"] = "coding"
    max_turns: int = Field(default=3, ge=1, le=20)
    capabilities: list[str] = Field(min_length=1)
    allowed_tools: list[str] = Field(default_factory=list)
    allowed_step_kinds: list[str] = Field(default_factory=list)
    requires_approval_for: list[str] = Field(default_factory=list)
    non_goals: list[str] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def validate_id_chars(cls, value: str) -> str:
        if not value or not value.replace("_", "").isalnum():
            raise ValueError("role id 只能包含字母、数字和下划线")
        return value

    @model_validator(mode="after")
    def enforce_dynamic_namespace(self) -> "RolePackageManifest":
        if self.is_dynamic and not self.id.startswith("dyn_"):
            self.id = f"dyn_{self.id}"
        return self


def enforce_least_privilege(
    requested_tools: list[str],
    authorized_tools: list[str],
) -> tuple[list[str], list[str]]:
    """Intersect requested tools with authorized scope; return (allowed, rejected)."""
    authorized_set = set(authorized_tools)
    allowed = [tool for tool in requested_tools if tool in authorized_set]
    rejected = [tool for tool in requested_tools if tool not in authorized_set]
    return allowed, rejected
