# Propagate

[English](README.md) | **简体中文**

**Propagate** 是一款开源的**自驱多智能体执行与监督框架（Self-Driving Multi-Agent Harness）**，采用 **LangGraph 循环状态机 + 动态角色工厂 + 自进化技能库 + Docker 沙盒验证** 架构。

它不是单次 prompt 调用器，而是把每个任务放进一条结构化、可观测、可暂停审批、可熔断的完整执行链：

1. **任务整理与主动技能检索** — 将用户目标整理为强类型 `MissionBrief`，并在启动阶段自动检索技能库中可复用的原子技能。
2. **动态角色选配与合成** — 优先匹配 `agents/registry/*.yaml` 中的内置角色；遇到未覆盖能力（如 UI 设计、前端开发、Playwright QA、安全审计、SEO）时，由动态角色工厂按需合成带 `system_prompt` 和 `model_tier` 的临时 `AgentSpec`。
3. **执行计划编译与审批门禁** — 编译强类型 `ExecutionPlan`（含依赖、重试与超时），在 `step` 或 `high_risk` 模式下自动暂停等待人工审批。
4. **循环执行、验收与重规划** — 通过 LangGraph 条件边真实驱动重试、重规划与熔断（`max_retries`、`max_replans`）。
5. **实时监督与产物管理** — 通过 SSE 将运行事件、审批请求、产物与诊断信息实时推送至 React 控制面。

## 核心特性

- **LangGraph 循环编排** — 完整的 `intake → select_agents → compile_plan → approval_gate → dispatch → execute → verify → supervisor_review → replan / finalize` 节点图与条件路由，支持接入 PostgreSQL Checkpoint。
- **动态角色工厂（`agent_factory.py`）** — 结合 10 个静态 YAML 角色与按需生成的临时 `AgentSpec`，覆盖开放式任务场景。
- **多厂商模型分层路由（`LiteLLMProvider`）** — 内置 `mock` 与 OpenAI Responses provider，同时提供可选的 **LiteLLM** 接入，按 `AgentSpec.model_tier`（`reasoning` / `coding` / `fast`）自动路由模型。
- **自进化技能仓库（`app/skills/`）** — 严格执行「先检索 → 再生成 → 静态安全检查 + 沙盒 `pytest` 自测 → 最后入库」四步准入规则。支持可选 **ChromaDB** 向量检索，并内置零依赖的中英文分词余弦相似度兜底。预置 `web_scaffold` 响应式网页脚手架示例技能。
- **隔离 Docker 与 Playwright QA 沙盒** — 容器默认 `--network none`，支持 CPU/内存限制与工作区挂载。`deploy/docker/runner.Dockerfile` 预装 Node.js、npm、pytest、无头 **Playwright**（Chromium）与 ESLint。
- **人工审批与安全边界** — 支持 `auto` / `step` / `high_risk` 审批模式及 `http_allowlist` 域名/方法白名单控制。
- **React 监督台（`apps/web`）** — 提供任务、运行详情、审批抽屉、产物、智能体目录、环境配置以及全新的**自进化技能库**页面（支持实时语义检索与查看 `SKILL.md`）。

## 项目结构

```text
propagate/
├── agents/registry/          # 内置 YAML 智能体定义（10 个角色）
├── apps/
│   ├── api/
│   │   ├── app/
│   │   │   ├── api/          # REST 与 SSE 接口（/api/v1/tasks, /agents, /skills, /profiles, /approvals）
│   │   │   ├── harness/      # 契约、选配器、动态角色工厂、LangGraph 状态机、Checkpoints
│   │   │   ├── providers/    # Mock、OpenAI Responses 与可选 LiteLLM 分层路由
│   │   │   ├── sandbox/      # 工作区隔离与可配置 DockerRunner（含 Playwright QA）
│   │   │   ├── services/     # RunService、审批、任务与 SSE 事件流服务
│   │   │   ├── skills/       # 技能注册表、静态安全检查、技能生成器与内置示例技能
│   │   │   └── tools/        # 内置工具（文件、python、shell、http_allowlist、skill_tools）
│   │   └── tests/            # Pytest 单元与接口测试
│   └── web/                  # React + Vite + TypeScript 监督台（含技能库页面）
├── deploy/
│   ├── docker/               # Dockerfiles（api、web、预装 Node/Playwright/ESLint 的 runner）
│   ├── scripts/              # 构建与打包发布脚本
│   └── docker-compose*.yml   # 生产与开发态 Compose 配置
├── docs/architecture/        # 中英文架构说明文档
├── evals/                    # Golden task 数据集与 fixtures
├── dev.sh                    # 服务器一键部署脚本
├── pyproject.toml            # Python 项目配置与可选依赖组（litellm, skills）
└── .env.example              # 环境变量模板
```

## 快速开始

### 环境要求

- **Python** `3.12+`（推荐使用 [`uv`](https://docs.astral.sh/uv/)）
- **Node.js** `20+` 与 `npm`（用于前端监督台）
- **Docker**（跑纯本地单测可选；真实沙盒隔离执行与 Playwright QA 检查必需）

### 1. 启动后端 API

```bash
cp .env.example .env
uv sync

# 可选：安装 LiteLLM 多模型路由与 ChromaDB 向量检索支持
uv sync --extra litellm --extra skills

PYTHONPATH=apps/api .venv/bin/uvicorn app.main:app --reload
```

访问 `http://localhost:8000/docs` 查看交互式 API 文档。

### 2. 启动前端监督台

```bash
cd apps/web
npm install
npm run dev
```

### 3. 构建 QA 沙盒镜像（可选）

```bash
docker build -f deploy/docker/runner.Dockerfile -t propagate-runner:latest .
```

### 4. Docker Compose 部署

生产态：

```bash
cd deploy
docker compose up --build
```

开发态：

```bash
cd deploy
docker compose -f docker-compose.dev.yml up --build
```

或使用根目录一键部署脚本（默认自动创建 `/data/propagate/{config,postgres,app}`）：

```bash
bash ./dev.sh
# 自定义目录或配置文件：
bash ./dev.sh --base-dir /data/my-propagate --env-file /data/my-propagate/config/prod.env
```

## 配置说明

所有环境变量统一使用 `PROPAGATE_` 前缀（完整模板见 `.env.example`）：

| 变量名 | 默认值 | 说明 |
| --- | --- | --- |
| `PROPAGATE_DATABASE_URL` | `sqlite+aiosqlite:///./data/propagate.db` | SQLAlchemy 异步连接串（生产建议 `postgresql+asyncpg://...`） |
| `PROPAGATE_DEFAULT_PROVIDER` | `mock` | 默认模型提供方：`mock`、`openai` 或 `litellm` |
| `PROPAGATE_DEFAULT_MODEL` | `gpt-4.1-mini` | 默认兜底模型 |
| `PROPAGATE_OPENAI_API_KEY` | `""` | OpenAI Responses API Key |
| `PROPAGATE_OPENAI_BASE_URL` | `https://api.openai.com/v1` | OpenAI 兼容端点地址 |
| `PROPAGATE_LITELLM_API_KEY` | `""` | LiteLLM API Key（可选） |
| `PROPAGATE_LITELLM_BASE_URL` | `""` | LiteLLM 自定义端点（可选） |
| `PROPAGATE_MODEL_TIER_REASONING` | `gpt-4.1` | `reasoning` 强推理分层模型 |
| `PROPAGATE_MODEL_TIER_CODING` | `gpt-4.1-mini` | `coding` 编码分层模型 |
| `PROPAGATE_MODEL_TIER_FAST` | `gpt-4.1-mini` | `fast` 快速执行分层模型 |
| `PROPAGATE_SANDBOX_PYTHON_IMAGE` | `python:3.12-slim` | Python / Shell 沙盒默认镜像 |
| `PROPAGATE_SANDBOX_QA_IMAGE` | `propagate-runner:latest` | Playwright QA 检查镜像 |
| `PROPAGATE_SKILLS_SIMILARITY_THRESHOLD` | `0.72` | 技能检索命中的最低相似度阈值 |
| `PROPAGATE_SKILL_MAX_FIX_ATTEMPTS` | `3` | 技能自研修复最大尝试次数 |
| `PROPAGATE_MAX_STEP_RETRIES` | `2` | 单步骤最大重试次数（熔断） |
| `PROPAGATE_MAX_RUN_REPLANS` | `3` | 单次运行最大重规划次数（熔断） |
| `PROPAGATE_AUTH_REQUIRED` | `false` | 是否强制要求 Bearer 会话认证（生产环境建议设为 `true`） |
| `PROPAGATE_SESSION_TTL_HOURS` | `24` | 会话 Token 有效期（小时） |

## 启动独立执行引擎（Engine Worker）

控制面（`POST /tasks`、`/approve`、`/replan`、`/reconcile`）只负责向数据库投递持久化作业，不会在请求内直接执行工具。请在独立终端启动后台 Worker：

```bash
PYTHONPATH=apps/api .venv/bin/python -m app.engine.worker
```

## 核心 API 接口（`/api/v1`）

- **认证与用户管理**：`POST /auth/bootstrap`、`POST /auth/login`、`POST /auth/logout`、`GET /auth/me`、`GET/POST /users`、`PATCH /users/{user_id}`（仅 `admin`）
- **任务与运行**：`GET/POST /tasks`、`GET /tasks/{task_id}`、`GET /tasks/{task_id}/runs/{run_id}`、`GET /tasks/{task_id}/runs/{run_id}/events`、`GET /tasks/{task_id}/runs/{run_id}/stream`（SSE）
- **审批与生命周期**：`POST /tasks/{task_id}/runs/{run_id}/approve`、`/reject`、`/cancel`、`/replan`、`/reconcile`、`/resume`（只读兼容接口）
- **智能体目录**：`GET /agents`
- **技能仓库**：`GET /skills`、`POST /skills/search`、`POST /skills/create`（支持 `auto_repair` 与 `repair_provider`）、`GET/DELETE /skills/{skill_id}`
- **审计与系统设置**：`GET /audit-logs`、`GET /settings`、`PUT /settings/{section}`、`POST /settings/test-hook`
- **环境配置**：`GET/POST /profiles`

## 测试与打包

```bash
# 运行全部后端单元与接口测试
.venv/bin/pytest -v

# 运行前端构建与测试
cd apps/web && npm run build && npx vitest run

# 服务器构建打包脚本（加 --with-tests 可先跑测试）
bash deploy/scripts/build_release.sh --output-dir /path/to/output --with-tests
```

## 相关文档

- [Architecture Overview (English)](docs/architecture/agent-harness.md)
- [架构说明 (简体中文)](docs/architecture/agent-harness.zh-CN.md)
- [Production Architecture Blueprint v3 (English)](docs/architecture/production-blueprint.md)
- [生产级架构蓝图 v3 (简体中文)](docs/architecture/production-blueprint.zh-CN.md)
- [Golden Tasks 评估指南](docs/evals/golden-tasks.md)

## 安全边界与当前范围

- 内置基于数据库的会话认证（`scrypt` 密码哈希 + SHA-256 哈希存储的 Bearer Token）与服务端 RBAC（`admin` / `operator` / `viewer`）。生产环境请设置 `PROPAGATE_AUTH_REQUIRED=true`，并通过 `POST /api/v1/auth/bootstrap` 或控制台「用户管理」页面初始化首个管理员。
- 所有工具调用统一经由 `ToolGateway`（`PreToolUse` 规则拦截、摘要绑定审批校验、敏感信息脱敏与 `AuditLog` 留痕）。
- Docker 沙盒默认以 `--network none` 运行，外部 HTTP 请求统一走 `http_allowlist` 工具受控放行。
- 新生成的技能必须通过静态 AST/正则安全检查（`apps/api/app/skills/safety.py`）和沙盒 `pytest` 测试后才会入库；无 Docker 环境时不会静默标记为已验证。
- 默认使用 `mock` provider 便于无密钥快速验证；真实模型调用请配置 `openai` 或 `litellm`。

## 开源协议

基于 [MIT License](LICENSE) 开源。
