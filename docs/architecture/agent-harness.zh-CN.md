# Propagate 架构说明

[English](agent-harness.md) | **简体中文**

Propagate 采用以任务为核心（mission-first）的自驱多智能体 harness 架构。任务先被整理为 `MissionBrief`，再经静态选配与动态角色合成编译为强类型 `ExecutionPlan`，最终进入可监督、可审批、可重试与可熔断的 **LangGraph** 状态机执行链路。

## 核心模块

- **`apps/api/app/harness/contracts.py`** — 定义 `MissionBrief`、`AgentSpec`（含 `system_prompt`、`is_dynamic`、`model_tier`）、`PlanStep`（含 `skill_id`、`qa_playwright`）、`ExecutionPlan`、`VerificationResult` 和 `StepAssessment` 等强类型契约。
- **`apps/api/app/harness/selector.py`** — 从任务目标、约束与交付物中推断能力需求，匹配 `agents/registry/` 中的静态 YAML 角色，强制补齐 `supervisor`、`verifier`、`reporter`，并输出 `uncovered_requirements`。
- **`apps/api/app/harness/agent_factory.py`** — 对静态注册表未覆盖的能力（UI 设计、前端研发、Playwright QA、安全审计、SEO 等）按需合成临时 `AgentSpec`；真实 provider 走结构化输出，`mock` 模式下走内置模板兜底。
- **`apps/api/app/harness/graph.py`** — 实现可注入 `GraphRuntimeHooks` 的 LangGraph 循环图（`intake → select_agents → compile_plan → approval_gate → dispatch → execute → verify → supervisor_review → replan / finalize`），支持人工审批暂停、失败重试、重规划及 `max_retries` / `max_replans` 熔断。
- **`apps/api/app/services/run_service.py`** — 通过 `build_task_graph()` 驱动任务执行，启动时主动检索技能库，推送 SSE 事件（`skills_searched`、`agents_synthesized`、`replan_triggered` 等），并处理审批恢复与最终验收汇总。

## 模型层与沙盒

- **模型提供方（`apps/api/app/providers/`）** — 支持 `mock`、`openai`（Responses API）以及可选的 `litellm`，按 `model_tier`（`reasoning` / `coding` / `fast`）路由不同性价比模型。
- **Docker 沙盒（`apps/api/app/sandbox/docker_runner.py`）** — 默认以 `--network none`、CPU/内存限制和工作区挂载运行代码；支持通过 `PROPAGATE_SANDBOX_PYTHON_IMAGE` 与 `PROPAGATE_SANDBOX_QA_IMAGE` 切换镜像（`deploy/docker/runner.Dockerfile` 预装 Node.js、pytest、Playwright 与 ESLint）。
- **受控网络策略（`apps/api/app/tools/http_allowlist.py`）** — 外部 HTTP 请求不走容器网络，而是统一经宿主机白名单工具受控放行。

## 自进化技能库

- **`apps/api/app/skills/safety.py`** — 静态 AST/正则安全检查，校验顶层 `def run(**kwargs) -> dict` 入口，拦截高危命令（`rm -rf`、`os.system`、`shell=True`、`eval`/`exec`、环境变量外泄及硬编码密钥）。
- **`apps/api/app/skills/registry.py`** — 每个技能按 `SKILL.md` + `tool.py` + `test_tool.py` 目录规范存储；支持可选 **ChromaDB** 向量检索，并内置中英文分词余弦相似度兜底。
- **`apps/api/app/skills/creator.py`** — 执行「安全检查 → 沙盒 `pytest` 自测 → 入库更新索引」流程，防止劣质或危险技能污染公共仓库。
- **`apps/api/app/tools/skill_tools.py` & `apps/api/app/api/skills.py`** — 暴露 `search_skill` / `create_skill` 元工具与 `/api/v1/skills` REST 接口。
- **`apps/api/app/skills/builtin/web_scaffold/`** — 预置的响应式网页脚手架示例技能。

## 控制面（`apps/web`）

React 监督台对接 `/api/v1`，提供任务收件箱、运行详情（Mission、计划、步骤、审批、产物、时间线、验证汇总）、智能体目录、**自进化技能库**（支持语义检索与查看 `SKILL.md`）、环境配置和评估场景视图。
