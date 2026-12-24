# Agent Platform 方案

本文记录 2026-10-26 的初期设计。当前平台已支持知识库和双引擎启动初始化，版本历史统一保存在选定的 MySQL 或 SQL Server 应用库。现行配置与使用入口见[文档索引](README.md)。

本方案采用 **FastAPI 主服务 + Deep Agents 内置能力 + 可视化数据/特征/规则配置 + Python 规则执行 Worker + MySQL 持久化**。平台接收请求并输出决策结果，保留审计、版本、定时任务、分布式并行和扩展接口。

本次补充：业务与 Agent 持久数据统一存 MySQL；SQL/HTTP 数据来源支持可配置连接池；内置 Agent 提供完整配置、调试与版本页面；Celery Beat 通过固定扫描任务驱动 MySQL 中的业务计划。

首期采用简单的规则迭代链路：**生成草稿 → 校验/必要回放 → 人工确认 → 发布到规则引擎**。RAG、知识库和企业 SSO 后置。

## 1 定位与首期范围

本系统定位为通用决策配置与执行平台。接入方通过 API、Kafka 或配置的定时取数任务提交决策请求；平台获取数据、提取特征、执行规则、保存审计并输出决策结果。申请、交易、登录等只是可选 scenario，不进入平台内部业务模型。

### 首期交付

| 领域 | 首期实现 |
| --- | --- |
| 主服务 | FastAPI，同一个 Python 项目组织 API、规则、数据连接、Agent 和任务模块 |
| 可视化 | 数据来源、特征、规则/规则集在同一画布；Agent 配置和对话放在同一管理台 |
| 数据来源 | SQL 数据库、HTTP API、请求上下文、派生表达式；首个数据库可接 Doris；SQL/HTTP 连接池可配置 |
| 规则执行 | ZEN Python SDK 为默认实现，预留其他规则服务与脚本 adapter |
| 并行部署 | 多 Worker 分摊不同请求；单次执行内按依赖做受控并发 |
| 定时任务 | 定时执行规则、取数扫描、历史分析和回放 |
| Agent | Deep Agents 内置；配置页面、调试对话、持久记忆；人工对话修改规则，定时分析产生候选规则 |
| 规则落地 | 内置工具/MCP 调用同一 RuleService；人工审核后发布到引擎 |
| 版本与审计 | 不可变版本、diff、审核、发布、回滚、运行证据；MySQL 保存配置历史 |
| 记忆与身份 | MySQL 持久会话、checkpoint 与跨会话记忆；基本用户身份、服务身份和权限 |
| 持久化 | 配置、规则、审核、计划、运行、结果、审计和 Agent 数据统一使用 MySQL |

RAG、知识库、企业 SSO、复杂多级审批、自动灰度晋级、单图跨机器的持久节点编排留待后续。首期保留相应接口和标识，按当前需要实现。

文中结构、接口与阈值为方案示例。平台职责到决策结果输出为止；本方案不定义接入方的后续业务流程。

## 2 推荐技术组合与部署方式

### 一个项目，几个运行角色

推荐采用模块化单体：一个 Python 代码库、一套领域模型和同一组服务方法，根据负载以不同进程启动。

| 运行角色 | 职责 | 初始部署 |
| --- | --- | --- |
| api | FastAPI 接口、管理台后端、Agent 对话流、审核、可选 MCP 入口 | 一个或多个副本 |
| rule-worker | 取数、特征、DAG 执行、ZEN 求值、结果与审计 | 多进程/多机器扩容 |
| agent-worker | Deep Agents 对话任务、定时分析、回放协调 | 独立队列和并发预算 |
| scheduler/control | 定时触发、待派发任务补发、异常运行恢复 | 首期一个有效调度实例 |

这些是同一个应用的运行角色，共用 RuleService、ConnectorRegistry、PoolRegistry、PolicyRunner 与持久化代码。长时间分析放到 Worker，轻量请求由 FastAPI 处理。

```mermaid
flowchart TD
  UI["统一管理台"] --> API["FastAPI"]
  IN["API、Kafka 接入"] --> API
  API --> RULE["RuleService"]
  API --> TASK["任务入口"]
  TIMER["定时调度"] --> TASK
  TASK --> RW["规则 Worker 池"]
  TASK --> AW["Agent Worker 池"]
  AW --> TOOL["内置工具或 MCP"]
  TOOL --> RULE
  RULE --> VER["规则版本与审核记录"]
  VER --> RW
  RW --> DATA["SQL、API 与特征"]
  RW --> ZEN["进程内 ZEN"]
  DATA --> OUT["决策结果与审计"]
  ZEN --> OUT
```

### 开源复用清单

| 组件 | 默认选择 | 复用内容 |
| --- | --- | --- |
| Web API | FastAPI | HTTP、schema、认证入口、流式接口 |
| 规则/数据画布 | JDM Editor + customNodes | 图、决策表、表达式编辑、模拟展示 |
| 规则计算 | zen-engine Python SDK | JDM 求值、异步接口、trace、版本内容加载 |
| Agent | Deep Agents SDK | 模型循环、Skills、文件工具、上下文、中断与恢复 |
| 后台任务 | Celery + Redis | 分布式任务投递、Worker、队列与重试机制 |
| 定时触发 | Celery Beat + 小型计划扫描器 | 固定 tick 触发，读取平台持久计划 |
| 平台持久化 | MySQL + SQLAlchemy | 配置、版本、计划、运行、结果、审核、审计；使用 InnoDB 事务 |
| Agent 持久化 | 社区 langgraph-checkpoint-mysql | MySQL Saver 与 Store；通过工厂适配并锁定兼容版本 |
| SQL/HTTP 连接复用 | SQLAlchemy 异步 Engine、HTTPX AsyncClient | 数据源池配置、连接复用、超时和生命周期管理 |
| 版本历史 | MySQL 不可变修订与审计 | 配置快照、diff、来源追踪 |
| MCP | 官方 Python SDK 的薄适配层 | 对同一领域方法提供标准工具协议 |

FastAPI 官方将 Celery 等队列工具作为跨进程、跨服务器后台任务的可选方案；本项目需要分布式任务与恢复，因此不用临时 BackgroundTasks 承担关键长任务。[FastAPI 后台任务](https://fastapi.tiangolo.com/tutorial/background-tasks/)。

ZEN Python SDK 已提供 create_decision、loader、async_evaluate 和 trace，可直接内嵌 Python Worker。首期不必为规则求值另起一个服务；若已有远程引擎，使用 adapter 接入。GoRules Agent 是后续远程部署选项。[Python SDK](https://docs.gorules.io/developers/sdks/python)；[GoRules Agent](https://github.com/gorules/agent-public)。

### 存储职责

| 组件 | 本方案职责 |
| --- | --- |
| MySQL | 平台与 Agent 的权威持久数据，包括规则和 Skills 内容、配置版本、审核、对话、执行状态、记忆、任务与审计 |
| Redis | Celery broker，以及可丢弃/可重建的缓存；任务、结果和审核事实仍以 MySQL 为准 |
| 配置历史 | 与业务数据共同保存在 MySQL，以版本 ID、revision、digest 和审计关联；无需独立同步 |
| Doris | 外部取数来源，按需接收运行分析副本；平台自身的事务与 Agent checkpoint 使用 MySQL |

首期优先以 MySQL 8.4 验证组件组合；实际部署版本在兼容性检查中确认。SQLAlchemy 管理业务事务和 SQL 数据源连接池；社区 Saver/Store 使用其支持的驱动连接方式与独立预算，不假设能直接接收 SQLAlchemy Engine。各池同属生命周期管理模块，但不共享一个数据库连接或把两层池嵌套在一起。

Doris 是可接入的数据源与分析存储；Kafka 是可选接入/结果通道。首期不要求把所有请求都先经过 Kafka，也不要求为 Agent 单独建设另一套管理门户。

## 3 统一可视化与数据抽象

### 同一个管理台

主导航可收敛为：策略、数据连接、Agent、定时任务、运行记录、版本审核。策略页面含画布、规则表、模拟结果与对话侧栏；Agent 选定当前策略后，直接读取并修改同一份草稿。

Agent 配置首期采用完整表单页面：基本信息、模型、提示词与输出、Skills、工具与 MCP、记忆与上下文、执行与权限、调试与版本。字段和存储见第 9 节。它与规则配置共用版本、权限和运行界面，不需要先开发自由多 Agent 流程设计器。

### 四个核心配置对象

| 对象 | 含义 |
| --- | --- |
| Connection | 数据库/API 连接及凭证引用、可访问资源、连接池、超时和并发预算 |
| DataOperation | 使用连接执行的一次 SQL/API 操作，含输入、输出与质量契约 |
| RuleSet | 决策表、表达式或纯规则 JDM 图 |
| Policy | 数据节点、派生特征、规则集和聚合关系组成的策略图 |

特征首期作为 DataOperation 输出和 Feature 节点的字段定义，不另建独立特征平台。公共操作可以复用，发布时将实际引用的版本打包固定。

每条规则或规则集都能配置所需数据：数据源、操作、参数绑定、字段映射、超时、新鲜度和缺失策略。界面上的“数据依赖”面板与图中连线保存为同一模型；一个操作输出可以供多个规则集共享。

```mermaid
flowchart TD
  I["决策请求"] --> H["SQL：历史行为"]
  I --> D["API：设备画像"]
  I --> L["API：名单信息"]
  H --> F["派生特征"]
  F --> R1["行为规则集"]
  D --> R2["设备规则集"]
  L --> R1
  L --> R2
  R1 --> A["固定优先级聚合"]
  R2 --> A
  A --> O["决策结果"]
```

三条数据分支可以受控并发；相同名单操作只取一次。各 RuleSet 在自己的数据依赖就绪后执行，聚合结果由规则配置决定。

### JDM 编辑器的使用边界

JDM Editor 官方提供 customNodes 与 createJdmNode，可承载 Data、Feature、RuleSet、Aggregate 等业务节点，GraphSimulator 也可调用自己的后端。[编辑器文档](https://docs.gorules.io/developers/jdm/jdm-editor)；[自定义节点示例](https://github.com/gorules/jdm-editor/blob/master/packages/jdm-editor/src/components/decision-graph/dg.stories.tsx)。

因此采用一套画布即可，但要区分：

| 产物 | 含义 | 执行者 |
| --- | --- | --- |
| policy.graph.json | 带 SQL/API/特征/规则集的业务图 | 轻量 Python PolicyRunner |
| rules/*.jdm.json | 引擎支持的完整纯规则图 | ZEN Python SDK |
| prepared plan | 发布校验后得到的依赖顺序、输入绑定、预算 | PolicyRunner 的内部对象 |

单张 DecisionTable 要包装为包含输入、决策表和输出的完整 JDM 图。扩展业务图不能直接交给原生 ZEN 执行。

首期显式放置 RuleSet 节点引用纯 JDM 文件，编译只做 schema、引用、无环依赖、字段类型和执行预算检查；不做任意混合图自动切割，也不独立建设“编译平台”。模拟、正式执行和回放共用相同 Runner。

## 4 SQL、API 与其他数据来源

### Connector 契约

连接器负责把外部数据变成结构化输出。首批实现 SQL、HTTP，Context 和 Expression 在 Runner 内实现；后续 Redis、特征服务、文件或模型服务按同一接口注册。

```python
from typing import Protocol

class DataConnector(Protocol):
    async def fetch(self, operation, inputs, context) -> "DataEnvelope":
        ...
```

这是本项目接口示意。context 包含可信身份、run_id、as_of_time、deadline 和资源预算。普通配置从注册连接器中选择能力；开发者通过插件扩展新类型。

### 一个操作示例

```yaml
kind: DataOperation
id: activity-last-24h
revision: 2
connector: sql
connection_ref: analytics-doris
query_ref: sql/activity_last_24h.sql
bindings:
  subject_id: request.subject_id
  tenant_id: context.tenant_id
  start_time: context.window_start
  end_time: context.as_of_time
outputs:
  activity_count_24h:
    path: rows[0].activity_count_24h
    type: int64
execution:
  timeout_ms: 800
  max_attempts: 2
quality:
  required: true
  on_unavailable: ERROR
```

SQL 编辑器写参数化查询；API 面板配置连接、路径、method、参数/body 映射和响应字段。上述超时只是格式示例。SQL 数据源的驱动、方言、返回类型与超时取消能力需要在接入时验证；首期先完成 Doris 和实际需要的一类数据库。

HTTP 的“只读/幂等”按接口契约声明，不能仅根据 GET/POST 判断。凭证留在服务端，图、配置历史和模型提示词只使用 secret_ref；SQL/API 都有资源范围、返回量和并发限制。送审时将操作及非秘密连接配置解析为具体 revision 并纳入候选摘要，避免执行时跟随可变配置；凭证轮换通过 secret_ref 独立管理。

### 连接池作为数据源配置的一部分

MySQL 保存 Connection 及不可变 ConnectionRevision，内容包括地址、数据库/默认资源、TLS、凭证引用、连接池和超时配置。规则与 DataOperation 引用连接版本；共用一个连接的数据操作复用相应池，不为每条规则单独建立池。

| 数据来源 | 连接复用方式 | 配置页面首期字段 |
| --- | --- | --- |
| SQL / Doris | SQLAlchemy 异步 Engine，使用验证通过的 asyncmy 或 aiomysql；首期选一个驱动 | pool_size、max_overflow、pool_timeout、pool_recycle、pool_pre_ping、连接超时、查询超时 |
| HTTP API | 复用 HTTPX AsyncClient | max_connections、max_keepalive_connections、keepalive_expiry、connect/read/write/pool timeout |
| 通用 | Connector 的并发与资源控制 | 节点总超时、数据源并发额度、有限重试、返回量限制、连接测试、启停、凭据版本 |

页面明确每个超时的单位。pool_timeout 是等待取连接的时限，connect_timeout 是建立连接的时限，查询/通信超时由连接器映射到对应驱动或源端配置，run 另有总 deadline。HTTP read_timeout 限制等待单个数据块的时间，不能替代整个请求的 deadline。[SQLAlchemy 连接池](https://docs.sqlalchemy.org/en/20/core/pooling.html)；[HTTPX Limits](https://www.python-httpx.org/advanced/resource-limits/)；[HTTPX Timeouts](https://www.python-httpx.org/advanced/timeouts/)。

连接配置示例，数值仅用于说明字段，实际按源库预算设置：

```yaml
kind: Connection
id: analytics-doris
revision: 3
type: doris
endpoint: doris-fe.internal:9030
database: analytics_data
secret_ref: analytics/doris/readonly
pool:
  pool_size: 5
  max_overflow: 0
  pool_timeout_s: 0.2
  pool_recycle_s: 900
  pool_pre_ping: true
timeouts:
  connect_s: 1
  query_s: 0.8
limits:
  process_max_concurrent_queries: 5
```

这些是平台字段，由 Connector 转换为驱动配置。pool_size 表示池容量，不承诺启动时预建所有连接。首期 max_overflow 默认 0，避免负载尖峰时连接数失控；允许管理员在总预算内调整。

### PoolRegistry 与运行生命周期

PoolRegistry 是 Connector 模块内的普通组件，负责池的懒创建、复用、租用计数、替换和关闭。每个 Registry 归属于一个进程及其稳定事件循环；池键包含 tenant_id、connection_id、connection_revision、credential_generation 和工作负载类型。MySQL 保存池配置，实际 Engine、Client 和活动连接只在进程内存在。

FastAPI 使用 lifespan 管理池。Celery prefork 在子进程创建后初始化 Registry，异步 DAG 在子进程内复用稳定事件循环，例如由生命周期受控的 asyncio.Runner 承载；实际连接在对应循环中懒创建。不能在父进程预建连接再跨 fork 共享，也不能每个任务新建 asyncio.run 事件循环却复用前一次的异步池。并行节点各自获取连接或 Session，不能共用同一个 AsyncSession。[SQLAlchemy fork 说明](https://docs.sqlalchemy.org/en/20/core/pooling.html#using-connection-pools-with-multiprocessing-or-os-fork)；[SQLAlchemy 多事件循环](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html#using-multiple-asyncio-event-loops)；[Python Runner](https://docs.python.org/3/library/asyncio-runner.html)。

SQLAlchemy 异步 Engine 使用适合 asyncio 的连接池，不套用同步 QueuePool，也不在其下再叠加一个驱动连接池。HTTP Client 不在每次取数时重复创建；响应消费或关闭后及时释放连接。数据库事务与连接只覆盖必要的读写，等待模型、人工审核和外部任务期间不占用业务事务。[HTTPX AsyncClient 生命周期](https://www.python-httpx.org/async/)。

连接健康检查和回收不是查询自动成功保证。pre_ping 在取连接时探测，recycle 在再次取连接时替换达到年龄的连接；执行中断线仍由节点层判断是否在剩余 deadline 内重试。查询取消后，协议状态不明的连接不能直接归还池。

### 配置变更与分布式连接预算

连接配置变更产生新 revision，新的策略版本显式引用它；仍被已发布策略或运行引用的旧 revision 继续可用，后续取数和重试仍按固定版本取得池。旧版本的空闲池可以关闭，需要时按原配置重建，但不能因为创建了新 revision 就把旧策略切到新连接。

同一 revision 的凭据轮换产生新的 credential_generation。创建新凭据池并探测成功后，新租约使用新凭据池；旧凭据池停止接收新租约，已有操作结束后关闭，设置排空期限。紧急撤销权限或凭据仍优先生效。Registry 限制缓存池数量，回收长期空闲池，避免版本增加导致连接池无限增长。

按每个源端计算总连接上限：所有 API/Worker 进程、所有仍活跃的池版本的 pool_size + max_overflow 之和，再计入其他客户端。比如 4 个实例、每个 4 个进程、每进程池上限 5，该数据源理论上限就是 80，轮换期间的新旧池也要计入预算。进程内信号量只约束本进程，扩容时需分配每实例额度；HTTP 连接数同样不能替代请求并发额度。

业务 MySQL、Agent checkpoint/Store、在线取数与 Agent 历史分析分别设置池和预算，避免相互挤占。管理台展示池占用、等待量、等待耗时、查询耗时和超时数；无需增加独立的连接池服务。

Doris 使用独立的 SQL 连接器适配类型，复用 MySQL 协议驱动。接入时验证 dialect 初始化、参数绑定、Decimal/时间类型、ping、超时与取消；支持 MySQL 网络协议不代表所有 MySQL 事务和会话行为一致。[Doris MySQL 协议连接](https://doris.apache.org/docs/4.x/connection-integration/mysql-proto/)。

### 输出与共享取数

DataEnvelope 保存 value、schema、status、operation revision、connection revision、输入摘要、captured_at、as_of_time、source_watermark 和必要的原始响应引用。状态区分 OK、MISSING、STALE、ERROR；错误不能自动变成 0、空名单或未命中。

同一次 run 内，操作版本、参数、连接 revision、权限范围、时间口径和质量要求全部相同才共享取数。成功输出持久化后固定，后续规则与故障重试复用；未成功的操作可有限重试。如果需要重新采集已使用的数据，创建新的评估。

多来源输出表示本次实际采集的数据集合，不代表跨数据库/API 的全局事务快照。每项特征至少声明类型、单位、时间窗口、缺失策略和新鲜度；历史事件时间与“当时已可用时间”分别保存。

Doris 的消费与摄入有独立进度，收到 Kafka 事件不能证明 Doris 已包含相关数据。校验实际可用水位或按策略标记未知，保留质量证据；只看最大 event_time 不能证明数据完整。[Doris Routine Load](https://doris.apache.org/docs/4.x/data-operate/import/import-way/routine-load-manual/)。

后期更换为实时特征服务，只需增加 connector 或替换 DataOperation 实现，并验证相同口径下的新旧输出。首期无需引入完整特征工程平台。

## 5 规则执行与分布式并行

### 轻量执行链

PolicyRunner 读取已经发布的 Policy 版本，解析已校验的依赖，执行 Data → Feature → RuleSet → Aggregate。规则执行器统一为平台接口：

```python
from typing import Protocol

class RuleExecutor(Protocol):
    async def evaluate(
        self,
        rule_ref,
        inputs,
        context,
    ) -> "RuleResult":
        ...
```

首期实现 EmbeddedZenExecutor。每个 Worker 进程按 bundle_digest 加载完整纯规则文件集合，形成不可变的引擎实例并缓存；新版本使用新的实例，运行期间持有固定版本引用。嵌套引用也必须在该 bundle 中解析，不再读取 latest。

SDK 官方支持静态 loader 和 async_evaluate，适合这个接入方式。规则加载/结构验证在载入阶段完成；执行记录保存实际 bundle、SDK 与运行环境版本。[ZEN Python SDK](https://docs.gorules.io/developers/sdks/python)。

### 首期只做两层并行

| 层次 | 做法 |
| --- | --- |
| 不同 run 之间 | Celery 将不同决策任务分发到多个 RuleWorker，支持多机器部署 |
| 同一 run 内部 | 一个 Worker 按数据依赖对就绪节点做有界并发，规则集在进程内求值 |

一条决策任务对应一个队列任务。首期不把每条规则都拆成远程任务，不自研跨 Worker 节点状态机；为后续拆分保留稳定 node_id、输入输出 schema 和 RuleExecutor 接口即可。

DAG 只支持有限节点与无环依赖。各节点等待自己的必需输入；条件未选中的分支记为 SKIPPED。聚合按固定优先级或评分公式执行，与返回先后无关。必需数据 ERROR/UNKNOWN 不能当作未命中，执行失败与决策结论分开记录。

### 最少的可靠执行约束

1. 请求先写 run，固定输入、policy_version、bundle_digest、时间锚和 deadline，再投递 run_id。
2. Worker 原子领取运行，取得 attempt/lease token；重复消息读取已有状态，过期 attempt 不能覆盖新结果。
3. 任务失败后按固定版本整体重试；已经持久化的取数输出复用。首期不承诺从任意规则节点继续执行。
4. 只对明确的临时错误做有限重试；整体 deadline 包括排队和退避。最终提交检查当前 attempt、未取消、未过期及必需特征有效性。
5. 最终结果和关键审计在 MySQL 事务中提交。数据库中的 run 是事实来源，Celery task_id 和 Redis 状态不承担业务去重。

同一请求幂等键配不同输入摘要应返回冲突。主动重新取数或换策略评估使用新 request_id/run，并可关联 previous_run_id；不修改原结果。

### 性能与资源

实时规则和 Agent/历史分析使用独立队列、Worker 和数据源预算。数据库/API 有有界连接池与集群总配额；多副本扩容时同步分配源端配额，不能让每个副本各自使用全部额度。

默认规则不执行模型调用，SQL/API I/O 使用异步接口或受控阻塞执行池。ZEN 的异步求值不意味着任意规则都可被强制取消；到达 deadline 后拒绝迟到结果，同时用规则规模和资源限制控制执行成本。复杂脚本另走受控执行器，首期只预留接口。

容量通过实际 SQL、外部延迟和规则数量压测；不以框架宣传数值承诺平台 QPS。Celery 的重投、确认与 worker-loss 配置也要按任务幂等和重试上限验证。[Celery Tasks](https://docs.celeryq.dev/en/stable/userguide/tasks.html)。

## 6 通用接入与决策结果

### 请求与输出

接入协议只使用通用字段，不绑定某一种业务单据。示例请求：

```json
{
  "request_id": "req-example-001",
  "scenario": "account_behavior",
  "subject_id": "subject-example",
  "event_time": "2026-10-22T08:00:00Z",
  "data": {
    "device_id": "device-example",
    "activity_type": "transfer"
  }
}
```

tenant_id、client_id 和数据访问范围由认证上下文确定。scenario 映射到已发布 Policy；有权限的测试或回放可以显式指定版本。首期用 (tenant_id, client_id, scenario, request_id) 去重，并校验输入摘要。

示例结果：

```json
{
  "run_id": "example-run",
  "request_id": "req-example-001",
  "scenario": "account_behavior",
  "execution_status": "SUCCEEDED",
  "result": {
    "decision": "REVIEW",
    "priority_level": "HIGH",
    "score": null,
    "reason_codes": ["NEW_DEVICE_HIGH_ACTIVITY"],
    "matched_rule_ids": ["device-activity-r1"]
  },
  "policy": {
    "id": "account-behavior-policy",
    "version": 7,
    "bundle_digest": "sha256:<digest>"
  },
  "feature_snapshot_ref": "<snapshot-ref>",
  "trace_id": "<trace-id>",
  "evaluated_at": "2026-10-22T08:00:01Z"
}
```

decision、priority_level 和 score 由该场景的输出 schema 定义。score 可为空；如使用分数，需在策略中说明范围和口径，不默认解释成风险概率。REVIEW 是决策标签，不表示平台启动了接入方的人工处理流程。

执行状态使用 QUEUED、RUNNING、SUCCEEDED、FAILED、EXPIRED、CANCELLED 等。失败时 result 为空并提供标准 error_code、缺失节点和 trace；不返回伪造的低决策结论。

### 接口与通道

| 入口/出口 | 首期行为 |
| --- | --- |
| POST /admin/platform/evaluations | 提交请求并返回 run_id；以异步模式为默认 |
| GET /admin/platform/evaluations/{run_id} | 查询状态与结构化结果 |
| GET /admin/platform/evaluations/{run_id}/trace | 查询获准可见的特征、命中及版本证据 |
| Kafka 输入 adapter | 消息映射为同一提交方法；持久化后提交消费进度 |
| Kafka 结果 adapter | 按需求发布同一结果结构，并记录投递状态 |

需要同步接口时，可以对同一 run 做有期限等待；超出等待时间返回运行标识，不另写一套决策实现。首期结果查询足以形成闭环，Kafka 结果输出按接入方式启用。

输入 Kafka 可能重复，最终结果输出也按至少一次投递设计。持久记录先于确认；未投递结果由后台重发，run_id/result_id 保持不变。轮询 Doris 仅是可选接入 adapter，应使用重叠窗口与事件 ID 去重，并记录水位；仓库轮询的及时性取决于实际数据摄入。

平台输出到此结束。业务系统接收到结果后的行为由接入方自行定义。

## 7 面向 Agent 的规则工具与人工审核

### 一个 RuleService，三种调用入口

管理台 API、Deep Agents 内置工具、可选 MCP 服务都调用同一 RuleService。它管理草稿、检查、审核、发布和查询。生产运行只执行已经审核发布的版本；校验与回放允许执行隔离的候选版本，其结果不改变当前生效版本。

```mermaid
flowchart TD
  UI["管理台与对话审核卡"] --> RS["RuleService"]
  A["Deep Agents"] --> T["内置工具"]
  A --> M["MCP 工具"]
  T --> RS
  M --> RS
  RS --> D["草稿与检查报告"]
  D --> R["人工审核记录"]
  R --> P["发布已确认版本"]
  P --> E["规则引擎加载"]
```

同进程 Agent 优先用内置 Python 工具调用服务方法，减少内部协议往返；外部 Agent 需要接入时，将同一方法封装成 MCP。官方 Python SDK 能提供 MCP tools；协议包装不另设一套版本或审核逻辑。[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)。

### 首期五个核心工具

| 工具 | 输入重点 | 输出/动作 |
| --- | --- | --- |
| rules.get | policy_id、version/change_id | 当前版本、草稿、diff、检查/发布状态 |
| rules.save_draft | policy_id、base_version、expected_revision、内容/受限 patch | 创建或更新草稿，服务端计算内容摘要 |
| rules.check | change_id、可选固定样本集 | schema、依赖、引擎校验、示例验证与按需回放报告 |
| rules.submit_review | change_id、expected_revision | 冻结候选内容，生成审核卡 |
| rules.publish | change_id、幂等键 | 校验服务端批准记录，发布到引擎并返回实际版本 |

查询历史运行和数据的工具另外调用已有查询服务，不必放进规则管理工具中。rules.check 明确区分“已验证”“未运行”“不适用”；没有回放数据时不能显示回放通过。

Agent 可以用 Deep Agents 文件工具编辑隔离草稿，再通过 save_draft 导入受管理版本，也可以直接提交结构化修改。画布保存使用相同 revision 检查，防止人工和 Agent 同时编辑互相覆盖。

### 审核来自可信用户动作

人工对话修改和定时分析优化都走：

**草稿 → 校验/必要回放 → 待审核 → 人工批准 → 发布。**

建议四个状态：DRAFT、PENDING_REVIEW、APPROVED、PUBLISHED。检查失败保留在 DRAFT；审核拒绝记下原因并回到草稿；修改内容会生成新 revision 并使原批准失效。

审核端点例如 POST /admin/platform/changes/{id}/approve，身份来自当前登录用户。页面或对话中展示实际 diff、检查报告、目标策略和基线版本，用户确认后由服务端产生 review_id。可以提供“审核并发布”按钮，内部仍调用同一审核与发布方法。

工具目录不提供让 Agent 自行批准的 approve，也不接受模型自报的 approval=true、reviewer_id。rules.publish 读取后端审核记录：即使模型说“已确认”，没有匹配记录也不能生效。Deep Agents 的 interrupt 可用于展示审核卡与恢复，批准事实仍由 RuleService 持久化。[Deep Agents 人工介入](https://docs.langchain.com/oss/python/deepagents/human-in-the-loop)。

### 两条修改路径

人工路径：用户在对话提出要求 → Agent 修改草稿 → 运行检查 → 展示审核卡 → 用户确认 → Agent 或后台调用 rules.publish。

定时路径：计划任务分析历史 → Agent 生成有证据的规则改进 → 运行检查并提交待审核 → 用户审核 → 同一个 rules.publish 落地。首期定时任务默认止于待审核，不做自我批准。

审核批准的是确切候选内容及其依赖，不只是自然语言意图。包括规则参数、依赖 SQL/API 操作、派生特征和聚合方式；不能审核规则 A 后发布修改过的 B。

## 8 简单的规则版本、Skill 与发布

### 版本管理的最小实现

MySQL 保存不可变 PolicyVersion，包含策略图、DataOperation/SQL、派生特征、规则参数、纯 JDM、输出 schema 及运行依赖标识。active_version 指向当前已发布版本。一次 run 创建时解析并固定版本，重试不重新查询 latest。

Skill 正文和业务资产的持久内容也保存在 MySQL；Worker 磁盘工作区是按版本重建的执行视图。

MySQL统一保存规则、Skill和Agent配置的不可变快照、内容摘要与关联审计，提供审阅、diff及历史追踪。规则发布保存PolicyVersion，Skill保存产生AgentAssetRevision，Agent草稿和发布使用AgentProfileRevision；发布时固定依赖，运行引用精确版本。版本正文、审核、发布和生效指针按业务契约在MySQL事务内提交，无需额外文件仓库或同步补偿。旧版本及审计保留，回退只切换受管理的生效指针，不覆盖历史正文。

最少保留三类变更记录：

| 记录 | 核心字段 |
| --- | --- |
| Change | id、policy_id、origin、base_version、revision、content_digest、check_report_id、status |
| Review | change_id、content_digest、base_version、report_digest、reviewer_id、decision、时间 |
| Publication | change_id、review_id、version、bundle_digest、previous_version、幂等键、状态、错误 |

origin 可以是 HUMAN_UI、AGENT_CHAT、AGENT_SCHEDULE。审核记录由受信用户动作产生，不能由模型填写 reviewer_id。

### 发布只做几件事

1. RuleService 检查调用者的发布权限，读取批准记录，验证候选内容、检查报告和基线仍匹配。
2. 根据已批准内容生成不可变版本，核对内容摘要，并用部署对应的执行器确认能加载所需规则及依赖。
3. 在事务中以 expected_current_version 条件切换 active_version，保存 Publication 与审计。基线已变化则返回冲突，回到校验与审核。
4. 新 run 固定新版本；Worker 依据版本与 digest 加载/复用对应引擎对象，并将实际执行版本写入结果。

PUBLISHED 表示确定内容已通过引擎加载验证并成为有效版本，不表示所有 Worker 在同一瞬间换完内存缓存。每个 Worker 必须在执行前取得所需版本；无法加载就报告版本不可用，不能静默执行其他版本。

发布请求重试复用同一个幂等键；中途失败可以留下未激活版本，但不改变当前生效指针。旧 run 继续使用其旧版本对象；Worker 重启后从持久版本恢复。缓存回收不能删除仍被运行引用的内容。

首期一个发布环境、一个审核环节即可。回滚由有权限的用户明确选择以前的已审核版本并确认，产生新的切换审计；原版本和历史结果保留。影子、灰度比例和多阶段晋级后期再加。

### Skill 与规则的关系

Skill 用来描述适用场景、特征口径、操作方法和修改约束。真正影响决策结果的是受管理的机器配置。业务 Skill 与规则资产可以一起版本化：

| 内容 | 作用 |
| --- | --- |
| SKILL.md | 规则意图、口径、修改与验证方法 |
| policy.graph.json | 数据与规则关系 |
| operations/、sql/ | 取数定义与参数化 SQL |
| rules/*.jdm.json、parameters.json | 可执行规则和唯一参数来源 |
| cases/ | 必要的边界、缺失值与回归样例 |

SKILL.md 引用参数定义，不再维护独立阈值。Agent 修改 Skill 时，通过 save_draft 提交实际规则资产；仅改自然语言说明不会自动改变线上结果。

工作方法 Skills，例如分析历史、解释结果、修改策略，与业务策略分开管理。批准过的工作方法默认只读，候选业务资产在隔离草稿区可写。Agent Skills 标准只定义技能文件组织，本方案的规则版本、审核与发布是平台契约。[Agent Skills 规格](https://agentskills.io/specification)。

## 9 FastAPI 内置 Agent、配置页面、记忆与历史分析

### 同一项目中的 Agent 模块

FastAPI/Worker 直接使用 Deep Agents SDK。agent_factory 根据已发布 AgentProfileRevision 创建或取得 Agent，领域工具直接调用 RuleService、查询服务与任务服务。长任务使用 agent 队列；对话流通过统一 API 返回，用户在同一管理台操作。

Deep Agents 提供 model、system_prompt、tools、skills、backend、checkpointer、store、interrupt_on、response_format 和 context_schema 等配置点。本项目实现配置页面、MySQL 配置模型及运行适配，不假设 SDK 自带一套可直接使用的 Agent 管理后台。[Deep Agents 自定义](https://docs.langchain.com/oss/python/deepagents/customization)。

Agent Chat UI 可以复用消息、工具和中断展示组件，但要接自有线程/运行/流式协议。配置表单、权限、版本和 MySQL 后端由本项目提供。[Agent Chat UI](https://github.com/langchain-ai/agent-chat-ui)。

### 配置页面：八个页签

Agent 列表提供新建、复制、启停、编辑、进入对话、查看运行历史。详情页使用同一套管理台组件，首期提供以下字段：

| 页签 | 首期配置与操作 |
| --- | --- |
| 基本信息 | 名称、说明、场景、拥有者、可见范围、启用状态、默认策略上下文 |
| 模型 | provider/模型连接引用、model_id、base_url 引用、temperature、top_p、输出 token 上限、流式开关、请求超时、有限重试、连接测试 |
| 提示词与输出 | 系统提示词、任务模板、允许变量与输入 schema、示例、文本/结构化输出及 JSON Schema |
| Skills | 关联 Skill、正文与版本、启用/排序、只读工作方法、可编辑策略范围、草稿预览与版本 diff |
| 工具与 MCP | 内置工具选择、MCP 连接引用、transport、认证引用、工具发现/测试、允许工具、命名冲突处理、调用超时和资源范围 |
| 记忆与上下文 | 会话持久化、thread 范围、跨会话记忆开关、命名空间策略、保留期限、上下文预算、受控的摘要/压缩策略 |
| 执行与权限 | 总时长、模型/工具调用次数和 token 预算、并发、重试、取消、工作区范围、需人工介入的工具 |
| 调试与版本 | 测试输入、试运行、流式消息、工具参数/结果、错误、耗时/token、配置 diff、保存草稿、发布配置、回退 |

页面支持通过 LangChain 已接入的模型提供方及兼容接口创建连接，实际可选 provider/model 列表由服务端登记和验证。temperature、top_p、结构化输出、流式等按所选模型能力显示与校验，不能静默忽略不支持的参数。

执行预算、后端权限、连接测试和配置 CRUD 是应用能力；通过 SDK 参数、middleware 或运行包装器落实，不把所有页面选项都宣称为 Deep Agents 原生参数。若展示费用，标为按当时价格表估算，并同时记录真实 token 用量。首期一个主 Agent；静态子 Agent 绑定可预留在高级配置中，复杂自由编排画布后置。

规则发布的人工审核要求不能由“免确认工具”开关关闭。拥有 Agent 编辑权限也不能任意新增工具或扩大资源权限；后端验证用户、Profile 和工具政策的交集。

### 配置的 MySQL 存储与生效方式

AgentProfile 保存名称、状态、owner 和 active_revision；AgentProfileRevision 保存不可变 config_json、schema_version、revision、digest、创建人及时间。模型连接、MCP 连接、凭据和 Skills 可复用独立记录；各版本中保存其明确引用。简单工具绑定和运行选项先放 config_json，避免把每个开关拆成一张表。

页面保存产生草稿，调试使用隔离的草稿快照，发布配置才更新 active_revision；每次任务启动时固定 profile_revision、提示词、模型、Skill 和工具目录版本。运行中的任务继续使用原快照；同一 thread 的中断恢复也使用原配置和兼容运行环境，不能在恢复过程中悄悄换图或工具 schema。普通对话在上一轮完成后，可以显式采用新配置，保留版本切换记录。

数据库保存配置与内容，不保存 Python Agent 对象。工厂从已验证快照构建运行对象；缓存按 revision、digest 和身份作用域隔离。凭据解析与权限校验仍在实际调用时执行，撤权不因旧配置缓存而失效。模型密钥、API/MCP 凭据使用服务端引用；需要落库时加密保存，主密钥由部署环境管理，不放进 config_json、配置历史或提示词。

### MySQL 保存四类 Agent 数据

| 数据层 | 内容与用途 | 存储方式 |
| --- | --- | --- |
| 配置及资产 | Profile、模型/MCP 连接、Skills、工具绑定、版本、审核关联 | 本项目 MySQL 业务表 |
| 对话与运行索引 | thread 所属人、标题、可见消息、agent_run、工具轨迹与用量，服务于页面展示和查询 | 本项目 MySQL 表；可见消息投影按事件 ID 去重 |
| Checkpoint | 图状态、channel versions、中断点、pending writes 与待完成工具调用，供执行恢复 | MySQL Checkpointer 管理的表与迁移 |
| 跨线程 Store | 用户偏好、经过筛选的经验、文件式记忆及来源/适用范围 | MySQL Store，按 namespace/key 保存 |

只保存聊天消息的 role/content，无法等价恢复图执行中断和 pending writes；消息页面与 Checkpointer 分别承担展示和执行恢复职责。checkpoint 也不能代替规则审核、发布和运行结果的业务记录。[LangGraph Persistence](https://docs.langchain.com/oss/python/langgraph/persistence)；[Checkpointer 契约](https://docs.langchain.com/oss/python/langgraph/checkpointers)。

### Deep Agents 接入 MySQL

MySQL 接法通过 AgentPersistenceFactory 封装。首期优先复用社区项目 langgraph-checkpoint-mysql，经锁版验证后注入 Deep Agents；它是社区维护的适配包，不是 LangChain 官方维护的 MySQL backend。当前官方集成目录未列出原生 MySQL 实现。[官方 Checkpointer 目录](https://docs.langchain.com/oss/python/integrations/checkpointers/index)；[官方 Store 目录](https://docs.langchain.com/oss/python/integrations/long-term-memory)；[社区仓库](https://github.com/tjni/langgraph-checkpoint-mysql)。

核对的社区 3.0.0 发布包包含以下对应实现。首期选择一组驱动即可：

| 驱动 | Checkpointer | Store |
| --- | --- | --- |
| asyncmy | AsyncMySaver | AsyncMyStore |
| aiomysql | AIOMySQLSaver | AIOMySQLStore |
| PyMySQL，同步调用 | PyMySQLSaver | PyMySQLStore |

采用异步 Agent 时选择对应异步 Saver/Store。不能仅把其他数据库 Saver 的连接字符串换成 MySQL；需要对应类、驱动、初始化和迁移。发布包中的 Store 可用于 namespace、JSON 值、过滤和分页等结构化记忆，不把它当作已经具备向量检索的 RAG。[发布包](https://pypi.org/project/langgraph-checkpoint-mysql/3.0.0/)；[MySQL Store 源码](https://github.com/tjni/langgraph-checkpoint-mysql/tree/main/langgraph/store/mysql)。

社区说明要求 MySQL >= 8.0.19，并特别指出 MySQL >= 9.6.0 的生成列 MD5 变化尚无迁移方案。因此以 MySQL 8.4 作为优先验证基线，锁定 Deep Agents、LangGraph、checkpoint 包和驱动版本；不把最低版本要求解释成所有更高版本都兼容。此处是依赖选择，尚未完成真实数据库联调。

Saver/Store 首次 setup 和后续迁移在受控初始化步骤执行，不能由每个请求或多个 Worker 同时建表。异步 Saver/Store 接受对应 asyncmy/aiomysql 原生驱动池，不直接接收 SQLAlchemy AsyncEngine；from_conn_string 示例使用单连接，不等于池工厂。由应用创建原生池后传入适配器，统一核算连接数，但不叠加两层池。适配器内部也有实例级锁，支持连接池不等于同一实例能够无限并发。[异步连接契约](https://github.com/tjni/langgraph-checkpoint-mysql/blob/main/langgraph/checkpoint/mysql/_ainternal.py)。按适配器要求配置连接、autocommit 和序列化；这不改变 RuleService、运行结果和审计使用显式 MySQL 事务的要求。异步 Saver/Store 和其池在对应进程/事件循环内初始化，生命周期规则与第 4 节一致。

### 首期记忆与恢复约束

会话由后端创建 thread_id 并绑定 tenant_id、actor_id、profile_id；不能接受模型自报 namespace 作为授权依据。同一 thread 同时只允许一个有效写入运行，排队或拒绝并发消息；不同 thread 可以并行。恢复同一 thread 前须确认原执行已结束或终止；原 Worker 状态不明时进入待恢复状态，不能只凭租约到期启动第二个写入者。长期记忆按租户、Agent 和用户隔离，记录来源与适用范围，保留期及清理由应用管理，不假设社区 Store 自动完成 TTL。

Deep Agents 的 memory 参数用于加载 AGENTS.md 一类指令文件，不等同于数据库聊天历史。文件式记忆可以由 MySQL 中的版本内容生成；执行草稿可使用随 checkpoint 持久化的 StateBackend，跨会话文件按需路由到 MySQL Store。持久资产以 MySQL 内容为准，磁盘工作区可重建。[Deep Agents 自定义](https://docs.langchain.com/oss/python/deepagents/customization)。

定时分析每次使用新 thread，恢复同一个任务时沿用原 thread。工具发布等副作用由 RuleService 幂等控制，不能只靠 checkpoint 防重复。消息、checkpoint 和记忆使用协调的保留/删除策略，删除 thread 时通过适配器能力清理关联状态，不随意删除部分底层记录破坏恢复链。

RAG 和知识库后置。首期通过规则文件、数据字典的已登记字段、SQL/API 查询、运行 trace 与结构化报告得到依据；无需先建设文档采集和向量索引。

### 历史分析保持简单

定时任务选定场景与时间窗 → 查询历史结果及可用标签 → Agent 提出假设与规则变更 → 用确定性程序校验/回放 → 生成报告和待审核草稿。

报告至少列出样本范围、基线/候选版本、决策变化、缺失/错误率、耗时变化和证据来源。有真实且成熟标签时才计算效果指标；旧规则结论不能自动充当事实标签。无标签或覆盖不足时，报告“行为差异与证据不足”，不编造优化收益。

回放优先使用当时实际保存的输入与特征，避免用后来才出现的数据评价过去。新增特征无法重建历史可用值时，先采集前向样本。首期不建设自动实验、自动全量发布或复杂自学习工作流。

## 10 定时任务与后台执行

### Celery Beat 与 MySQL 的关系

Celery 可以与 MySQL 一起使用，但需要区分三种存储职责：

| 部分 | 组件支持 | 本方案 |
| --- | --- | --- |
| Beat 调度计划 | 默认 PersistentScheduler 使用本地文件；支持替换调度器，例如 django-celery-beat | Beat 只配置固定 tick，业务计划保存在 MySQL 的 schedule 表 |
| 消息 Broker | 传递任务消息，与调度表独立 | 保留 Redis |
| 任务结果 | Celery 的 SQLAlchemy result backend 支持 MySQL，例如 db+mysql://… | 首期由 MySQL run 表保存权威状态和结果；对应任务使用 ignore_result，无需再维护一份 Celery 结果 |

设置 result_backend 只改变 Celery 结果存储，不会把 Beat 计划自动迁入 MySQL。FastAPI 项目沿用轻量计划扫描器即可，不需要为了定时任务引入 Django，也不需要首期自研完整 Beat scheduler。[Celery 默认与自定义调度器](https://docs.celeryq.dev/en/stable/userguide/periodic-tasks.html#using-custom-scheduler-classes)；[Celery 数据库结果 backend](https://docs.celeryq.dev/en/stable/userguide/configuration.html#database-backend-settings)。

### 默认选择

使用 Celery Beat 单实例固定 tick 加一个轻量 scan_due_schedules 任务。所有可视化计划保存在 MySQL；扫描器读取数据库决定哪些计划到期。页面修改计划无需重启 Beat，也不依赖某个 API 副本内存中的 cron 配置。Beat 的本地文件仅记录固定 tick 的调度进度，业务计划、next_run_at 和触发记录都在 MySQL；本地文件可重建。

Celery 官方要求同一计划只有一个有效 Beat 调度器，并指出周期任务可能重叠。平台仍须处理逻辑触发去重与重叠执行。[Celery Periodic Tasks](https://docs.celeryq.dev/en/stable/userguide/periodic-tasks.html)。

首期采用秒到分钟级扫描精度，具体 tick 按需求配置；不是实时硬定时系统。调度与恢复扫描使用独立短任务队列，避免被 Agent 长任务堵塞。

### 可配置内容

| 项目 | 首期字段 |
| --- | --- |
| 计划 | 名称、enabled、revision、interval 或 cron、时区、next_run_at |
| 目标 | RULE_EVALUATION、DATA_SCAN、AGENT_ANALYSIS、REPLAY |
| 输入 | 参数模板、场景、数据窗口 |
| 版本 | 固定版本，或创建 run 时解析当前已发布版本 |
| 运行 | 服务身份、deadline、最大尝试次数 |
| 管理 | 立即执行、暂停、恢复、指定窗口重跑、运行历史 |

cron 方言与时区在界面明确显示，并预览未来执行时间。数据窗口基于逻辑计划时刻计算，不基于迟到扫描器的当前时间；创建 run 后固定版本和窗口。

### 首期固定几条默认规则

- 同一计划已有排队、运行或等待重试的任务时，跳过本轮并记录 SKIPPED_OVERLAP。
- 停机期间漏掉多轮时，只补最近一个逻辑时刻，其他漏轮记录跳过；持续数据扫描使用自己的未处理游标，不因跳过 cron 而跳过数据。
- 需要历史补跑时由用户明确指定窗口，新建 run 并保存原因，不自动无限追赶。
- 暂停只阻止未来触发，取消已有运行是独立、可审计的动作。

计划扫描在同一事务中锁定计划、检查 enabled/revision/effective_at、计算到期逻辑时间、创建 run 并推进 next_run_at。普通触发用 (schedule_id, scheduled_for) 唯一约束，定时触发时两列均非空；revision 单独审计，手动重跑明确区分。占用检查与创建一起完成，防止并发扫描产生两个有效运行。

MySQL 领取使用 InnoDB 的短事务和 SELECT … FOR UPDATE；多扫描者争用时可用 SKIP LOCKED 处理队列类领取，配置行格式复制。占用检查与更新使用锁定读取或条件更新，配置到期索引，对死锁做有限的整笔事务重试。事务中不等待外部 SQL/API、模型调用或 Redis 投递。MySQL 唯一索引允许多个 NULL，因此不能用含空值的定时键防重复。[MySQL 锁定读取](https://dev.mysql.com/doc/refman/8.4/en/innodb-locking-reads.html)；[唯一索引](https://dev.mysql.com/doc/refman/8.4/en/create-index.html)；[死锁处理](https://dev.mysql.com/doc/refman/8.4/en/innodb-deadlocks-handling.html)。

### 最小可靠队列机制

run 表带 dispatch_state、last_dispatch_at、attempt、lease_until、deadline 和结果。事务提交后投递 run_id；扫描器发现已持久化但未被领取的任务时补发。Worker 原子领取，同一 run 的重复消息不会产生第二个有效终态。过期领取通过新 token 接管，旧 Worker 提交被拒绝。

定时、API、Kafka 与 Agent 发起的任务都复用这套机制。它是运行级恢复，不扩展成规则节点级分布式调度。

Celery late ack 不能单独保证所有进程故障都会重投；worker-loss、重试次数、Redis visibility timeout 与最大任务时长需一起配置验证。长周期计划留在数据库，不用远期 ETA 消息代替。[Celery Tasks](https://docs.celeryq.dev/en/stable/userguide/tasks.html)；[Redis broker 说明](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/redis.html)。

## 11 审计、基础权限与最小数据模型

### 两类审计贯通

运行审计保存 request/run、受保护的输入快照及其摘要、实际使用的特征与质量、数据操作版本、规则包摘要、各规则结果、最终结论、耗时和错误。界面可以回到原策略图查看节点 trace；大型响应保留受控引用。

规则变更审计保存来源、发起人、草稿 diff、校验/回放报告、人工审核人、批准内容摘要、发布版本和回滚动作。Agent 记录 profile_revision、模型/提示词/Skill 版本、实际工具调用、MCP 来源、用量与产物引用；配置发布、数据连接变更及凭据轮换保存操作者和 revision；不要求记录模型隐藏思维链。

结果与关键审计在事务中保存后再作为完成结果返回/投递。Doris 可异步接收分析副本，MySQL 保持运行与规则版本的权威记录。敏感字段按实际权限控制留存和查看，凭证不进入审计正文。

### 重放

用原输入与已保存特征执行旧版本，可以复查规则计算；用同一快照执行候选版本，可以比较规则差异。重新请求当前 API/数据库属于新的采集与评估，不能冒充原时刻重放。

回放使用独立 mode 和结果标识，审计查询能区分正式评估、模拟、历史回放；计算结果不覆盖原 run。

### 基础身份先做，SSO 后接

首期保留 actor_id、tenant_id、client/service_principal、基本的读/编辑/审核/发布权限。对话、MCP、查询、调度和发布都验证后端权限；定时任务使用自己的服务身份。

企业 SSO 后期在认证入口映射外部 issuer/subject 到已有 actor_id，运行、审核和记忆继续关联稳定内部身份。首期不要求部署专门 IAM 平台。

### MySQL 逻辑记录

| 记录 | 内容 |
| --- | --- |
| connection / connection_revision / data_operation | 数据连接及版本、池和超时配置、凭证引用、操作与版本 |
| policy / policy_version | 当前版本指针、不可变图与规则/依赖内容 |
| skill / skill_revision | Skill 正文、资产引用、内容摘要、来源和版本 |
| rule_change / review / publication | 草稿、检查、审核与发布记录 |
| run | 通用运行、来源、固定版本、调度时刻、派发状态、租约、结果与重试 |
| run_data / audit_event | 固定特征数据、逐节点证据和人工操作 |
| model_connection / mcp_connection / credential | 模型与 MCP 连接、能力、服务端凭据引用或加密内容 |
| agent_profile / agent_profile_revision | Agent 元信息、active_revision、不可变 config_json、schema_version 与 digest |
| agent_thread / agent_run / agent_message | 会话归属、运行与 Profile 版本关联、页面消息/事件索引、工具轨迹及用量 |
| checkpoint 适配器表组 | 图状态、写入与恢复依赖；由选定包管理表结构和迁移 |
| Store 适配器表组 | namespace/key 对应的跨线程记忆；由选定包管理表结构 |
| schedule | 可视化计划、时区、next_run_at 与输入窗口 |

这些是逻辑实体，可按查询需求合并或拆分；首期工具绑定、Skill 绑定和普通 Agent 选项可以放在 profile_revision 的 JSON 中，不必分别建立管理服务。

业务表使用 InnoDB、utf8mb4，时间统一以 UTC 保存，使用 DATETIME(6) 表达需要的精度；计划另外保存 IANA 时区。版本内容及小型依赖配置使用 MySQL JSON，较大正文使用适当文本字段。Checkpoint 的序列化状态可能使用二进制字段，沿用适配器格式，不能强制把所有状态转成普通 JSON。

经常筛选的 tenant_id、状态、版本、next_run_at、created_at 使用真实列和对应索引。幂等键及 (schedule_id, scheduled_for) 建唯一约束并明确空值规则；版本切换使用带预期版本的条件更新。配置快照、审核和关键审计在同一个业务事务中提交，checkpoint 通过独立适配器写入，不宣称两者天然处于同一事务。

首期持久资产、不可变版本和配置历史统一保存在MySQL。大样本文件与长期归档将来可通过存储接口迁移到对象存储；这不作为首期额外组件。

### 核心管理接口

除决策输入输出接口外，首期提供策略草稿读写、check、submit-review、approve、publish、rollback；数据连接 CRUD、版本、连接测试与池指标；AgentProfile 草稿/发布/回退、模型/MCP 连接测试、会话与运行流；定时计划管理和运行查询。HTTP API、内置工具与 MCP 复用相同服务方法和 schema。

关键观测是排队时间、端到端与取数延迟、规则错误、特征缺失/陈旧、超时、未投递任务、发布冲突和 Agent 工具失败、连接池等待/耗尽和 checkpoint 写入失败。使用 trace_id 关联明细，指标标签避免放每个 request_id。

## 12 首期落地顺序与扩展接口

### 三步做出完整闭环

| 阶段 | 交付 | 可验收的结果 |
| --- | --- | --- |
| P1 可执行决策 | FastAPI、MySQL 模型、统一画布、SQL/API 连接池、ZEN、结果查询、运行审计 | 一个通用 scenario 从输入到规则结果完整运行，能看到数据与命中依据 |
| P2 可管理规则 | 草稿与版本、固定样例/回放、人工审核、发布回滚、MySQL配置快照 | 同一规则可在画布或对话修改，确认后引擎实际执行新版本 |
| P3 内置 Agent 与任务 | 八个页签的 Agent 配置、MySQL checkpoint/Store、调试对话、定时分析、Celery 多 Worker、MySQL 计划管理 | 定时 Agent 产生待审核优化，审核后走同一发布工具；并行与重试可验证 |

实施前先完成 MySQL 适配的小范围验证：业务事务、一个 Agent 的多轮对话/中断恢复、Saver/Store 连接池，以及目标 Doris 驱动。实际实施时先做一条纵向样例，再补齐页面和更多规则。P2 的对话可与 P3 的 Agent 模块同时推进；阶段用于排列依赖，不表示每阶段必须单独上线。

### 第一版保留的扩展点

| 接口/标识 | 后续可扩展内容 |
| --- | --- |
| DataConnector + PoolRegistry | Redis、特征平台、其他数据来源及池管理适配 |
| RuleExecutor | 远程规则服务、GoRules Agent、受控脚本 |
| PolicyRunner + node_id | 有明确需要时增加跨 Worker 节点执行 |
| RuleService 工具协议 | 外部 MCP Agent、更多管理端 |
| VersionStore | 在明确需求后接入其他存储实现、制品仓库或多环境发布 |
| AgentProfile + AgentPersistenceFactory | RAG、知识库、更复杂子 Agent，以及 MySQL 持久化实现替换 |
| 稳定 actor_id | SSO、组织权限映射 |

### 必须跑通的几项验证

- 同一画布配置 SQL、API、特征和多个规则集；共享取数正确，独立分支可并行。
- 多 Worker 消费请求；重复消息、任务重试和过期 Worker 不覆盖已完成结果。
- 同一个请求执行中发布新版，原 run 仍固定原版本。
- Agent 生成草稿、检查、提交审核，人工确认后 publish 真正改变新 run 的规则版本。
- 缺少审核、批准后内容变化或发布基线变化时，publish 不能生效。
- 计划修改、重复 tick、停机补一次、重叠跳过与人工重跑均可追踪。
- 数据或引擎异常保留明确错误；模拟/回放能重用当时特征。
- Agent 配置保存到 MySQL 后重启仍可加载；草稿调试、发布、回退、模型能力校验及工具权限限制可验证。
- MySQL checkpoint 支持多轮会话、人工中断后重启恢复、pending writes 恢复和工具副作用幂等；跨租户/线程隔离有效。
- SQL/HTTP 池在同进程复用、跨进程/事件循环隔离；额度、超时、连接中断、配置/凭据轮换及旧池排空可验证。
- MySQL 中的运行/审核事实与页面消息索引、checkpoint 的职责分明，消息或缓存丢失不改变已发布规则及结果。

首期以一个规则执行器、SQL/API 两类外部 connector、一个主 Agent、一个发布环境落地。RAG、知识库、企业 SSO、复杂工作流和精细灰度后续按实际需求增加。

## 13 参考资料与实现边界

以下官方文档及社区项目的一手资料用于核对组件能力；社区 MySQL 适配器已单独标注。本方案的 RuleService、审核记录、Policy/AgentProfile 模型、PoolRegistry、计划扫描器、run 去重和发布协议由本项目实现。

- [FastAPI Background Tasks 与 Celery 建议](https://fastapi.tiangolo.com/tutorial/background-tasks/)
- [Deep Agents 仓库](https://github.com/langchain-ai/deepagents)
- [Deep Agents 自定义与持久化注入](https://docs.langchain.com/oss/python/deepagents/customization)
- [Deep Agents 人工介入](https://docs.langchain.com/oss/python/deepagents/human-in-the-loop)
- [Deep Agents 权限](https://docs.langchain.com/oss/python/deepagents/permissions)
- [LangGraph Persistence](https://docs.langchain.com/oss/python/langgraph/persistence)
- [Agent Chat UI](https://github.com/langchain-ai/agent-chat-ui)
- [Agent Skills 规格](https://agentskills.io/specification)
- [JDM Editor 文档](https://docs.gorules.io/developers/jdm/jdm-editor)
- [JDM customNodes 源码示例](https://github.com/gorules/jdm-editor/blob/master/packages/jdm-editor/src/components/decision-graph/dg.stories.tsx)
- [ZEN Python SDK](https://docs.gorules.io/developers/sdks/python)
- [ZEN PyPI 包与平台支持](https://pypi.org/project/zen-engine/)
- [GoRules Agent 可选远程执行器](https://github.com/gorules/agent-public)
- [MCP 官方 Python SDK](https://github.com/modelcontextprotocol/python-sdk)
- [Celery Periodic Tasks](https://docs.celeryq.dev/en/stable/userguide/periodic-tasks.html)
- [Celery Tasks](https://docs.celeryq.dev/en/stable/userguide/tasks.html)
- [Celery Redis broker](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/redis.html)
- [Apache Doris Routine Load](https://doris.apache.org/docs/4.x/data-operate/import/import-way/routine-load-manual/)

- [LangGraph Checkpointer 集成目录](https://docs.langchain.com/oss/python/integrations/checkpointers/index)
- [LangGraph Store 集成目录](https://docs.langchain.com/oss/python/integrations/long-term-memory)
- [社区 MySQL Checkpointer/Store 仓库](https://github.com/tjni/langgraph-checkpoint-mysql)
- [核对的社区 MySQL 3.0.0 发布包](https://pypi.org/project/langgraph-checkpoint-mysql/3.0.0/)
- [社区异步 Store 基类](https://github.com/tjni/langgraph-checkpoint-mysql/blob/main/langgraph/store/mysql/aio_base.py)
- [SQLAlchemy 连接池与 fork](https://docs.sqlalchemy.org/en/20/core/pooling.html)
- [SQLAlchemy 异步生命周期](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html)
- [SQLAlchemy MySQL 驱动](https://docs.sqlalchemy.org/en/20/dialects/mysql.html)
- [HTTPX AsyncClient](https://www.python-httpx.org/async/)
- [HTTPX 连接池参数](https://www.python-httpx.org/advanced/resource-limits/)
- [HTTPX 超时](https://www.python-httpx.org/advanced/timeouts/)
- [Celery MySQL result backend](https://docs.celeryq.dev/en/stable/userguide/configuration.html#database-backend-settings)
- [MySQL InnoDB 锁定读取](https://dev.mysql.com/doc/refman/8.4/en/innodb-locking-reads.html)
- [MySQL 唯一索引](https://dev.mysql.com/doc/refman/8.4/en/create-index.html)
- [Doris MySQL 协议连接](https://doris.apache.org/docs/4.x/connection-integration/mysql-proto/)

本次方案按 2026-10-23 可核对的官方资料与社区发布包修订。实施前锁定 Python、Deep Agents、LangGraph、MySQL Saver/Store、SQLAlchemy/驱动、ZEN、Celery、MCP SDK 和前端组件的兼容版本，验证目标镜像、MySQL 与 Doris。本文为架构设计，未对实际数据或部署容量压测；示例字段和预算不代表现有线上配置。

