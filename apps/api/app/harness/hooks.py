from __future__ import annotations

import hashlib
import json
import re
from typing import Literal

from pydantic import BaseModel, Field


POLICY_VERSION = "1.0.0"

SideEffectClass = Literal["read_only", "idempotent_write", "non_idempotent_write"]
HookAction = Literal["allow", "require_approval", "block"]
RiskLevel = Literal["low", "medium", "high", "critical"]

TOOL_SIDE_EFFECT_CLASS: dict[str, SideEffectClass] = {
    "workspace_read": "read_only",
    "search_skill": "read_only",
    "qa_playwright": "read_only",
    "workspace_write": "idempotent_write",
    "workspace_files": "idempotent_write",
    "artifact_store": "idempotent_write",
    "create_skill": "idempotent_write",
    "sandbox_python": "non_idempotent_write",
    "sandbox_shell": "non_idempotent_write",
    "http_allowlist": "non_idempotent_write",
    "skill_run": "non_idempotent_write",
}


class SensitiveCommandRule(BaseModel):
    rule_id: str
    category: str
    pattern: str
    action: HookAction
    risk_level: RiskLevel
    description: str


DEFAULT_SENSITIVE_RULES: list[SensitiveCommandRule] = [
    SensitiveCommandRule(
        rule_id="network_exec",
        category="network",
        pattern=r"\b(curl|wget)\b.*\|\s*(sh|bash|zsh)",
        action="block",
        risk_level="critical",
        description="禁止远程下载脚本并直接管道执行",
    ),
    SensitiveCommandRule(
        rule_id="fs_destructive",
        category="filesystem",
        pattern=r"\b(rm\s+-[a-z]*r[a-z]*f|rmdir\s+/|mkfs\b|dd\s+if=)",
        action="require_approval",
        risk_level="high",
        description="破坏性文件或磁盘删除操作需要人工确认",
    ),
    SensitiveCommandRule(
        rule_id="perm_change",
        category="permissions",
        pattern=r"\b(chmod\s+777|chown\s+-R)\b",
        action="require_approval",
        risk_level="high",
        description="高危权限变更需要人工确认",
    ),
    SensitiveCommandRule(
        rule_id="secret_access",
        category="credentials",
        pattern=r"(^|[\s/'\"])(\.env\b|\.ssh\b|id_rsa\b|credentials\.json\b)",
        action="require_approval",
        risk_level="high",
        description="访问敏感凭据或密钥文件需要人工确认",
    ),
    SensitiveCommandRule(
        rule_id="db_destructive",
        category="database",
        pattern=r"\b(DROP\s+TABLE|DROP\s+DATABASE|TRUNCATE\s+TABLE|DELETE\s+FROM\s+\w+\s*(;|$))",
        action="require_approval",
        risk_level="critical",
        description="破坏性数据库操作需要人工确认",
    ),
    SensitiveCommandRule(
        rule_id="git_force",
        category="vcs",
        pattern=r"\bgit\s+(push\s+(--force|-f)\b|reset\s+--hard\b|clean\s+-fd\b)",
        action="require_approval",
        risk_level="high",
        description="强制 Git 重写或清理操作需要人工确认",
    ),
]


_SECRET_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"sk-[a-zA-Z0-9_-]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{16,}", re.IGNORECASE), r"\1[REDACTED_TOKEN]"),
    (
        re.compile(r"((?:api[_-]?key|password|secret|token)\s*[:=]\s*['\"]?)([^\s'\";&]+)", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
]


def redact_sensitive_text(text: str, max_length: int = 2000) -> str:
    """Redact credential-like substrings and bound output length for safe audit storage."""
    if not text:
        return ""
    sanitized = text
    for pattern, replacement in _SECRET_REDACTION_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    if len(sanitized) > max_length:
        return f"{sanitized[:max_length]}...[truncated]"
    return sanitized


def compute_payload_digest(tool_name: str, args: dict) -> str:
    canonical = json.dumps({"tool": tool_name, "args": args}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class HookDecision(BaseModel):
    action: HookAction = "allow"
    matched_rule_id: str | None = None
    risk_level: RiskLevel = "low"
    reason: str = "未命中敏感规则，允许执行"
    redacted_command: str = ""
    policy_version: str = POLICY_VERSION
    side_effect_class: SideEffectClass = "read_only"
    matched_rules: list[str] = Field(default_factory=list)


_ACTION_PRIORITY: dict[HookAction, int] = {
    "allow": 0,
    "require_approval": 1,
    "block": 2,
}

_RISK_PRIORITY: dict[RiskLevel, int] = {
    "low": 0,
    "medium": 1,
    "high": 2,
    "critical": 3,
}


def evaluate_pre_tool_use(
    tool_name: str,
    raw_command: str,
    *,
    allowed_tools: list[str] | None = None,
    revoked_role: bool = False,
    revoked_skill: bool = False,
    rules: list[SensitiveCommandRule] | None = None,
) -> HookDecision:
    """Evaluate a single tool invocation before execution (block > require_approval > allow)."""
    side_effect = TOOL_SIDE_EFFECT_CLASS.get(tool_name, "non_idempotent_write")
    redacted = redact_sensitive_text(raw_command)

    if revoked_role:
        return HookDecision(
            action="block",
            matched_rule_id="role_revoked",
            risk_level="critical",
            reason="该角色已被紧急撤权，阻止继续执行",
            redacted_command=redacted,
            side_effect_class=side_effect,
            matched_rules=["role_revoked"],
        )

    if revoked_skill:
        return HookDecision(
            action="block",
            matched_rule_id="skill_revoked",
            risk_level="critical",
            reason="该技能已被紧急停用，阻止继续执行",
            redacted_command=redacted,
            side_effect_class=side_effect,
            matched_rules=["skill_revoked"],
        )

    if allowed_tools is not None and tool_name not in allowed_tools:
        return HookDecision(
            action="block",
            matched_rule_id="tool_not_authorized",
            risk_level="high",
            reason=f"工具 `{tool_name}` 不在当前角色或任务的授权白名单内",
            redacted_command=redacted,
            side_effect_class=side_effect,
            matched_rules=["tool_not_authorized"],
        )

    active_rules = rules if rules is not None else DEFAULT_SENSITIVE_RULES
    action: HookAction = "allow"
    risk_level: RiskLevel = "low"
    matched_rule_id: str | None = None
    reason = "未命中敏感规则，允许执行"
    matched_ids: list[str] = []

    for rule in active_rules:
        if re.search(rule.pattern, raw_command, flags=re.IGNORECASE):
            matched_ids.append(rule.rule_id)
            if _ACTION_PRIORITY[rule.action] > _ACTION_PRIORITY[action] or (
                _ACTION_PRIORITY[rule.action] == _ACTION_PRIORITY[action]
                and _RISK_PRIORITY[rule.risk_level] > _RISK_PRIORITY[risk_level]
            ):
                action = rule.action
                risk_level = rule.risk_level
                matched_rule_id = rule.rule_id
                reason = rule.description

    return HookDecision(
        action=action,
        matched_rule_id=matched_rule_id,
        risk_level=risk_level,
        reason=reason,
        redacted_command=redacted,
        side_effect_class=side_effect,
        matched_rules=matched_ids,
    )
