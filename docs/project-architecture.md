# Agent Platform：项目架构规划

初稿日期：2026-10-23；版本存储修订：2026-10-26。本文保留架构规划的职责划分，按用户最新要求采用MySQL统一版本历史；当前实现和验证进展以README及需求覆盖记录为准，本地验证不代表生产容量结论。

需求依据：[Agent Platform 方案](withdrawal-risk-agent-architecture.md)。原文定义范围与业务约束，本文补齐代码组织、模块责任、数据契约、事务边界和实施依赖；原文中的示例阈值不作为生产配置。

## 1. 架构结论与适用范围

应用库现支持 MySQL（默认）和 SQL Server 2022。以下历史规划中 MySQL 作为权威应用库的职责由部署时选定的引擎承担。连接器中的外部 MySQL、Doris 等协议不随平台库切换。启动迁移、双库方言和 SDK 存储边界见[应用库说明](../sql/README.md)。

采用 **模块化单体 + 同一后端镜像的多个运行角色 + 独立 React 管理台**。镜像默认在每个容器内运行 API、Worker、Beat、受管理 Kafka 接入和结果投递，副本共享 Broker 的调度租约。按角色独立部署的入口仍然可用。规则执行是确定性路径；Agent 通过受管理工具生成、检查和提交规则变更，人工审核后才影响正式版本。

| 决策 | 规划 | 依据与状态 |
| --- | --- | --- |
| 后端 | 一个 Python 项目，FastAPI 管理/接入，Celery 执行后台任务 | 需求已确定 |
| 前端 | React + TypeScript + Vite，JDM Editor/customNodes，表单式 Agent 配置 | React 与 JDM 集成匹配；Vite 为建议选型 |
| 数据 | MySQL 8.0（最低 8.0.19）与 8.4；SQLAlchemy 业务事务，最新 ORM 与统一建表 SQL 管理结构，平台/结果/SDK 同库 | 2026-10-29明确支持MySQL 8；最低补丁受锁版Agent SDK限制，默认开发基线仍为8.4 |
| 队列 | Redis broker；run 表为权威状态；rule、agent、control 分队列 | 需求已确定 |
| 规则 | Python PolicyRunner 执行业务 DAG；EmbeddedZenExecutor 执行纯 JDM | 需求已确定 |
| Agent | Deep Agents + AgentPersistenceFactory；MySQL checkpoint/Store | 需求已确定；社区适配器必须实测 |
| 历史 | MySQL统一保存不可变版本、快照、diff来源与审计 | 2026-10-26用户明确修订 |
| 交付形式 | 单工作区维护后端、管理台和部署配置；后端角色可独立扩容 | 本文建议 |

下面的目录、服务和表保留初稿的职责规划，不逐项等同于当前文件布局。已有实现见README；Trellis索引中已固化的契约描述实际行为，仍标为模板的文件不视为实现依据。首期不引入微服务注册中心、独立特征平台、向量库、跨机器节点编排或单独 Agent 门户。

## 2. 系统拓扑与部署角色

```mermaid
flowchart TB
  UI["React 统一管理台"] --> API["FastAPI /admin/riskcenter 与 SSE"]
  CLIENT["业务接入方"] --> API
  KIN["Kafka 接入进程"] --> SUBMIT["统一提交服务"]
  API --> SUBMIT
  API --> MANAGE["规则、连接、Agent、计划管理服务"]
  SUBMIT --> DB[("MySQL：配置、版本、run、审计、Agent 状态")]
  MANAGE --> DB
  BEAT["Celery Beat：固定 tick"] --> REDIS[("Redis broker")]
  CONTROL["control-worker：计划扫描、补投、恢复"] --> DB
  REDIS --> CONTROL
  SUBMIT --> REDIS
  CONTROL --> REDIS
  REDIS --> RW["rule-worker：PolicyRunner"]
  REDIS --> AW["agent-worker：Deep Agents"]
  RW --> DATA["ConnectorRegistry + PoolRegistry"]
  DATA --> SOURCES["SQL / Doris / HTTP"]
  RW --> ZEN["进程内 ZEN"]
  RW --> DB
  DB --> DELIVERY["结果投递进程"]
  DELIVERY --> TARGETS["Kafka / Redis / MySQL"]
  AW --> TOOLS["受限工具 → 同一业务服务"]
  TOOLS --> MANAGE
  AW --> DB
```

图中的组件是代码职责或进程角色，业务服务不单独部署。内部管理/业务接口使用 `/admin/riskcenter`，外部应用只使用 `/rpc-api/riskcenter`；部署入口可配置额外前缀，前端通过生成客户端的base URL处理。

| 角色 | 承担工作 | 隔离边界 |
| --- | --- | --- |
| api | 认证、校验、管理接口、运行查询、SSE、可选 MCP | 请求不承载长时间规则/模型任务 |
| rule-worker | 取数、特征、规则、聚合、模拟、回放 | 在线队列 `rule.online` 与后台 `rule.batch` 分开预算 |
| agent-worker | 对话、规则草稿、历史分析、checkpoint 恢复 | `agent` 队列；独立模型和数据源配额 |
| control-worker | 扫描计划、派发补偿、超时处理、结果补发 | `control` 队列仅执行短控制任务 |
| beat | 固定 tick 触发控制任务 | 首期一个有效实例；业务计划不存 Beat 文件 |
| kafka_ingress | 消费、映射、提交、确认 offset 和恢复消息分支 | 组合容器默认启动，按启用的触发器订阅 |
| result_delivery | 领取持久化的结果事件并记录目标回执 | 组合容器默认启动，运行与投递分别记录状态 |

开发环境建议 Docker Compose 提供 MySQL、Redis 和以上角色；管理台独立开发服务器。生产可由现有容器平台部署同一镜像的不同命令，不以 Kubernetes 为首期前置条件。

## 3. 项目目录与依赖规则

建议后端使用 `src` 布局；`web/` 维护独立前端包，避免把多个运行角色拆成多个 Python 项目。

```text
agent-platform/
├── pyproject.toml                 # 后端依赖、命令、lint/type/test 配置
├── uv.lock                       # 建议采用 uv 锁定经验证的依赖
├── src/agent_platform/
│   ├── bootstrap/                # 设置、依赖装配、各进程资源生命周期
│   ├── api/                      # HTTP入口，按agents/skills等业务模块组织
│   │   ├── app.py                # FastAPI、路由装配与生命周期
│   │   ├── dependencies.py       # 可信身份及服务装配
│   │   └── middleware/          # HTTP中间件；业务逻辑仍在modules
│   ├── entrypoints/
│   │   ├── celery_app.py         # 队列路由与轻量任务包装
│   │   ├── worker_runtime.py     # prefork 子进程稳定事件循环
│   │   ├── beat.py               # 固定 tick
│   │   ├── kafka.py              # 可选消费入口
│   │   └── mcp.py                # 可选工具协议入口
│   ├── modules/
│   │   ├── identity/             # actor、tenant、服务身份、授权
│   │   ├── connections/          # ConnectionRevision、DataOperationRevision
│   │   ├── policies/             # Policy、RuleSet 资产、bundle、schema/图校验
│   │   ├── changes/              # RuleService、草稿、检查、审核、发布、回滚
│   │   ├── runs/                 # 通用 run、领取、重试、结果、证据查询
│   │   ├── agents/               # Profile、thread、消息、工具目录、Skills
│   │   ├── schedules/            # 到期计算、trigger、重叠策略、取数游标
│   │   └── audit/                # 业务审计写入与有权限的查询
│   ├── orchestration/
│   │   ├── evaluations.py        # 正式/模拟评估入口和执行协调
│   │   ├── policy_runner.py      # Data → Feature → RuleSet → Aggregate
│   │   ├── replays.py            # 快照回放和报告
│   │   ├── agent_runner.py       # SDK 调用、thread 写入约束、事件投影
│   │   └── control.py            # 扫描、派发、恢复协调
│   ├── adapters/
│   │   ├── connectors/           # SQL、Doris、HTTP，ConnectorRegistry
│   │   ├── pools/                # PoolRegistry、版本池、排空
│   │   ├── engines/              # EmbeddedZenExecutor
│   │   ├── agent_runtime/        # Deep Agents factory、MySQL Saver/Store factory
│   │   └── delivery/             # Celery 投递、可选 Kafka 输出
│   └── shared/                   # 少量公共类型、错误、DB UoW、时钟、观测
├── sql/                          # 当前 ORM 生成的单份完整建表 SQL；SDK setup 单独执行
├── tests/
│   ├── unit/                     # DAG、状态机、参数绑定、聚合
│   ├── integration/              # 真 MySQL/Redis、ZEN、checkpoint
│   ├── contract/                 # API、图、bundle、connector、SSE
│   ├── e2e/                      # 提交→执行→审核发布→再执行
│   └── fixtures/                 # 无敏感信息的样例策略、数据与检查报告
├── web/
│   ├── package.json
│   ├── pnpm-lock.yaml            # 建议 pnpm；具体工具随骨架一起锁定
│   └── src/
│       ├── app/                  # 路由、页面框架、会话
│       ├── features/             # policies/connections/agents/schedules/runs/reviews
│       ├── components/           # 共用表单、版本、错误、trace 组件
│       └── api/                  # OpenAPI 生成类型与客户端、SSE 解码
├── Dockerfile                    # 后端生产镜像，按 uv.lock 安装运行依赖
├── deploy/                       # 本地依赖与兼容性验证的 Compose 配置
├── docs/                         # 需求、架构、ADR、运维说明
```

模块初期用 `schemas.py / models.py / service.py / repository.py / ports.py` 按需组织，文件变大后再拆目录。Repository 实现可以留在所属业务模块；不为每张表生成一整套空抽象层。

依赖从 `api / entrypoints → orchestration / modules` 流动；模块声明外部能力端口，`bootstrap` 注入适配器。SDK 类型不穿透业务契约，`shared` 不放具体风控业务。

具体约束：

1. HTTP、MCP、Agent 工具只适配身份、输入和输出，均调用相同应用服务；不复制审核、去重逻辑。
2. 跨模块通过服务或窄查询接口调用，不直接修改其他模块的 ORM 对象。需要原子写入时传递同一个业务 UnitOfWork，由最外层用例提交。
3. `runs` 只管理运行生命周期，不导入 Agent 或 Runner；Runner 根据 `run.kind` 由装配层注册，避免循环依赖。
4. `policies` 不依赖 Agent 会话/Profile/Runner；LLM 节点复用当前位于 `modules/agents` 的资产版本、Skill 文本包与共享工具契约，经窄授权端口执行相同业务服务，不建立隐藏 Agent。`changes` 使用策略校验和执行器验证端口；回放通过异步运行服务提交，避免规则管理与 Runner 互相引用。
5. SQLAlchemy Session 不进入 ZEN/Deep Agents；Celery task 只装配并调用用例，不承担业务规则。

## 4. 核心模块责任

| 模块/组件 | 负责 | 主要接口/产物 |
| --- | --- | --- |
| IdentityService | 登录用户/服务身份、租户范围、能力授权 | `AuthContext`、权限交集 |
| ConnectionService | 连接草稿/版本、操作版本、测试、凭据引用 | `ConnectionRevision`、`DataOperationRevision` |
| DataQueryService（connections 模块） | Agent 查询的授权、SQL 校验、预算和证据，复用现有 connector/池 | Doris 元数据、`DorisQueryResult` |
| PolicyCatalog / PolicyCompiler | 策略元信息、场景映射、资产解析、类型/环/预算检查 | `PolicyBundle`、`PreparedPlan` |
| RuleService | 草稿并发编辑、检查报告、审核、发布与回滚 | `Change`、`Review`、`Publication` |
| RunService | 幂等提交、派发意图、领取、attempt、取消和终态提交 | `RunSpec`、`RunResult`、证据 |
| PolicyRunner | 共享取数、依赖就绪、有界并发、质量策略、聚合 | 逐节点 trace、确定性输出 |
| PolicyLlmExecution | 固定模型/Skill、免审批工具循环、累计预算与执行证据 | 文本/JSON节点结果、逐步骤预留及完成记录 |
| BuiltinToolDispatcher | Agent 与策略 LLM 共享内置工具分派 | 窄授权端口、既有业务服务与工具回执 |
| ConnectorRegistry / PoolRegistry | 外部数据适配与进程内资源复用 | `DataEnvelope`、资源指标 |
| RuleExecutor | 纯规则加载验证与执行 | 首期 `EmbeddedZenExecutor` |
| AgentService / AgentRunner | 配置版本、会话归属、运行、工具绑定、流和恢复 | `AgentProfileSnapshot`、可见事件 |
| ScheduleService / ControlRunner | 时间计算、触发审计、重叠、补投、恢复、扫描游标 | `ScheduleTrigger`、运行提交 |
| ReplayService | 原快照复用、候选对比、样本覆盖与质量报告 | `ReplayReport`，关联原 run |
| AuditService / 版本查询 | 运行/变更审计、MySQL配置历史与diff | `AuditEvent`、固定版本/修订及内容摘要 |

## 5. 四类核心契约

### 5.1 策略资产与执行计划

`PolicyGraph` 是平台业务图，节点类型以 `NodeKind` 为准，包含上下文、数据操作、名单、特征、规则集、条件分支/汇合、聚合、LLM 和输出；连线与“数据依赖”表单编辑同一份绑定模型。`RuleSet` 引用完整纯 JDM 图，单个决策表也包装为完整引擎图。

LLM 卡片属于主策略图，在运行时调用固定模型连接并输出文本或严格 JSON 对象。工具和 Skill 在卡片内显式选择，只允许免审批工具；免审批不意味着只读，外部数据库继续按所绑定账号权限执行。Skill 固定完整文本包，只读按需加载。模型/工具发送权、结果和累计预算持久化，未知结果不得自动重发；回放只消费完整固定证据。

`PolicyBundle` 至少包含：`schema_version`、业务图、输入/输出 schema、DataOperation 与非秘密 Connection 的固定 revision 和内容、SQL、派生表达式、参数、纯 JDM 文件集合、Skill/case 资产引用及摘要、所需运行环境兼容标识。凭据仅使用 `secret_ref`；轮换 generation 是运行证据，不把秘密加入 bundle。

送审时解析依赖，不留 `latest`；嵌套规则只能在 bundle 清单内解析。规范化序列化规则明确 key 排序、Unicode、数值和时间表示，计算内容摘要；不直接哈希 MySQL JSON 的读回文本。审核使用同一摘要算法。

`PreparedPlan` 是 bundle 与 compiler 版本的可重建缓存，包含依赖顺序、节点输入绑定、预算、输出映射。发布前检查无环、引用、字段类型、输出完整性及节点预算；Worker 验证 digest/schema/runtime 兼容后才执行。画布坐标等展示字段可以单独存储，不能丢失待审核的执行内容。

JDM Editor 可嵌入 React 并接后端模拟器，官方源码有 customNodes 示例；本文据此选择它承载画布，业务图的编译与执行仍由本项目实现。[JDM Editor](https://docs.gorules.io/developers/jdm/jdm-editor)、[customNodes 示例](https://github.com/gorules/jdm-editor/blob/master/packages/jdm-editor/src/components/decision-graph/dg.stories.tsx)。

### 5.2 取数与特征

`DataConnector.fetch(operation, inputs, context) → DataEnvelope`。可信 context 含租户、主体授权范围、run/attempt、as_of_time、deadline、预算；模型或请求正文不能覆盖它。

`DataEnvelope` 含 `value/schema/status`、操作/连接版本、参数摘要、`captured_at/as_of_time/source_watermark`、错误和原始响应引用。质量状态统一为 `OK/MISSING/STALE/ERROR`；节点执行状态另为 `PENDING/RUNNING/SUCCEEDED/FAILED/SKIPPED`。未知值表现为相应质量状态，避免另生一套含糊枚举。

共享取数键包含操作版本、规范化参数、连接版本、授权范围、时间口径和质量要求。仅在单个 run 内共享；成功结果先持久化再供下游消费，重试复用已固定结果。按策略允许消费的缺失/陈旧状态及其默认值也须固定，不能在重试时悄悄换成新采集值。金额/高精度字段、Decimal、时间戳、空值和整数范围在 connector 到 ZEN 的转换契约中明确，禁止无声精度损失。

必需数据不满足策略时执行失败；可选数据仅能按已审核的明确缺失规则处理。缺失、源端错误或陈旧值不能默认变成零、空名单或低风险。跨源结果是实际采集集合，不声称全局事务快照。

Feature 使用受限、类型明确的表达式，优先复用 ZEN 表达式能力，不执行 Python eval 或任意导入。Compiler 维护允许的规则节点类型和资源限制；任意脚本执行器属于后续扩展。

### 5.3 通用运行与结果

`RunSpec` 固定 `kind/mode/source`、输入及摘要、时间锚/窗口、策略或 Profile 版本、bundle/config digest、执行身份、deadline、最大尝试次数与 runtime 兼容标识。

首期 `kind`：`RULE_EVALUATION/REPLAY/AGENT_CHAT/AGENT_ANALYSIS/DATA_SCAN`；`mode` 区分正式、模拟、回放。模拟候选使用冻结草稿快照，不能读取不断变化的编辑器内容。

REPLAY 的数据节点只读取所选原 run 的输入/特征快照，缺少候选所需特征时报告不可回放及覆盖率，不静默查询当前 SQL/API。重新采集使用新评估并关联 previous_run_id；新增历史不可重建特征先采集前向样本。对比报告记录样本范围、基线/候选、决策变化、缺失/错误率、耗时和证据；只有真实且成熟标签才计算效果指标，旧规则结论不作为事实标签。

运行生命周期为 `QUEUED → RUNNING → SUCCEEDED`，临时错误进入 `RETRY_WAIT → RUNNING`；其他终态为 `FAILED/EXPIRED/CANCELLED`。Agent 可另进入非终态 `WAITING_APPROVAL/RECOVERY_PENDING`；等待期间不持有数据库连接，原 deadline 不因等待自动重置。

`RunResult` 将 `execution_status` 与 `result.decision` 分离；失败时 `result=null`，提供标准 `error_code`、失败节点、`trace_id`。score 只有场景 schema 声明后才出现，不默认是风险概率。

### 5.4 公共 API 与事件

HTTP JSON 使用 `snake_case`、ISO-8601 UTC 时间、稳定字符串 ID；业务数据库存 UTC `DATETIME(6)`。AuthContext 由认证生成，所有读取和关联均受 tenant 范围约束。

| 接口族 | 关键接口 | 语义 |
| --- | --- | --- |
| 风控评估 | `POST /admin/riskcenter/risk/evaluations`；GET `/{run_id}`、`/{run_id}/trace` | 新请求 202；重复同输入返回原 run；同键异输入 409 |
| 策略/草稿 | `/admin/riskcenter/policies`、`/admin/riskcenter/changes`；`check/submit-review/approve/publish` | 修改带 `expected_revision`；approve 仅可信用户入口 |
| 回滚/版本 | `/admin/riskcenter/policies/{id}/versions`、`/rollback` | 指定历史版本、预期当前版本、原因和幂等键 |
| 连接/操作 | `/admin/riskcenter/connections`、`/admin/riskcenter/data-operations`、`/test`、`/metrics` | 测试与版本化；前端拿不到明文凭据 |
| Agent | `/admin/riskcenter/agents`、配置版本、`/admin/riskcenter/agent-threads`、`/admin/riskcenter/agent-runs` | 发布配置、调试、消息提交、恢复/取消 |
| 流式事件 | `GET /admin/riskcenter/agent-runs/{id}/events` | SSE `event_id/sequence/type/payload`，断线续读 |
| 通用运行/回放 | `/admin/riskcenter/runs`、`/admin/riskcenter/replays` | 查询各类任务、取消、关联原快照 |
| 计划 | `/admin/riskcenter/schedules`、`/preview`、`/trigger`、`/pause`、`/resume` | 时区预览、显式补跑、触发历史 |

资源不可用/请求校验/权限/冲突使用稳定错误码；例如 `IDEMPOTENCY_CONFLICT/REVISION_CONFLICT/APPROVAL_STALE/BUNDLE_UNAVAILABLE/DATA_STALE/DEADLINE_EXCEEDED`。已经创建的 run 执行失败仍是可查询业务记录，不用轮询接口的 HTTP 500 代替失败详情。

## 6. MySQL 模型与事务设计

业务表采用 InnoDB、utf8mb4。租户字段、状态、版本、时间、调度到期时间做真实列；大型配置和稀疏选项用 JSON/TEXT。应用生成全局唯一 ID，同时保留 tenant 条件；敏感大小写标识和幂等键使用明确的二进制比较语义。

| 表组 | 主要字段/关系 | 核心约束 |
| --- | --- | --- |
| actor / service_principal / role_binding / credential | 内部身份、令牌摘要、权限、加密凭据或引用 | 服务身份与用户身份分开；密钥不进入审计正文 |
| connection / connection_revision | 类型、状态、revision、config、secret_ref | `(tenant_id, connection_id, revision)` 唯一；已发布 revision 不可变 |
| data_operation / data_operation_revision | SQL/HTTP 定义、schema、参数、质量策略 | 可编辑对象与不可变操作版本分开 |
| policy / scenario_binding / policy_version | active_version、输出契约、bundle/digest/runtime | 场景映射明确；`(tenant_id, policy_id, version)` 唯一 |
| rule_change / check_report / review / publication | 基线、revision、候选/报告摘要、批准人与发布状态 | 批准绑定确切 revision/digest；发布幂等键按租户/策略唯一 |
| run / run_attempt | kind、mode、input_digest、版本、状态、token、lease、deadline、结果 | `run_attempt(run_id, attempt)` 唯一；过期 token 无写权限 |
| request_dedup | tenant、client、scenario、request_id、input_digest、run_id | 四列非空复合唯一；内部任务不填虚假的外部请求键 |
| command_dedup | tenant、actor/client、operation、幂等键、输入摘要、目标记录 | 消息提交/手动触发等创建命令非空唯一；同键异输入冲突 |
| run_data / run_node_trace / audit_event | 原始输入、固定特征、节点证据、操作审计 | 已固定采集值不可覆盖；trace 区分 attempt；数据受租户权限约束 |
| agent_profile / agent_profile_revision / skill / skill_revision | active_revision、config/schema/digest、资产内容 | 发布快照不可变；模型/MCP 连接依赖固定版本 |
| model_connection / mcp_connection 及 revision | provider、能力、工具清单、secret_ref | 测试后的能力与工具目录摘要进入 Profile 快照 |
| agent_thread / agent_run / agent_message / agent_event | 所属用户/Profile、active_run、消息、序列、SDK 关联 | run 与 agent_run 一对一；事件去重，thread 单写入者 |
| checkpoint / Store 适配器表组 | SDK 状态、pending writes、namespace/key | 独立迁移、池、序列化；不手写其 ORM 或业务外键 |
| schedule / schedule_trigger / scan_cursor | 时区、revision、next_run_at、占用、逻辑时刻/跳过原因 | 普通 trigger `(schedule_id, scheduled_for)` 非空唯一 |
| result_delivery（启用出口时） | result_id、目的地、payload 摘要、状态、重试时间 | `(result_id, destination)` 唯一；外部按 result_id 去重 |

`request_dedup` 与 `schedule_trigger` 将条件式唯一需求变成明确的非空键；普通定时 run 仍存 schedule_id/scheduled_for 并加唯一约束，两个字段必须同时非空。手动重跑以 `source=MANUAL` 和 original_trigger_id 关联原触发，其用于自动触发去重的 scheduled_for 为空，逻辑数据窗口单独保存；使用独立非空幂等键，不能借 NULL 绕过请求幂等。对消息提交、手动触发等其他创建命令，采用 `(tenant_id, actor_or_client_id, operation, idempotency_key)` 命令去重记录，与目标 run 在同一事务写入。

关键索引包括：run 的 `(status, next_attempt_at)`、`(dispatch_state, last_dispatch_at)`、`(status, lease_until)`、`(tenant_id, created_at, id)`；schedule 的 `(enabled, next_run_at, id)`；事件的 `(run_id, sequence)`。最终索引结合查询计划与实测调整。

| 用例 | 同一业务事务内 | 事务外 |
| --- | --- | --- |
| 提交评估 | 幂等记录、固定版本、run、提交审计 | Redis 投递 |
| 保存取数 | 校验当前 attempt/token/lease/deadline，写固定 run_data | SQL/HTTP 外部请求 |
| 发布 | 重新验证审批/候选/基线、版本可见性、CAS 切换、publication、审计 | 引擎加载预检 |
| 完成运行 | 校验 token/取消/deadline，结果、关键审计、可选 result_delivery | 结果通知/Kafka 发送 |
| 计划触发 | 锁定 schedule、占用检查、trigger/run、推进 next_run_at | 向 broker 投递 |

checkpointer 自己写库，不与上述事务天然原子。避免把外部 SQL、Redis、模型和人工等待放进业务事务；死锁只做有上限的整笔事务重试。

## 7. 三条主要业务链路

### 7.1 接入 → 评估 → 结果

Kafka 输入先按受管理触发器匹配数据源/Topic，原文与全部策略处理分支同事务保存后才确认分区位置，随后各分支分别进入下面的统一提交链路。消息正文不能选择未绑定策略；分支接受与运行终态分开表达。

1. API/Kafka/计划适配器取得可信身份，调用统一提交方法。校验场景和输入 schema；同幂等键同摘要返回原 run，异摘要返回冲突。
2. 在事务中固定场景对应的已发布策略、bundle、输入、as_of_time 和 deadline，写 run 及待派发状态。Redis 不可用也保留已接受请求，可返回 run_id。
3. 提交后投递 run_id。Worker 用条件更新领取并取得单调 attempt 和随机 token；终态/被占用消息安全退出。
4. Runner 加载固定 bundle，复用该 run 已成功持久化的取数。就绪节点有界并发，独立分支并行，共享操作只执行一次。
5. Feature 与 RuleSet 只消费已验证类型和质量的数据；Aggregate 按固定规则合并，与任务返回顺序无关。外层 `branch/merge` 采用首次命中及默认路径，未选路径在取数前记录 SKIPPED，汇合只消费选中映射；普通 `when` 不提供整片路径跳过。
6. 在 token 仍有效、未取消且 deadline 未过时，结果和关键审计事务提交。查询返回该结果；可选结果出口重试发送同一个 result_id。

ZEN 官方提供 loader、`create_decision`、`async_evaluate` 和 trace，可封装进 RuleExecutor；不同 bundle 使用不可变实例缓存。异步接口不作为强制终止所有规则计算的保证。[ZEN Python SDK](https://docs.gorules.io/developers/sdks/python)。

### 7.2 草稿 → 检查 → 人工批准 → 发布/回滚

```mermaid
sequenceDiagram
  participant U as 管理台或 Agent
  participant R as RuleService
  participant H as 可信人工审核端点
  participant M as MySQL
  participant W as RuleWorker
  U->>R: save_draft(expected_revision)
  R->>M: 保存新 revision，旧批准失效
  U->>R: check + submit_review
  R->>M: 冻结候选依赖、检查报告及摘要
  H->>R: approve(当前登录用户、确切候选)
  R->>M: 保存不可伪造的批准记录
  U->>R: publish(change_id, idempotency_key)
  R->>R: 验证批准、bundle、目标运行环境加载能力
  R->>M: 事务重验 + CAS active_version + 审计
  R-->>U: publication_id + version + digest
  W->>M: 新 run 读取固定 version/bundle
```

五个规则管理工具为 `rules.get/save_draft/check/submit_review/publish`，数据查询工具独立见 §7.4。**工具目录没有 approve**；工具调用中的 reviewer_id、approval=true 或聊天文字都不能构成批准。

检查报告显式区分已通过、失败、未运行、不适用。每项报告绑定候选摘要、样本集和运行环境；送审/发布必须满足该策略明确规定的必需检查，不把“没有历史数据”显示成“回放成功”。

引擎预检针对冻结候选，可在事务外耗时执行。最终事务必须重新读取候选、review 和当前版本，验证内容/报告/基线一致，CAS 切换并记录 publication。并发发布发生冲突时不自动 rebase；修改后重新检查和审核。

发布成功后新 run 固定新版本，旧 run 和重试保持旧版本。Worker 无法加载指定版本时返回明确错误，不退回其他版本。配置快照、来源和摘要直接保存在MySQL版本及发布记录中，不需要control同步；Skill和Agent使用各自不可变修订表保存历史。

回滚选择以前已审核版本，校验权限、预期当前版本、原因、兼容性和凭据可用性，再原子切换并写新 publication/审计。保留历史版本和结果；不通过删除新版本实现回滚。

需要分批放量时，发布者可以选择灰度入口。稳定指针与灰度回执分别管理，新线上运行按主体分桶并固定一次选版结果。比例、晋级、停止和各执行入口的语义见[策略流量灰度](design/policy-traffic-rollout.md)。

### 7.3 Agent 对话与恢复

1. 服务端创建并授权 thread，提交消息时锁定 thread 并检查 active_run。首期建议并发消息返回 `THREAD_BUSY`；后续可增加同线程队列。
2. 创建 run/agent_run，固定 Profile、模型、提示词、Skill、工具目录和 runtime 版本；AgentWorker 从 MySQL 快照装配运行对象。
3. 工具从可信上下文取得用户/服务身份，执行“调用者权限 ∩ Profile 范围 ∩ 工具政策”。模型参数不能扩大租户和资源范围；缓存不绕过实时撤权。
4. SDK 事件映射为平台 `agent_event`；消息投影按事件 ID 幂等。消息增量可批量合并落库，持久化事件具有 sequence；API 按游标短查询返回 SSE，可用 Redis 作通知加速。
5. SSE 断线后从最后持久序列重放；重启可能丢失尚未落库的 token 增量，通过最终消息/状态重新同步。业务批准、工具副作用和 run 终态不依赖 token 流。
6. 中断后保存 checkpoint 并进入 WAITING_APPROVAL；可信用户操作产生 review 后才恢复。恢复沿用原 thread、Profile 和兼容运行环境。
7. lease 过期但旧 Agent 进程是否终止不明时进入 RECOVERY_PENDING。必须取得旧执行确已结束/被终止的进程实例证据后接管；Celery revoke 请求或心跳超时本身不是终止证明。

通用 run 的 fencing 不能保护 SDK 自有 checkpoint 表的所有写入，因此 Agent 不直接套用普通规则任务的租约超时接管。业务工具写操作仍需验证当前运行授权，并使用稳定副作用幂等键；重放工具调用不会重复发布。

MySQL 保存配置、页面消息、checkpoint、Store 四类数据。AgentPersistenceFactory 隔离社区适配器，setup/迁移由单独受控步骤执行；保留/删除协调清理四类关联。Deep Agents 的配置注入和文件式 memory 不等于聊天消息恢复；本文的会话归属、审核和事件协议均由项目实现。[Deep Agents 自定义](https://docs.langchain.com/oss/python/deepagents/customization)。

### 7.4 旧 Doris 数据工具兼容

Agent 通过已登记的 Doris Connection 查询数据，用于历史分析、解释特征和生成有证据的规则草稿。首期增加三个内置工具：

| 工具 | 能力 |
| --- | --- |
| `doris.list_tables` | 分页列出授权连接、库范围内的可见表 |
| `doris.describe_table` | 查看授权表的字段、类型及说明 |
| `doris.query` | 执行受控的只读参数化 SQL，返回结构化数据、截断状态及证据引用 |

调用路径为 `Agent → 工具适配层 → DataQueryService → DorisConnector / PoolRegistry → Doris`。连接版本和允许范围绑定至 AgentProfile；凭据由服务端解析，不交给模型。工具与管理端复用连接配置、鉴权和池机制，Agent 查询使用独立分析配额。

SQL 必须通过单语句只读/方言解析、嵌套资源权限与值参数校验；同时控制总 deadline、并发、结果行数和字节量。元数据工具也受租户/库表列范围限制。查询成功、失败、空结果和截断明确区分；调用身份、连接版本、查询摘要、时间及结果证据持久化，相同工具调用恢复复用已保存结果。

已有配置中的这些工具继续保留只读及原授权语义，不因新能力重写历史。将分析 SQL 纳入规则时转为 DataOperation，随候选版本发布；历史回放仍使用原快照。新账号模式不复用此节的只读门禁。

### 7.5 数据库账号执行

新配置通过 `tools.database_connections` 显式绑定固定连接修订（绑定协议1、access_mode=database_account），启用 `database.execute`。调用链为 `Agent → 工具适配层 → SqlExecutionService → SQL/Doris ConnectorRegistry / PoolRegistry → 外部数据库`。源端账号决定查询、DML和DDL权限；不再额外设置表列/函数白名单、只读或同库限制。默认database可空，平台仍验证可信身份、租户连接归属、启用/凭据修订兼容及资源预算。

执行前在短ORM事务内提交PENDING回执。完成、明确拒绝与结果未知分开保存，同调用或相同未决效果不能通过更换tool_call自动重发。新执行为独立AUTOCOMMIT租约，结束后仅丢弃本次物理连接；不支持跨调用事务。只采首个结果集，后续集存在或返回预算截断为accepted/truncated；只有协议完整结束才能completed，Doris异步DDL仍保守报告accepted。取消或断线不等于源端回滚。

回执通过租户/操作者私有的有界GET入口阅读，Agent与运行详情复用同一组件。它不能替代规则审核、历史快照或源端状态核验。本轮不把规则DATA节点扩成副作用工作流，也不增加SQL脚本控制台。平台自身MySQL业务仍由SQLAlchemy ORM与最新建表 SQL 维护。

## 8. 执行可靠性与调度

### 8.1 至少一次投递与唯一有效提交

run 行同时承载持久派发意图：`dispatch_state/last_dispatch_at/next_attempt_at/attempt/token/lease_until/deadline`。投递后未及时领取的任务也会被补发，不能只补 `dispatch_state=PENDING`，否则 Redis 丢消息后可能永久卡住。

重复消息仅使 Worker 再读 run；领取、心跳、固定特征写入、节点证据及最终提交均检查有效 token，终态不可被迟到 Worker 覆盖。并发领取使用短事务和条件更新，必要时锁行；所有租约时间比较采用统一数据库时钟口径。

临时错误由 RunService 决定重试、退避与次数，不能再由多层无约束重试放大。节点层重试计入同一总 deadline；只有契约明确只读/幂等的外部操作允许重试。HTTP method 不是副作用判断依据。

规则执行超时/取消先冻结可接受状态并阻止后续提交，再尽力取消 I/O；不承诺源端 SQL 或引擎已立即停止。旧 attempt 不能继续写可复用特征。Agent 则应用第 7.3 节更严格的单写入者恢复规则。

Celery broker 确认、late ack、worker-loss、visibility timeout 和硬超时在 P0/P3 注入故障验证；`ignore_result`，不把 Celery result backend 当作第二套业务状态库。

### 8.2 计划与持续扫描

Beat 仅触发固定 tick；control 读取 MySQL 计划，用计划保存的 IANA 时区计算 interval/cron，存储 UTC 逻辑时刻。界面显示 cron 方言及未来执行时间；在夏令时重复/不存在时刻上使用明确、可预览的策略并测试。

每次扫描在同一事务中锁定 schedule，检查 enabled/revision/effective_at、活动 run，创建唯一 trigger/run 并推进 next_run_at。已有 QUEUED/RUNNING/RETRY_WAIT/WAITING_APPROVAL/RECOVERY_PENDING 任务时记录 SKIPPED_OVERLAP，不创建第二个有效运行。

停机遗漏多轮只补最近逻辑时刻，其余记录 SKIPPED_MISFIRE；大量漏轮可存明确的跳过区间与数量，避免无界写入。窗口锚定 scheduled_for。暂停只影响未来触发；手动补跑必须指定窗口、原因和独立幂等键。

DATA_SCAN 使用持久 cursor 和稳定事件 ID：取一批数据，逐条/分批幂等创建评估 run，确认该批均持久接受后再推进 cursor。崩溃重读使用去重；分页键建议 `(event_time, event_id)`，结合重叠窗口及源端实际水位。扫描游标与 cron 补偿分离，跳过调度轮次不跳过业务数据。

官方 Celery 文档要求同一计划一个有效调度器，也提醒周期任务可能重叠；本文的 trigger 去重、占用和漏轮策略是平台责任。[Celery Periodic Tasks](https://docs.celeryq.dev/en/stable/userguide/periodic-tasks.html)。

## 9. 连接池与进程生命周期

| 资源 | 创建与复用 | 关闭/替换 |
| --- | --- | --- |
| API 业务池、HTTP client | FastAPI lifespan 内创建 | graceful shutdown |
| Celery 子进程池 | fork 后初始化稳定 asyncio.Runner，首次任务懒创建 | 子进程退出前关闭；强杀靠恢复机制 |
| SQL/Doris 池 | SQLAlchemy AsyncEngine；一个已验证驱动 | 无引用空闲池回收，旧 revision 按需重建 |
| checkpoint/Store 池 | 适配器支持的原生驱动池，单独预算 | 与对应事件循环同生命周期 |
| ZEN/Agent 缓存 | bundle/Profile digest + runtime + 授权作用域 | 引用计数/有界缓存，不删除持久版本 |

PoolRegistry 键为 `(tenant_id, connection_id, revision, credential_generation, workload)`，Registry 自身归属固定进程和事件循环。每个并发任务独立 Session/连接，不跨任务共享 AsyncSession；不从父进程继承连接，不每任务新建循环后沿用旧异步池。[SQLAlchemy 异步生命周期](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html#using-multiple-asyncio-event-loops)。

凭据轮换验证新池可用后切换新租约，旧池排空；紧急撤权优先。配置 revision 改变不改写旧策略引用。可缓存池数量有上限，源端预算计算覆盖所有进程及新旧池，Agent 分析不得耗尽在线池。

集群连接上限按 `Σ(活跃池 pool_size + max_overflow) + 其他客户端` 规划；HTTP 同时有连接数与请求并发限制。SQL 查询超时、HTTP 分段超时、取连接等待和 run 总 deadline 分别配置；源端断线/取消后协议状态不明的连接丢弃。

## 10. 前端与后端边界

导航固定为策略、数据连接、Agent、定时任务、运行记录、版本审核。策略详情把业务画布、RuleSet 编辑、模拟 trace、版本 diff 和 Agent 对话侧栏放在同一上下文。

| 页面/功能 | 前端职责 | 后端权威 |
| --- | --- | --- |
| 策略画布 | 节点展示、连线、字段映射、编辑暂存 | schema/依赖/类型校验、revision、bundle |
| 模拟与 trace | 高亮 node_id、输入输出与质量展示 | 同一个 Runner，冻结候选快照和 mode |
| 版本审核 | diff、检查状态、批准/发布反馈 | review 与 publication 状态；权限和基线重验 |
| 连接配置 | 池/超时单位、测试结果、指标 | 驱动能力、凭据解析和资源额度 |
| Agent 八页签 | 基本、模型、提示词/输出、Skills、工具/MCP、记忆、执行/权限、调试/版本 | 能力校验、Profile 版本、运行预算和工具范围 |
| 对话与任务 | SSE 展示、断线续读、取消和恢复入口 | thread 归属、单写入者、checkpoint、run 状态 |
| 计划 | cron 方言/时区、未来时间、触发历史 | 时间计算、占用、去重和游标 |

建议服务端状态使用统一查询缓存，画布未保存草稿保持本地状态；不要在前端另维护一份“已批准”事实。保存遇 revision 冲突展示差异，由用户合并，不能静默覆盖 Agent 或他人的改动。

OpenAPI 生成前端类型；业务图、bundle、SSE payload 使用有 schema_version 的契约。编译时类型不能替代边界运行时校验。UI 组件库和表单库在骨架阶段按团队习惯选择，不影响服务契约。

## 11. 身份、审计与运维

采用单组织、管理员/普通账号两类人工身份，所有业务查询保留可信租户过滤。人工当前权限只由可信is_admin及固定能力集合决定；普通账号业务权限一致，系统管理只给管理员。RS256 JWT绑定稳定身份、sid及凭据代数，access默认1小时，refresh和会话从登录起固定48小时；管理员和普通账号默认都须完成 MFA 才能访问业务。仅显式本机开发模式允许密码登录。管理员修改本人密码、关闭或更换已绑定验证器时，须验证当前密码及原验证器动态码或未使用的恢复码。管理员类型变更采用租户安全锁、CAS、会话复核、禁止自改和最后管理员保护，并撤销旧会话。原角色关系仅供历史及内部服务授权；后台计划继续使用自己的受限服务身份。

外部应用使用独立服务身份及绑定应用的长期Bearer凭证，只认证/rpc-api/riskcenter下的策略执行与本应用结果查询，不再进行OAuth换票或签发应用JWT。禁用凭证即拒绝后续请求，不能借此登录后台或调用Agent/MCP。新运行固定应用、策略、业务结果模式、预算与deadline；旧运行仍受原接受字段上限限制。持久预算、租户/应用隔离及池等待后的发送前复验保留。接口、ORM和历史兼容见[身份模块](../src/agent_platform/modules/identity/README.md)、[应用模块](../src/agent_platform/modules/applications/README.md)及[最新简化契约](design/system-management-simplification.md)。

读、编辑、审核、发布仍为独立业务检查点，但普通人工账号统一持有这些业务能力；业务自身的审核与禁止自审约束继续生效。候选编辑权限不自动授予数据源/MCP 工具扩权；真实用户动作才可批准。SQL 参数化且受允许资源约束，HTTP/MCP 目标受连接登记限制，Agent 不获得生产任意 shell 或网络配置权限。

审计关联 `tenant_id/actor_id/run_id/attempt/trace_id` 和版本摘要；记录工具参数/结果的受控版本、模型用量和产物，不记录隐藏思维链或明文凭据。查看原输入/特征需要单独授权，留存期限按实际数据类别配置。

关键指标：排队、端到端、取数/规则延迟；数据缺失/陈旧；池占用与等待；未领取/重试/过期 run；发布冲突；Agent 工具/checkpoint 失败；调度滞后和补投积压。run_id 放 trace/log，不作为高基数指标标签。

各角色就绪前统一检查应用库，默认在会话锁内自动迁移并记录版本、校验和与执行时间。MySQL SDK 沿用原生 setup，SQL Server 使用独立持久化适配器和有界连接池。旧库升级前须备份并停止旧版本写入。发布新镜像时验证旧 bundle 可加载、未完成 thread 可恢复；不兼容时先排空/保留兼容 Worker，再升级。业务版本回滚、Agent Profile 回退和应用镜像回退分别管理。

MySQL 备份需包含业务与 SDK 状态并演练整体恢复；Redis缓存和可重建磁盘视图不能代替数据库备份。首期不新增对象存储依赖，大体积快照设置上限；未来通过资产存储端口迁移归档。

## 12. 实施路线与验收门槛

P0 为新增技术验证阶段，P1–P3 保留需求阶段名称。可靠运行和最小发布路径需前置到 P1；P2 再完成管理能力，P3 扩展 Agent 与完整调度。

| 阶段 | 依赖与交付 | 通过门槛 |
| --- | --- | --- |
| P0 兼容性验证 | 目标 Python/OS、MySQL、驱动、ZEN、Deep Agents/LangGraph/MySQL Saver/Store、JDM 构建、Celery 事件循环 | 形成可复现锁版矩阵；真库事务/并发、Agent 中断重启/pending writes、Doris 类型/超时、fork 后池复用通过 |
| P1A 骨架与可靠运行 | P0；后端/前端骨架、空库初始化、身份、run/attempt、补投、审计、最小 RuleService 发布 | run 持久化先于投递；人工确认的初始策略可发布；重复消息/迟到提交可验证 |
| P1B 可执行风控 | P1A；SQL/HTTP、PoolRegistry、Compiler、Runner、ZEN、最小画布与结果/trace | 一个通用 scenario 跑通 SQL+HTTP+Feature+RuleSet；共享取数、独立分支并行、错误不伪装结论 |
| P2 可管理规则 | P1；完整草稿/diff/check/送审/批准/发布/回滚、固定样例与回放、MySQL配置历史 | 并发编辑/发布返回冲突；审核内容变化不能发布；新旧 run 固定各自版本；快照、审核及发布审计可按版本重读 |
| P3A Agent | P2，且 P0 持久化验证通过；八页签、版本、调试/对话、规则与 Doris 数据工具、记忆与恢复 | 对话查询 Doris→生成草稿→检查→人工批准→发布；只读授权/限额/证据、重启恢复、同线程隔离和撤权验证 |
| P3B 计划与规模验证 | P3A/P2；MySQL 计划、DATA_SCAN、历史分析、多 Worker 故障验证，可选 Kafka | 重复 tick、重叠、漏轮、补跑可追踪；游标不丢数据；定时分析停在待审核；资源配额压测通过 |

P1 的最小发布路径可以使用简化管理接口/CLI，但仍调用 RuleService 并保存可信人工批准，不能让正式 Runner 长期直接执行未审核草稿。P2 对话入口依赖 P3A Agent，画布管理闭环可以先完成。

关键集成测试必须使用真实 MySQL/Redis 和所选 SDK，不能用 SQLite 或内存 Saver 替代锁、NULL 唯一语义、pending writes 和驱动行为。验收至少包括：

1. 同键同输入重复提交、异输入冲突、提交后 broker 故障与补投。
2. 重复消息、Worker 强杀、lease 接管、旧 token 写特征/结果均被拒绝。
3. 运行中发布新版本，原 run 与重试仍执行旧 bundle；指定版本不可用明确失败。
4. 审核缺失、报告/依赖变化、并发发布、发布重试和回滚。
5. 必需数据缺失/陈旧/错误、deadline、pool 耗尽、连接中断和凭据排空。
6. 真快照回放、缺少历史特征的明确报告、不把旧决策当成标签。
7. Agent 多轮、人工中断后重启、pending writes、副作用幂等、thread/租户隔离。
8. 计划编辑、时区/夏令时、重复 tick、漏轮、重叠、手动补跑、扫描崩溃后游标恢复。
9. SSE 断线续读与消息去重；消息投影丢失不改变业务批准/结果。
10. 多进程池隔离、连接预算、Agent 与在线队列隔离、应用升级对旧版本的兼容。

## 13. 尚需实测的决策与演进边界

| 项目 | 当前规划 | 后续验证/决策 |
| --- | --- | --- |
| 依赖版本 | MySQL 8.0.19及以上8.0与8.4，Python及SDK锁兼容组合 | 按[版本矩阵](../deploy/README.compatibility.md)记录准确补丁、架构和真实证据；不直接追随latest |
| MySQL Saver/Store | 社区适配器经 Factory 隔离 | 验证原生池、setup、恢复/删除；失败则修适配器或调整版本后重新验证，不能静默换持久化要求 |
| Doris | 连接区分Doris2/4，独立connector复用MySQL协议驱动 | 2.1/4.0/4.1已实测；2.0受本机VM条件阻塞待验。单database.execute从固定修订读取版本；SQL能力由源端决定 |
| SLO/容量 | 独立队列、有界并发、端到端 deadline | 用真实请求峰值、SQL/HTTP 延迟、图规模、Agent 并发制定预算；本方案不承诺 QPS/P99 |
| 数据保留/权限策略 | 分数据类别、租户与用途配置 | 上线前明确输入/特征/消息/checkpoint 保留期限、可见范围与清理条件 |
| 可选通道 | HTTP 查询构成首期闭环；Kafka/MCP 按需启用 | 接入方确认 topic/schema/鉴权和投递需求后启用对应 adapter |

当前锁版社区适配器3.0.0要求MySQL至少8.0.19，已在本项目8.0.19、8.0.44与8.4.10矩阵中验证setup、恢复及Store；这不推断为任意MySQL版本可用。MySQL9.x不在本次支持范围。[社区仓库](https://github.com/tjni/langgraph-checkpoint-mysql)、[3.0.0 发布包](https://pypi.org/project/langgraph-checkpoint-mysql/3.0.0/)。

扩展只在边界处增加：新数据来源实现 DataConnector；远程引擎实现 RuleExecutor；配置主源调整 VersionStore；新 Agent 持久化实现替换 Factory；SSO 映射稳定 actor_id。跨机器节点调度、对象存储、RAG 和复杂实验必须由实际需求另行驱动。

本文交付的是可评审的架构与实施顺序。下一项工程工作是 P0 兼容性样例与项目骨架，完成后才能把真实代码惯例写回 Trellis spec。
