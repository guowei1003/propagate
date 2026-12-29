# Propagate 生产级架构蓝图（v3）

[English](production-blueprint.md) | **简体中文**

**评审稿，非已上线功能说明。** 首个发布目标是单组织、单机 Docker Compose 部署：用户批准一次，系统只执行获批的操作；即使浏览器断开、引擎重启，也能查明执行结果或明确提示需要人工核对。不把共享宿主机上的 Docker 容器作为不可信多租户的强隔离边界。

## 1. 可行性与取舍

保留 FastAPI、PostgreSQL、LangGraph 和 React 19 + Vite。先用 PostgreSQL 持久化作业和事件，独立 `engine` 消费作业。相比在 API 请求内续跑，这能隔离长任务；相比首版就引入 Redis 队列，审批和入队可以共用一个数据库事务，减少双写故障。代价是数据库轮询和领取竞争，按第 6 节的指标决定是否扩容。

| 当前仓库证据 | 对实施的影响 |
| --- | --- |
| `apps/api/app/services/run_service.py` 的 Shell、Python 分支仍执行固定示例；构图未传入检查点，`resume_run` 另走待执行步骤循环 | 先接入真实、结构化的工具调用，再统一首次执行与恢复入口。不能只给示例命令加 Hook |
| `apps/api/app/api/approvals.py` 未使用路径中的任务和运行 ID；`apps/web/src/pages/RunDetailPage.tsx` 先批准再调用 `/resume` | 服务端核对归属、权限和当前状态，负责可靠调度；前端移除第二次请求 |
| `apps/api/app/api/stream.py` 每 0.5 秒重读全部事件；`services/stream_service.py` 用 `max + 1` 分配序号 | 多写入方上线前改为事务内分配序号，按游标增量读取 |
| `apps/api/app/skills/creator.py` 只执行一轮测试；`sandbox/docker_runner.py` 默认使用配置中的 `python:3.12-slim` | 显式选择预装 pytest 的验证镜像，区分基础设施故障与代码失败 |
| `deploy/docker-compose.yml` 只有 web、api、postgres；数据库映射宿主机端口，API 镜像未配置 Docker CLI | 生产环境只暴露 Web，执行能力移到独立引擎和受限代理 |

## 2. 执行、审批与恢复

### 2.1 统一调用入口

```text
Web → API → PostgreSQL（运行、调用、审批、作业、审计、事件）
               ↑ ↓
             engine → PreToolUse → 策略决策
                       ├─ block → 记录原因，停止
                       ├─ require_approval → 持久化等待状态，释放 Worker
                       └─ allow → 受限执行器 → PostToolUse → 结果与事件
```

每个步骤可包含多次调用。服务端为每次调用生成稳定的 `call_id`，保存 `task_id/run_id/step_id`、角色与技能版本、工具名、规范化参数、输入文件摘要、镜像摘要和策略版本。执行内容冻结，凭据只保存受控引用。模型只能提交候选调用，不能指定审批结果。未知工具、非法参数和缺失授权一律拒绝，示例执行仅用于显式 Mock 模式。

工具网关覆盖 Shell、Python、文件写入、HTTP、技能和 QA。有效权限取系统、调用者、任务、Profile 与角色授权的交集，优先级为 `block > require_approval > allow`。审批不能扩大授权。默认阻止越界路径、未授权域名和远程脚本管道执行；授权范围内的破坏性文件操作、权限变更、敏感文件访问、破坏性 SQL、强制 Git 操作需要审批。规则变更须经过测试、版本化并记录操作者。

**审计粒度是一次工具调用。** AST 和正则用于筛查，不能观察任意脚本内部的每个子进程。要求逐条审批时只接受结构化单操作，不接受任意复合脚本。脚本和技能在离线沙盒运行；外部 HTTP 只能经独立白名单适配器，逐次校验目标、方法和重定向。

### 2.2 审批 API 与事务边界

`POST /api/v1/tasks/{task_id}/runs/{run_id}/approve` 和同路径的 `/reject` 接收 `approval_id` 与可选评论。首版每个运行最多有一个待审批调用，审批只授权该调用，不解除整个步骤的限制。

1. 从认证会话获取身份。`Viewer` 只读；`Operator` 和 `Admin` 仅能审批其有权访问的任务。校验任务、运行、步骤、调用与审批的关联、有效期及调用摘要。
2. 在同一 PostgreSQL 事务内锁定运行与审批，条件更新 `pending → approved`，追加审计和运行事件，将调用置为 `queued`，插入唯一键为 `resume:<call_id>` 的作业。提交后返回 `202` 和调用标识；表示已排队，不表示已执行。事务失败则全部回滚。
3. 同一决定重试返回已有结果，不新增作业；相反决定或失效状态返回 `409`，无权限返回 `403`，资源不匹配返回 `404`。拒绝或过期时追加事件、终止当前运行并说明原因，不投递执行作业。取消使未领取作业及待审批项失效。
4. 引擎执行前再次检查取消状态、输入摘要和当前权限。内容变化需要新调用和新审批；授权撤销则阻止执行。已开始的调用尽力取消并记录实际结果，不能承诺撤销已发生的外部操作。

前端只发一次审批请求，通过 SSE 或查询读取状态。迁移期 `/resume` 仅返回已调度状态，不得直接执行或绕过审批；所有旧客户端升级后移除兼容入口。

### 2.3 故障恢复与一致性

- **唯一调度来源**：数据库中的运行、步骤和调用状态决定下一步。首次执行和恢复走同一套 LangGraph 节点；从持久化状态重建上下文，不依赖进程内闭包。若启用 PostgreSQL Checkpointer，以 `run_id` 作为稳定的 `thread_id`，仅恢复图上下文，不单独授权执行。重放节点先查 `call_id` 对应的结果。
- **短事务领取**：Worker 用 `FOR UPDATE SKIP LOCKED` 领取作业，记录租约、代次和尝试次数，提交后再调用模型或工具。每个运行只允许一个有效执行者；心跳续租，旧代次不得提交结果。结果、审计、运行事件及后续作业在同一事务提交。
- **按至少一次投递设计**：每个工具契约显式声明 `side_effect_class`（`read_only` | `idempotent_write` | `non_idempotent_write`）。租约过期后，仅对 `read_only` 或 `idempotent_write` 调用按退避策略重试，超过预算转人工处理。外部写入优先传递 `call_id` 作为幂等键。若 `non_idempotent_write` 操作可能已生效且无法核实，置为 `needs_reconciliation`，停止自动重放，由操作员核对并记录决定。
- **单待审批串行调度（v1）**：同一运行存在 `waiting_approval` 调用时暂停派发后续步骤，避免并行分支产生第二个待审批项。
- **事件回放**：事务内递增每个运行的计数器，约束 `UNIQUE(run_id, sequence)`。SSE 设置 `id: sequence`，从 `Last-Event-ID` 之后分页读取已提交事件；客户端按序号去重。游标早于保留窗口时先刷新快照，再从快照水位继续。

### 2.4 审计与隐私

`Approval` 和 `ToolCall` 保存可变状态；`AuditLog` 只追加 `requested / approved / rejected / expired / blocked / started / completed / failed / canceled` 等事件，不更新旧行。应用账号仅可插入和按授权查询，审计写入失败时不得启动新操作。数据库管理员仍有管理权限；有防篡改合规要求时另行归档到不可改写存储。

每条事件包含事件 ID、时间、任务至调用的关联 ID、操作者与审批人、角色和工具版本、命中规则、风险、决策、脱敏参数摘要；结束事件补充退出码、耗时、截断且脱敏的输出。凭据及原始敏感载荷不得写入日志、SSE、模型修复提示或导出文件。`GET /api/v1/audit-logs` 按资源权限过滤，导出与配置变更同样留痕。

## 3. 动态角色治理

草稿仅在当前运行可见。发布包保存在 `agents/registry/<role_id>/<version>/`，包含 `ROLE.yaml` 与描述职责、禁止行为及输出格式的 `PROMPT.md`。

```yaml
id: dyn_ui_designer
name: UI 设计师
version: 1.0.0
status: draft                # draft | reviewed | published | deprecated
is_dynamic: true
model_tier: reasoning        # reasoning | coding | fast
max_turns: 3
capabilities: [ui, design, tailwind]
allowed_tools: [workspace_files, search_skill, artifact_store]
allowed_step_kinds: [analysis, report]
requires_approval_for: [shell_write, external_http]
non_goals: [禁止修改后端数据库结构]
```

Pydantic 严格校验字段、枚举、预算和工具标识。动态角色必须使用 `dyn_` 前缀，不得覆盖内置角色。`requires_approval_for` 只能收紧限制。审核人查看权限差异后发布；已发布内容不可原地修改，运行固定版本，回滚仅切换新运行的默认版本。紧急撤权在执行前立即生效。

## 4. 技能准入与复用

`skills/library/<skill_id>/<version>/` 包含 `SKILL.md`、提供 `def run(**kwargs) -> dict` 的 `tool.py`、`test_tool.py` 及可选的锁定依赖文件 `requirements.txt`。示例 Frontmatter：

```yaml
skill_id: seo_meta_generator
name: SEO Meta 生成器
description: 根据页面元数据生成 HTML 头部标签。
version: 1.0.0
tags: [seo, html, meta]
triggers: [生成 SEO meta 标签]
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

1. **检索**：`top_k=3`、`0.72` 仅为初始候选阈值。按检索后端用标注样本校准；复用前核对发布状态、权限、输入输出契约及版本。相似度不是授权依据。
2. **校验**：严格解析元数据和 JSON Schema，拒绝一次性业务逻辑、硬编码凭据、非法入口和危险操作。生成者不能自证 `verified`。代码、测试及依赖均视为不可信输入。
3. **验证**：使用预装 pytest 和已审依赖的固定镜像，断网运行 `pytest -q test_tool.py` 及平台维护的独立契约、边界测试。禁止运行时联网安装。空测试、未执行测试或沙盒不可用均不得发布；基础设施故障单独告警，不让模型改写代码。
4. **修复**：代码失败时仅回传脱敏诊断，含首次在内最多 3 轮，每轮重新校验和测试。失败版本隔离保存，不自动降级执行。确需一次性脚本时重新走第 2 节的完整授权与沙盒流程。
5. **发布**：先写入不可变版本包并核对摘要，再在数据库事务中登记已审核版本与索引作业。数据库是发布状态的唯一依据；索引失败可重建，检索降级为元数据查询。未登记的包定期清理。记录 `usage_count`、`success_rate`、`last_verified_at`，支持停用和回滚。

## 5. 控制台与管理模块

保留 React 19、TypeScript 和 Vite，不为后台引入 SSR。先改运行详情与审批交互，再按需引入 TanStack Query/Table、React Router、Tailwind CSS、shadcn/ui 和 lucide-react，不以全站迁移作为上线条件。

- **运行详情**：展示待审批、已排队、运行中、待核对和终态。抽屉显示脱敏命令、输入差异、风险、命中规则和审批范围。提交中禁用重复操作；断线重连后按服务端状态刷新。
- **管理模块**：用户与 API Token、角色和技能版本、系统规则与资源限额、全局审计检索及 CSV/JSON 导出。基础鉴权和资源授权从 P0 启用，不依赖管理页面交付。
- **界面规范**：中性色、高对比度、单一强调色；状态同时显示文字。分组侧栏、面包屑、待审批计数、可筛选分页表格和等宽日志。支持键盘操作、浅色/深色/跟随系统及密度偏好。

## 6. 部署、运维与扩容

| 服务 | 网络 | 职责 |
| --- | --- | --- |
| `web` | `edge_net` | 唯一对外入口，TLS 终止或接入上游反代，代理 API 和 SSE，关闭流式响应缓冲 |
| `api` | `edge_net`, `core_net` | 认证、授权、CRUD、审批、SSE；仅内部监听 8000 |
| `engine` | `core_net`, `sandbox_ctrl_net` | 领取作业、编排模型、调用工具网关；外部模型和 HTTP 经受控出口 |
| `postgres` | `core_net` | 状态、作业、事件、审计和可选检查点，不映射宿主机端口 |
| `sandbox-proxy` | `sandbox_ctrl_net` | 仅接受认证引擎的受限运行、查询和终止请求，管理临时 Runner |

- **执行边界**：API 和引擎不挂载 Docker Socket。代理不透传任意 Docker 参数，只接受受信镜像摘要、工作区 ID 和限额内的运行参数。代理将 ID 映射到专用卷中的运行目录，不使用引擎容器内的临时路径作为宿主机路径。Runner 使用非 root、只读根文件系统、独立可写工作区、禁网及 CPU、内存、进程数、输出和时间上限。超时按容器 ID 终止并回收，定期清理孤儿容器。
- **启动与恢复**：健康检查通过后执行单次版本化迁移，再开放 API 和引擎就绪探针。独立持久化数据库、工作区、产物及版本包。备份包含数据库和同一恢复点引用的文件；恢复时先暂停消费，核对摘要及未决副作用，重建索引后再放行。
- **扩容条件**：监控最老待领取作业年龄、审批至启动延迟、租约超时、待核对数量、SSE 延迟和数据库负载。压测确认轮询或广播影响目标延迟后，再增加第六个服务 Redis，做提交后唤醒与事件广播；通知丢失时仍由数据库补偿。多副本需要共享向量检索时再独立部署 ChromaDB。

## 7. 实施顺序与验收

| 阶段 | 交付范围 | 放行条件 |
| --- | --- | --- |
| P0：可信调用 | 基础身份与授权、真实工具契约、审批事务、只追加审计、单次审批 UI | 用受控测试执行器验证：跨任务审批失败；并发批准只创建一个作业；拒绝、过期、摘要变化均不执行原调用；审计写入失败时回滚 |
| P1：生产执行 | 五服务部署、统一恢复路径、租约、沙盒代理、增量 SSE、备份恢复 | 用真实 Runner 生成并校验产物；审批提交后关闭浏览器并重启引擎仍可续跑；外部写入后崩溃不盲目重放；断线补齐事件，超时无残留容器，完成恢复演练 |
| P2：角色与技能 | 严格契约、审核发布、离线验证、版本回滚 | 越权角色、空测试及验证失败版本不能发布；索引离线不影响已发布版本按 ID 调用；回滚不改变运行中版本 |
| P3：控制台与扩容 | 管理模块、审计导出、主题和按需扩容 | 验证不同角色的查询和导出范围；压测记录并发量与延迟分位数；启用 Redis 时，断开 Redis 仍能完成审批续跑 |

**切换与回退**：先增量建表、部署兼容 API，再更新前端并停止旧执行入口。排空或人工核对旧运行后才启用新消费者，禁止两套执行器同时领取同一运行。回退时暂停新作业、保留审计与未决记录；旧版本不能识别的新状态不得自动重跑。P1 验收前仅限受控测试，P2 验收前关闭动态技能共享发布。
