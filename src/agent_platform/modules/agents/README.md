# Agent 配置、会话与规则协作

本模块管理不可变 Profile 修订、资产引用、私有会话与统一 Run 扩展。HTTP入口只适配身份和参数；`AgentProfileService`校验/发布配置，`ConversationService`用短 ORM 事务接受消息、绑定上下文及单写入者，`AgentWorker`装配真实 DeepAgents、MySQL Saver/Store 和统一工具。外部模型/MCP I/O 不占用业务事务。工具说明见 [tools/README.md](tools/README.md)。

## 新建运行默认与历史预算

`AgentConfig.for_creation()` 为新建 API 和前端提供同一份默认配置。单次最大输出 `model.max_tokens` 默认 160,000 token，可设为 1 至 524,288 之间的整数。实际调用还需满足所选模型的输出限制，并在上下文窗口中为输入留出空间。
上下文输入预算`memory.context_token_budget`默认null，自动跟随模型窗口；显式阈值上限仍为128000。新建模型单次时限与运行总活动时限均显式为null，不设时间上限；运行总时限可另设1–86400秒。
模型调用10000次、工具调用100000次、总token预算1000000000仍是持久化的有限额度，
上下文null只取消额外输入阈值，不绕过运行计费；工具并发保持默认1及原有1–16范围。
保存超出单项上限的请求返回422/`VALIDATION_ERROR`，不产生新修订。

运行仍按完整请求的输入上界加最大输出预留额度，不自动缩小输出或扩大总预算。
已有显式配置及固定运行保持原值；历史JSON缺少上述字段时仍分别解析为4096、16000、
32000；缺失活动时限、模型次数、工具次数时仍分别为120秒、10次、20次。已有显式256000
或其他预算同样保留，历史读取不回填原文。若将旧 Agent 的单次最大输出调到 160,000，而运行总预算仍为 32,000，
需另行调整总预算并保存、发布和采用该修订。额度不足时在模型发送前返回
`AGENT_TOKEN_BUDGET`。上下文输入上界包含消息、工具Schema及封装开销，不只是用户文本。

接受及人工恢复读取固定配置时限，内部死亡写入者恢复保留显式null的无限语义，有限配置允许最多86400秒剩余预算；恢复保留
已经累计的活动耗时、模型/工具次数和token计费，不赠送新额度。显式配置的有限模型请求超时、重试和外部
连接预算继续独立生效；取消总时限不会自动取消旧配置的有限模型时限，两项均为null时才不设模型请求时间上限。

## 内部关系与公开身份

Profile、资产、会话及消息分别使用数字 `id` 关联和公开 `uid` 响应；版本行只保留数字父键与修订号。`AgentRun.run_id` 共享数字运行主键，模型请求账本仍以数字 `run_id/call_index` 组成主键。会话所有者和 Profile 拥有者使用可信 `Actor.internal_id` 校验；该字段由身份服务构造并排除公开序列化。

配置快照、依赖清单、工具回执正文、消息 `run_id`、SSE `run.uid:sequence`、Store 命名空间与 checkpoint 派生继续使用公开 UUID。目录用联表或有界父键集合批量投影，不逐行读取父资源。内部扩展通过 `thread_by_id/require_by_id` 直接授权数字父键；公开入口只接受 UUID。清理续扫游标是数字运行键，SDK 清理目标仍是固定公开运行和 checkpoint key，不能用自增值重建旧 SDK 身份。

## 目录软删与只读历史

`DELETE /admin/riskcenter/agents/{id}` 要求 READ/EDIT、租户与private可见性；模型/MCP删除要求
READ/`connections.manage`，Skill要求READ/EDIT。资产共用 `AgentAssetService.delete`，
对应入口为 `/admin/riskcenter/model-connections/{id}`、`/admin/riskcenter/mcp-connections/{id}`、`/admin/riskcenter/skills/{id}`。
五类资源均由界面二次确认，Agent/资产传 `{expected_revision,reason}`，原因5–2000字符。
后端行锁检查CAS，首次仅写deleted_at、enabled=false和一条审计；相同CAS重复删除
返回原公开详情，不重复审计，不递增revision或切换active_revision。

普通目录/count排除已删项，`include_deleted=true`显式读取；详情/metadata与目录均带
`deleted_at`。精确修订、原JSON/摘要、固定依赖、加密凭据、Run/会话/消息/SDK记录不改写。
已删对象保留历史可见性，不能重新启用、修改、复制、发布/回退、预览、接受新运行或恢复；
分别返回 `AGENT_DELETED`/`ASSET_DELETED`。资产测试与凭据发送同样拒绝，禁止对已删
端点新发起探测。数据连接仍复用原Connection删除与连接池drain。

新thread/send/计划接受与删除在最终短事务共用Profile行锁，快照再按稳定资产ID及策略ID
顺序锁依赖并复验。新调用实时复验Profile/资产启停与删除，固定Skill被删也阻止本地工具，
不能借没有网络调用绕过撤权。删除不撤回已经发出的请求，不重写接受快照。
全局Profile可见性条件不排除deleted_at：历史、取消和有停写证据的安全终结仍可使用。
删除本身不设置writer_stopped、不释放active_run/thread，未知writer必须沿原fencing/恢复
契约处理。原消息幂等键先返回旧接受事实，不能因为资源已删就重发。

结构迁移及真实MySQL验证见策略模块README与 `test_resource_soft_delete.py`。

## 策略候选上下文

创建会话可带 `policy_context: {policy_id, change_id, expected_revision}`，候选与修订必须成对；也可仅指定 `policy_id` 而不自动选择候选，两者不一致拒绝。服务端核验租户、READ/EXECUTE、候选归属和所用 Profile 的策略范围。发送时可以显式更新同候选的 `expected_revision`，不能换策略或草稿。没有上下文的旧会话不会自动选择“最新草稿”。

每轮 Run.inputs 固定经过校验的上下文，并实际进入模型 HumanMessage；模型提示不是授权来源。规则工具省略目标时使用固定候选；同一 run 的成功工具回执可以推进所见修订，其他编辑者修改则返回 `REVISION_CONFLICT`。两个并存草稿不会互相漂移。`rules.get`支持正整数`version`且与`change_id`互斥；无版本返回当前发布包，无指定版本记录返回`VERSION_NOT_FOUND`。

规则配置工具回执与其平台副作用同事务保存，同一 tool_call_id 重放不会重做保存。外部数据库执行采用下述预发送回执，不能与源端提交合成同一事务。幂等摘要包含当前完整输入与上下文，不为历史缺字段构造新执行语义。人工中断发生在工具默认参数补全之前，因此 publish 恢复只从固定 run inputs 解析缺省目标；仍必须查到当前修订/摘要/报告/基线对应的真实人工 APPROVE Review。Agent 永远不能自行批准。

处于 `WAITING_APPROVAL` 时，`GET /admin/riskcenter/agent-runs/{run_id}` 为会话所有者返回 `pending_approval`，包含 `attempt` 和本批次所有 `actions`。每项提供工具名、参数预览及可用的工具说明。参数预览沿用运行事件的脱敏与大小限制，截断时标记 `args_truncated`。历史载荷缺少可解读的操作时，动作数组为空。仅当执行器已停写且用户有执行权限时可提交决定。

对话卡片向 `POST /admin/riskcenter/agent-runs/{run_id}/resume` 提交例如 `{"decision":"approve","expected_attempt":2}`。决定为 `approve` 或 `reject`，作用于本批次所有动作；服务端在重新排队的同一事务中核对用户所见的 attempt。后续批次即使动作和参数相同，也会拒绝旧决定并返回 HTTP 409（`APPROVAL_ATTEMPT_CONFLICT`）。未传 `expected_attempt` 的旧客户端继续使用原恢复协议。

最终回复随成功结果在同一事务保存。文本模式只接受图末尾助手消息中的公开正文，纯工具结束可没有助手消息。结构化模式保存经固定输出 Schema 验证的 JSON。已结束的轮次若没有有效最终答复，`GET /admin/riskcenter/agent-threads/{thread_id}/messages/page` 会在 `reply_previews` 中按运行公开 ID 返回该轮的过程输出。正文来自按序保存的 `message.delta`，最多 128 个片段和 8192 个字符，超过任一上限时标记 `truncated`。无公开文本时该轮只有运行记录。补读时会同时检查 `after` 锚点所属运行，即使新页没有消息，也可恢复该轮结束前生成的文字。此投影保留历史消息和分页游标。

### 翻阅历史运行

`GET /admin/riskcenter/agent-runs/{run_id}/events/page` 读取当前用户在该会话下可见的历史事件。缺省 `kind=trace` 读取调用链证据，过滤回复增量。传 `kind=reply` 可逐页读取已保存的全部 `message.delta` 公开正文分片，按序拼接 `payload.content`。

从 `after=0` 开始，`limit` 默认 30，最多 100。返回 `run_id`、读取时的 `status`、升序 `items`、`has_more` 和 `next_after`。还有下一页时，在同一运行、同一类型上使用 `after=next_after`。服务按条数和约 1 MiB 的单页体积择页，较大事件单独成页，原始载荷超过 16 MiB 时返回 `EVENT_PAYLOAD_TOO_LARGE`（HTTP 413）。翻页始终重新校验会话所有权、Profile 可见性和清理状态。

## 固定依赖与会话采用配置

`database.execute` 通过显式 `tools.database_connections` 绑定现有 SQL/MySQL 协议或 Doris 连接：`{binding_protocol_version:1,access_mode:"database_account",connection_id,revision,max_rows,timeout_ms}`。两项模式标记必填，只固定连接修订和返回/时间预算；默认数据库可以为空，也不限制跨库引用。不填写表列矩阵，不依赖旧 DorisGrant，新建表无需预登记。源端账号决定 DQL/DML/DDL 权限；平台保留身份、租户、停用、凭据修订兼容和运行预算校验。

账号执行是局部绑定协议，不升级整个 Profile。保存产生新修订，发布后由新会话或明确采用配置生效；旧 `doris.query`、`tools.doris_connections`、Grant 和历史运行保持原只读语义。连接选择接口为 `GET /admin/riskcenter/agent-resources/database`，仅投影固定修订、类型、启停、默认数据库和当前入口权限，不暴露地址或凭据。

新工具声明 `side_effect=true`，SDK 名为 `database_execute`，入口要求 READ/EXECUTE，`data.read` 不代表源端账号权限。ANALYSIS 模式也可调用显式选中的账号执行，规则发布与自定义 MCP 继续受原模式限制。v4 可自行增加该工具中断，不强制逐条 DDL 审批。

执行调用由可信 SDK `tool_call_id` 和运行身份固定。服务在外部发送前用短 ORM 事务保存执行回执，再经现有连接器/连接池执行；MySQL 提交确认、Doris 异步受理、表格/命令和未知结果分别记录。外部提交与回执不具备分布式原子性：断线、超时、取消或保存确认丢失不能证明回滚。未知会中止图，不自动重发、不更换调用标识重试；先凭执行 ID 和源端状态核验。恢复的同一调用只读取原回执，输入变化拒绝。

首次发布 Profile 时，`AgentProfileRevision.dependency_bindings`固定模型连接修订及每个MCP连接修订；发布摘要覆盖配置和清单。Skill本身已显式引用修订。重复发布/回退/新run读取同一清单，不跟随资产最新配置。调试未发布草稿按本轮接受快照固定，不承诺尚未发布草稿的未来调试引用不变。

密钥、身份/资产启停和现时模型/工具白名单仍live校验。运行读取固定的非秘密端点，**若当前模型provider/base_url或MCP url/transport与固定快照不同，在解密密钥和网络调用前返回`ASSET_ENDPOINT_CHANGED`**。只有同端点的密钥轮换可直接生效；绝不能把针对新端点的密钥送往旧端点。

新会话创建时固定当时的已发布Profile revision；调试创建可显式指定`debug_revision`，要求EDIT。后续消息默认沿用thread.profile_revision。调试消息可同时提供目标`debug_revision`与所见`expected_profile_revision`，在空闲停写后以CAS采用新修订并保留上下文；未提供CAS的旧请求跨修订仍返回`THREAD_PROFILE_CONFLICT`。创建可提供`idempotency_key`，同作用域同键同请求返回原会话。

采用已发布配置通过：

```json
POST /admin/riskcenter/agent-threads/{thread_id}/profile-revision
{
  "expected_profile_revision": 1,
  "revision": 2,
  "reason": "人工确认采用已验证的新配置"
}
```

只允许当前会话所有者、具备EXECUTE、没有active run且执行器确认停写时采用；目标必须是同Profile **曾发布** 的版本，权限和当前策略范围重新校验。并发采用使用CAS，原因/前后修订进入审计。已接受和中断中的run继续原bundle，不能通过采用新Profile改变恢复配置。

## 最新配置与旧开发数据清理

新写入与执行仅接受明确的 `schema_version:4` 和 `prompt.protocol_version:2`。创建时省略整个config可以使用服务端完整默认；显式提交raw config必须同时包含当前协议和必需字段，不补版本或静默转换。旧结构/提示词返回不可执行错误，列与JSON版本不一致返回 `AGENT_SCHEMA_MISMATCH`。普通目录和原文读取不为了显示而恢复旧图，也不重写旧摘要。

本项目未上线，已按明确授权在备份与隔离恢复验证后定向清理旧开发对象；清单外、混合最新版、共享依赖、未知写入者/外部效果均不能级联删除。没有产品化迁移向导，旧checkpoint不能采用新图继续。可信terminate与执行Loader分离，仍要求原进程身份/停写证明、attempt和fence；缺证据不能伪改终态。原审计、正常MySQL业务修订和源端数据库事实继续保留。

数据库结构仅维护最新ORM和完整建表SQL，全部项目表及SDK状态同库；业务历史不改写。候选上下文、固定依赖及会话修订列的结构版本不是Agent配置迁移；历史缺依赖的发布版本不能把当前资产伪称固定依赖。会话采用已发布修订仍是正常业务操作，但新执行目标必须为最新版协议。

## 页面和查询

策略侧栏按生效Profile的`active_policy_ids`筛选可用配置，服务端联表投影避免逐行查询；权限仍由创建/发送/工具再次验证。会话列表支持policy_id/change_id过滤和有界分页，避免前端只过滤首屏导致旧会话丢失。会话选择按身份/Profile/策略/候选隔离。

Agent完成或停写等待审核后权威重读候选；本地dirty时不覆盖，提示保存或放弃后再读取。普通会话状态、SSE、停写轮询、取消、清理继续复用原实现。

## 验证

`tests/integration/test_agent_policy_context.py`覆盖模型不预知ID、同策略两草稿隔离、CAS/迟到修改、幂等回执、真实审核恢复；`test_mcp_rule_versions.py`走真实HTTP。`test_agent_fixed_configuration.py`覆盖固定依赖、live凭据/撤权、四类端点身份变化零传输、会话显式采用、旧记录与旧请求摘要。原worker/recovery/approval_binding/purge测试继续验证真实MySQL、SDK和进程退出边界。外部模型传输替身不代表真实供应商推理验收。

## 基本信息、可见性与协议版本

`AgentConfigLoader`只构造v4/prompt2执行对象，缺失/旧/损坏格式不能保存、复制、发布或恢复执行；原始JSON历史投影不执行自动升级。`execution_available`同时核对JSON与数据库列标记。新的basic.scenario默认general，basic.default_policy_id可空；完整字段和型别由最新DTO及生成客户端维护。

默认策略必须属于Profile策略范围。仅新会话未显式选择上下文时使用，不自动挑选候选；会话采用新Profile不会变更原上下文。新运行使用固定scenario分类，底层request_id按thread和用户消息键确定性散列，避免两个会话同消息键碰撞；AgentRun保留原消息键，旧run不改。

Profile的owner_id只读，由服务端创建身份确定。visibility为tenant或private，旧记录兼容tenant。private仅owner可见，owner仍需要READ/EDIT/EXECUTE/PUBLISH等独立权限；tenant可见不意味着共享会话或记忆。visibility与enabled是live属性，保存即生效，无需发布。模型、工具、恢复、最终成功提交、thread/SSE和通用run证据入口复验同一访问规则。收紧可见性后不删除旧证据，但其他身份无法继续读取Profile或其关联Agent运行；只有同时缺AgentRun与bundle.profile_id的孤立旧通用记录保留原tenant+actor只读访问，不能恢复执行。

计划使用独立服务身份，不能冒用owner。private Profile不能新建/修改为计划目标；既有计划目标收紧后派发也失败。需要定时分析时使用tenant可见Profile，并继续依赖服务身份与Profile资源权限交集。

迁移 `b3c8206e91af` 串接 `a9d512c3e6f0`，仅增加visibility和revision.schema_version列，不修改历史配置内容。回退这项迁移会移除private限制，部署方必须先停止Agent访问并明确处理这一权限变化，不自动降级。

## 完整历史与显式采用

`GET /admin/riskcenter/agents/{id}/versions?offset=0&limit=30&published=true` 在数据库按发布事实过滤后分页，total为全部匹配数；limit范围1–100。省略published可查看全部修订；`GET /admin/riskcenter/agents/{id}/versions/{revision}`读取指定原始版本。前端历史与会话采用支持翻页，选择可以跨页保留；曾发布、固定依赖有效、当前权限和CAS仍在采用时重新校验。不能因为历史可达就采用未发布或缺依赖清单的旧版本。

新增验证：`test_agent_basic_access.py`覆盖实际MySQL、HTTP/Bearer、默认上下文/场景/幂等、live收紧、残缺关联拒绝、最新版真实SDK中断恢复及旧格式拒绝及114个修订的分页采用；`test_agent_config_loader.py`验证原始事实隔离。前端AgentBasicFields/AgentVersionHistory/ThreadProfileRevision测试覆盖只读owner、权限、固定prompt模式与跨页确认。

## 模型请求和提示词协议

在「连接与资源 → 大模型管理」选择厂商，填写该账号获准使用的模型 ID 和 API Key，保存后即可在 Agent 或 Workflow 的模型配置中引用。Azure 使用部署名称，Bedrock 使用区域端点和已授权的模型 ID。其他兼容网关可以通过「自定义」登记。

`GET /admin/riskcenter/model-providers` 返回接入模板和本租户创建的连接数。OpenRouter 表单的「从官方目录选择模型」读取公开对话模型列表，实际可用范围由账号授权决定。在连接的「测试连接」操作中选择模型后，管理台会通过当前修订的端点发送一条固定的简短消息，凭据在服务端解密。带 `model_id` 的 `POST /admin/riskcenter/model-connections/{id}/test` 验证一次推理并返回耗时，省略请求体时沿用供应商模型列表探测。

新配置固定v4/prompt2；显式旧配置或缺标记被拒绝。新建运行预算与历史默认的区别见上方“新建运行默认与历史预算”，既有修订不回写。模型 `request_timeout_seconds` 显式null表示取消单请求时限，新建默认null；历史缺字段仍解释为30秒，显式有限值保留1–300秒兼容。模型还提供 `retry:{max_retries,backoff_seconds}`（重试0–2次，不含首次；等待0–5秒）。部署可用 `AGENT_PLATFORM_AGENT_MODEL_REQUEST_TIMEOUT_MAX_SECONDS`、`AGENT_PLATFORM_AGENT_MODEL_RETRY_MAX_RETRIES` 收紧显式有限值及重试；null不受单请求部署时限限制。`ModelRequestLimits`在发布/接受与运行装配共用校验，既有快照超额会明确失败，不静默改写。

`BudgetedChatOpenAI` 和 `BudgetedChatAnthropic` 共用一次物理调用的预算控制器，两者都是锁定 SDK 的窄适配器，仅接管异步 `_agenerate/_astream`，保留 SDK 的请求编码、工具绑定和结构化解析。每次真实请求前以**最终请求载荷**（系统消息、上下文、示例、工具定义、输出 Schema 与 SDK 动态 Skill 提示）估算 UTF-8 字节上界，并在短 ORM 事务中持久扣除调用数与输入+输出 token 预留。SDK 自带 retry 始终为0、Responses API 关闭、缓存关闭；HTTP 客户端在本轮 Worker 内复用并最终关闭。预算跨中断和恢复累计，不重试整张图。

仅429/500/502/503/504、明确临时连接错误和超时可在配置次数/总活动时间/剩余预算内重试。每次重试重新取得 live 凭据并检查身份、Profile、资产启停、端点、模型白名单及能力。普通/结构化流的第一块（包括空role和tool-call delta）一旦交给 SDK 回调或消费者就禁止重试；外层 SSE 尚未凑够显示缓冲也不例外。取消原样传播；401/403/404/422、证书、永久DNS、未知连接原因和最终 Schema 错误不重试。错误不返回供应商正文或密钥。

每次请求产生 `model.attempt.started/completed/failed` 与可选 `model.retry` 事件，仅含调用序号、受控错误、预留/已知用量等标量。预算计数是持久事实；事件不作为计费或事务原子完成的替代。只有成功收到明确 usage 才结算；失败/取消/缺usage保留预留，供应商实际用量超额会阻止后续执行。预留是安全上界而非真实费用。

模型预留和退避前容量检查在现有 Run 行锁/事务中使用数据库时间校验 `AgentRun.budget_deadline`；有限配置缺失活动期限，或有限活动期限到期时返回 `AGENT_TIME_BUDGET`，不发请求、不增加调用和 token 预留。固定配置与父运行均明确无限时允许空活动期限，其余预算照常校验。Run fencing 继续先处理取消、attempt 与总期限，本地计时只负责及时取消，不能替代持久权威期限。

模型管理的 `GET /admin/riskcenter/model-providers` 同时返回厂商的官方文档、密钥申请入口、协议、地域说明及本租户的连接数量。连接数量统计当前修订且排除已删除资产，包含停用资产。可选的 `preset_id` 存入公开配置修订，历史连接按协议和已知官方地址归类。模型 ID 或部署名称由当前账号填写，各模板的适配范围和模型权限以所选厂商文档为准。Azure、Bedrock 等需要资源名或区域的服务在配置时填写实际基址。

`provider` 控制实际调用协议。`openai` 和 `openai-compatible` 使用 Chat Completions，`anthropic` 使用 Messages，后者的 API 基址以 `/v1` 结尾。修改带密钥连接的协议、协议方案、主机或端口，必须同次提交新目标的密钥。相同目的端允许单独轮换密钥。登记状态、模型探测和实际生成测试是分开的结果。

模型连接可登记 `model_capabilities:{model_id:{streaming,structured_output,temperature,top_p}}`。单模型覆盖优先，未覆盖模型使用原连接默认能力；覆盖键必须属于登记的 model_ids。`GET /admin/riskcenter/model-connections/{id}/catalog?revision=&offset=0&limit=30`返回固定公开修订、provider/base_url、能力来源和真实total，不解密凭据、不探测供应商。Profile固定能力与当前live能力均校验，当前能力放宽不改变旧快照。表单保留失效选择并提示核对，不静默更换模型。

新建及显式更新能力使用`ModelCapabilityDeclaration`，四项未知值全部false；raw部分声明和逐模型部分声明同样保守补齐，完整已声明布尔按原值保存。省略整组更新仍保留既有配置；显式声明落库必须完整保存false，不能递归exclude_unset剥掉默认再让历史读取补回true。`ModelCapabilities`继续用于历史读取，不因新默认改写旧修订。前端`modelCapabilityDefaults`与Agent默认均由离线api:generate从后端工厂导出，api:check同时检查漂移。

### 提示词输入契约

prompt2 的 `input_mode:text|json` 分别验证用户文本或JSON对象；`content`在JSON模式是可选附加说明，会实际进入模型消息。身份、策略候选和调度窗口不属于用户值。模板仅支持已声明的 `input/policy_id/thread_id/scenario`，`{{`/`}}`表示字面括号；禁止属性、下标、转换和格式表达式。用户输入不进行第二次模板解析。`allowed_variables`不能重复。`output_mode:text`要求清空output_schema；`json_schema`要求非空Schema，最终响应验证失败不生成成功消息或成功记忆。

`examples`最多8组，按输入/输出模式及同一Schema验证。每次请求临时添加示例Human/AI前缀，不持久为用户聊天、工具调用或回执，重试不重复累加。Schema限制64KB、深度24和4000节点，仅允许本地`#`引用，禁止外部`$ref/$dynamicRef`和改变基址的`$id`；验证器不连接网络。输入和示例总量分别最多1MiB，过深递归引用返回受控错误。字段/Schema校验是同步本地计算，不声明能接受任意复杂的无成本Schema。

### 输入、预览和计划

用户内容的最终消息投影受现有 MySQL TEXT 限制：规范 JSON、附加说明和正文合计不得超过 65,535 个 UTF-8 字节。超过时统一返回 `PAYLOAD_TOO_LARGE`（413），不截断、不留下部分 Run/消息；预览、交互发送和计划接受共用该边界。1MiB 用户对象检查只是较外层的资源上限，并不表示全部内容都能写入消息列。

`POST /agent-threads/{id}/messages`在JSON模式传`structured_input`对象，文本模式禁止附带隐藏结构化数据。同幂等键的不同对象拒绝，同一幂等键固定完整用户值及上下文，不回退历史缺字段摘要。线程列表联表读取固定修订的`input_mode/prompt_protocol_version`，不会因为Profile最新草稿改模式就改变已有线程的发送方式。输入编辑器按线程/固定修订隔离，失败保留草稿及同请求幂等键。

`POST /agents/{id}/prompt-preview`传`expected_revision/config/sample`，可选真实thread与policy_context；要求EDIT和live Profile访问，真实thread必须属于当前身份和Profile，候选身份须匹配。没有thread时显示preview占位；默认策略和范围仍验证。该接口复用正式输入校验和`PromptRenderer`，不调用模型、不创建Run或新修订。UI展示真实换行的任务及示例，完整JSON折叠；结果绑定配置/样例/修订，迟到响应不能冒充新草稿校验。

计划prompt2/json使用已有`parameters.payload`作为用户对象、`content`作为附加说明，可信`window_start/window_end/schedule_id/schedule_revision`另存`Run.inputs.schedule_context`并实际进入任务提示。prompt2/text拒绝非空payload。创建/修改和派发均校验固定所选Profile模式，active指针后来采用不兼容输入时派发失败，不伪造输入。`ScheduledAgentInput`只封装接受参数，外层调度仍拥有事务。分析模式禁止发布和自定义 MCP，可在人工确认后使用部署授权的 [Grafana 默认查询](../../../../docs/deployment-guide.md#默认-grafana-mcp)。

验证入口：`test_agent_model_attempts.py`直接测锁定SDK四请求分支、预留可见性、首chunk、超时/取消；`test_agent_prompt_runtime.py`测真实Worker/Saver/HTTP、目录、旧格式拒绝、JSON幂等、预览与计划；`test_agent_prompt_contract.py`测纯模板/Schema边界；前端`PromptProtocol/ResourceForm`验证最新输入、Schema清空确认、JSON失败草稿和预览失效。这些本机合成模型响应不代表真实供应商推理、模型能力或生产容量验收。

## Agent 指标提交边界

ConversationService和本机AgentRecoveryService接受可选MetricsRecorder，复用RunService指标；API cancel和恢复CLI/Worker装配真实进程recorder。恢复取得`RunMetricReceipt`后必须先成功提交整个thread/run/audit事务，再emit；提交失败不计终态。工具middleware记录固定family/outcome与耗时，包含权限、预算及handler；返回ToolMessage.status=error也计error，取消/异常保持原样传播。不记录工具名、输入、结果或错误正文。`test_agent_runtime_metrics.py`验证提交失败0计、成功1计、重复不计与工具返回/异常分类。

## v4 工具、Skill、工作区与经验

当前结构固定物理模型请求预算及prompt2用户值语义。`tools`使用具名 `mcp_connections:[{connection_id,allowed_tools,timeout_seconds}]`，`execution.interrupt_tools`和`workspace:{mode}`明确提供。mode为thread_draft或read_only，后者从SDK目录和真实入口同时禁止写文件/编辑文件。额外中断只接受已选内置工具，不能削弱rules.publish及全部MCP强制人工确认。

不再接受protocol_migration。保存、发布和会话采用是独立业务步骤。`POST /admin/riskcenter/agents/{id}/runtime-preview`接受expected_revision/config，返回Skill目录、固定/草稿MCP来源、经验、中断以及skill_budget整数事实；不访问模型/远端、不保存依赖。预算中的remaining_initial_state_bytes表示仅初始固定技能后余量，已有会话工作区和未来工具参数还会消耗额度；发布和运行接受仍核验完整固定快照/请求。

`SkillPresentationPlan` 是 SDK 的输入适配器：按启用绑定顺序提供 `/skills/<asset-id>/` 来源，每个来源包含 `<runtime-name>/SKILL.md`及该固定包的references/scripts等文本文件。安全 frontmatter 保留；无 frontmatter 时仅运行投影补头部，不改资产正文/摘要。YAML 有字节/token/深度上限，禁止别名、锚点和非 JSON 标量；同名技能拒绝。新 turn 清除旧 Skill 文件及发现 metadata 后按固定修订重建；中断恢复沿原 checkpoint，不执行这一步。Skill 是参考内容，不能授权工具。

经验与对话上下文分开：`memory.enabled` 决定 checkpoint 使用 thread 或 run；关闭后仍能恢复同一 run。v4 跨会话经验使用 `(agent_memory,tenant,profile,actor,v4)`，不导入旧四段记录，旧读取显式过滤 exact namespace 防止 SDK 前缀查询越界。成功结果才保存输入投影、结果摘录、run/thread、配置修订/摘要和固定 expiry，字段摘录有标记。每次最多扫描 50 条、返回 5 条其他会话有效来源，按完整条目限制 JSON 到 12000 字节；不会截断序列化结果。TTL 清理覆盖两代 namespace，协调会话 purge 仅按已冻结 run key 精确删除，不扩大删除其他会话范围。

### 资源投影接口

| 入口 | 用途与边界 |
| --- | --- |
| `GET /admin/riskcenter/agent-tools` | 真实内置工具注册表，包含输入 Schema、权限提示、强制中断和分析模式约束；目录不是授权 |
| `GET /admin/riskcenter/<skills或model-connections或mcp-connections>/{id}?metadata_only=true` | 离页绑定的当前元数据：仅 id/name/description/revision/enabled；单次窄列查询，不加载版本正文或凭据 |
| `GET /admin/riskcenter/<skills或model-connections或mcp-connections>/{id}/version-options?offset=0&limit=30` | 完整历史元数据分页与真实 total，不带大正文；limit 最大100 |
| `GET /admin/riskcenter/<同上>/{id}/versions/{revision}` | 按需读取精确修订正文/非秘密配置 |
| `GET /admin/riskcenter/mcp-connections/{id}/catalog?revision=1&offset=0&limit=30` | 已登记白名单，明确 `schema_discovery:runtime`，不伪称已握手 Schema |
| `GET /admin/riskcenter/agent-resources/doris?connection_id=<id>&revision=1` | 当前租户、固定或活动修订、现时 Grant 交集；只投影库表列授权，不暴露端点/凭据 |

旧 `/versions` 最近100项接口保持兼容，新选择器使用 metadata 分页再按需正文。Doris 资源目录要求 READ/EDIT，`can_analyze` 另提示 DATA_READ/EXECUTE 与启停；真正查询仍由 Doris 工具现时授权。MCP 管理测试会握手并返回 Schema/稳定 wire 名；该结果只用于展示，运行仍自行冻结并复验目录。

三资产详情省略 `metadata_only` 时保持原完整公开详情；轻量模式同样要求 READ、同租户和正确资产类型，停用资产仍可展示真实状态。资产版本仅在内部修订参数为 `None` 时读取当前版本；显式 0、负数或不存在修订返回 `ASSET_REVISION_NOT_FOUND`，不能回退当前正文。

实现模式：registry 是真实工具扩展的单一目录，factory 依 family 装配既有网关；Skill plan/资源服务/预览服务分别处理 SDK 投影、ORM 查询和无副作用校验，避免入口复制业务规则。

## A11 管理与用量

`AgentManagementService` 使用现有 Profile 行锁及 revision CAS，不另造启停状态机。`POST /admin/riskcenter/agents/{id}/copies` 必须指定 `source_revision`、`expected_source_digest`、`name`；可选 visibility 默认为 private。新资源属于当前身份，停用、未发布、active_revision为空。来源必须为最新格式；复制其原始 JSON、schema_version 及已存在依赖清单，不补默认字段、不升级协议，不复制资产凭据、会话、消息、审核或发布事实；来源修订与摘要进入审计。缺少历史依赖仍保持缺失，由随后发布重新校验。此 POST 不隐式幂等，网络结果未知时先核对列表。

`POST /admin/riskcenter/agents/{id}/enabled` 接受 `{expected_revision,enabled,reason}`。状态变化 raw-clone 当前配置及依赖为新未发布修订，active_revision不变；相同状态且CAS匹配则无副作用。停用实时阻止新运行、恢复及后续受控模型/工具操作，不宣称撤回已在途外部请求。重新启用不重新启动失败运行，也不自动发布当前草稿。

`GET /admin/riskcenter/agents/{id}/diff?from_revision=1&to_revision=2` 按明确修订比较 config 和 dependency_bindings，返回 JSON Pointer、add/remove/replace、before/after 的 exists/value/truncated/digest。数组保持顺序，缺失与null不同，布尔值与数字不同。最多遍历4000节点、200条差异，返回预算128KiB；单侧叶值超过4096字节只提供摘要和截断标记，可通过版本详情按需读取原文。名称/可见性/启停不是历史配置事实，不能由此diff推测，需查审计。

`GET /admin/riskcenter/agents/{id}/runs` 支持 offset/limit（最多100）、status、profile_revision，count同条件、created_at/id稳定排序。只返回本人tenant+actor且live Profile可见的运行元数据与用量摘要；tenant共享Profile不意味着共享聊天。查询不包含输入/结果/事件正文，账本按本页run_id一次完整ORM分组聚合，最多返回100个聚合结果，不加载每run的全部明细，避免N+1与大页内存累积。旧证据内容入口仍沿用独立权限要求。

用量列表/详情对 Run 与 AgentRun 按实际使用字段执行 `load_only(..., raiseload=True)`，不为计数读取 `tool_catalog` 或 `resume_payload`；等待统计只投影 RunAttempt 的 attempt/status，不读取 token、environment 或 failure_evidence。分页有界仍必须限制每行载荷，避免大目录/诊断在一页中累积。

`GET /admin/riskcenter/agent-runs/{run_id}/usage` 的类型契约位于 `usage_contracts.py`。`model_reservations/tool_reservations` 是持久预留次数；`budget_tokens` 是预算计数，包含未知请求预留及已结算报告值，不能称实际计费token。`reported_*` 只汇总明确供应商报告，无报告时为null，明确报告0则保留0。coverage的complete/partial/unknown只表示call_index账本覆盖，不表示每次均有usage。`instrumentation:not_instrumented` 标识旧逻辑预留；旧历史不回填。

同一usage入口支持`offset>=0`与`limit=1..100`，无参数默认首100条，明细按call_index升序。
响应`attempts_total/attempts_offset/attempts_limit`明确完整账本行数与当前页；`attempts`只是该页，
摘要始终聚合全部账本，不受页边界或旧100次上限影响。覆盖完整需账本count等于模型预留次数、
min(call_index)=1且max等于模型预留次数，联合主键保证此时中间无缺号。仅有reported_total的
请求参与报告汇总；其输入/输出分项只要有一条缺失，该分项总计仍为null。详情只读取固定执行
额度与上下文额度JSON，不为限额加载提示词正文，也不以新建默认补全旧快照。

`AgentModelRequestUsage` 是观测账本，不是第二套运行状态机。当前协议每次物理请求的预算预留和(run_id,call_index)插入同事务；成功usage和预算结算同事务，重复相同结算不二次退款，不同结算返回AGENT_USAGE_CONFLICT。RESERVED只证明预算预留，不证明请求已到供应商；失败/取消/超时保留预留，无usage不伪造0。取消观察允许在同attempt/token终态写入，旧attempt不能修改恢复后的记录。无额外模型请求或O02指标计数。

活动时间只展示已持久 `active_seconds_recorded`；墙钟由接受/完成时间计算，未完成标记wall_complete=false。人工等待不从墙钟减活动推算：详情有界读取最多200次attempt，全部等待attempt均有唯一有序的pause/resume审计才返回human_wait_status=recorded及区间（source=pause_resume_audit）；缺失、进行中、歧义或超限均unknown。区间反映持久审计时间，不声称精确用户点击时刻。列表不逐行查审计，人工等待保持unknown，由详情按需解析。

迁移 `d7a420e83f16` 接 `c8f630e51a92`，仅新增账本表，无历史回填。验证见任务下 `agent-management-usage-backend-report.md`，核心入口为 `management.py/config_diff.py/usage.py/wait_usage.py`；新业务扩展通过 ORM 和已有 Profile/Run 授权服务组合，HTTP层只做协议适配。

## Skill多文件包

`SkillPackage`/`SkillTextFile`是统一值对象：content唯一表示根SKILL.md，files是附属path/content列表，正文不重复保存在files。包通过同一AgentAssetRevision JSON/digest及expected_revision CAS保存，附属文件规范排序；保持正文空白，不回写旧修订。更新省略files表示保留，显式[]清空，null拒绝。路径采用NFC的POSIX相对路径，拒绝绝对/编码/控制字符/点段、大小写重名、目录前缀冲突及嵌套SKILL.md。

根正文最多64000字符且不超过256000 UTF-8字节；单附属文件最多256000字节；包含根文件共64个、规范JSON包不超过512KiB。新建/修改同一校验，非法包在写修订前拒绝。完整Run快照仍受部署payload上限（默认1MiB），单包上限不代表20个绑定都能放满。`SkillFileProjection`仅在适配层构建真实SDK状态，公开预算事实不泄漏FileData；预览/发布核验初始文件，Worker新turn叠加既有workspace，写工具同源1MiB上限，不放大预算或截断正文。

Skill目录以两条ORM查询投影元数据、file_count和total_bytes，不把正文读到每行；total_bytes为数据库JSON文本投影字节，仅作目录体积提示，保存上限按canonical JSON计算。修订目录用version-options，正文一次读取明确修订的整个有界包。固定Profile及Run保存全包，Skill r2不影响绑定r1；新turn清掉旧Skill全目录再挂载附属文件，恢复沿用原checkpoint。Skill文件只读，scripts只可读取源码，没有新增shell/execute或宿主路径工具。

前端CodeMirror6按需加载，单EditorView保留每文件撤销/光标/滚动，文件树/手机选择操作整个父包草稿，Markdown相对引用仅定位当前包。文件增删改名、原文/预览及双修订按文件比较，CAS/未知结果保留草稿；保存是唯一持久化动作。新建文件的Portal子表单停止submit冒泡，不能触发资源父表单保存/入口校验。实际浏览器覆盖正常点击输入、切文件、撤销重做与移动布局，jsdom仅验证状态。

新增验证：test_agent_skill_package纯边界、test_agent_skill_packages真实ORM/CAS/固定包/目录查询及完整快照预算、test_agent_skill_files真实SDK读取根/refs/scripts及只读拒绝，v4_runtime验证解绑/恢复。前端SkillPackageForm/Workspace/Comparison与CodeEditorSurface分别验证Portal、业务草稿/文件差异及真实编辑器；真实浏览器证据与供应商/生产验证分开记录。

## 策略协作候选目录

`AgentProfileService.list(actor, AgentListQuery(offset=0, limit=30, policy_id=None))` 统一目录入口。HTTP `GET /admin/riskcenter/agents` 可传可选 `policy_id`（1–36字符）；不传时保持普通目录与草稿信息。指定策略时，在已有租户和私有可见性条件上，联接生效修订并要求Agent启用、修订已发布、协议标记受支持、已固定依赖且selected维护权限精确包含该策略，或明确授予tenant维护范围。只保存新草稿不改变协作候选的生效授权。active_policy_ids及active_policy_scope共同投影生效范围，不能只用当前草稿重新过滤。

列表与total共用SQLAlchemy ORM过滤条件，先筛选再分页；不读取全部配置在Python分页，不向外部模型/数据库发请求。目录中的config、schema_version、execution_available等原有字段仍描述当前草稿，协作候选资格由生效修订判定，前端不能再次用草稿标记剔除已获准候选。运行时仍重新核验权限和依赖，不把目录展示视作执行授权。

`test_agent_collaboration_catalog.py`使用真实MySQL独立样例验证计数、两页互斥、启停/发布、旧生效协议、依赖缺失、精确策略授权、草稿差异、私有与跨租户不可见，并在finally清理测试数据。无候选返回items空且total为0；超出当前页返回空items但保留筛选总数。

## 规则策略与数据操作工具补齐

实际目录48项，工具选择及额外中断统一受AgentToolLimits.MAX_BUILTINS=64限制，每run调用预算仍独立。新增能力不自动启用，也不改变旧Profile正文。策略维护范围policy_scope默认为selected；显式tenant只授予可信当前租户维护，history仍按policy_ids与原计划窗口收权。默认策略、Profile发布、会话创建/发送/采用配置、工具和协作目录共用AgentPolicyAccess语义，固定会话上下文继续进一步限定目标。

生命周期、候选局部编辑、连接发现及数据库回执的入口、事务、错误和示例见[工具说明](tools/README.md#策略规则集与数据操作维护)。规则集/数据操作没有第二套全局仓库，仍随候选及MySQL不可变版本固定；静态NOT_RUN、真实模拟证据与人工批准分别表达。

## 失败对话的继续与历史展示

失败后保留历史会话与最近运行展示，使用新的SDK generation隔离未完成工具任务。开启记忆时，新检查点通过有界普通文本投影带入此前对话、失败状态及工具事实，不重放旧执行图；关闭记忆保持原隔离。数据库工具从本轮固定绑定生成可选连接ID，避免模型猜测连接名称。

自动上下文压缩通过受管网关计数，模型窗口在连接能力中按默认/逐模型声明。新建暂时故障额外重试2次；可修正工具异常交回模型，未知写入与已交付流不重放。原始事件带脱敏有界input/output，截断明确标识。

模型单次与总时限均为null时，SDK/HTTP显式关闭单请求默认时限，运行以可空deadline表达无限，不用大秒数代替。主动取消、心跳租约、fence、调用次数及token预算仍有效；MCP和数据库等工具自身时限不随之关闭。定时触发保留计划自身明确期限，人工恢复沿固定快照保留有限或无限语义。

### 运行内连接与目录复用

每次 Worker 执行创建独立的 RunMCPSessions，按固定 Profile 中的连接串行借用。每次调用复查工具目录、Schema、权限和凭据，握手、等待与发送共用原请求期限。凭据轮换、断开或运行退出时释放 SDK 和 HTTP 会话。同一会话断开仅重建并重试一次只读目录发现，绝不重放工具调用。Grafana 的目录展示按快照对象隔离，最多保留 32 个目录、每项 15 秒。工具发送仍校验远端目录及固定摘要。SDK 版本最多缓存 64 个包，升级后需重启进程。

SSE 订阅 `ap:agent_run:{run_id}` 的空提示，消息和终态仍来自 MySQL。无 Redis 时等待从 0.3 秒退避至 2 秒，空闲每 15 秒复核身份并发送保活，每批正文发送前也执行授权检查。取消订阅归还专用连接，慢客户端等待期间不占 MySQL 连接。验证见 `tests/unit/test_backend_hot_paths.py` 与 `tests/unit/test_backend_runtime.py`。

Agent Worker 独立于 SSE 连接续租。心跳间隔按 `AGENT_PLATFORM_RUN_LEASE_SECONDS` 的三分之一计算，最长 3 秒，避免短租约到期后才尝试续租，也为取消时等待图退出和确认停写留出时间。数据库延迟和图清理耗时另计。验证见 `tests/integration/test_agent_worker.py` 和 `tests/integration/test_agent_sse_disconnect.py`。
