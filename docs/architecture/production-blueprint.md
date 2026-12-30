# Propagate Production Architecture Blueprint (v3)

**English** | [简体中文](production-blueprint.zh-CN.md)

**Proposal for review, not a description of shipped features.** The first release targets one organization on a single Docker Compose host. One approval authorizes one specific operation. Closing the browser or restarting the engine must leave either a recoverable result or an explicit request for reconciliation. Shared-host Docker is not a strong isolation boundary for mutually untrusted tenants.

## 1. Feasibility and trade-offs

Keep FastAPI, PostgreSQL, LangGraph and React 19 + Vite. Start with durable PostgreSQL jobs and events consumed by a separate `engine`. Unlike inline API execution, this isolates long tasks. Unlike starting with a Redis queue, it makes approval and scheduling one database transaction without a dual write. The cost is polling and claim contention; use the measurements in section 6 to decide when to scale.

| Repository evidence | Implementation consequence |
| --- | --- |
| Shell and Python in `apps/api/app/services/run_service.py` still run fixed examples; graph construction omits a checkpointer and `resume_run` uses a separate pending-step loop | Connect real structured calls and unify initial execution and recovery. Hooks around examples are insufficient |
| `apps/api/app/api/approvals.py` ignores task and run path IDs; `apps/web/src/pages/RunDetailPage.tsx` calls `/resume` after approval | Check ownership, permissions and state on the server, schedule durably and remove the second browser request |
| `apps/api/app/api/stream.py` reloads all events every 0.5 seconds; `services/stream_service.py` allocates sequences with `max + 1` | Allocate sequences transactionally and read incrementally before adding concurrent writers |
| `apps/api/app/skills/creator.py` runs one test pass; `sandbox/docker_runner.py` defaults to the configured `python:3.12-slim` | Explicitly select a verification image containing pytest; distinguish infrastructure errors from code failures |
| `deploy/docker-compose.yml` has only web, api and postgres, publishes the database port, and the API image does not provision the Docker CLI | Expose only Web in production and move execution to a separate engine and restricted proxy |

## 2. Execution, approval and recovery

### 2.1 One invocation gateway

```text
Web → API → PostgreSQL (runs, calls, approvals, jobs, audit, events)
               ↑ ↓
             engine → PreToolUse → policy decision
                       ├─ block → record reason and stop
                       ├─ require_approval → persist wait and release worker
                       └─ allow → restricted executor → PostToolUse → result and events
```

A step may contain several invocations. The server assigns a stable `call_id` to each and stores `task_id/run_id/step_id`, role and skill versions, tool name, normalized arguments, input file digests, image digest and policy version. Freeze the execution payload and reference credentials only through controlled handles. Models propose calls, not decisions. Reject unknown tools, invalid arguments and missing grants. Examples run only in explicit mock mode.

Route shell, Python, file writes, HTTP, skills and QA through the gateway. Intersect system, caller, task, profile and role permissions; precedence is `block > require_approval > allow`. Approval never extends a grant. Block out-of-scope paths, unauthorized domains and piped remote scripts. Within authorized scope, require approval for destructive file operations, permission changes, sensitive file access, destructive SQL and forced Git operations. Test, version and attribute rule changes.

**The audit unit is a tool invocation.** AST and regex screening cannot observe every subprocess inside arbitrary code. Where individual commands need approval, accept only structured single operations, not opaque compound scripts. Scripts and skills run offline. External HTTP goes through a separate allowlist adapter that checks destinations, methods and each redirect.

### 2.2 Approval API and transaction boundary

`POST /api/v1/tasks/{task_id}/runs/{run_id}/approve` and its `/reject` sibling take `approval_id` and an optional comment. Initially allow at most one waiting call per run. A decision covers only that call, not the entire step.

1. Derive identity from the authenticated session. `Viewer` is read-only. `Operator` and `Admin` may approve only within their task scope. Verify task, run, step, call and approval relationships, expiry and payload digest.
2. In one PostgreSQL transaction, lock the run and approval, conditionally transition `pending → approved`, append audit and run events, mark the call `queued` and insert a job with unique key `resume:<call_id>`. Return `202` and the call identifier after commit. This means scheduled, not executed. Roll back everything on failure.
3. Repeating the same decision returns the existing result without another job. Return `409` for conflicting decisions or stale state, `403` for missing permission and `404` for mismatched resources. Rejection or expiry appends an event and terminates the run with a reason, without scheduling execution. Cancellation invalidates unclaimed work and pending approvals.
4. Before execution, recheck cancellation, input digests and current permissions. Changed content needs a new call and approval; revoked access blocks execution. Cancel started calls on a best-effort basis and record actual outcomes. Cancellation cannot undo external effects.

The client sends one approval request and observes state via SSE or queries. During migration `/resume` only reports scheduled state; it must not execute directly or bypass approval. Retire the shim after old clients upgrade.

### 2.3 Recovery and consistency

- **One scheduling authority:** persisted run, step and call state determines the next action. Use the same LangGraph nodes for startup and recovery. Rebuild context from storage, not process-local closures. If enabled, a PostgreSQL checkpointer uses `run_id` as stable `thread_id` to restore graph context, never to authorize execution independently. Replayed nodes check the stored `call_id` result first.
- **Short claims:** workers claim jobs with `FOR UPDATE SKIP LOCKED`, record a lease, generation and attempt count, then commit before calling a model or tool. Allow one active owner per run. Renew leases with heartbeats and reject stale generations on completion. Commit results, audit, run events and follow-up work together.
- **At-least-once delivery:** declare `side_effect_class` (`read_only` | `idempotent_write` | `non_idempotent_write`) per tool. On lease expiry, retry `read_only` or `idempotent_write` calls with backoff and escalate when the budget is exhausted. Pass `call_id` as an idempotency key for external writes where supported. If a `non_idempotent_write` may have occurred and cannot be verified, set `needs_reconciliation`, stop automatic replay and record an operator's resolution.
- **Sequential single-wait scheduling (v1):** while a run has a `waiting_approval` call, pause dispatching further steps for that run so parallel branches cannot produce a second pending approval.
- **Replayable events:** increment a per-run counter transactionally and enforce `UNIQUE(run_id, sequence)`. Emit SSE `id: sequence`, page through committed events after `Last-Event-ID` and deduplicate by sequence on the client. If the cursor predates retention, refresh the snapshot and continue from its high-water mark.

### 2.4 Audit and privacy

`Approval` and `ToolCall` hold mutable state. `AuditLog` appends events such as `requested / approved / rejected / expired / blocked / started / completed / failed / canceled` without updating old rows. Application identities may only insert and perform authorized reads. Do not start new operations if audit persistence fails. Database administrators retain administrative access; use separate write-once archival when tamper resistance is required.

Each event includes an ID, timestamp, task-through-call correlation IDs, actor and approver, role and tool versions, rules, risk, decision and a redacted argument summary. Completion adds exit code, duration and bounded redacted output. Exclude credentials and raw sensitive payloads from logs, SSE, repair prompts and exports. Filter `GET /api/v1/audit-logs` by resource permission and audit exports and configuration changes.

## 3. Dynamic role governance

Drafts are run-scoped. Published packages live in `agents/registry/<role_id>/<version>/` and contain `ROLE.yaml` plus `PROMPT.md` describing responsibilities, non-goals and output format.

```yaml
id: dyn_ui_designer
name: UI Designer
version: 1.0.0
status: draft                # draft | reviewed | published | deprecated
is_dynamic: true
model_tier: reasoning        # reasoning | coding | fast
max_turns: 3
capabilities: [ui, design, tailwind]
allowed_tools: [workspace_files, search_skill, artifact_store]
allowed_step_kinds: [analysis, report]
requires_approval_for: [shell_write, external_http]
non_goals: [Do not modify backend database schemas]
```

Validate fields, enums, budgets and tool identifiers strictly with Pydantic. Require the `dyn_` prefix and prevent replacement of built-ins. `requires_approval_for` can only tighten policy. Review permission diffs before publishing. Published content is immutable; pin versions per run and roll back by changing the default for new runs. Emergency revocations apply before execution even to pinned versions.

## 4. Skill admission and reuse

`skills/library/<skill_id>/<version>/` contains `SKILL.md`, `tool.py` exposing `def run(**kwargs) -> dict`, `test_tool.py` and an optional pinned `requirements.txt`. Example frontmatter:

```yaml
skill_id: seo_meta_generator
name: SEO Meta Generator
description: Generate HTML head tags from page metadata.
version: 1.0.0
tags: [seo, html, meta]
triggers: [generate SEO meta tags]
atomic_scope: general
input_schema:
  type: object
  required: [title, description]
  properties:
    title: { type: string }
    description: { type: string }
output_schema:
  type: object
  required: [html_head, summary]
  properties:
    html_head: { type: string }
    summary: { type: string }
verified: false
author_type: agent           # builtin | human | agent
```

1. **Search:** use `top_k=3` and `0.72` only as initial candidate settings. Calibrate per retrieval backend with labeled examples. Check publication, grants, I/O contracts and versions before reuse. Similarity is not authorization.
2. **Validate:** strictly parse metadata and JSON Schema. Reject one-off business logic, embedded credentials, invalid entry points and dangerous operations. Authors cannot self-assert `verified`. Treat code, tests and dependencies as untrusted.
3. **Verify:** use a pinned offline image containing pytest and reviewed dependencies. Run `pytest -q test_tool.py` and independent platform-owned contract and boundary tests. No runtime network installs. Empty or skipped suites and unavailable sandboxes cannot qualify for publication. Alert separately on infrastructure errors rather than asking the model to rewrite code.
4. **Repair:** send only redacted diagnostics for code failures. Allow at most three rounds including the initial attempt, repeating validation and tests each time. Quarantine failures; never execute them automatically as fallback scripts. Any separate one-off script must pass the full section 2 authorization and sandbox flow.
5. **Publish:** write an immutable package and verify its digest before registering the reviewed version and indexing job in one database transaction. The database owns publication status. Rebuild failed indexes and fall back to metadata search. Collect unregistered packages periodically. Track `usage_count`, `success_rate`, `last_verified_at`, deprecation and rollback.

## 5. Console and management

Keep React 19, TypeScript and Vite without SSR for the console. Update run details and approval interactions first. Adopt TanStack Query/Table, React Router, Tailwind CSS, shadcn/ui and lucide-react incrementally, not as release prerequisites.

- **Run detail:** distinguish waiting, queued, running, reconciliation and terminal states. A drawer shows redacted commands, input changes, risk, matched rules and approval scope. Disable duplicate submissions and refresh server state after reconnecting.
- **Administration:** users and API tokens, role and skill versions, policy and resource settings, global audit search and CSV/JSON exports. Basic authentication and resource authorization start in P0, independently of admin screens.
- **Interface:** high-contrast neutrals, one accent and explicit text labels for status. Use grouped navigation, breadcrumbs, pending counts, filterable paginated tables and monospace logs. Support keyboard use, light/dark/system themes and density preferences.

## 6. Deployment, operations and scaling

| Service | Networks | Responsibility |
| --- | --- | --- |
| `web` | `edge_net` | Only public entry, TLS termination or upstream reverse proxy, API and SSE proxy with stream buffering disabled |
| `api` | `edge_net`, `core_net` | Authentication, authorization, CRUD, approvals and SSE; port 8000 internal only |
| `engine` | `core_net`, `sandbox_ctrl_net` | Job claims, model orchestration and tool gateway; controlled egress for model and HTTP requests |
| `postgres` | `core_net` | State, jobs, events, audit and optional checkpoints; no host port |
| `sandbox-proxy` | `sandbox_ctrl_net` | Authenticated restricted run, inspect and terminate requests from the engine; ephemeral runner lifecycle |

- **Execution boundary:** neither API nor engine mounts the Docker socket. The proxy accepts trusted image digests, workspace IDs and bounded parameters, not arbitrary Docker flags. Resolve IDs to per-run directories on dedicated volumes, never interpreting an engine-local temporary path as a host path. Use non-root runners, read-only roots, isolated writable workspaces, no network and CPU, memory, process, output and time limits. Terminate by container ID on timeout and periodically reap orphans.
- **Startup and recovery:** wait for dependency health, apply versioned migrations once, then enable API and engine readiness. Persist the database, workspaces, artifacts and versioned packages separately. Back up the database and referenced files at a consistent recovery point. Pause consumers on restore, verify digests and unresolved effects, rebuild indexes and only then resume.
- **Scaling triggers:** monitor oldest ready job age, approval-to-start latency, expired leases, reconciliation backlog, SSE lag and database load. When load tests show polling or fanout compromising latency targets, add Redis as a sixth service for post-commit wake-ups and event fanout. Database polling still recovers lost notices. Deploy ChromaDB separately only when replicas require shared vector search.

## 7. Delivery sequence and release gates

| Phase | Scope | Exit criteria |
| --- | --- | --- |
| P0: trusted calls | Basic identity and authorization, real invocation contracts, approval transaction, append-only audit and single-request UI | With a controlled test executor, reject cross-task decisions, create one job for concurrent approvals, never execute the original call after rejection, expiry or digest change, and roll back on audit failure |
| P1: production execution | Five-service deployment, unified recovery, leases, sandbox proxy, incremental SSE and restore | Generate and verify an artifact with a real runner. Close the browser and restart the engine after approval commit; work resumes. No blind replay after a crash following an external write. Replay missed events, reap timed-out runners and complete a restore drill |
| P2: roles and skills | Strict contracts, reviewed publication, offline verification and rollback | Reject excessive grants, empty tests and failed versions. Published versions remain callable by ID with the index offline. Rollback preserves active pins |
| P3: console and scaling | Management screens, audit export, themes and measured scaling | Verify read and export scope by role; record concurrency and latency percentiles under load. If Redis is enabled, approval recovery still works during its outage |

**Cutover and rollback:** add schema changes first, deploy the compatible API, then update the client and stop legacy execution. Drain or reconcile old runs before enabling new consumers. Never let both executors own a run. Pause new jobs during rollback, retain audit and unresolved records, and never replay states an older version cannot interpret. Restrict execution to controlled testing until P1 passes; keep shared dynamic skill publication disabled until P2 passes.
