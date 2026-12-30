# Propagate

**English** | [简体中文](README.zh-CN.md)

**Propagate** is an open-source, self-driving multi-agent harness built on a supervised **LangGraph cyclic state machine**, a **dynamic role factory**, a **self-evolving skill library**, and **isolated Docker sandbox verification**.

Instead of firing a single prompt and hoping for the best, Propagate runs every task through a structured, observable, and interruptible lifecycle:

1. **Intake & Proactive Skill Lookup** — Turns a user goal into a strongly typed `MissionBrief` and checks the skill repository for reusable atomic skills.
2. **Dynamic Role Selection & Synthesis** — Matches built-in agents from `agents/registry/*.yaml` and automatically synthesizes temporary `AgentSpec` roles (with tailored `system_prompt` and `model_tier`) for uncovered capabilities such as UI design, frontend development, Playwright QA, security auditing, or SEO.
3. **Plan Compilation & Approval Gate** — Compiles a typed `ExecutionPlan` with dependencies, retries, and timeouts. Pauses cleanly for human approval under `step` or `high_risk` approval modes.
4. **Cyclic Execution, Verification & Replanning** — Drives execution through LangGraph conditional edges with automatic retry, replanning, and circuit-breaker limits (`max_retries`, `max_replans`).
5. **Supervision & Artifacts** — Streams real-time SSE events, artifacts, verification summaries, and diagnostics to a built-in React control plane.

## Key Features

- **LangGraph Cyclic Orchestration** — Real node hooks (`intake → select_agents → compile_plan → approval_gate → dispatch → execute → verify → supervisor_review → replan / finalize`) with optional PostgreSQL checkpointing.
- **Dynamic Role Factory (`agent_factory.py`)** — Combines 10 static YAML roles with on-demand dynamic `AgentSpec` synthesis when task capabilities aren't covered by the registry.
- **Multi-Vendor Model Routing (`LiteLLMProvider`)** — Built-in `mock` and OpenAI Responses providers, plus optional **LiteLLM** integration with per-role `model_tier` routing (`reasoning`, `coding`, `fast`).
- **Self-Evolving Skill Repository (`app/skills/`)** — Follows the four-step rule: **Search → Generate → Static Safety Check + Sandbox `pytest` → Register**. Supports optional **ChromaDB** vector search with a zero-dependency multilingual cosine-similarity fallback out of the box. Includes the built-in `web_scaffold` example skill.
- **Isolated Docker & QA Sandbox** — Runs code with `--network none`, CPU/memory limits, and mounted task workspaces. `deploy/docker/runner.Dockerfile` pre-installs Node.js, npm, pytest, headless **Playwright** (Chromium), and ESLint for automated web QA checks.
- **Human-in-the-Loop Safety** — Configurable approval modes (`auto`, `step`, `high_risk`) and `http_allowlist` enforcement keep network and high-risk operations under explicit control.
- **React Supervision Console (`apps/web`)** — Inspect tasks, run timelines, approval drawers, artifacts, built-in agents, profiles, and the **Skills Library** (with live semantic search and `SKILL.md` inspection).

## Project Structure

```text
propagate/
├── agents/registry/          # Built-in YAML agent definitions (10 roles)
├── apps/
│   ├── api/
│   │   ├── app/
│   │   │   ├── api/          # REST & SSE endpoints (/api/v1/tasks, /agents, /skills, /profiles, /approvals)
│   │   │   ├── harness/      # Contracts, selector, dynamic agent_factory, LangGraph state machine, checkpoints
│   │   │   ├── providers/    # Mock, OpenAI Responses, and optional LiteLLM tiered provider
│   │   │   ├── sandbox/      # Workspace isolation and configurable DockerRunner (incl. Playwright QA)
│   │   │   ├── services/     # RunService, approval, task, and SSE streaming orchestration
│   │   │   ├── skills/       # Self-evolving skill registry, static safety guard, creator, and builtin skills
│   │   │   └── tools/        # Built-in tools (files, python, shell, http_allowlist, skill_tools)
│   │   └── tests/            # Pytest unit and API integration tests
│   └── web/                  # React + Vite + TypeScript supervision console (includes Skills page)
├── deploy/
│   ├── docker/               # Dockerfiles (api, web, runner with Node/Playwright/ESLint)
│   ├── scripts/              # Build and release scripts
│   └── docker-compose*.yml   # Production and development Compose stacks
├── docs/architecture/        # Architecture docs (English & Simplified Chinese)
├── evals/                    # Golden task datasets and fixtures
├── dev.sh                    # One-command server deployment helper
├── pyproject.toml            # Python project metadata & optional extras (litellm, skills)
└── .env.example              # Environment variable template
```

## Quick Start

### Prerequisites

- **Python** `3.12+` (managed with [`uv`](https://docs.astral.sh/uv/) recommended)
- **Node.js** `20+` and `npm` (for the web console)
- **Docker** (optional for local unit tests; required for isolated sandbox and Playwright QA execution)

### 1. Backend API

```bash
cp .env.example .env
uv sync

# Optional: enable multi-vendor LiteLLM routing and ChromaDB vector search
uv sync --extra litellm --extra skills

PYTHONPATH=apps/api .venv/bin/uvicorn app.main:app --reload
```

API docs are available at `http://localhost:8000/docs`.

### 2. Web Supervision Console

```bash
cd apps/web
npm install
npm run dev
```

### 3. Build the QA Sandbox Image (Optional)

```bash
docker build -f deploy/docker/runner.Dockerfile -t propagate-runner:latest .
```

### 4. Docker Compose Deployment

Production:

```bash
cd deploy
docker compose up --build
```

Development:

```bash
cd deploy
docker compose -f docker-compose.dev.yml up --build
```

Or use the server helper script (creates `/data/propagate/{config,postgres,app}` by default):

```bash
bash ./dev.sh
# Custom directory or env file:
bash ./dev.sh --base-dir /data/my-propagate --env-file /data/my-propagate/config/prod.env
```

## Configuration

All environment variables use the `PROPAGATE_` prefix (see `.env.example`):

| Variable | Default | Description |
| --- | --- | --- |
| `PROPAGATE_DATABASE_URL` | `sqlite+aiosqlite:///./data/propagate.db` | SQLAlchemy async database URL (`postgresql+asyncpg://...` for production) |
| `PROPAGATE_DEFAULT_PROVIDER` | `mock` | Default provider: `mock`, `openai`, or `litellm` |
| `PROPAGATE_DEFAULT_MODEL` | `gpt-4.1-mini` | Fallback model name |
| `PROPAGATE_OPENAI_API_KEY` | `""` | API key for OpenAI Responses provider |
| `PROPAGATE_OPENAI_BASE_URL` | `https://api.openai.com/v1` | Base URL for OpenAI-compatible endpoints |
| `PROPAGATE_LITELLM_API_KEY` | `""` | Optional API key for LiteLLM |
| `PROPAGATE_LITELLM_BASE_URL` | `""` | Optional base URL for LiteLLM |
| `PROPAGATE_MODEL_TIER_REASONING` | `gpt-4.1` | Model used for `reasoning` tier roles |
| `PROPAGATE_MODEL_TIER_CODING` | `gpt-4.1-mini` | Model used for `coding` tier roles |
| `PROPAGATE_MODEL_TIER_FAST` | `gpt-4.1-mini` | Model used for `fast` tier roles |
| `PROPAGATE_SANDBOX_PYTHON_IMAGE` | `python:3.12-slim` | Default Docker image for Python/shell sandbox steps |
| `PROPAGATE_SANDBOX_QA_IMAGE` | `propagate-runner:latest` | Docker image for Playwright QA checks |
| `PROPAGATE_SKILLS_SIMILARITY_THRESHOLD` | `0.72` | Minimum similarity score considered a reusable skill hit |
| `PROPAGATE_SKILL_MAX_FIX_ATTEMPTS` | `3` | Retry budget for skill creation/repair |
| `PROPAGATE_MAX_STEP_RETRIES` | `2` | Circuit breaker limit for step retries |
| `PROPAGATE_MAX_RUN_REPLANS` | `3` | Circuit breaker limit for run replanning |
| `PROPAGATE_AUTH_REQUIRED` | `false` | Enforce Bearer session authentication on protected endpoints (`true` recommended in production) |
| `PROPAGATE_SESSION_TTL_HOURS` | `24` | Lifetime of issued Bearer session tokens (hours) |

## Starting the Engine Worker

The control plane (`POST /tasks`, `/approve`, `/replan`, `/reconcile`) enqueues durable jobs into the database instead of executing tools inline. Start the background worker in a separate terminal:

```bash
PYTHONPATH=apps/api .venv/bin/python -m app.engine.worker
```

## Core API Endpoints (`/api/v1`)

- **Auth & Users**: `POST /auth/bootstrap`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`, `GET/POST /users`, `PATCH /users/{user_id}` (admin only)
- **Tasks & Runs**: `GET/POST /tasks`, `GET /tasks/{task_id}`, `GET /tasks/{task_id}/runs/{run_id}`, `GET /tasks/{task_id}/runs/{run_id}/events`, `GET /tasks/{task_id}/runs/{run_id}/stream` (SSE)
- **Approvals & Lifecycle**: `POST /tasks/{task_id}/runs/{run_id}/approve`, `/reject`, `/cancel`, `/replan`, `/reconcile`, `/resume` (read-only compatibility)
- **Agents**: `GET /agents`
- **Skills Library**: `GET /skills`, `POST /skills/search`, `POST /skills/create` (supports `auto_repair` & `repair_provider`), `GET/DELETE /skills/{skill_id}`
- **Audit & Settings**: `GET /audit-logs`, `GET /settings`, `PUT /settings/{section}`, `POST /settings/test-hook`
- **Profiles**: `GET/POST /profiles`

## Testing & Verification

```bash
# Run backend unit & API tests
.venv/bin/pytest -v

# Run frontend build & tests
cd apps/web && npm run build && npx vitest run

# Release bundle script (optional --with-tests flag)
bash deploy/scripts/build_release.sh --output-dir /path/to/output --with-tests
```

## Documentation

- [Architecture Overview (English)](docs/architecture/agent-harness.md)
- [架构说明 (简体中文)](docs/architecture/agent-harness.zh-CN.md)
- [Production Architecture Blueprint v3 (English)](docs/architecture/production-blueprint.md)
- [生产级架构蓝图 v3 (简体中文)](docs/architecture/production-blueprint.zh-CN.md)
- [Golden Tasks Evaluation Guide](docs/evals/golden-tasks.md)

## Security Boundaries & Current Scope

- Supports session-based authentication (`scrypt` password hashing + SHA-256 hashed opaque Bearer tokens) and server-side RBAC (`admin`, `operator`, `viewer`). Set `PROPAGATE_AUTH_REQUIRED=true` in production and bootstrap the first admin via `POST /api/v1/auth/bootstrap` or the **Users** console page.
- All tool calls pass through `ToolGateway` (`PreToolUse` rule evaluation, digest-bound approval verification, redaction, and `AuditLog` recording).
- Docker execution runs with `--network none`; external HTTP access is routed exclusively through the `http_allowlist` tool.
- Generated skills must pass static AST/regex safety checks (`apps/api/app/skills/safety.py`) and sandbox `pytest` verification before being admitted to the shared skill repository. When Docker is unavailable, skills are not silently admitted as verified.
- Default provider is `mock`, which enables deterministic local testing without API keys. Configure `openai` or `litellm` for live LLM execution.

## License

Licensed under the [MIT License](LICENSE).
