from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field


@dataclass
class SafetyCheckResult:
    passed: bool
    issues: list[str] = field(default_factory=list)


_DANGEROUS_PATTERNS: list[tuple[str, str]] = [
    (r"\brm\s+-rf\s+/", "禁止执行根目录删除命令 rm -rf /"),
    (r"\brm\s+-rf\b", "禁止使用高危删除命令 rm -rf"),
    (r"\bshutil\.rmtree\s*\(\s*['\"]/['\"]", "禁止递归删除系统根目录"),
    (r"\bos\.system\s*\(", "禁止直接调用 os.system，请使用受控工具"),
    (r"\bshell\s*=\s*True\b", "禁止 subprocess 使用 shell=True"),
    (r"\beval\s*\(", "禁止使用 eval 执行动态代码"),
    (r"\bexec\s*\(", "禁止使用 exec 执行动态代码"),
    (r"\bcurl\b.*\|\s*(sh|bash)", "禁止远程下载并直接管道执行脚本"),
    (r"\bwget\b.*\|\s*(sh|bash)", "禁止远程下载并直接管道执行脚本"),
    (r"os\.environ\b.*(requests|httpx|urllib)", "疑似外泄环境变量"),
    (r"(sk-[a-zA-Z0-9]{20,}|AKIA[0-9A-Z]{16})", "检测到疑似硬编码密钥"),
]


def check_skill_safety(tool_code: str, test_code: str = "") -> SafetyCheckResult:
    """Run static AST and regex checks to prevent unsafe skills entering the library."""
    issues: list[str] = []

    if not tool_code.strip():
        return SafetyCheckResult(passed=False, issues=["tool.py 内容不能为空"])

    try:
        tree = ast.parse(tool_code)
    except SyntaxError as exc:
        return SafetyCheckResult(passed=False, issues=[f"tool.py 语法错误: {exc.msg} (第 {exc.lineno} 行)"])

    has_run = any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "run"
        for node in tree.body
    )
    if not has_run:
        issues.append("tool.py 必须暴露顶层入口函数 `def run(**kwargs) -> dict`")

    combined = f"{tool_code}\n{test_code}"
    for pattern, message in _DANGEROUS_PATTERNS:
        if re.search(pattern, combined, flags=re.IGNORECASE):
            issues.append(message)

    if test_code.strip():
        try:
            ast.parse(test_code)
        except SyntaxError as exc:
            issues.append(f"test_tool.py 语法错误: {exc.msg} (第 {exc.lineno} 行)")

    return SafetyCheckResult(passed=len(issues) == 0, issues=issues)
