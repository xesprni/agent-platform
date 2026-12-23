# 运行与快照

`RunService(Database, Settings)` 是所有入口共用的运行状态服务。业务状态、输入、bundle 和派发意图使用 SQLAlchemy ORM 写入 MySQL；Redis 仅唤醒 Worker。每个用例独立短 Session，不在事务内等待外部数据或模型。`DbSnapshotStore` 实现共享 SnapshotStore 端口；`SimulationService` 和 `ReplayService` 使用相同 Compiler/Runner。


## 标识边界

`Run.id` 是数据库生成的数字内部键，`Run.uid` 是独立稳定的公开 UUID。公开服务参数、Celery 通知、审计资源、配置正文和结果事件只传 UUID；`RunService.get/submit/accept_generic` 返回应用内部 ORM 实体，协议入口必须用 `public_run_result(row, policy_uid)` 等显式投影，不能直接序列化数字键。

`RunClaim.run_id` 与 `ExecutionContext.run_id/actor_id` 保留公开身份；新增的 `RunClaim.internal_id` 仅用于 fencing、attempt、快照和预算账本的数据库关联。领取时一次定位公开 UID，此后同 attempt 不重复解析运行身份。`ReplaySnapshotStore` 的来源参数为已授权源运行的数字键；SDK checkpoint 与模型输入仍读取公开上下文。非法公开 UID 按资源不存在处理，不绑定到 BINARY 字段或与数字键隐式比较。


## 接受、领取与提交

线上正式请求在策略行锁内按主体选择本轮灰度版本。运行记录保存首次分流的比例、桶号、回执和版本，重试与领取均使用原快照。后台、业务应用、Kafka 及固定计划的入口约定见[策略流量灰度](../../../../docs/design/policy-traffic-rollout.md)。

线上入口使用 `submit(EvaluationCommand, Actor)`，在锁定策略入口的事务中固定当前已发布版本。幂等范围为 `(tenant_id, client_id, kind, scenario, request_id)`，其中 `client_id` 为可信身份 ID；同键同输入返回原运行，异输入返回 `IDEMPOTENCY_CONFLICT`。固定数据包括原始已发布 bundle、输入、权限、数据库时钟的 `as_of_time` 与 deadline。

Worker 调用 `claim(run_id)` 获得不可变 `RunClaim`，把其 `context` 交给 Runner，把 `DbSnapshotStore(database, claim)` 作为证据存储。引擎成功结果映射成 `CompleteRunCommand` 后调用 `complete`。失败通过 `fail` 保存机器错误码；`EvaluationError` 携带的节点 trace 同样落库。只有明确暂时错误才允许 `retryable=True`。

领取时由 `RunWorkload.resolve` 根据 MySQL 固定 `kind/mode` 统一选择资源用途：`AGENT` 以及 `AGENT_SIMULATION`、`AGENT_REPLAY` 使用 `agent.analysis`，普通回放使用 `rule.replay`，普通规则和人工模拟保留 `rule.online`。同步执行与 Worker 补投均传递该 context；请求 payload 不能指定用途。回放重建历史 actor、权限和时间时必须保留领取的 workload，同时继续禁止外部取数。分析子运行因此计入独立连接池配额，不能借模拟占用线上预算。

心跳、取数读写、终态提交都校验状态、attempt、随机 token、租约和 deadline。旧 attempt、取消或超时运行不能继续固定数据或提交结果。`recover_due` 恢复非 Agent 过期租约；`dispatchable(limit=100, kind="RULE")` 按工作类型同时补投尚未发送以及发送后一直未领取的运行，避免 broker 丢消息留下永久队列。control 调用这两个方法，并使用返回的 ID 投递任务。

Agent、模拟、回放和调度使用 `submit_generic(GenericRunCommand, Actor)`。需要和 thread/trigger 同事务时使用 `accept_generic(session, command, actor)`，该方法只 flush，不 commit；调用方必须持有上层资源锁并原子提交相关记录。调度也可指定 `kind=RULE`，服务会核验 policy_id/version 属于本租户已发布版本、scenario 匹配且 snapshot 完全一致；不能通过通用接口绕过发布。`max_attempts` 固定在每个 run，默认采用运行配置，调度可在有限范围内覆盖。

## Agent 中断

`claim(run_id, kind="AGENT")` 不会接管过期 RUNNING Agent，而是置 `RECOVERY_PENDING`。`pause` 将有效 attempt 转为 `WAITING_APPROVAL` 并立刻使 token 失效，保存 `pause_payload`。`resume_in_transaction` 与会话服务共同事务使用；会话服务须先锁 thread、核验真实审核和 `writer_stopped`，然后重设 deadline 并排队。心跳超时不是 SDK writer 已结束的证明。

## 模拟与离线回放

模拟要求 execute 与 data.read，因为响应含取数与特征 trace。模拟创建 `SIMULATION` 运行，取数与正式执行一致并保存真实快照，结果不会切换策略 active_version。HTTP 模拟/单样本回放的总预算限制为配置的 run lease 秒数，长批次应交给后台任务。

`ReplayService.evaluate(ReplayCommand, Actor)` 要求 execute 与 data.read。它复制原始输入，使用原 actor、权限维度和 `as_of_time` 来定位原消费快照。新的 deadline 仅用于限制本次回放执行，不改变历史窗口。`RunnerOptions(replay=True)` 禁止源数据访问；`ReplaySnapshotStore` 将同租户源证据复制至新 run。新候选增加依赖或改变操作后没有对应原快照，会返回 `SNAPSHOT_MISSING` 与覆盖不足，绝不实时补取。

报告明确区分行为变化、数据覆盖和标签：原业务结论仅用于比较；没有已核实标签时 `labels.status=NOT_AVAILABLE` 且 `accuracy=null`。原始输入、快照和 trace 通过独立 data.read 能力保护。

## 业务 ID 与业务方查询

所有新策略执行显式关联`business_id`，订单/申请编号和request_id/subject_id分别表达；相同业务ID可有多次执行，原请求键继续幂等。业务ID严格字符串1—160字符，保留大小写/前导零，拒绝空白、边界空白与控制字符。Run实列供索引和公开读取，历史null不猜测补充。

`BusinessEvaluationReader`以短Session、原Run可见范围和公开投影读取正式RULE结果。GET `/admin/riskcenter/risk/evaluations?scenario=...&business_id=...`返回倒序分页历史，`/admin/riskcenter/risk/evaluations/latest`返回最新提交的真实状态，包括运行中/失败；无最新结果为404。两者不返回输入/trace，普通证据权限不变。调用示例、错误和全入口规则见[接入说明](../../../../docs/policy-business-id-api.md)。

## 使用与验证

先完成统一空库建表（见 [安装说明](../../../../sql/README.md)）与 `python -m agent_platform.bootstrap.initialize`，再启动 API 与 Worker。公开 HTTP 输入契约见[离线 OpenAPI](../../../../web/openapi.json)：POST `/admin/riskcenter/risk/evaluations` 接受线上评估，GET `/admin/riskcenter/runs/{id}` 查询，POST `/admin/riskcenter/replays` 执行离线回放。

`tests/integration/test_core.py` 使用隔离真实 MySQL 验证并发发布/接受/领取、迟到写入、补投、重试、取消、Agent 中断、真实 SQL 快照回放及缺失数据报告。不能用 SQLite 代替这些锁与隔离测试。运行前需要有效 `.env` 和已迁移的测试数据库。

`tests/integration/test_run_workloads.py` 验证同步模拟和 Worker 补投时实际 SQLConnector 收到的 workload、真实源连接池的用途及查询计数，并验证两种回放路径保留用途且不增加源查询。

## 会话隐私与恢复补偿

所有通用运行列表、详情、trace、快照及取消复用 `RunService.visible_condition`：普通规则结果按租户可见，AGENT 以及 mode 为 AGENT_SIMULATION/AGENT_REPLAY 的派生运行只允许原 actor 查看。Agent 模拟的离线回放继承私有模式，不能通过子运行泄露聊天输入。检查门禁读取运行证据时也使用同一过滤条件。审计记录只保存动作、稳定标识、摘要与安全状态，不应追加聊天/模型原文。

通用 HTTP 取消自己的 AGENT 会返回 `AGENT_CANCEL_REQUIRED`，要求使用 Agent 专用取消入口，避免 queued run 已取消但 thread 活动锁未释放。服务级 `cancel` 保留给会话用例协调，但仍核验 actor 归属；不是跨账号管理员后门。

control 使用 `mark_recovery_pending(limit=100)` 有界扫描 Agent 过期租约，仅置待恢复和审计，保留 token/会话锁且不自动接管。`expire_owned(claim, error=None)` 仅允许精确旧 token/attempt 且总 deadline 已过的 RUNNING/RECOVERY_PENDING 收尾 TIMED_OUT；调用者必须已经确认旧 SDK writer 停止。若 control 已先收尾，同一持久 attempt token 可以一次性补充有限失败诊断，不改结果、终态或完成时间；已取消、已成功、新 attempt 及其他租户不可覆盖。`complete_in_transaction(session, claim, outcome)` 不提交，可与 Agent assistant 消息和完成事件同事务原子写入。

模拟/回放 run 的 candidate_change_id 与 candidate_revision 固定审批证据的目标。旧运行和旧审批缺少这些元数据时不能冒充新门禁证据，需重新生成样例或回放。


## 实际领取环境与有限失败诊断

每次 `claim` 在领取进程的事务外采集 `RuntimeEnvironmentCollector` 证据，随 `RunAttempt` 原子保存：Python 版本/实现、系统版本/架构、PID、平台包、ZEN、Deep Agents、LangGraph、MySQL Saver、SQLAlchemy、HTTPX 与 Celery 实际安装版本以及固定 bundle_digest。包版本按 PID 有界缓存，运行中更新依赖必须重启进程。允许清单外不采集环境变量、主机名或秘密；包元数据缺失为 null。迁移 `d871b6c320f9` 新增可空列，历史 environment 为 null 明确表示未知，不回填当前进程版本。

`fail` 保存该 attempt 的 `failure_evidence`，新 attempt 不覆盖旧证据。诊断优先保留完整 trace，超过 `payload_max_bytes` 后只保留节点标识、状态、错误码、证据键及耗时；响应中的 `trace_truncated` 和 `omitted_nodes` 明示降级，不能当作完整执行记录。超大证据不会阻止失败或超时收尾。所有到期终态设置 `DEADLINE_EXCEEDED` 且业务 result 为 null；普通成功和快照写入仍使用严格 fenced，超时补充诊断入口不能提交业务结果。

`GET /admin/riskcenter/runs/{id}/attempts?limit=30&offset=0` 按 attempt 倒序分页（limit 上限 100），返回环境、状态、开始/结束时间与失败证据；不输出 token。`GET /admin/riskcenter/runs/{id}/graph` 返回固定 bundle.graph 和版本定位信息，只支持 RULE/SIMULATION/REPLAY，其余 kind 或没有图时 graph 为 null，绝不暴露整个 Agent 配置。以上两者与 trace 一样要求 read + data.read，并应用租户和私有 Agent 派生运行约束。标准评估 trace 别名为 `/admin/riskcenter/risk/evaluations/{id}/trace`，与 `/admin/riskcenter/runs/{id}/trace` 共用处理函数。

Agent 仍通过统一 claim 自动记录环境；现有 Agent Worker 没有节点 trace 时不会伪造 SDK 轨迹，其超时只保存明确错误。会话 writer 停写确认仍是独立安全前提。

新增验证入口：`test_run_attempt_evidence.py` 真实独立 Python 进程与 MySQL 证明不同领取 PID、不可覆盖环境、队列到期、取消/成功/旧 token 隔离、超限证据以及 Worker/同步模拟实际超时；`test_evaluation_trace_alias.py` 证明双 trace 路由、attempt 分页/未知环境及实际再次发布后旧运行图不变；`test_failure_evidence.py` 覆盖 UTF-8 体积边界。测试中的慢源是明确的等待替身，不用于证明外部供应商能力。


## 请求与运行关联

HTTP 请求的关联 ID 由服务端纯 ASGI 中间件生成，不采信客户端 `X-Trace-ID`。响应 `X-Trace-ID`、错误正文 `trace_id`、结构化 `http.request.completed` 日志使用同一值；该应用日志包含固定方法、脱敏实际路径、已注册路由模板、状态、耗时和可信身份关联，不记录查询串、正文或异常文本。SSE 逐块透传，不为日志缓存响应；未知异常返回脱敏 INTERNAL_ERROR，流已开始时只能安全结束。

部署时须使用 `uvicorn ... --no-access-log`（程序化配置 `access_log=False`），否则 Uvicorn 自带访问日志仍会输出原始路径和查询串。其他 ASGI 宿主、反向代理、网关的日志也需独立配置脱敏或关闭。中间件只约束自身日志，不在应用中全局关闭其他 logger；安全关联日志继续启用。

首次 HTTP 接受的 Run.request_trace_id 来自请求 ContextVar，并进入 run.accept 审计和 RunResponse；重复幂等请求返回旧 Run，不覆盖首次关联。重试请求自己的响应头仍是本次请求的新 ID，两者分别表示当前访问和最初接受。非 HTTP 提交或历史记录为 null，不构造虚假 HTTP 来源。Worker 的 RunClaim 继承该持久值，安全 `run.attempt.finished` 日志同时记录 run_id/attempt/trace_id；该事件只表示 attempt 已退出，不冒充业务成功。

迁移 `a9d512c3e6f0` 只新增可空列。`test_request_logging.py` 覆盖错误/响应/日志一致、恶意 header 脱敏、并发隔离、上下文清理和 SSE 逐块透传，另用无日志预配置的独立进程证明默认实际输出；`test_run_request_trace.py` 用真实 MySQL/API/审计证明首次关联和幂等保留。

原始固定 bundle 的摘要不能因当前格式新增默认值而变化。执行调用 `PolicyCompiler.compile_snapshot` 校验显式当前契约和 claim.bundle_digest，规范化内容只供运行与引擎缓存；模拟/回放接受也保存原始快照，数据证据 key 读取原始组件。`test_legacy_bundle_execution.py` 验证旧/缺失格式在新执行前拒绝、历史原文与摘要保留；当前契约稀疏快照的摘要分离由 `test_policy_execution.py` 覆盖，不通过重写历史摘要绕过 complete 校验。


## Agent无总时限

`Run.deadline`与可信`ExecutionContext.deadline`允许`None`，只表示Agent没有总运行时限，公开运行投影如实返回null。`GenericRunCommand.deadline_seconds`省略仍为旧120秒；仅`kind=AGENT`接受显式null，规则、计划、模拟和应用评估继续有限时限。正常领取和续租仍产生有限`lease_until`，取消、attempt/token与失租拒写不变；无deadline不会被超时扫描误判，失租仍进入待人工证明恢复。

审核恢复和运维恢复可传入由固定Agent配置推导的无限剩余预算；不得以null擅自扩大旧有限快照。外部SQL/HTTP的操作时限通过`bounded_timeout`与可空父deadline合并，父无限不取消连接器自己的超时。源端已发送后超时仍是结果未知，不自动重发。真实验证见`test_unlimited_agent_runs.py`与`test_sql_connector.py`，结构变更同步统一ORM和完整建表SQL。

## 策略可选执行兜底

策略包可声明 `fallback: {"result": {...}}`，也可指定 `business_id_field`。例如 `{"result":{"decision":"REVIEW"},"business_id_field":"withdraw_order_id"}` 会把本次运行受理的业务编号写入该笔兜底结果。配置该字段时，发布的 `output_schema` 必须允许此字符串字段。静态值与绑定字段同名会在保存时拒绝；真实编号和完整正文在终态再次校验，缺少有效编号时不生成可消费的兜底。兜底配置随候选审核和发布固定。没有配置时不增加默认业务结论，也不改变旧包摘要。画布与 Agent 维护入口使用同一保存校验，即使图尚未完成也不能保存无效兜底。

`RunFallback.select(FallbackDecision)` 是终态事务内的纯选择器：只处理 RULE/SIMULATION/REPLAY 的最终执行失败和总超时，不调用外部系统。RunService 在既有锁/fencing 后固定 `fallback_result`，并与终态、审计和投递意图同事务提交。重试中不产生兜底，取消、输入拒绝、授权撤销及快照完整性失败不兜底。Runner 通过可信 `FailureOrigin` 区分输入和输出同码错误；未知外围异常不被当作计算失败。直接消费 request 的节点/操作输入校验也属于输入拒绝；混合请求和派生输入的整体约束失败保守不兜底，纯上游派生输入违约仍是执行错误。规则未命中不增加判断，空对象不自动认定失败。

原 `result`、FAILED/TIMED_OUT、error、trace 和失败指标保持真实含义；超时原结果仍为 null。`project_run_result(result, fallback_result)` 统一产生 `effective_result` 与 `result_source=EXECUTION/FALLBACK/NONE`，空对象兜底有效。查询只消费持久事实，不读取最新配置生成兜底。HTTP/API 的 result 仍是原结果；外部事件 v2 的 result 是可消费结果，详见[投递模块](../deliveries/README.md)。

模拟首轮与重读都显示已固定兜底和原失败；回放继续以真实成功结果判断 behavior_changed，另展示 effective_result_changed，不把相同兜底视为验证通过。模拟和回放不外发，缺快照仍拒绝重新采集。部署需独立核验 Run 新增可空 JSON 列，不在应用启动或请求中改表，不回填历史运行。

验证入口：`tests/unit/test_policy_fallback.py` 覆盖配置、同码不同阶段、缺失/损坏证据与空对象；`tests/integration/test_run_fallback.py` 使用真实 MySQL 验证 Worker、超时入口、有限重试、旧 token、模拟/回放和持久投影。

### 运行读取与缓存

Agent 的 profile 引用由不可变快照派生，读取仍须校验当前会话拥有者、租户、Profile 可见范围与原始引用。未回填及损坏的引用拒绝访问。列表保留公开结果，快照端点保留 inputs。只读 fencing 使用共享锁和六个契约字段，首次写入、续租继续用窄列排他锁。内置 DbSnapshotStore.put 成功后返回已提交值，旧适配器返回 None 时仍回读。

PolicyCompiler 复算摘要后按编译器版本和摘要缓存 64 个不可变计划，Runner 每轮解包一次。Schema 校验器、只读 SQL 改写各最多 512 项。均为进程内 LRU，进程更新丢弃。只缓存纯结构和校验逻辑，不共享绑定值、可变执行对象或权限结果。验证见 tests/unit/test_backend_hot_paths.py。
