# Agent 执行适配层

本目录隔离 DeepAgents、LangGraph、模型协议与 MCP；平台身份、配置、消息、预算和工具回执继续由 SQLAlchemy ORM 管理。`persistence.py` 使用锁定版本 MySQL SDK 自带的 Saver/Store，不复制 SDK SQL。

## 入口和生命周期

Celery 子进程在固定事件循环中装配 `Database`、`bootstrap.runtime.Runtime` 和 `AgentPersistenceFactory`。网页首次设置、部署 CLI 及已有安装的组件状态页统一由 `bootstrap.sdk_schema.SdkSchemaService` 在同库锁内调用官方 Saver/Store 初始化。Worker 在执行期间只调用 `open()`，退出时先排空 Agent 图，再关闭持久池。

Store 运行池和结构读探针均显式传入 `store_json.deserialize_store_value`。asyncmy 返回的 UTF-8 字节串和文本由标准库 `json.loads` 解码为对象，格式错误直接失败。SDK 对已解码字典直接透传。此措施绕过 Store 读取时默认的 `orjson.loads`，不替换 Saver 的序列化协议，也不消除 `langgraph-checkpoint-mysql==3.0.0` 对 orjson 的依赖。升级适配器时复核加载路径，运行 `uv run pytest tests/unit/test_agent_store_json.py tests/unit/test_sdk_schema.py`。

```python
# 示意：database、settings、runtime、persistence 已由宿主装配和打开。
worker = AgentWorker(database, settings, runtime, persistence)
await worker.execute(run_id)
```

`modules/agents/worker.py` 领取统一 AGENT run，并固定 Profile、模型连接、Skill 内容、SDK 版本。重复消息没有新的领取令牌时直接返回。`AgentFactory` 采用真实 `create_deep_agent`，生产模型按连接协议使用 `ChatOpenAI(use_responses_api=False)` 或原生 `ChatAnthropic`；`model_override` 只供测试替换外部模型传输。

## 模型、工具和状态文件

- 模型请求先持久预留调用次数和输入/输出 token 上界，再调用外部服务。输入 token 上界使用序列化消息、工具 Schema、Skill 内容的 UTF-8 字节数及消息开销，偏保守，不能作为供应商计费值。响应有 usage 时结算；无 usage、异常或进程崩溃不退还预留，避免重放获得额外额度。
- `ModelGateway` 每次调用实时验证身份、模型连接启停和当前凭据；HTTP 传输在一轮图执行内复用。SDK 自动重试关闭，所有模型调用经过统一预算。
- SDK 按 middleware 名称替换机制关闭裸自动摘要及默认子 Agent，由受管ContextCompactor提供预算内自动压缩。文件工具只有 `ls/read_file/write_file/edit_file/glob/grep`，不存在 shell/task。模型目录与实际工具入口都使用白名单。
- 文件后端仅使用 `StateBackend`，不读取宿主文件系统。写入只允许 `/workspace/`；文件内容和累计状态有字节上限。旧协议 Skill 由 MySQL 快照加载至 `/skills/<id>/SKILL.md`，v4 使用下述有序二级目录；不可由模型修改；新轮次清除已经解绑的 Skill。
- `rules.*` 复用 RuleToolGateway，`doris.*` 复用 DataQueryService 和进程内 PoolRegistry，Doris 工作负载为 `agent.analysis`。身份与 `tool_call_id` 来自服务器上下文及 SDK `ToolRuntime`，不出现在模型参数中。SDK wire 名使用下划线，平台工具名仍使用点。
- `rules.publish` 必须 SDK 人工中断；没有 `rules.approve` 工具。人工恢复不能代替真实规则审核，规则服务还会检查确切 revision/digest 的 Review。
- MCP 工具全部要求人工确认。首次执行冻结远端目录，每次实际调用重新握手比对 Schema；漂移返回 `MCP_CATALOG_CHANGED`。调用前保存 PENDING 回执，成功后保存 COMPLETED；结果未知时返回 `MCP_OUTCOME_UNKNOWN`，不会自动重发可能有副作用的请求。远端 API 自身没有幂等承诺时，本平台不宣称恰好执行一次。
- 固定 `ANALYSIS` 模式在工具目录、SDK middleware 和实际调用入口都禁止 `rules.publish` 及自定义 MCP。仅允许部署授权的默认 Grafana 只读查询，仍需人工确认。
- 输出 Schema 同时传给 SDK ProviderStrategy 并在最终结果处校验，失败不成为成功 run。

### 默认 Grafana 客户端

`GrafanaMCPClient` 由 Runtime 按进程装配并关闭专用 HTTP 池。接入步骤、查询示例及故障处理见[部署说明](../../../../docs/deployment-guide.md#默认-grafana-mcp)。`RunService` 在接受 Agent、正式策略或模拟运行时将非秘密连接契约写入同一事务的 `RunSnapshot`，不修改历史配置与发布摘要。无此授权的旧运行不补写。两个稳定入口按需读取目录，避免每次请求模型都传输所有远端 Schema。

查询会话共用一次握手，完整目录最多 10 页、256 项、1 MiB。首次发现固定查询工具的参数摘要，每次发送前比对当前目录和数据读取权限。只有固定清单与远端目录的交集可以调用，明确标记有破坏性或非只读的工具也会排除。Agent 复用工具回执，策略 LLM 使用节点步骤预留。验证见 `tests/unit/test_grafana_mcp_contract.py` 和 `tests/integration/test_grafana_mcp.py`。

部分模型在 `search_dashboards` 中输出字符串形式的条数。仅当本次核验的参数结构明确要求 `limit` 为整数，才将无前导零、长度有界的正十进制文本转为等值整数，再做完整 Schema 校验。原始审批内容、调用摘要和历史证据保持不变。其他工具、查询文本和标识符不做转换。

## 取消、中断和持久化

运行期间每秒检查令牌并续租。取消、超时或租约失效会取消图任务，然后等待 SDK 流上下文和后台 checkpoint 写任务退出，最后由 `AgentWriterService.confirm_stopped` 校验确切 attempt 和当前进程身份再确认停止。SDK 启动前 `begin` 持有 run fencing 锁注册进程，取消先提交时不会有迟到 SDK 写；恢复排队阶段仍保持已停止标记。失联进程不能只因租约超时而被声明退出。

模型、工具和 token 额度持久在 AgentRun，人工恢复不会清零。`execution_seconds` 累计活动时间，人工等待不占用活动预算；每次恢复从剩余时长计算 deadline，同时受当前统一 run 的 deadline 约束。

等待人工时先保存中断事件和 SDK checkpoint，再进入 WAITING_APPROVAL；恢复使用实际 interrupt ID 构造 Command，不通过展示消息重建状态。结果、assistant 消息及完成 SSE 事件在同一 ORM 事务提交。流式 token 按字符批量保存，避免每个 token 都占一次数据库事务。

记忆关闭时使用每个 run 独立 checkpoint，仍可恢复该 run 的人工中断。普通多轮会话的 checkpoint key 由可信 tenant、actor、thread 摘要构成。跨会话记忆使用真实 MySQL Store，命名空间为 `(agent_memory, tenant_id, profile_id, actor_id)`；只写已成功运行的有限输入/结论，显式保存 expires_at，读取时过滤和删除过期项。部署清理任务负责主动回收；Store 自身 TTL 不是本实现的依赖。

## 验证与边界

```sh
.venv/bin/pytest tests/integration/test_agent_worker.py tests/integration/test_agent_mcp_worker.py -q
.venv/bin/ruff check src/agent_platform/adapters/agent_runtime src/agent_platform/modules/agents/worker.py src/agent_platform/modules/agents/tools/factory.py
```

2026-10-23：上述 12 项 Worker 集成测试通过，使用真实 MySQL 8.4、DeepAgents/LangGraph/Saver/Store，以及本地真实 MCP HTTP 服务。测试只替换外部模型网络传输，覆盖规则工具受信注入与回执、多轮恢复、记忆开关和 actor 隔离、预算与隐藏工具拒绝、人工中断恢复、取消排空、超时终态、模型撤权、MCP 目录漂移及输出 Schema。

尚需部署者提供真实模型和业务 Doris 凭据完成外部服务验收。MCP SDK 当前提示 `streamablehttp_client` 别名弃用，升级应由该客户端适配器集中处理，并重跑中断恢复测试。SDK 的 middleware 替换和流式排空行为属于版本兼容契约，升级必须运行这些测试。

## 资产管理契约

模型连接、MCP 连接和 Skill 的 `PATCH /admin/riskcenter/<资源>/{id}` 都要求 `expected_revision`。更新在资产行锁下检查 CAS，任意配置/启停/密钥修改都产生新 revision；旧 Agent 快照仍使用固定配置。`credential` 缺省或 null 表示保留，密钥非空时才加密替换，不提供隐式清空。历史版本、列表、详情和审计均不保存明文密钥，审计仅记录改动字段及轮换标记。

- 模型连接可更新 `name/enabled/provider/base_url/model_ids/capabilities/credential`。
- MCP 连接可更新 `name/enabled/url/transport/allowed_tools/credential`，空工具列表表示撤销全部能力。
- Skill 可更新 `name/description/enabled/content`；原 `/revisions` 内容接口继续复用同一用例。
- 模型/MCP 新增 `/versions` 查询不可变历史配置。运行时实时检查资产启停、模型/工具白名单和所有固定 Skill 的启停；不因为引用旧版本而绕过撤权。
- `execution.max_concurrency` 表示**单次运行工具并发上限**，不是 Profile 同时运行数；同一 thread 的单写入者另由会话事务保证。

新增 `test_agent_asset_updates.py` 验证并发 CAS、跨租户/权限拒绝、凭据轮换/空值保留/不泄密、MCP 能力撤销和 Skill 停用。与执行层一并运行共 16 项通过（8.07 秒）。测试环境使用真实 MySQL，生产模型与业务 Doris 外部验证仍待真实凭据。

## 本机故障恢复与终止

`python -m agent_platform.entrypoints.agent_recovery` 是人工运维入口，不暴露为模型工具或普通恢复 API。需要正常登录获得的有效人工身份，并同时具备 `identity.manage` 和 `execute` 权限。运行必须已有 Worker 自行持久化的 host、PID、进程创建时刻和 attempt；历史无证据记录不会自动恢复。

```sh
# 在原 Worker 所在主机和 PID 命名空间执行；token 由隐藏提示输入。
.venv/bin/python -m agent_platform.entrypoints.agent_recovery \
  --run-id <run-id> --expected-attempt 1 --action resume \
  --reason '确认原执行进程退出，恢复固定版本的运行'
# 确定不再执行旧 pending 工作时，将 action 改为 terminate。
```

也可使用 `--token-file <受保护文件>`，不支持把 token 放入命令行参数。工具仅输出恢复元信息或稳定错误码；审计保存人工操作原因、原 attempt、进程证据和处理结果。

Linux 有 machine-id 的主机沿用原有主机名、machine-id、boot-id 和 PID namespace 摘要，macOS 沿用内核 boot session UUID。精简 Linux 镜像缺少或清空 `/etc/machine-id` 时，Worker 从内核读取本次启动的 UUID v4，并校验 `/proc/self/ns/pid` 的命名空间标识与 inode 相符，以此形成独立版本的摘要。同一容器重启后的 PID 命名空间通常会变化，其他副本即使共享内核也无法用自己的进程视图证明原写入者死亡。主机、系统启动或 PID 命名空间不一致返回 `WORKER_HOST_MISMATCH`；无读取权限或不支持的平台返回 `WORKER_PROOF_UNAVAILABLE`。不能用主机名、租约过期或用户声明替代死亡证明。原 PID 不存在或已被不同创建时刻的进程复用才允许操作；原进程仍在时返回 `WORKER_STILL_ALIVE`，attempt 变化返回 `RECOVERY_ATTEMPT_CONFLICT`。跨主机、重启后或缺证据的历史运行必须保持隔离，不能由此 CLI 强制解锁。

- `resume` 使用原 run、配置快照、checkpoint、工具回执和累计预算。原始 HumanMessage 使用 run ID 作稳定消息标识；checkpoint 已包含此输入时继续原 pending 图，不重复追加用户消息。模型调用中崩溃时保留原 token 预留，新调用另扣预算。未知死亡时刻保守计费至核验时刻（上限原活动 deadline），剩余活动时间为零则拒绝恢复，可改为终止。
- 崩溃发生在 `WAITING_APPROVAL` 写入之后时，`resume` 仅确认旧写入者停止，保留人工等待状态；必须继续走正常审核与批准流程，CLI 不批准工具调用。
- `terminate` 取消运行并递增 thread 的 checkpoint generation。下一轮不读取旧 pending 工作；旧 SDK checkpoint 和工具证据保留供审计。该操作不会撤销已经成功提交的业务副作用。
- 一次操作在 thread/run 行锁下执行精确 attempt CAS，并记录 `agent.recovery` 审计和 `run.recovery` SSE 事件。失联运行不会自动接管。

验证命令：`.venv/bin/pytest tests/integration/test_agent_recovery.py -q`。测试启动真实独立子进程运行 DeepAgents/MySQL 和规则草稿工具，在工具已提交且后续模型调用挂起时执行 SIGKILL，再通过真实 CLI 验证恢复不重复消息/草稿、预算不清零及终止隔离；仅外部模型传输为确定性测试实现。

## 会话保留与协调清理

消息与 checkpoint 在正常运行期间保留，不因为页面离开、运行终态或记忆 TTL 自动删除。`memory.retention_days` 只控制跨会话 Store 内容；读取与控制任务负责回收过期记忆。用户主动清理会话时，消息、事件、SDK checkpoint/pending writes 和该会话来源的 Store 记录通过同一持久清理状态机处理。

```http
POST /admin/riskcenter/agent-threads/<thread-id>/purge
Authorization: Bearer <当前所有者 token>
Content-Type: application/json

{"confirmed":true,"reason":"该会话已结束，清理对话内容并保留业务证据"}
```

仅会话所有者且拥有 `read/execute` 权限可提交，必须没有 active run，所有历史 run 均为终态且 writer 已确认停止。等待人工、未知 Worker、恢复排队或其他活动运行均拒绝。返回 HTTP 202 只表示接受；`GET /admin/riskcenter/agent-threads/<thread-id>/purge` 返回持久状态和阶段，`PURGED/DONE` 才表示完成。其他身份不可查询进度。重复 POST 不重新开始、不替换原确认原因。

- 接受事务持有 thread 行锁，立即置为 `PURGING`；普通消息、恢复和 Agent 明细入口返回 410，thread 列表隐藏该会话。清理不可取消，以免部分 SDK 状态已删除后恢复不完整的图。专用状态入口保留至墓碑态，调用方需保留清理目标 ID 轮询进度。
- 控制 Worker 复用进程持久池调用 `AgentThreadPurgeWorker.sweep()`。整个 tick 最多十秒，SDK 单批默认八秒；扫描、清单、消息和事件均分批。独立清单表按 `(thread_id, kind, target_key)` 去重 checkpoint，避免把无限 key 列表放进 JSON 或一次全表载入内存。
- `DISCOVER` 只投影 run ID、固定 checkpoint ID 和记忆开关。兼容早期没有 checkpoint ID 的 generation 0 记录：记忆开启时按 tenant/actor/thread 派生，关闭时按 tenant/actor/run 派生。新 generation 使用已固定 ID。
- `EXTERNAL` 经持久化适配器调用 SDK `adelete_thread`，删除该 namespace 的 checkpoints、blobs 和 pending writes；Store 仅删除 `(agent_memory, tenant, profile, actor)` 及其明确的 `v4` 子 namespace 下以所属 run ID 为 key 的条目，不删除同一用户的其他 thread 记忆。
- SDK 与业务 ORM 不共用事务。SDK 删除部分成功后失败，清单仍在，消息/事件尚未删；失败保持 `PURGING` 并返回稳定 `THREAD_PURGE_FAILED`，后台延迟重试。已冻结状态允许幂等重复删除；claim token CAS 防止旧清理进程覆盖新批次进度，外部 I/O 期间不持有数据库行锁。
- `MESSAGES/EVENTS` 按有限 ID 删除展示内容，全部完成才标记 `PURGED`，标题改为墓碑文本。`agent.thread.purge_requested` 和 `agent.thread.purged` 审计保留原因与完成事实。

**清理不等于抹除全部业务数据。** 统一 Run（包括受权限保护的输入与结果）、AgentRun 索引、工具回执、取数证据、规则版本、审核、发布和审计继续保留，不级联删除。普通 Agent 会话页面不再读取这些内容，已有运行/审计权限入口仍可访问其业务事实。界面确认文案必须明确这一范围，不能声称“彻底删除所有数据”。

验证：`tests/integration/test_agent_purge.py` 使用每项测试新建随机租户内的合成会话和真实 MySQL Saver/Store，覆盖跨批去重、legacy key、同命名空间其他 thread 隔离、业务事实保留、SDK 部分失败与超时、新进程续作、旧 claim fencing、未知写入者拒绝、API 确认和状态查询。测试只通过精确新建 thread ID 调用 process，不调用全局 sweep，不删除用户旧数据。

### 人工决定与中断绑定

人工批准/拒绝只针对当前展示的完整 SDK 中断集合。Worker 从实际 SDK `Interrupt.id` 和完整动作/审核配置计算摘要，随 `run.pause_payload` 保存；人工恢复时把这些权威绑定和固定 SDK thread key（`checkpoint_id` 字段，含 generation，并非单个 LangGraph checkpoint 版本 ID）写入 `AgentRun.resume_payload`，HTTP 不接收调用者提交的中断绑定。运行只在 checkpoint、全部中断 ID 及摘要完全匹配时发送 `Command(resume=...)`。

同一中断在 SDK 接受决定前崩溃，可保留并幂等重放该决定；原工具副作用仍由持久回执约束。图推进后清空决定。出现新中断、动作变化、不同 checkpoint generation、集合不完整或升级前无绑定记录时，旧决定被 fencing 事务清空，运行回到人工等待，不把旧批准用于新工具。终态释放与运维终止也清空决定。

`test_agent_approval_binding.py` 使用真实 MySQL/DeepAgents 和本地 MCP HTTP：两次参数完全相同但中断 ID 不同的工具调用必须分别确认；在 A 已执行、B checkpoint 已提交而平台 pause 尚未写入时真实 SIGKILL，运维恢复只重新展示 B，直到第二次人工批准才发生第二个测试副作用。

## v4 适配边界

配置与资源 API 见 [agents README](../../modules/agents/README.md)。v4 的 Skill 来源按绑定顺序逐个传给真实 SDK，每个来源 `/skills/<id>/` 下只有一个运行名称目录；只有新 turn 清理 `skills_metadata`，resume 保留原图。read_only 工作区在模型目录和实际 middleware 入口同时拒绝写入，仍保留已有文件。

MCP 执行能力为固定连接修订白名单、Profile 选择和 live 白名单交集。固定端点身份变化在解密/网络前拒绝。首次目录保存到 run；恢复使用原目录，实际调用前重新发现并逐项比较 Schema。v4 发现最多10页、100工具、1MiB目录，检测重复名称/cursor循环/缺失工具，Schema 只允许本地引用；result 同样最多1MiB。旧协议保留原发现语义。

v4 首次发现发送凭据前也检查完整选择仍属于 live 白名单；已撤销选择直接返回 `ASSET_CAPABILITY_REVOKED`，不会先握手再拒绝。两种 MCP 传输的 SDK 流退出会将本地校验包入单成员 ExceptionGroup；适配器仅解包这种明确的受控 DomainError，保留 `MCP_CATALOG_LIMIT` 等原错误。多成员协议失败仍脱敏，取消保持原样传播。

`MCPDeadline` 用绝对 monotonic 时间贯穿发现、会话初始化和调用，额度取 binding timeout、部署 `AGENT_PLATFORM_AGENT_MCP_TIMEOUT_MAX_SECONDS`、持久活动 budget deadline 和 run deadline 最小值；不为重连重置时限，不自动重试。新调用在网络执行前保存 PENDING，完成后保存 COMPLETED；完成回执仍需重新授权才可读取，PENDING 不会再次调用远端。超时不能证明远端无副作用，因此恢复返回 `MCP_OUTCOME_UNKNOWN`。

v4 Store 是五段独立 namespace，读取 bounded scan 后按来源校验并生成完整 JSON；旧读取仅增加 exact namespace 过滤，以免 prefix 读取到 v4。`AgentMemoryCleaner` 仍遍历 agent_memory 前缀；协调 purge 只给已冻结 run key 增加精确 v4 删除，不扫描扩大删除范围。所有平台业务读写均经 ORM；Saver/Store 继续使用锁定第三方实现的公开接口。

## 模型请求观测账本

`AgentBudget.reserve_model` 对managed(v3/v4)请求在同一Run行锁事务中预留次数/token并插入 `AgentModelRequestUsage`。`ModelAttemptController` 继续使用原物理SDK四路径与预算公式，仅把成功usage分项和可证明失败结果传给预算适配器。所有失败/未知保留预留，成功无usage标记SUCCEEDED但settled=false；并发重复相同结算幂等。SDK网络外无长事务，不重复发出O02指标。

预留与网络之间存在崩溃窗，RESERVED不能证明已发请求；账本不提供计费估算。取消/超时是本地观察，不能证明供应商未完成；旧attempt/token的迟到观察被拒绝。读取与权限、覆盖率及等待时间边界见 [agents README](../../modules/agents/README.md)。

## 上下文、错误恢复与原始事件

`context_compaction.py`根据显式输入阈值/模型窗口或明确超窗错误发起受管摘要；摘要与后续请求均经ModelGateway/物理账本，保留当前目标和完整工具配对，SDK消息状态更新不覆盖ORM历史。`tool_errors.py`只将确定可修正错误交给模型，未知副作用不重放。`event_payloads.py`提供16KiB脱敏输入/输出投影；流式内容先有界拼接再脱敏，截断和部分输出不等于完整结果。

## SDK 提前拒绝与受管工具边界

`managed_filesystem.py` 使用 SDK 公开的 `FilesystemMiddleware.awrap_tool_call` 扩展点，在同名默认槽位外包 `GuardedExecution.execute_tool_call`。DeepAgents 会把该槽位放在普通自定义中间件之前，因此仅追加 guard 会遗漏 SDK 的同路径并行写提前拒绝。现在所有实际工具尝试先经权限、预算和 started，再进入 SDK；返回后再授权并写 completed。原模型 hooks 保留在原 GuardedExecution 中，不重复注册工具 hook 或计数。

文件目录穿越、NUL 和非字符串路径在访问 StateBackend 前以 `InputRejectedError` 拒绝，模型可解释或修正；原路径约束不放开。写 Skill 或只读工作区、隐藏工具、已有文件状态损坏仍保持停止。SDK 原生缺文件、编辑未匹配以及并行同路径拒绝保留其 error ToolMessage，不通过解析错误文本猜测副作用阶段。Command 携带当前调用的错误消息时，指标和 completed 也明确为 error。

MCP 仅对冻结 Schema 的输入实例校验使用可恢复来源类型；固定 Schema 无法解析返回 `INVALID_AGENT_SCHEMA` 并停止，不能让模型靠修改业务参数修复目录。确认前仍不扣工具尝试预算，人工确认后本地参数拒绝计数一次、没有新 PENDING、零远端业务调用。远端 isError、断线、超时及完成回执保存失败不证明未执行，保留原 PENDING 与禁止重发语义。

验证入口：`tests/unit/test_agent_file_feedback.py`、`tests/unit/test_agent_mcp_input_feedback.py`、`tests/integration/test_agent_mcp_worker.py`、`tests/integration/test_agent_mcp_rejection_receipts.py`，以及 Skill 文件、v4 运行、MCP 和指标回归。模型传输可用确定性替身，SDK 图、隔离 MySQL 回执和本地 MCP HTTP 使用真实实现；不把测试结果视为所有远端工具的执行保证。

### 默认连接探测

管理接口 `describe` 仅列出部署配置与允许的查询项。`discover` 使用已有专用 HTTP 池与有界会话完成初始化和分页发现，和实际运行共用 `_eligible` 过滤，仅返回允许的工具与参数结构。成功只确认本次握手及目录读取。管理探测不写运行快照，不发送业务查询。探测与运行均将 SDK 异常映射为阶段、错误码和可公开的排查提示，不拼接原始请求、响应及认证信息。验证见 `tests/unit/test_mcp_discovery.py` 和 `tests/integration/test_grafana_mcp.py`。
