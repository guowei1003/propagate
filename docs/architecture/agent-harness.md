# Propagate Architecture Guide

**English** | [简体中文](agent-harness.zh-CN.md)

Propagate is designed as a mission-first, self-driving multi-agent harness. Every task is normalized into a `MissionBrief`, mapped to static and dynamically synthesized agents, compiled into a strongly typed `ExecutionPlan`, and executed through a supervised **LangGraph** state machine.

## Core Modules

- **`apps/api/app/harness/contracts.py`** — Defines Pydantic contracts for `MissionBrief`, `AgentSpec` (including `system_prompt`, `is_dynamic`, and `model_tier`), `PlanStep` (including `skill_id` and `qa_playwright`), `ExecutionPlan`, `VerificationResult`, and `StepAssessment`.
- **`apps/api/app/harness/selector.py`** — Infers required capabilities from task goals, constraints, and deliverables, selects matching YAML roles from `agents/registry/`, enforces mandatory roles (`supervisor`, `verifier`, `reporter`), and reports `uncovered_requirements`.
- **`apps/api/app/harness/agent_factory.py`** — Synthesizes temporary `AgentSpec` definitions for uncovered capabilities (e.g., UI design, frontend development, Playwright QA, security auditing, SEO), using structured LLM output on live providers or deterministic templates in `mock` mode.
- **`apps/api/app/harness/graph.py`** — Implements the cyclic LangGraph topology (`intake → select_agents → compile_plan → approval_gate → dispatch → execute → verify → supervisor_review → replan / finalize`) with injectable `GraphRuntimeHooks`, approval pauses, retries, replanning, and circuit breakers (`max_retries`, `max_replans`).
- **`apps/api/app/services/run_service.py`** — Drives task execution through `build_task_graph()`, triggers proactive skill lookup at intake, emits SSE events (`skills_searched`, `agents_synthesized`, `replan_triggered`, etc.), and handles approval resume and final verification summaries.

## Providers & Sandbox

- **Model Providers (`apps/api/app/providers/`)** — Supports `mock`, `openai` (Responses API), and optional `litellm` with `model_tier` routing (`reasoning`, `coding`, `fast`).
- **Docker Sandbox (`apps/api/app/sandbox/docker_runner.py`)** — Executes code with `--network none`, CPU/memory caps, and mounted task workspaces. Supports configurable images via `PROPAGATE_SANDBOX_PYTHON_IMAGE` and `PROPAGATE_SANDBOX_QA_IMAGE` (see `deploy/docker/runner.Dockerfile`, which pre-installs Node.js, pytest, Playwright, and ESLint).
- **Network Policy (`apps/api/app/tools/http_allowlist.py`)** — External HTTP requests stay outside the container and pass through explicit domain/method allowlists.

## Self-Evolving Skill Library

- **`apps/api/app/skills/safety.py`** — Static AST and regex checks enforcing a top-level `def run(**kwargs) -> dict` entrypoint while blocking dangerous commands (`rm -rf`, `os.system`, `shell=True`, `eval`/`exec`, env exfiltration, hardcoded secrets).
- **`apps/api/app/skills/registry.py`** — Stores each skill as `SKILL.md` + `tool.py` + `test_tool.py`. Uses optional **ChromaDB** vector indexing with a built-in multilingual cosine-similarity fallback.
- **`apps/api/app/skills/creator.py`** — Runs safety checks and sandbox `pytest` verification before admitting any generated skill into the shared library.
- **`apps/api/app/tools/skill_tools.py` & `apps/api/app/api/skills.py`** — Exposes `search_skill` / `create_skill` agent tools and `/api/v1/skills` REST endpoints.
- **`apps/api/app/skills/builtin/web_scaffold/`** — Built-in example skill demonstrating the standard package layout and test suite.

## Control Plane (`apps/web`)

The React supervision console connects to `/api/v1` and provides views for Tasks, Run Supervision (Mission, Plan, Steps, Approvals, Artifacts, Timeline, Verification), Built-in Agents, **Skills Library** (semantic search + `SKILL.md` viewer), Profiles, and Evals.
