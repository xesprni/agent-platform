# Agent Platform 全新上线表结构设计

更新日期：2026-12-24。本文面向全新部署，覆盖整个项目当前的物理表、逻辑关系、事务边界、状态机、幂等与索引设计，供后端开发、DBA 和运维使用。配套首次部署步骤见[上线文档](deployment-guide.md)。

## 1. 结构基线与所有权

| 范围 | 数量/版本 | 权威来源 |
| --- | --- | --- |
| 项目业务及结果表 | 76 张、864 列 | 统一 SQLAlchemy `Base.metadata`，由 `bootstrap.models.load_models()` 注册 |
| SDK 状态表 | 4 张 | 锁定 `langgraph-checkpoint-mysql==3.0.0` 的 Checkpointer/Store setup |

合计 76 张项目定义的数据表、864 列，另说明 4 张 SDK 状态表。SDK 自用的内部初始化记录不在业务字典中展开。所有项目表、结果表和 SDK 状态共用一个应用数据库；启动迁移的连续回执存于 `schema_migration`，详见[双库部署](../sql/README.md)。

字段字典依据当前 ORM 和生成的 MySQL 建表脚本核对。76 张项目表均使用单列主键，其中 70 个为自增主键、3 个为共享父键、3 个为字符串业务主键。ORM 定义了 47 个独立公开 UUID 和 130 个逻辑引用。76 张表及其 864 列均有中文数据库注释。完整首次建表脚本位于 [sql/](../sql/README.md)。

### 1.1 通用物理约定

- 70 张项目表使用 `BIGINT UNSIGNED AUTO_INCREMENT` 内部主键。`agent_model_request_usage`、`access_role_permission`、`identity_role`、`role_delegation`、`application_policy_grant` 的原业务组合键分别保留为唯一约束，用于防止重复记账或授权。`agent_run.run_id`、`run_access_context.run_id` 与 `workflow_trigger_run.run_id` 共享父 `run.id`。`tenant_security_policy`、`auth_throttle`、`application_rate_bucket` 分别以租户名或有限预算键作为字符串主键。自增值不保证连续，也不作为业务数量或跨库身份。
- 47 张需要公开身份的表另有唯一 `uid BINARY(16)`，ORM 读写规范 UUID 字符串。API 的 `id/run_id/policy_id`、事件、配置快照、Celery 和 SDK 上下文使用公开标识；同库关联和连接使用数字键。版本/内部账本通过父资源公开标识＋版本或序号定位，不额外制造 UUID。
- 平台时间通常为 `DATETIME(6)`，应用保存 UTC 无时区值；租约、deadline 采用数据库 UTC 时钟。`broker_timestamp` 是 Kafka 毫秒时间戳，不能按秒解释。SDK Store 的时间列为 `TIMESTAMP`，与平台类型不同。
- 类型/状态以字符串列保存，由枚举、输入 schema 和应用状态转换校验；目前未声明数据库原生 ENUM/CHECK 状态约束。
- ORM 在列的 `info["reference"]` 中记录 130 个内部数字键引用。项目表的 DDL 不创建物理外键，MySQL 不会自动校验父行存在性或阻止删除被引用的行。应用写入及清理流程负责引用完整性、租户、所有者和分支元组校验。来源、占用等生命周期指针也由所属服务维护。
- 并非每张表都有 `tenant_id`；如审核、Agent 子记录、尝试表等需经已授权父对象限定。不能仅凭子记录 ID 公开查询，也不能伪称数据库具有行级租户策略。
- MySQL 平台业务读写使用 SQLAlchemy 2.x ORM + AsyncSession；平台空库由统一建表入口初始化。外部 SQL 工具和 SDK 内部实现处于各自适配边界，不得借此绕过平台 ORM。
- JSON 保存受管理配置、固定快照、证据及回执；摘要通常为 64 位十六进制内容摘要，不能替代正文。版本不可变性主要由应用服务保证，没有数据库触发器自动阻止 UPDATE。
- Python `default` 不等于数据库 `server_default`。第 8 节分栏列明，`—` 表示当前 ORM 未声明对应默认值，不代表字段可省略。
- 受管ORM运行结构使用InnoDB、utf8mb4和 `utf8mb4_bin`；本轮受控安装SQL按用户要求省略显式引擎/字符集/排序声明，继承部署者事先核对的目标默认值。字典仍列出实际数据库类型及排序属性；公开UUID为二进制列，tenant/business/topic保留大小写与前导零，不能依赖隐式字符到数字转换。

### 1.2 模块表目录

| 领域 | 表 |
| --- | --- |
| 身份与审计（3） | `identity`、`api_key`、`audit_record` |
| 服务权限、历史角色与安全策略（6） | `access_role`、`access_role_permission`、`identity_role`、`role_delegation`、`tenant_security_policy`、`access_operation` |
| 人工会话与因子（7） | `auth_session`、`refresh_credential`、`identity_challenge`、`mfa_factor`、`factor_recovery_code`、`mfa_enrollment`、`auth_throttle` |
| [助手与 A2A](a2a-bots.md)（9） | `bot_profile`、`bot_memory`、`bot_chat`、`bot_turn`、`bot_item`、`bot_item_event`、`bot_chain`、`bot_a2a_message`、`external_a2a_agent` |
| 外部应用与执行授权（5） | `application`、`application_credential`、`application_policy_grant`、`run_access_context`、`application_rate_bucket` |
| 数据连接（4） | `data_connection`、`connection_revision`、`doris_grant`、`database_execution_receipt` |
| 策略治理（5） | `policy`、`policy_change`、`policy_review`、`policy_version`、`publication` |
| 执行与历史（4） | `run`、`run_attempt`、`run_snapshot`、`history_analysis_report` |
| Agent（11） | `agent_profile`、`agent_profile_revision`、`agent_asset`、`agent_asset_revision`、`agent_thread`、`agent_thread_purge_target`、`agent_run`、`agent_message`、`agent_event`、`agent_tool_receipt`、`agent_model_request_usage` |
| 调度（2） | `schedule`、`schedule_trigger` |
| HTTP/WS触发器（2） | `workflow_trigger`、`workflow_trigger_run` |
| 名单（3） | `risk_list`、`risk_list_revision`、`risk_list_entry` |
| Kafka（9） | `kafka_topic_subscription`、`kafka_trigger`、`kafka_trigger_revision`、`kafka_inbox`、`kafka_message_route`、`kafka_route_attempt`、`kafka_message_operation`、`kafka_message_attempt`、`kafka_outbox` |
| 新结果投递（3） | `result_delivery`、`result_delivery_attempt`、`result_delivery_retry` |
| 同库 MySQL 结果（1） | `risk_policy_result`，统一 Base.metadata |

## 2. 核心逻辑关系

图中连线表示业务引用。第 8 节逐表列出 ORM 声明的逻辑引用。JSON 内公开引用、版本号组合、来源与占用指针及跨库身份由所属服务校验。

### 2.1 策略与运行

```mermaid
erDiagram
  identity ||--o{ api_key : identity_id
  identity ||--o{ audit_record : actor_id
  policy ||--o{ policy_change : policy_id
  policy_change ||--o{ policy_review : change_id
  policy ||--o{ policy_version : policy_id
  policy ||--o{ publication : policy_id
  policy_version ||--o{ run : policy_id_and_version
  run ||--o{ run_attempt : run_id
  run ||--o{ run_snapshot : run_id
  run ||--o{ history_analysis_report : parent_run_id
  data_connection ||--o{ connection_revision : connection_id
  run ||--o{ database_execution_receipt : run_id
  risk_list ||--o{ risk_list_revision : list_id
  risk_list ||--o{ risk_list_entry : list_id
```

`policy.active_version` 是当前生效指针，不是版本正文；`policy_version(policy_id,version)` 才是固定版本身份。run 的 bundle、连接快照、输入及权限在接受时固定，历史 run 不跟随当前策略变化。模拟/候选运行还可指向 change/revision，不能据此推断一定存在对应已发布版本。

### 2.2 Agent 与调度

```mermaid
erDiagram
  agent_profile ||--o{ agent_profile_revision : profile_id
  agent_asset ||--o{ agent_asset_revision : asset_id
  agent_profile ||--o{ agent_thread : profile_id
  agent_thread ||--o{ agent_run : thread_id
  run ||--o| agent_run : run_id
  agent_thread ||--o{ agent_message : thread_id
  agent_thread ||--o{ agent_thread_purge_target : thread_id
  run ||--o{ agent_event : run_id
  run ||--o{ agent_tool_receipt : run_id
  run ||--o{ agent_model_request_usage : run_id
  schedule ||--o{ schedule_trigger : schedule_id
  run ||--o{ schedule_trigger : run_id
```

`agent_run` 是统一 run 的扩展索引和单写入者证明，不重复保存执行状态。会话 `active_run_id` 是数字占用指针；SDK 使用公开身份及 generation 构造的线程键，由 `agent_run.checkpoint_id` 管理，不能把它当作数据库数字 `agent_thread.id`。

Profile 修订与资产修订的依赖保存在 JSON 中，发布后固定内容与摘要；Skill、模型和 MCP 复用 `agent_asset`，没有独立的 skill/model/mcp 业务表。计划定义及 scan_cursor 同样为受管理 JSON，固定触发时刻和 run 关联另外持久化。

### 2.3 Kafka 与结果出口

```mermaid
erDiagram
  data_connection ||--o{ kafka_topic_subscription : connection_id
  kafka_topic_subscription ||--o{ kafka_trigger : subscription_id
  kafka_trigger ||--o{ kafka_trigger_revision : trigger_id
  policy ||--o{ kafka_trigger : policy_id
  kafka_topic_subscription ||--o{ kafka_inbox : subscription_id
  kafka_inbox ||--o{ kafka_message_route : message_id
  kafka_trigger ||--o{ kafka_message_route : trigger_id
  kafka_message_route ||--o{ kafka_route_attempt : route_id
  kafka_message_route ||--o{ kafka_message_operation : route_id
  run ||--o{ kafka_message_route : run_id
  run ||--o{ kafka_message_operation : run_id
  run ||--o{ result_delivery : run_id
  result_delivery ||--o{ result_delivery_attempt : delivery_id
  result_delivery ||--o{ result_delivery_retry : delivery_id
```

一份物理消息关联多条策略分支，各分支可关联首次 run 和多次人工派生操作。不同源坐标的重复业务请求也可能复用同一幂等 run，因此消息与 run 不能简单建模为一对一。`risk_policy_result` 是同库结果记录，投递事务与运行终态事务仍分别提交；同库不意味着两者状态自动一致。

### 2.4 人工账户、安全历史与外部应用

```mermaid
erDiagram
  identity ||--o{ identity_role : identity_id
  access_role ||--o{ identity_role : role_id
  access_role ||--o{ access_role_permission : role_id
  access_role ||--o{ role_delegation : grantor_role_id
  access_role ||--o{ role_delegation : target_role_id
  identity ||--o{ access_operation : actor_id
  identity ||--o{ auth_session : identity_id
  auth_session ||--o{ refresh_credential : session_id
  identity ||--o{ identity_challenge : identity_id
  identity ||--o| mfa_factor : identity_id
  mfa_factor ||--o{ factor_recovery_code : factor_id
  identity ||--o{ mfa_enrollment : identity_id
  auth_session ||--o{ mfa_enrollment : session_id
  identity ||--o| application : service_identity_id
  identity ||--o{ application : owner_identity_id
  application ||--o{ application_credential : application_id
  api_key ||--o| application_credential : api_key_id
  application ||--o{ application_policy_grant : application_id
  policy ||--o{ application_policy_grant : policy_id
  run ||--o| run_access_context : run_id
  application ||--o{ run_access_context : application_id
  application_credential ||--o{ run_access_context : credential_id
  policy ||--o{ run_access_context : policy_id
```

人工当前权限只按is_admin区分管理员/普通账号，普通账号固定业务能力一致；角色管理和分配入口取消。旧角色、绑定、委派及permissions JSON保留，不再给人工授予能力。service继续在legacy/roles两种来源中互斥读取，roles限定启用、同租户、同主体种类绑定。tenant_security_policy作为安全策略及账户类型/启停变更的串行锁锚点，缺省读取不隐式创建该行。

`auth_session` 绑定人工Identity、凭据epoch与真实完成的认证方式；每代refresh通过内部session_id关联，固定继承首次登录截止。所有人工账号默认访问业务须完成MFA，未完成 `mfa_enrollment` 不能成为有效因子；确认后的TOTP、恢复码和挑战必须在锁内单次消费。`identity_challenge` 的激活、密码恢复、MFA登录和受控MFA恢复各自限定用途及epoch，不能交换为业务Bearer。匿名安全事件允许 `audit_record.actor_id=NULL`，已认证业务审计仍要求真实actor；`audit_record.application_id` 保存用于追踪的应用公开 UUID。

`Application.uid` 是应用公开UUID，独占service身份；负责人不提供人工登录能力。长期凭证直接认证/rpc-api/platform，ApplicationCredential与ApiKey强关联，摘要只存在ApiKey。expires_at为空表示长期有效，legacy_expires_at保留切换前截止；已到期凭据先禁用，不会因清空当前截止重新有效。旧bzk行不猜测回填应用；应用secret不能认证后台或MCP。Run.client_id继续是内部Identity键，不是应用公开ID。

新外部运行同事务新增run_access_context，固定应用/凭据/策略、内部预算、deadline及version=2的business_result模式，只返回本应用业务result。旧run不推测归属、不改接受事实，仍与原scope/字段上限及当前旧授权取交集；原空字段集合不会获得完整结果。Worker及连接池等待后的发送前继续复验当前状态。application_rate_bucket的有限桶、数据库时钟和行锁提供跨实例原子预算，不依赖每进程内存计数。

接口、密钥及模块职责以[授权说明](../src/agent_platform/modules/identity/ACCESS.md)、[人工会话说明](../src/agent_platform/modules/identity/SESSIONS.md)及[应用说明](../src/agent_platform/modules/applications/README.md)为准。

## 3. 关键事务和一致性设计

| 用例 | 原子边界与并发保护 | 边界外事实 |
| --- | --- | --- |
| 账户开通/类型/启停 | 先锁租户安全锚点，再复核当前is_admin、会话有效性、CAS和最后管理员；禁止自改类型，epoch、挑战、防重回执及审计原子提交 | INVITED无初始公共密码，不计唯一后备；重新启用不恢复旧会话或旧凭据 |
| 登录/刷新/因子 | 昂贵散列不持DB事务；锁内复核身份/epoch/因子；refresh消费与新代、重放整组撤销及安全审计真实提交 | 响应未知重新登录，不能重发已消费秘密；MFA恢复不给管理员目标JWT |
| 应用管理/凭据 | 应用、独占受限service、内部预算及审计同事务；应用/凭据状态锁内校验 | 新secret仅首次返回、长期有效；禁用拒绝新请求，已接受运行按原回执收尾 |
| 外部运行接受/读取 | 复用run幂等和精确发布版本；run、接受授权上限、归属、派发意图和审计同事务；同应用行/预算锁协调并发 | 人工或应用凭证状态变化不抹除已接受run；当前撤权阻止后续新发送，已发动作不声称回滚 |
| 策略发布/回退 | 锁、期望修订/基线、检查摘要与人工审批；版本、发布回执、指针和审计同事务 | 已接受运行继续引用原固定 bundle，配置历史统一保存于 MySQL |
| 规则接受 | run 幂等键与输入摘要、固定版本/输入/权限一起持久化 | 提交后发送 Celery 唤醒，失败由 MySQL control 补投 |
| Worker 执行 | 领取 attempt/token/租约，写证据和终态时重验；旧 token 拒写 | 网络取数/模型调用不放在平台业务事务中等待 |
| Kafka 接入 | 锁订阅并核验连接/触发器；原文和完整匹配分支同事务 | `STORED` 后才提交 Kafka offset+1，允许确认窗口重读去重 |
| Kafka 分支接受/恢复 | 分支锁、有限尝试、run 与关联操作同事务；等待锁后刷新 ORM 实体 | 分支接受与执行状态分开，某策略失败不回滚其他分支 |
| 结果意图 | 正式规则终态与各 `result_delivery` 固定目标/事件同事务 | 发送在事务外；外部确认与平台记账间可能 UNKNOWN/重复 |
| Agent 接受与恢复 | thread 占用、run、agent_run 与消息按用例协调；单 writer 与 checkpoint 证明 | SDK 与 ORM 不共事务；失联先 RECOVERY_PENDING，不擅自接管 |
| 数据库命令工具 | 发送前预留持久 receipt 和并发身份，固定连接修订、调用/副作用摘要 | 目标 SQL 提交与平台 receipt 不原子，未知不能解释为回滚 |
| 计划触发 | 锁 schedule，唯一逻辑时刻/触发键，run 与占用指针同事务 | Beat 是唤醒者，计划事实不依赖 Beat 本地文件 |
| 名单修改 | 锁名单，更新数据修订，成员与审计按用例提交 | 缓存按租户/修订隔离；固定运行证据不随当前名单更新 |
| 会话状态清理 | 冻结会话、持久清理目标、分页删除与状态推进 | SDK 删除与平台表不原子，保留可续作清单，不假装一次回滚 |

## 4. 幂等键与锁设计

| 表/用例 | 唯一键或身份 | 含义 |
| --- | --- | --- |
| `access_role` / `identity_role` | tenant_id, code；identity_id, role_id | 角色代码租户内唯一；一个主体角色绑定一份事实，类型/同租户由服务校验 |
| `role_delegation` | grantor_role_id, target_role_id | 显式可委派目标，不推导本人执行能力 |
| `tenant_security_policy` | tenant_id | 串行化同租户账户类型、启停及最后管理员变更 |
| `access_operation` | tenant_id, operation_id | 安全操作相同摘要防重，已完成秘密不可再次读取；异摘要冲突 |
| `refresh_credential` | token_hash；session_id, generation | 单代一次消费；并发/重放不产生多个有效后继 |
| `identity_challenge` / `factor_recovery_code` | token_hash / code_hash | 摘要唯一，锁内同时校验用途、epoch、期限/尝试或消费状态 |
| `mfa_factor` | identity_id | 每身份最多一个确认因子，消费最大时间步阻止OTP重放 |
| `application` / `application_credential` | service_identity_id / api_key_id | 应用独占service、凭据元数据强关联唯一摘要存储 |
| `application_policy_grant` | application_id, policy_id | 每应用具体策略一份执行/读取及叶字段范围 |
| `run_access_context` | run_id | 与父run共享主键，固定单份接受上限，不建立第二套执行状态 |
| `application_rate_bucket` | key | global/tenant/application的有限用途桶，行锁原子预留 |
| `run` | tenant_id, client_id, kind, scenario, request_id | 相同业务接受请求复用事实；异摘要冲突。business_id 不在此键内 |
| `policy_review` | change_id, revision | 审批绑定候选修订，另保存正文/报告摘要及基线 |
| `publication` | tenant_id, idempotency_key | 全量发布、回退及灰度操作的固定回执 |
| `connection_revision` | connection_id, revision | 固定公开配置，秘密代次另管理 |
| `agent_profile_revision` / `agent_asset_revision` | profile_id/asset_id, revision | 精确配置修订，不用 latest 代替历史 |
| `agent_run` | thread_id, request_key | 同会话请求复用接受事实 |
| `agent_tool_receipt` | run_id, tool_call_id | checkpoint 重放读取原回执，避免重复创建业务对象 |
| `database_execution_receipt` | tenant_id, run_id, tool_call_id | 命令调用身份；effect_digest 另外帮助检测未决副作用 |
| `kafka_topic_subscription` | tenant_id, connection_id, topic | 同来源/Topic 共享一个稳定订阅；source_id/group 各自全局唯一 |
| `kafka_trigger` | subscription_id, policy_id | 同订阅不能重复绑定同一策略 |
| `kafka_inbox` | tenant_id, source_id, topic, partition, offset | 物理消息坐标去重，不按 request_id 丢弃原文 |
| `kafka_message_route` | message_id, trigger_id | 首次匹配集合，每策略一份处理事实 |
| `kafka_message_operation` | message_id, actor_id, idempotency_key | 幂等范围仍为消息级；摘要包含所选 route 和参数，不能同键换分支 |
| `kafka_route_attempt` | route_id, attempt | 接受阶段尝试编号，不等于 Worker attempt |
| `result_delivery` | tenant_id, run_id, output_id | 一个正式运行的一个固定出口意图 |
| `result_delivery_retry` | tenant_id, actor_id, idempotency_key | 人工补投接受回执，同键异参数拒绝 |
| `risk_policy_result` | tenant_id, event_id | 同库同事件同摘要幂等；不同摘要不可覆盖 |
| `schedule_trigger` | schedule_id, trigger_key；schedule_id, scheduled_for | 手动键与定时时刻身份分离，不依赖 NULL 实现定时防重 |
| `risk_list_entry` | tenant_id, list_id, active_match_digest | 未删除成员唯一；软删除置空活动摘要以释放占位，原摘要保留 |

上述同库关联列使用内部数字身份；公开操作参数在可信租户内解析 UUID 后再查询。`risk_policy_result.run_id/policy_id` 与平台同库，但作为固定结果事件证据继续保存公开 UUID；不因统一部署改变载荷身份。

唯一键只保护对应身份，不能证明跨 Kafka/MySQL/Redis/外部 SQL 的全局 exactly-once。attempt token、数据库时间、锁和固定副作用回执共同保护合法状态转换。

## 5. 状态与 JSON 契约

### 5.1 状态必须分层读取

| 位置 | 当前状态集合或关键值 | 解读 |
| --- | --- | --- |
| `identity.credential_state` | READY / INVITED / RESET_REQUIRED | enabled仍是停用权威；锁定另看locked_until，不复制第二套enabled |
| `identity.authz_mode` / `service_purpose` | 人工simple；服务legacy/roles；internal/application/NULL | 人工只按is_admin取固定能力；应用service不能走人工或legacy key认证 |
| 人工认证状态 | epoch、revoked_at、expires_at、consumed_at、remaining_attempts | 会话/刷新/挑战/因子各有用途，不以单个enabled概括；首次登录固定48小时，无空闲续期 |
| `audit_record.category/outcome` | business / security；success / failure / rejected | 匿名安全事件actor可空，独立审计读取权限，不泄漏秘密 |
| `application` / credential | enabled、authz_revision、expires_at、revoked_at | 请求JWT匹配当前授权修订；运行来源凭据不决定已受理任务自然期限 |
| `policy_change.status` | DRAFT / IN_REVIEW / APPROVED / PUBLISHED / ARCHIVED | 审核生命周期；修改修订使旧检查/审批失效 |
| `run.status` | QUEUED / RUNNING / RETRY_WAIT / SUCCEEDED / FAILED / CANCELLED / TIMED_OUT / WAITING_APPROVAL / RECOVERY_PENDING | 唯一权威执行状态，Agent 扩展不另存副本 |
| Inbox/route 接受状态 | RECEIVED / SUBMIT_RETRY_WAIT / ACCEPTED / REJECTED；父消息另有 PARTIAL | 已接受不等于执行成功；PARTIAL 是父消息分支汇总 |
| `kafka_inbox.storage_status` | AVAILABLE / TOO_LARGE / UNAVAILABLE | 原文是否完整可用，独立于业务接受/执行结果 |
| `kafka_inbox.routing_mode` | LEGACY / TRIGGER | 全新部署由受管理触发器写入 TRIGGER，按策略分支恢复 |
| `result_delivery.status` | PENDING / SENDING / RETRY_WAIT / SENT / FAILED / UNKNOWN / EXPIRED | 外部投递事实，不能由 run.status 推导 |
| `database_execution_receipt.status` | PENDING / COMPLETED / REJECTED / OUTCOME_UNKNOWN | 单次外部命令观察事实；accepted 等细分在结果内表达 |
| `agent_model_request_usage.outcome` | RESERVED / SUCCEEDED / FAILED / CANCELLED / TIMED_OUT / UNKNOWN | 物理模型请求观测，预留不等于已发送/已计费 |
| `kafka_outbox.status` | PENDING / SENDING / SENT | 旧输出兼容状态，不替代新投递状态模型 |

### 5.2 重点 JSON 字段

| 字段 | 内容与约束 |
| --- | --- |
| `identity.permissions` | 人工保留历史JSON；服务legacy仍是当前来源，服务roles不得合并旧JSON |
| `access_role.permission_ceiling` | 自定义角色创建时固定能力上限，后续编辑不能扩大 |
| `tenant_security_policy.options` | 类型化安全期限/密码下限，MFA固定voluntary，不提供idle或强制模式 |
| `auth_session.auth_methods` | 本次实际完成的password/totp/recovery_code，不因管理员类型变化自动提高认证等级 |
| `application.scopes/budgets` | scope仅兼容历史；预算仍为受控内部资源上限，取消公开配置入口 |
| `application_policy_grant.allowed_output_paths` | 仅历史运行使用原JSON Pointer字段上限；空集不代表完整结果 |
| `run_access_context.scopes/allowed_output_paths/fixed_projection/budgets` | 接受时不可扩大的授权、结果类型与资源上限，不含原JWT/secret/bundle |
| `policy_version.bundle`、`run.bundle` | 版本化策略包：图、特征/操作、规则、聚合、连接快照及 outputs；run 副本保证接受时固定 |
| `policy_change.check_report` | 当前修订的样例/模拟/回放检查依据，审批绑定相同摘要 |
| `connection_revision.config` | 非秘密端点、TLS/超时/池等参数；明文凭据不进入其中 |
| `agent_profile_revision.config/dependency_bindings` | 当前 Agent 格式 v4 及已发布固定依赖；旧修订保留可读，执行受格式/兼容校验 |
| `agent_asset_revision.config` | 模型/MCP/Skill 正文与配置；密钥在独立加密列 |
| `run.inputs/result/trace`、`run_snapshot.payload` | 固定输入、结果、节点及来源证据；含业务数据，读取必须授权 |
| `kafka_inbox.raw_headers` | 有序、可重复名称的 header 元数据；原始二进制按模块协议编码，不能改造成丢重的字典 |
| `kafka_topic_subscription.partition_offsets` | 每分区首次初始化位置；不是 broker 提交位置的持续镜像，重启优先采用 broker committed offset |
| `result_delivery.target` | 固定 output 定义和连接公开快照；后续改配置不改历史投递目标 |
| `result_delivery.payload` | 事件标识、run/policy/业务请求/来源标识、结果/错误及完成时间；不默认包含原文/完整 trace |
| `result_delivery.redis_command` | 按 source/result/event 映射冻结的类型、key、值/字段等；不含用户任意脚本 |
| `schedule.definition` | interval/cron、IANA 时区、目标类型、参数、预算、固定/当前版本模式 |
| `history_analysis_report.statistics` | 确定性统计及固定证据引用，不复制所有原始样本 |
| `risk_list.fields/match_fields` | 自定义字段 schema 和有序联合精确匹配键，不能据此推断支持任意模糊查询 |

Redis 支持 string/hash/list/set/zset/stream，自定义 key/字段名/值可以引用 source/result/event 的受限路径。TTL 在意图生成时固定绝对到期，补投不延长；内部 `__ap_delivery:` 回执保留防重。MySQL/Kafka 固定统一事件，Kafka 至少一次，下游按 event_id 去重。

## 6. 索引与规模设计

索引的精确名称、列序和唯一性见第 8 节。下面说明主要用途，不声称已对所有生产查询执行 EXPLAIN 或完成容量验证。

| 查询/领取场景 | 当前索引设计 | 注意事项 |
| --- | --- | --- |
| 账户目录/历史绑定 | identity租户用户名唯一键、历史角色code唯一键及主体/角色组合唯一键 | 账户按is_admin筛选、MFA有界批量投影；items与total使用同一谓词 |
| 人工会话与挑战 | `ix_auth_session_owner_expiry`、refresh摘要唯一键、challenge到期索引 | 验证按sid/主体定位；回收限定部署租户及保留窗口，有界批量 |
| 应用/凭据目录 | `ix_application_tenant_created`、`ix_application_credential_application` | 列表不取秘密；详情仅有界凭据摘要，完整历史独立分页 |
| 本应用运行 | `ix_run_access_application_policy(application_id,policy_id,run_id)` | 同应用、策略授权和运行种类谓词进入详情、列表及总数 |
| 共享预算 | `auth_throttle.bucket_hash`、`application_rate_bucket.key`主键 | 数据库时钟与短行锁预留，不能每实例独立限流后宣称全局额度 |
| run 派发/重试 | `ix_run_dispatch(kind,status,next_attempt_at,last_dispatch_at)` | 按状态与就绪时间有界扫描；不等同任意字段全量检索 |
| 租户运行时间线 | `ix_run_tenant_created(tenant_id,created_at)` | 应分页；结果/trace 单独授权读取 |
| 业务对象历史 | `ix_run_business_lookup(tenant_id,business_id,kind,scenario,created_at,id)` | 相同 business_id 可多次评估，索引不是唯一键 |
| 消息目录 | 租户/策略/状态与时间索引、route 的 policy/run/trigger 索引 | 多策略筛选以同分支 EXISTS，物理消息与字节只计一次 |
| 消息原文 | `raw_value/raw_key/raw_headers` 默认 deferred | 列表不加载 LONGBLOB；原文按独立权限与预算读取 |
| 分支恢复 | `ix_kafka_route_due(status,next_attempt_at,id)` | 接受阶段与 Worker 执行阶段分别领取和重试 |
| 投递领取 | `ix_result_delivery_due(status,next_attempt_at,lease_until)` | 短事务领取/续记，事务外发送；不可无界并发外发 |
| 计划扫描 | `ix_schedule_due(enabled,next_run_at)` | 先锁计划，唯一触发身份防重复 |
| 会话与清理 | owner 时间索引、`ix_agent_thread_purge_due`、消息分页索引 | 受控分页并冻结 SDK 删除目标，不能把无限目标塞入单个 JSON |
| 名单分页/命中 | tenant/list/deleted/time/id 索引、活动摘要唯一键 | 软删除释放活动键；运行保留固定证据 |

原文保存预算默认最大 16 MiB，处理预算默认 1 MiB；大于处理预算但可保存时保留完整原文并拒绝执行，超保存预算保留长度/摘要及 TOO_LARGE，不存截断伪原文。Kafka 同 Topic 最多 100 策略分支、订阅最多保存 512 分区初始位置；这些是服务契约上限，不是数据库自动约束。

JSON 正文没有普遍建立字段索引；当前也没有业务表分区、自动冷热分层或消息证据自动归档。索引和容量优化须依据真实查询计划与运行规模，不能为所有 JSON 路径盲加索引。

当前建表 SQL 共有 277 个二级索引，其中 111 个唯一索引来自唯一约束，166 个普通索引由 ORM 显式声明。第 8 节逐表列出索引名称及列序。原结构优化阶段的微测量基于当时的表集合，使用同一组公开UUID、每表2000条合成记录、批次250、并发1；未将本轮18张新增表视为已完成相同微测量，既有本机波动也不能作为生产容量承诺。

## 7. 安全、保留与新库初始化

- 密码保存Argon2摘要；API key、refresh、挑战和恢复码只存不可恢复摘要；TOTP秘密、连接/资产凭据保存受控加密密文。RS256签名密钥从受控文件配置注入并轮换，不入业务表或历史；数据库备份不能替代密钥备份。
- 人工access默认1小时，refresh及会话首次登录固定48小时，活动/刷新不延长期限且无30分钟空闲强退。所有人工账号默认在 MFA 后访问业务，未绑定账号的受限会话仅用于首次绑定。只有显式本机开发模式允许密码登录。管理员修改本人密码时始终验证当前密码和 MFA。
- 因子变化、改密、停用及恢复提升凭据代数并撤销旧认证状态。刷新重放撤销必须真实提交，不能抛异常时一起回滚；提交确认丢失按结果未知处理，不自动重签秘密。
- 认证元数据回收通过受控 `session_cleanup` 指定保留窗口和部署租户，分页处理过期会话/刷新/挑战，不删除身份、有效因子或安全审计。业务身份、授权、运行及撤销历史前向保留，不以安全迁移回退恢复旧凭据。
- 外部凭证绑定应用、长期有效且只认证/rpc-api/platform；禁用后新请求立即拒绝。旧到期时间单独保留，原已失效秘密不会在迁移时复活。新业务结果只属于本应用，旧运行继续遵守固定字段上限；持久资源预算保持。
- raw message、run inputs/result/trace、快照、会话、tool receipt、投递 payload 可能包含敏感业务数据。列表元数据不授予完整证据权限；下载、日志、备份及下游出口均需遵守实际授权范围。
- 资源软删除不删除旧版本/运行/工具回执，`deleted_at` 不自动级联。会话状态清理也不等于删除全部 run/审核/审计，需沿受管理清理服务执行。
- 规则、Skill、Agent 配置历史统一 MySQL；`publication.mirror_status/mirror_attempted_at/commit_sha` 仅保留历史 Git 兼容值，新事实不依赖同步。
- 全新部署统一由 Kafka 触发器生成逐策略分支；首次接入时保存实际匹配集合，后续新增触发器不自动重做已经接入的消息。
- 平台模型集中登记于 `load_models()`，新库通过统一入口创建；不在应用请求或 Worker 启动时临时建表。
- SDK 状态由独立 `setup()` 初始化，不加入平台 Base。平台结构检查不能代替 SDK 状态可用性验证或完整数据审计。
- 备份和恢复须包含平台、SDK 状态与匹配密钥，并先在独立库验证；数据库恢复不撤销已发 Kafka/Redis/MySQL 或外部 SQL/MCP 副作用。

## 8. 项目表完整字段字典

每张表列出全部字段、主键、唯一约束、ORM 声明的逻辑引用和建表 SQL 中的普通及唯一二级索引。

字段列含义：`可空=是` 表示数据库列允许 NULL；`主键=是` 为主键成员；`自增=是` 表示实际 AUTO_INCREMENT；`应用默认` 为 Python/ORM 插入默认；`数据库默认` 为 ORM 当前声明的 server_default。`new_id()` 表示应用生成 UUID，`utcnow()` 表示应用 UTC 时间，`dict()` 表示每次新建空对象。字段业务范围仍以输入 schema 与用例服务为准。

### 8.1 身份、安全历史、会话与审计

#### `identity`：身份

用户与服务身份

源码：[models.py](../src/agent_platform/modules/identity/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `username` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 租户内用户名 |
| `display_name` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | `''` | `''` | 账号显示名称 |
| `revision` | `INT` | 否 | — | — | `1` | `1` | 管理状态乐观锁修订 |
| `is_admin` | `TINYINT(1)` | 否 | — | — | `False` | `0` | 人工账号是否为管理员 |
| `credential_epoch` | `INT` | 否 | — | — | `1` | `1` | 凭据撤销代数 |
| `credential_state` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | `'READY'` | `'READY'` | READY/INVITED/RESET_REQUIRED |
| `authz_mode` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | `'legacy'` | `'legacy'` | 人工simple；服务legacy/roles；唯一权限来源 |
| `service_purpose` | `VARCHAR(20) COLLATE utf8mb4_bin` | 是 | — | — | — | — | internal/application；人工为空 |
| `locked_until` | `DATETIME(6)` | 是 | — | — | — | — | 临时认证锁定截止；UTC |
| `auth_failure_window_start` | `DATETIME(6)` | 是 | — | — | — | — | 密码与第二因素共用的失败窗口起点，UTC |
| `auth_failure_count` | `INT` | 否 | — | — | `0` | `0` | 五分钟窗口内累计的认证失败次数 |
| `last_login_at` | `DATETIME(6)` | 是 | — | — | — | — | 最近完成登录时间；UTC |
| `kind` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | `'human'` | — | 资源或执行类型 |
| `password_hash` | `VARCHAR(255) COLLATE utf8mb4_bin` | 是 | — | — | — | — | Argon2密码摘要 |
| `permissions` | `JSON` | 否 | — | — | — | — | 实时权限集合 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 是否允许新使用 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |
| `theme_preferences` | `JSON` | 是 | — | — | — | — | 本人管理台主题偏好，空值使用默认主题 |
| `theme_revision` | `INT` | 否 | — | — | `0` | `0` | 主题偏好独立修订号 |

唯一约束：

- `uq_identity_tenant_id`：`(tenant_id, username)`。
- `uq_identity_uid`：`(uid)`。

逻辑引用：无。

二级索引：

- `ix_identity_tenant_id`（普通）：`(tenant_id)`。
- `uq_identity_tenant_id`（唯一）：`(tenant_id, username)`。
- `uq_identity_uid`（唯一）：`(uid)`。

#### `api_key`：可撤销 API key

服务凭据摘要

源码：[models.py](../src/agent_platform/modules/identity/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `identity_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属身份内部键 |
| `token_hash` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 服务密钥SHA256摘要 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 是否允许新使用 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_api_key_token_hash`：`(token_hash)`。
- `uq_api_key_uid`：`(uid)`。

逻辑引用：

- `identity_id` → `identity.id`。

二级索引：

- `ix_api_key_identity_id`（普通）：`(identity_id)`。
- `uq_api_key_token_hash`（唯一）：`(token_hash)`。
- `uq_api_key_uid`（唯一）：`(uid)`。

#### `audit_record`：关键审计

业务与安全审计

源码：[models.py](../src/agent_platform/modules/audit/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `actor_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 操作者内部键 |
| `category` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | `'business'` | `'business'` | business/security事件类别 |
| `outcome` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | `'success'` | `'success'` | success/failure/rejected事件结果 |
| `trace_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 脱敏请求追踪标识 |
| `application_id` | `BINARY(16)` | 是 | — | — | — | — | 外部应用公开UUID；匿名事件可空 |
| `action` | `VARCHAR(80) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 操作类型 |
| `resource_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 多态资源公开标识 |
| `payload` | `JSON` | 否 | — | — | `dict()` | — | 固定业务载荷 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_audit_record_uid`：`(uid)`。

逻辑引用：

- `actor_id` → `identity.id`。

二级索引：

- `ix_audit_record_actor_id`（普通）：`(actor_id)`。
- `ix_audit_record_resource_id`（普通）：`(resource_id)`。
- `ix_audit_tenant_time`（普通）：`(tenant_id, created_at)`。
- `uq_audit_record_uid`（唯一）：`(uid)`。

#### `access_role`：角色与不可变能力上限

角色与不可变能力上限

源码：[access_models.py](../src/agent_platform/modules/identity/access_models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 角色公开UUID |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `code` | `VARCHAR(80) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 租户内稳定角色代码 |
| `name` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 角色显示名称 |
| `description` | `VARCHAR(1000) COLLATE utf8mb4_bin` | 否 | — | — | `''` | — | 角色职责说明 |
| `kind` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | `'human'` | — | 适用主体human/service |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 是否参与当前授权 |
| `permission_ceiling` | `JSON` | 否 | — | — | `list()` | — | 创建时固定的自定义角色能力上限 |
| `protected` | `TINYINT(1)` | 否 | — | — | `False` | — | 管理及模板角色受控维护 |
| `revision` | `INT` | 否 | — | — | `1` | — | 乐观锁修订 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_access_role_tenant_id`：`(tenant_id, code)`。
- `uq_access_role_uid`：`(uid)`。

逻辑引用：无。

二级索引：

- `ix_access_role_tenant_id`（普通）：`(tenant_id)`。
- `uq_access_role_tenant_id`（唯一）：`(tenant_id, code)`。
- `uq_access_role_uid`（唯一）：`(uid)`。

#### `access_role_permission`：角色有限能力成员

角色有限能力成员

源码：[access_models.py](../src/agent_platform/modules/identity/access_models.py)。物理主键：`(id)`。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `role_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 角色内部键 |
| `permission_code` | `VARCHAR(80) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 有限目录的能力代码 |

唯一约束：

- `uniq_access_role_permission`：`(role_id, permission_code)`。

逻辑引用：

- `role_id` → `access_role.id`。

二级索引：

- `uniq_access_role_permission`（唯一）：`(role_id, permission_code)`。

#### `identity_role`：同租户身份角色绑定

同租户身份角色绑定

源码：[access_models.py](../src/agent_platform/modules/identity/access_models.py)。物理主键：`(id)`。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `identity_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 主体内部键 |
| `role_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 角色内部键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |

唯一约束：

- `uniq_identity_role`：`(identity_id, role_id)`。

逻辑引用：

- `identity_id` → `identity.id`。
- `role_id` → `access_role.id`。

二级索引：

- `ix_identity_role_role_id`（普通）：`(role_id)`。
- `ix_identity_role_tenant_id`（普通）：`(tenant_id)`。
- `uniq_identity_role`（唯一）：`(identity_id, role_id)`。

#### `role_delegation`：显式角色委派

显式角色委派

源码：[access_models.py](../src/agent_platform/modules/identity/access_models.py)。物理主键：`(id)`。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `grantor_role_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 委派方角色内部键 |
| `target_role_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 允许分配的角色内部键 |

唯一约束：

- `uniq_role_delegation`：`(grantor_role_id, target_role_id)`。

逻辑引用：

- `grantor_role_id` → `access_role.id`。
- `target_role_id` → `access_role.id`。

二级索引：

- `ix_role_delegation_target_role_id`（普通）：`(target_role_id)`。
- `uniq_role_delegation`（唯一）：`(grantor_role_id, target_role_id)`。

#### `tenant_security_policy`：安全策略与租户串行锁

安全策略与租户串行锁

源码：[access_models.py](../src/agent_platform/modules/identity/access_models.py)。物理主键：`(tenant_id)`。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | 是 | — | — | — | 可信租户命名空间 |
| `revision` | `INT` | 否 | — | — | `1` | — | 安全策略乐观锁修订 |
| `options` | `JSON` | 否 | — | — | `dict()` | — | 经SecurityPolicyOptions验证的配置 |

唯一约束：无。

逻辑引用：无。

二级索引：无。

#### `access_operation`：安全操作防重回执

安全操作防重回执

源码：[access_models.py](../src/agent_platform/modules/identity/access_models.py)。物理主键：`(id)`。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `operation_id` | `BINARY(16)` | 否 | — | — | — | — | 调用方防重操作UUID |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 真实操作者内部键 |
| `action` | `VARCHAR(80) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 安全操作种类 |
| `request_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 无秘密业务输入SHA256摘要 |
| `resource_id` | `BINARY(16)` | 否 | — | — | — | — | 已操作资源公开UUID |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_access_operation_tenant_id`：`(tenant_id, operation_id)`。

逻辑引用：

- `actor_id` → `identity.id`。

二级索引：

- `ix_access_operation_actor_id`（普通）：`(actor_id)`。
- `uq_access_operation_tenant_id`（唯一）：`(tenant_id, operation_id)`。

#### `auth_session`：人工持久会话

人工持久会话

源码：[session_models.py](../src/agent_platform/modules/identity/session_models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `credential_epoch` | `INT` | 否 | — | — | — | — | 接受时凭据版本 |
| `auth_time` | `DATETIME(6)` | 否 | — | — | — | — | 最近实际认证时间UTC |
| `auth_methods` | `JSON` | 否 | — | — | — | — | 实际完成的认证方式 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 首次登录UTC |
| `last_seen_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 最近活动UTC，不延长期限 |
| `expires_at` | `DATETIME(6)` | 否 | — | — | — | — | 固定绝对截止UTC |
| `revoked_at` | `DATETIME(6)` | 是 | — | — | — | — | 撤销时间UTC |
| `user_agent` | `VARCHAR(256) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 有界客户端描述 |
| `ip` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 直连来源，不信任任意转发头 |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开UUID |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `identity_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属身份内部键 |

唯一约束：

- `uq_auth_session_uid`：`(uid)`。

逻辑引用：

- `identity_id` → `identity.id`。

二级索引：

- `ix_auth_session_identity_id`（普通）：`(identity_id)`。
- `ix_auth_session_owner_expiry`（普通）：`(tenant_id, identity_id, expires_at)`。
- `uq_auth_session_uid`（唯一）：`(uid)`。

#### `refresh_credential`：单次刷新凭据

单次刷新凭据

源码：[session_models.py](../src/agent_platform/modules/identity/session_models.py)。物理主键：`(id)`。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `session_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属会话内部键 |
| `generation` | `INT` | 否 | — | — | — | — | 单调轮换代数 |
| `token_hash` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 高熵刷新凭据SHA256摘要 |
| `issued_at` | `DATETIME(6)` | 否 | — | — | — | — | 签发UTC |
| `expires_at` | `DATETIME(6)` | 否 | — | — | — | — | 继承首次登录固定截止UTC |
| `consumed_at` | `DATETIME(6)` | 是 | — | — | — | — | 单次消费UTC |

唯一约束：

- `uq_refresh_credential_session_id`：`(session_id, generation)`。
- `uq_refresh_credential_token_hash`：`(token_hash)`。

逻辑引用：

- `session_id` → `auth_session.id`。

二级索引：

- `ix_refresh_credential_session_id`（普通）：`(session_id)`。
- `uq_refresh_credential_session_id`（唯一）：`(session_id, generation)`。
- `uq_refresh_credential_token_hash`（唯一）：`(token_hash)`。

#### `identity_challenge`：限定用途身份挑战

限定用途身份挑战

源码：[session_models.py](../src/agent_platform/modules/identity/session_models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `purpose` | `VARCHAR(32) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 封闭的挑战用途 |
| `token_hash` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 随机挑战SHA256摘要 |
| `credential_epoch` | `INT` | 否 | — | — | — | — | 签发时凭据版本 |
| `expires_at` | `DATETIME(6)` | 否 | — | — | — | — | 截止UTC |
| `remaining_attempts` | `INT` | 否 | — | — | `3` | — | 剩余验证次数 |
| `consumed_at` | `DATETIME(6)` | 是 | — | — | — | — | 消费或废止UTC |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开UUID |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `identity_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属身份内部键 |

唯一约束：

- `uq_identity_challenge_token_hash`：`(token_hash)`。
- `uq_identity_challenge_uid`：`(uid)`。

逻辑引用：

- `identity_id` → `identity.id`。

二级索引：

- `ix_identity_challenge_expiry`（普通）：`(expires_at)`。
- `ix_identity_challenge_identity_id`（普通）：`(identity_id)`。
- `uq_identity_challenge_token_hash`（唯一）：`(token_hash)`。
- `uq_identity_challenge_uid`（唯一）：`(uid)`。

#### `mfa_factor`：本人确认的 MFA 因子

本人确认的 MFA 因子

源码：[session_models.py](../src/agent_platform/modules/identity/session_models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `encrypted_secret` | `TEXT COLLATE utf8mb4_bin` | 否 | — | — | — | — | 受控Fernet加密TOTP秘密 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 本人确认后才启用 |
| `last_used_step` | `INT` | 否 | — | — | `-1` | — | 已消费的最大TOTP时间步 |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开UUID |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `identity_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属身份内部键 |

唯一约束：

- `uq_mfa_factor_identity_id`：`(identity_id)`。
- `uq_mfa_factor_uid`：`(uid)`。

逻辑引用：

- `identity_id` → `identity.id`。

二级索引：

- `ix_mfa_factor_identity_id`（普通）：`(identity_id)`。
- `uq_mfa_factor_identity_id`（唯一）：`(identity_id)`。
- `uq_mfa_factor_uid`（唯一）：`(uid)`。

#### `factor_recovery_code`：单次MFA恢复码

单次MFA恢复码

源码：[session_models.py](../src/agent_platform/modules/identity/session_models.py)。物理主键：`(id)`。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `factor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属因子内部键 |
| `code_hash` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 随机恢复码SHA256摘要 |
| `consumed_at` | `DATETIME(6)` | 是 | — | — | — | — | 消费UTC |

唯一约束：

- `uq_factor_recovery_code_code_hash`：`(code_hash)`。

逻辑引用：

- `factor_id` → `mfa_factor.id`。

二级索引：

- `ix_factor_recovery_code_factor_id`（普通）：`(factor_id)`。
- `uq_factor_recovery_code_code_hash`（唯一）：`(code_hash)`。

#### `mfa_enrollment`：待确认MFA绑定

待确认MFA绑定

源码：[session_models.py](../src/agent_platform/modules/identity/session_models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `session_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 发起会话内部键 |
| `encrypted_secret` | `TEXT COLLATE utf8mb4_bin` | 否 | — | — | — | — | 受控加密待确认秘密 |
| `credential_epoch` | `INT` | 否 | — | — | — | — | 发起时凭据版本 |
| `expires_at` | `DATETIME(6)` | 否 | — | — | — | — | 绑定截止UTC |
| `remaining_attempts` | `INT` | 否 | — | — | `3` | — | 剩余确认次数 |
| `consumed_at` | `DATETIME(6)` | 是 | — | — | — | — | 确认或废止UTC |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开UUID |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `identity_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属身份内部键 |

唯一约束：

- `uq_mfa_enrollment_uid`：`(uid)`。

逻辑引用：

- `identity_id` → `identity.id`。
- `session_id` → `auth_session.id`。

二级索引：

- `ix_mfa_enrollment_identity_id`（普通）：`(identity_id)`。
- `ix_mfa_enrollment_session_id`（普通）：`(session_id)`。
- `uq_mfa_enrollment_uid`（唯一）：`(uid)`。

#### `auth_throttle`：共享认证窗口预算

共享认证窗口预算

源码：[session_models.py](../src/agent_platform/modules/identity/session_models.py)。物理主键：`(bucket_hash)`。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `bucket_hash` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | 是 | — | — | — | 入口和主体摘要 |
| `window_start` | `DATETIME(6)` | 否 | — | — | — | — | 当前窗口起点UTC |
| `attempts` | `INT` | 否 | — | — | — | — | 当前窗口已预留次数 |

唯一约束：无。

逻辑引用：无。

二级索引：

- `ix_auth_throttle_window_start`（普通）：`(window_start)`。

### 8.2 数据连接

#### `data_connection`：连接资源与秘密

连接资源与秘密

源码：[models.py](../src/agent_platform/modules/connections/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `name` | `VARCHAR(160) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 资源显示名称 |
| `kind` | `VARCHAR(16) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 资源或执行类型 |
| `active_revision` | `INTEGER` | 否 | — | — | `1` | — | 当前生效修订号 |
| `credential_generation` | `INTEGER` | 否 | — | — | `1` | — | 凭据轮换代次 |
| `credential_ciphertext` | `TEXT COLLATE utf8mb4_bin` | 是 | — | — | — | — | 受控凭据密文 |
| `deleted_at` | `DATETIME(6)` | 是 | — | — | — | — | 软删除时间；UTC；为空表示未删除 |
| `credential_revisions` | `JSON` | 是 | — | — | — | — | 当前凭据已验证的修订号；空值表示历史未记录 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 是否允许新使用 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_data_connection_tenant_id`：`(tenant_id, name)`。
- `uq_data_connection_uid`：`(uid)`。

逻辑引用：无。

二级索引：

- `ix_data_connection_tenant_id`（普通）：`(tenant_id)`。
- `uq_data_connection_tenant_id`（唯一）：`(tenant_id, name)`。
- `uq_data_connection_uid`（唯一）：`(uid)`。

#### `connection_revision`：公开连接修订

公开连接修订

源码：[models.py](../src/agent_platform/modules/connections/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `connection_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 连接内部键 |
| `revision` | `INTEGER` | 否 | — | — | — | — | 修订号 |
| `config` | `JSON` | 否 | — | — | — | — | 不含秘密的固定配置正文 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_connection_revision_connection_id`：`(connection_id, revision)`。

逻辑引用：

- `connection_id` → `data_connection.id`。

二级索引：

- `ix_connection_revision_tenant_id`（普通）：`(tenant_id)`。
- `uq_connection_revision_connection_id`（唯一）：`(connection_id, revision)`。

#### `doris_grant`：旧 Doris 实时授权

旧 Doris 实时授权

源码：[doris_models.py](../src/agent_platform/modules/connections/doris_models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `connection_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 连接内部键 |
| `database_name` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 外部数据库名称 |
| `tables` | `JSON` | 否 | — | — | — | — | 授权表集合 |
| `source_isolation` | `VARCHAR(30) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 来源隔离模式 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 是否允许新使用 |

唯一约束：

- `uq_doris_grant_tenant_id`：`(tenant_id, connection_id, database_name)`。

逻辑引用：

- `connection_id` → `data_connection.id`。

二级索引：

- `ix_doris_grant_connection_id`（普通）：`(connection_id)`。
- `ix_doris_grant_tenant_id`（普通）：`(tenant_id)`。
- `uq_doris_grant_tenant_id`（唯一）：`(tenant_id, connection_id, database_name)`。

#### `database_execution_receipt`：外部数据库命令回执

外部数据库命令回执

源码：[execution_models.py](../src/agent_platform/modules/connections/execution_models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 操作者内部键 |
| `run_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 运行内部键 |
| `tool_call_id` | `VARCHAR(160) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 运行内工具调用标识 |
| `input_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 输入内容摘要 |
| `effect_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 外部副作用摘要 |
| `attempt` | `INTEGER` | 否 | — | — | — | — | 执行尝试序号 |
| `attempt_token` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 当前尝试隔离令牌 |
| `connection_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 连接内部键 |
| `connection_revision` | `INTEGER` | 否 | — | — | — | — | 固定连接修订号 |
| `status` | `VARCHAR(24) COLLATE utf8mb4_bin` | 否 | — | — | `PENDING` | — | 业务状态 |
| `result` | `JSON` | 是 | — | — | — | — | 固定结果正文 |
| `error_code` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 机器错误码 |
| `source_error_code` | `INTEGER` | 是 | — | — | — | — | 外部来源错误码 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |
| `observed_at` | `DATETIME(6)` | 是 | — | — | — | — | 事实观测时间；UTC |

唯一约束：

- `uq_database_execution_receipt_tenant_id`：`(tenant_id, run_id, tool_call_id)`。
- `uq_database_execution_receipt_uid`：`(uid)`。

逻辑引用：

- `actor_id` → `identity.id`。
- `connection_id` → `data_connection.id`。
- `run_id` → `run.id`。

二级索引：

- `ix_database_execution_effect`（普通）：`(tenant_id, run_id, effect_digest, status)`。
- `ix_database_execution_receipt_actor_id`（普通）：`(actor_id)`。
- `ix_database_execution_receipt_connection_id`（普通）：`(connection_id)`。
- `ix_database_execution_receipt_run_id`（普通）：`(run_id)`。
- `uq_database_execution_receipt_tenant_id`（唯一）：`(tenant_id, run_id, tool_call_id)`。
- `uq_database_execution_receipt_uid`（唯一）：`(uid)`。

### 8.3 策略治理

#### `policy`：策略入口

策略入口

源码：[models.py](../src/agent_platform/modules/policies/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `name` | `VARCHAR(160) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 资源显示名称 |
| `scenario` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 业务场景标识 |
| `description` | `TEXT COLLATE utf8mb4_bin` | 否 | — | — | `''` | — | 资源说明 |
| `check_requirements` | `JSON` | 是 | — | — | — | — | 发布检查要求 |
| `active_version` | `INTEGER` | 是 | — | — | — | — | 当前生效版本号 |
| `rollout_publication_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 当前灰度配置的不可变回执键 |
| `paused` | `BOOL` | 否 | — | — | `False` | — | 暂停新正式运行；不取消已接受运行 |
| `lifecycle_revision` | `INTEGER` | 否 | — | — | `1` | — | 生命周期CAS修订 |
| `deleted_at` | `DATETIME(6)` | 是 | — | — | — | — | 软删除时间；UTC；为空表示未删除 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_policy_tenant_id`：`(tenant_id, scenario)`。
- `uq_policy_uid`：`(uid)`。

逻辑引用为 `rollout_publication_id` → `publication.id`。

二级索引：

- `ix_policy_rollout_publication_id` 覆盖按当前灰度回执查找策略的查询。
- `ix_policy_tenant_id`（普通）：`(tenant_id)`。
- `uq_policy_tenant_id`（唯一）：`(tenant_id, scenario)`。
- `uq_policy_uid`（唯一）：`(uid)`。

#### `policy_change`：受管理候选

受管理候选

源码：[models.py](../src/agent_platform/modules/changes/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `policy_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 策略内部键 |
| `revision` | `INTEGER` | 否 | — | — | `1` | — | 修订号 |
| `status` | `VARCHAR(24) COLLATE utf8mb4_bin` | 否 | — | — | `DRAFT` | — | 业务状态 |
| `origin` | `VARCHAR(24) COLLATE utf8mb4_bin` | 否 | — | — | `HUMAN_UI` | `HUMAN_UI` | 可信候选来源 |
| `base_version` | `INTEGER` | 是 | — | — | — | — | 候选基线版本号 |
| `bundle` | `JSON` | 否 | — | — | — | — | 可编辑候选策略包 |
| `content_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 规范化内容摘要 |
| `check_report` | `JSON` | 是 | — | — | — | — | 固定检查报告 |
| `created_by` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 创建者内部键 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_policy_change_uid`：`(uid)`。

逻辑引用：

- `created_by` → `identity.id`。
- `policy_id` → `policy.id`。

二级索引：

- `ix_policy_change_created_by`（普通）：`(created_by)`。
- `ix_policy_change_policy_id`（普通）：`(policy_id)`。
- `ix_policy_change_tenant_id`（普通）：`(tenant_id)`。
- `uq_policy_change_uid`（唯一）：`(uid)`。

#### `policy_review`：人工审核

人工审核

源码：[models.py](../src/agent_platform/modules/changes/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `change_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 候选内部键 |
| `revision` | `INTEGER` | 否 | — | — | — | — | 修订号 |
| `content_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 规范化内容摘要 |
| `base_version` | `INTEGER` | 是 | — | — | — | — | 候选基线版本号 |
| `report_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 固定报告摘要 |
| `decision` | `VARCHAR(16) COLLATE utf8mb4_bin` | 否 | — | — | `APPROVE` | `APPROVE` | 人工审核决策 |
| `reason` | `VARCHAR(2000) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 人工操作原因 |
| `reviewer_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 审核者内部键 |
| `reviewed_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 审核时间；UTC |

唯一约束：

- `uq_policy_review_change_id`：`(change_id, revision)`。
- `uq_policy_review_uid`：`(uid)`。

逻辑引用：

- `change_id` → `policy_change.id`。
- `reviewer_id` → `identity.id`。

二级索引：

- `ix_policy_review_reviewer_id`（普通）：`(reviewer_id)`。
- `uq_policy_review_change_id`（唯一）：`(change_id, revision)`。
- `uq_policy_review_uid`（唯一）：`(uid)`。

#### `policy_version`：不可变策略版本

不可变策略版本

源码：[models.py](../src/agent_platform/modules/policies/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `policy_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 策略内部键 |
| `version` | `INTEGER` | 否 | — | — | — | — | 不可变版本号 |
| `bundle` | `JSON` | 否 | — | — | — | — | 不可变策略包正文 |
| `content_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 规范化内容摘要 |
| `change_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 候选内部键 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_policy_version_policy_id`：`(policy_id, version)`。

逻辑引用：

- `change_id` → `policy_change.id`。
- `policy_id` → `policy.id`。

二级索引：

- `ix_policy_version_change_id`（普通）：`(change_id)`。
- `ix_policy_version_tenant_id`（普通）：`(tenant_id)`。
- `uq_policy_version_policy_id`（唯一）：`(policy_id, version)`。

#### `publication`：发布与回退回执

发布与回退回执

源码：[models.py](../src/agent_platform/modules/changes/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `policy_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 策略内部键 |
| `change_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 候选内部键 |
| `version` | `INTEGER` | 否 | — | — | — | — | 不可变版本号 |
| `previous_version` | `INTEGER` | 是 | — | — | — | — | 操作前生效版本号 |
| `rollout_action` | `VARCHAR(16) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 灰度操作类型 |
| `rollout_bps` | `INTEGER` | 是 | — | — | — | — | 操作后候选份额，单位为万分之一 |
| `idempotency_key` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 请求幂等键 |
| `request_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 规范化请求摘要 |
| `content_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 规范化内容摘要 |
| `mirror_status` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | `NOT_REQUIRED` | — | 历史Git镜像状态；不参与新发布 |
| `mirror_attempted_at` | `DATETIME(6)` | 是 | — | — | — | — | 历史Git镜像尝试时间；UTC |
| `commit_sha` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 历史Git提交标识；不参与新发布 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_publication_tenant_id`：`(tenant_id, idempotency_key)`。
- `uq_publication_uid`：`(uid)`。

逻辑引用：

- `change_id` → `policy_change.id`。
- `policy_id` → `policy.id`。

二级索引：

- `ix_publication_change_id`（普通）：`(change_id)`。
- `ix_publication_mirror_status`（普通）：`(mirror_status)`。
- `ix_publication_policy_id`（普通）：`(policy_id)`。
- `ix_publication_tenant_id`（普通）：`(tenant_id)`。
- `uq_publication_tenant_id`（唯一）：`(tenant_id, idempotency_key)`。
- `uq_publication_uid`（唯一）：`(uid)`。

### 8.4 执行与历史

#### `run`：统一权威运行

统一权威运行

源码：[models.py](../src/agent_platform/modules/runs/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `client_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 接受请求的身份内部键 |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 操作者内部键 |
| `kind` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | `RULE` | — | 资源或执行类型 |
| `mode` | `VARCHAR(24) COLLATE utf8mb4_bin` | 否 | — | — | `ONLINE` | — | 执行模式 |
| `scenario` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 业务场景标识 |
| `request_id` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 请求幂等标识；不等同业务编号 |
| `business_id` | `VARCHAR(160) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin` | 是 | — | — | — | — | 执行业务编号；区分大小写并保留前导零 |
| `request_trace_id` | `VARCHAR(36) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 请求追踪标识 |
| `source_kind` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | `UNKNOWN` | `UNKNOWN` | 来源类型 |
| `source_message_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 来源消息内部键；由应用维护 |
| `source_run_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 来源运行内部键 |
| `input_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 输入内容摘要 |
| `policy_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 策略内部键 |
| `policy_version` | `INTEGER` | 是 | — | — | — | — | 固定策略版本号 |
| `rollout_publication_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 首次分流使用的回执键 |
| `rollout_decision` | `JSON` | 是 | — | — | — | — | 受理时固定的分桶与版本证据 |
| `candidate_change_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 候选内部键；由应用维护 |
| `candidate_revision` | `INTEGER` | 是 | — | — | — | — | 候选固定修订号 |
| `bundle_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 策略包内容摘要 |
| `bundle` | `JSON` | 否 | — | — | — | — | 不可变策略包正文 |
| `delivery_snapshot` | `JSON` | 是 | — | — | — | — | 接受运行时冻结的独立投递目标配置；不修改 bundle 摘要 |
| `inputs` | `JSON` | 否 | — | — | — | — | 接受时固定的输入 |
| `permissions` | `JSON` | 否 | — | — | `list()` | — | 接受时固定的权限快照 |
| `status` | `VARCHAR(24) COLLATE utf8mb4_bin` | 否 | — | — | `QUEUED` | — | 业务状态 |
| `dispatch_state` | `VARCHAR(16) COLLATE utf8mb4_bin` | 否 | — | — | `PENDING` | — | 后台派发状态 |
| `attempt` | `INTEGER` | 否 | — | — | `0` | — | 执行尝试序号 |
| `max_attempts` | `INTEGER` | 否 | — | — | `3` | `3` | 最大尝试次数 |
| `attempt_token` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 当前尝试隔离令牌 |
| `lease_until` | `DATETIME(6)` | 是 | — | — | — | — | 当前租约截止时间；UTC |
| `deadline` | `DATETIME(6)` | 是 | — | — | — | — | 执行截止时间；UTC，NULL 表示 Agent 无总时限 |
| `as_of_time` | `DATETIME(6)` | 否 | — | — | — | — | 固定证据截止时间；UTC |
| `next_attempt_at` | `DATETIME(6)` | 否 | — | — | — | — | 下次尝试时间；UTC |
| `last_dispatch_at` | `DATETIME(6)` | 是 | — | — | — | — | 最近派发时间；UTC |
| `result` | `JSON` | 是 | — | — | — | — | 固定结果正文 |
| `fallback_result` | `JSON` | 是 | — | — | — | — | 终态固定的兜底结果；不覆盖真实执行结果 |
| `trace` | `JSON` | 是 | — | — | — | — | 脱敏执行轨迹 |
| `error` | `JSON` | 是 | — | — | — | — | 脱敏错误事实 |
| `pause_payload` | `JSON` | 是 | — | — | — | — | 人工暂停载荷 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |
| `completed_at` | `DATETIME(6)` | 是 | — | — | — | — | 完成时间；UTC |

唯一约束：

- `uq_run_tenant_id`：`(tenant_id, client_id, kind, scenario, request_id)`。
- `uq_run_uid`：`(uid)`。

逻辑引用：

- `actor_id` → `identity.id`。
- `client_id` → `identity.id`。
- `policy_id` → `policy.id`。
- `rollout_publication_id` → `publication.id`。

二级索引：

- `ix_run_actor_id`（普通）：`(actor_id)`。
- `ix_run_business_lookup`（普通）：`(tenant_id, business_id, kind, scenario, created_at, id)`。
- `ix_run_client_id`（普通）：`(client_id)`。
- `ix_run_dispatch`（普通）：`(kind, status, next_attempt_at, last_dispatch_at)`。
- `ix_run_policy_id`（普通）：`(policy_id)`。
- `ix_run_rollout_publication_id` 覆盖按灰度回执聚合运行的查询。
- `ix_run_tenant_created`（普通）：`(tenant_id, created_at)`。
- `uq_run_tenant_id`（唯一）：`(tenant_id, client_id, kind, scenario, request_id)`。
- `uq_run_uid`（唯一）：`(uid)`。

#### `run_attempt`：Worker 尝试证据

Worker 尝试证据

源码：[models.py](../src/agent_platform/modules/runs/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `run_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 运行内部键 |
| `attempt` | `INTEGER` | 否 | — | — | — | — | 执行尝试序号 |
| `token` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 尝试隔离令牌 |
| `status` | `VARCHAR(24) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 业务状态 |
| `started_at` | `DATETIME(6)` | 否 | — | — | — | — | 开始时间；UTC |
| `ended_at` | `DATETIME(6)` | 是 | — | — | — | — | 结束时间；UTC |
| `environment` | `JSON` | 是 | — | — | — | — | 领取进程与运行依赖环境快照 |
| `failure_evidence` | `JSON` | 是 | — | — | — | — | 固定失败证据 |

唯一约束：

- `uq_run_attempt_run_id`：`(run_id, attempt)`。

逻辑引用：

- `run_id` → `run.id`。

二级索引：

- `uq_run_attempt_run_id`（唯一）：`(run_id, attempt)`。

#### `run_snapshot`：固定来源快照

固定来源快照

源码：[models.py](../src/agent_platform/modules/runs/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `run_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 运行内部键 |
| `snapshot_key` | `VARCHAR(200) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 运行内固定证据键 |
| `payload` | `JSON` | 否 | — | — | — | — | 固定业务载荷 |
| `attempt` | `INTEGER` | 否 | — | — | — | — | 执行尝试序号 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_run_snapshot_run_id`：`(run_id, snapshot_key)`。

逻辑引用：

- `run_id` → `run.id`。

二级索引：

- `ix_run_snapshot_run_id`（普通）：`(run_id)`。
- `uq_run_snapshot_run_id`（唯一）：`(run_id, snapshot_key)`。

#### `history_analysis_report`：历史分析报告

历史分析报告

源码：[models.py](../src/agent_platform/modules/history/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 操作者内部键 |
| `request_key` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 请求幂等键 |
| `input_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 输入内容摘要 |
| `parent_run_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 父运行内部键 |
| `policy_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 策略内部键 |
| `candidate_change_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 候选内部键；由应用维护 |
| `candidate_revision` | `INTEGER` | 是 | — | — | — | — | 候选固定修订号 |
| `candidate_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 候选固定内容摘要 |
| `report_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 固定报告摘要 |
| `statistics` | `JSON` | 否 | — | — | — | — | 固定脱敏统计 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_history_analysis_report_tenant_id`：`(tenant_id, actor_id, request_key)`。
- `uq_history_analysis_report_uid`：`(uid)`。

逻辑引用：

- `actor_id` → `identity.id`。
- `candidate_change_id` → `policy_change.id`。
- `parent_run_id` → `run.id`。
- `policy_id` → `policy.id`。

二级索引：

- `ix_history_analysis_report_actor_id`（普通）：`(actor_id)`。
- `ix_history_analysis_report_candidate_change_id`（普通）：`(candidate_change_id)`。
- `ix_history_analysis_report_parent_run_id`（普通）：`(parent_run_id)`。
- `ix_history_analysis_report_policy_id`（普通）：`(policy_id)`。
- `ix_history_report_parent`（普通）：`(tenant_id, parent_run_id, created_at, id)`。
- `uq_history_analysis_report_tenant_id`（唯一）：`(tenant_id, actor_id, request_key)`。
- `uq_history_analysis_report_uid`（唯一）：`(uid)`。

### 8.5 Agent

#### `agent_profile`：Agent 配置入口

Agent 配置入口

源码：[models.py](../src/agent_platform/modules/agents/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `owner_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所有者内部键 |
| `visibility` | `VARCHAR(16) COLLATE utf8mb4_bin` | 否 | — | — | `tenant` | `tenant` | 资源可见范围 |
| `name` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 资源显示名称 |
| `description` | `TEXT COLLATE utf8mb4_bin` | 否 | — | — | `''` | — | 资源说明 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 是否允许新使用 |
| `revision` | `INTEGER` | 否 | — | — | `1` | — | 修订号 |
| `active_revision` | `INTEGER` | 是 | — | — | — | — | 当前生效修订号 |
| `deleted_at` | `DATETIME(6)` | 是 | — | — | — | — | 软删除时间；UTC；为空表示未删除 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_agent_profile_uid`：`(uid)`。

逻辑引用：

- `owner_id` → `identity.id`。

二级索引：

- `ix_agent_profile_owner_id`（普通）：`(owner_id)`。
- `ix_agent_profile_tenant_id`（普通）：`(tenant_id)`。
- `uq_agent_profile_uid`（唯一）：`(uid)`。

#### `agent_profile_revision`：Agent 配置修订

Agent 配置修订

源码：[models.py](../src/agent_platform/modules/agents/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `profile_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | Agent配置内部键 |
| `revision` | `INTEGER` | 否 | — | — | — | — | 修订号 |
| `schema_version` | `INTEGER` | 否 | — | — | `4` | `4` | 正文格式版本号 |
| `config` | `JSON` | 否 | — | — | — | — | 不含秘密的固定配置正文 |
| `digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 规范化内容摘要 |
| `dependency_bindings` | `JSON` | 是 | — | — | — | — | 公开依赖标识及固定版本绑定 |
| `published` | `TINYINT(1)` | 否 | — | — | `False` | — | 该修订是否已发布 |
| `creator_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 修订创建者内部键 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_agent_profile_revision_profile_id`：`(profile_id, revision)`。

逻辑引用：

- `creator_id` → `identity.id`。
- `profile_id` → `agent_profile.id`。

二级索引：

- `ix_agent_profile_revision_creator_id`（普通）：`(creator_id)`。
- `uq_agent_profile_revision_profile_id`（唯一）：`(profile_id, revision)`。

#### `agent_asset`：模型/MCP/Skill 资产

模型/MCP/Skill 资产

源码：[models.py](../src/agent_platform/modules/agents/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `kind` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 资源或执行类型 |
| `name` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 资源显示名称 |
| `description` | `TEXT COLLATE utf8mb4_bin` | 否 | — | — | `''` | — | 资源说明 |
| `revision` | `INTEGER` | 否 | — | — | `1` | — | 修订号 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 是否允许新使用 |
| `encrypted_credential` | `TEXT COLLATE utf8mb4_bin` | 是 | — | — | — | — | 受控凭据密文 |
| `deleted_at` | `DATETIME(6)` | 是 | — | — | — | — | 软删除时间；UTC；为空表示未删除 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_agent_asset_uid`：`(uid)`。

逻辑引用：无。

二级索引：

- `ix_agent_asset_tenant_kind`（普通）：`(tenant_id, kind)`。
- `uq_agent_asset_uid`（唯一）：`(uid)`。

#### `agent_asset_revision`：资产不可变修订

资产不可变修订

源码：[models.py](../src/agent_platform/modules/agents/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `asset_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 资产内部键 |
| `revision` | `INTEGER` | 否 | — | — | — | — | 修订号 |
| `config` | `JSON` | 否 | — | — | — | — | 不含秘密的固定配置正文 |
| `digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 规范化内容摘要 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_agent_asset_revision_asset_id`：`(asset_id, revision)`。

逻辑引用：

- `asset_id` → `agent_asset.id`。

二级索引：

- `uq_agent_asset_revision_asset_id`（唯一）：`(asset_id, revision)`。

#### `agent_thread`：会话与清理状态

会话与清理状态

源码：[models.py](../src/agent_platform/modules/agents/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 操作者内部键 |
| `profile_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | Agent配置内部键 |
| `creation_key_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 会话创建幂等键摘要；旧调用为空 |
| `creation_input_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 原始创建请求摘要；不包含动态发布指针 |
| `title` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 会话标题 |
| `profile_revision` | `INTEGER` | 是 | — | — | — | — | 固定Agent修订号 |
| `policy_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 策略内部键 |
| `policy_context` | `JSON` | 是 | — | — | — | — | 固定策略公开上下文 |
| `active_run_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 当前占用运行内部键；由应用维护 |
| `checkpoint_generation` | `INTEGER` | 否 | — | — | `0` | `0` | 检查点隔离代次 |
| `purge_state` | `VARCHAR(16) COLLATE utf8mb4_bin` | 否 | — | — | `ACTIVE` | `ACTIVE` | 清理状态 |
| `purge_phase` | `VARCHAR(16) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 清理阶段 |
| `purge_cursor` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 内部清理续扫游标 |
| `purge_reason` | `TEXT COLLATE utf8mb4_bin` | 是 | — | — | — | — | 清理原因 |
| `purge_requested_at` | `DATETIME(6)` | 是 | — | — | — | — | 清理申请时间；UTC |
| `purge_completed_at` | `DATETIME(6)` | 是 | — | — | — | — | 清理完成时间；UTC |
| `purge_claim_token` | `VARCHAR(36) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 清理领取隔离令牌 |
| `purge_lease_until` | `DATETIME(6)` | 是 | — | — | — | — | 清理租约截止时间；UTC |
| `purge_error_code` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 清理错误码 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_agent_thread_creation_key`：`(tenant_id, actor_id, profile_id, creation_key_digest)`。
- `uq_agent_thread_uid`：`(uid)`。

逻辑引用：

- `actor_id` → `identity.id`。
- `policy_id` → `policy.id`。
- `profile_id` → `agent_profile.id`。

二级索引：

- `ix_agent_thread_actor_id`（普通）：`(actor_id)`。
- `ix_agent_thread_owner`（普通）：`(tenant_id, actor_id, created_at)`。
- `ix_agent_thread_policy_id`（普通）：`(policy_id)`。
- `ix_agent_thread_profile_id`（普通）：`(profile_id)`。
- `ix_agent_thread_purge_due`（普通）：`(purge_state, purge_lease_until)`。
- `uq_agent_thread_creation_key`（唯一）：`(tenant_id, actor_id, profile_id, creation_key_digest)`。
- `uq_agent_thread_uid`（唯一）：`(uid)`。

#### `agent_thread_purge_target`：冻结清理目标

冻结清理目标

源码：[models.py](../src/agent_platform/modules/agents/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `thread_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 会话内部键 |
| `kind` | `VARCHAR(16) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 资源或执行类型 |
| `target_key` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 冻结SDK清理目标标识 |

唯一约束：

- `uq_agent_thread_purge_target_thread_id`：`(thread_id, kind, target_key)`。

逻辑引用：

- `thread_id` → `agent_thread.id`。

二级索引：

- `uq_agent_thread_purge_target_thread_id`（唯一）：`(thread_id, kind, target_key)`。

#### `agent_run`：Agent 运行扩展

Agent 运行扩展

源码：[models.py](../src/agent_platform/modules/agents/models.py)。物理主键：`(run_id)`。

共享父 `run.id` 数字主键；对外身份复用父 `run.uid`。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `run_id` | `BIGINT UNSIGNED` | 否 | 是 | — | — | — | 运行内部键 |
| `thread_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 会话内部键 |
| `request_key` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 请求幂等键 |
| `input_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 输入内容摘要 |
| `profile_revision` | `INTEGER` | 否 | — | — | — | — | 固定Agent修订号 |
| `resume_payload` | `JSON` | 是 | — | — | — | — | 恢复输入载荷 |
| `event_sequence` | `INTEGER` | 否 | — | — | `0` | — | 运行内事件序号 |
| `writer_stopped` | `TINYINT(1)` | 否 | — | — | `True` | — | 已确认旧写入者停止 |
| `model_calls` | `INTEGER` | 否 | — | — | `0` | `0` | 已预留模型调用次数 |
| `tool_calls` | `INTEGER` | 否 | — | — | `0` | `0` | 已预留工具调用次数 |
| `tokens_reserved` | `INTEGER` | 否 | — | — | `0` | `0` | 累计预留令牌数 |
| `execution_seconds` | `DECIMAL(18, 6)` | 否 | — | — | `0` | `0.000000` | 累计执行耗时；秒 |
| `tool_catalog` | `JSON` | 是 | — | — | — | — | 固定可调用工具目录 |
| `budget_deadline` | `DATETIME(6)` | 是 | — | — | — | — | 预算截止时间；UTC |
| `worker_host` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 所属Worker主机 |
| `worker_pid` | `INTEGER` | 是 | — | — | — | — | 所属Worker进程号 |
| `worker_process_started_at` | `DATETIME(6)` | 是 | — | — | — | — | Worker进程创建时间；UTC |
| `worker_attempt` | `INTEGER` | 是 | — | — | — | — | 当前Worker尝试序号 |
| `worker_registered_at` | `DATETIME(6)` | 是 | — | — | — | — | Worker身份登记时间；UTC |
| `checkpoint_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 包含隔离代次的SDK线程键；不是检查点版本号 |
| `recovery_requested` | `TINYINT(1)` | 否 | — | — | `False` | `0` | 是否请求恢复 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_agent_run_thread_id`：`(thread_id, request_key)`。

逻辑引用：

- `run_id` → `run.id`。
- `thread_id` → `agent_thread.id`。

二级索引：

- `ix_agent_run_thread_id`（普通）：`(thread_id)`。
- `uq_agent_run_thread_id`（唯一）：`(thread_id, request_key)`。

#### `agent_message`：页面持久消息

页面持久消息

源码：[models.py](../src/agent_platform/modules/agents/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `thread_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 会话内部键 |
| `run_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 运行内部键 |
| `role` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 消息角色 |
| `content` | `TEXT COLLATE utf8mb4_bin` | 否 | — | — | — | — | 内容正文 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_agent_message_uid`：`(uid)`。

逻辑引用：

- `run_id` → `run.id`。
- `thread_id` → `agent_thread.id`。

二级索引：

- `ix_agent_message_run_id`（普通）：`(run_id)`。
- `ix_agent_message_thread_created`（普通）：`(thread_id, created_at)`。
- `ix_agent_message_thread_id`（普通）：`(thread_id, id)`。
- `uq_agent_message_uid`（唯一）：`(uid)`。

#### `agent_event`：持久 SSE 事件

持久 SSE 事件

源码：[models.py](../src/agent_platform/modules/agents/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `run_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 运行内部键 |
| `sequence` | `INTEGER` | 否 | — | — | — | — | 父运行内事件序号 |
| `type` | `VARCHAR(40) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 事件类型 |
| `payload` | `JSON` | 否 | — | — | — | — | 固定业务载荷 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_agent_event_run_id`：`(run_id, sequence)`。

逻辑引用：

- `run_id` → `run.id`。

二级索引：

- `uq_agent_event_run_id`（唯一）：`(run_id, sequence)`。

#### `agent_tool_receipt`：工具幂等回执

工具幂等回执

源码：[models.py](../src/agent_platform/modules/agents/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `run_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 运行内部键 |
| `tool_call_id` | `VARCHAR(160) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 运行内工具调用标识 |
| `input_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 输入内容摘要 |
| `result` | `JSON` | 否 | — | — | — | — | 固定结果正文 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_agent_tool_receipt_run_id`：`(run_id, tool_call_id)`。

逻辑引用：

- `run_id` → `run.id`。

二级索引：

- `uq_agent_tool_receipt_run_id`（唯一）：`(run_id, tool_call_id)`。

#### `agent_model_request_usage`：物理模型请求用量

物理模型请求用量

源码：[usage_models.py](../src/agent_platform/modules/agents/usage_models.py)。物理主键：`(id)`。

用量按内部运行键和调用序号唯一记账，公开查询通过父 `run.uid` 定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `run_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 运行内部键 |
| `call_index` | `INTEGER` | 否 | — | — | — | — | 运行内模型请求序号 |
| `reserved_tokens` | `BIGINT` | 否 | — | — | — | — | 本次预留令牌数 |
| `reported_input_tokens` | `BIGINT` | 是 | — | — | — | — | 供应商报告的输入令牌数 |
| `reported_output_tokens` | `BIGINT` | 是 | — | — | — | — | 供应商报告的输出令牌数 |
| `reported_total_tokens` | `BIGINT` | 是 | — | — | — | — | 供应商报告的总令牌数 |
| `settled` | `TINYINT(1)` | 否 | — | — | `False` | — | 用量预留是否已结算 |
| `outcome` | `VARCHAR(16) COLLATE utf8mb4_bin` | 否 | — | — | `RESERVED` | — | 观测结果状态 |
| `started_at` | `DATETIME(6)` | 否 | — | — | — | — | 开始时间；UTC |
| `finished_at` | `DATETIME(6)` | 是 | — | — | — | — | 结束时间；UTC |

唯一约束：

- `uniq_agent_model_request_call`：`(run_id, call_index)`。

逻辑引用：

- `run_id` → `run.id`。

二级索引：

- `uniq_agent_model_request_call`（唯一）：`(run_id, call_index)`。

### 8.6 计划

#### `schedule`：计划定义及游标

计划定义及游标

源码：[models.py](../src/agent_platform/modules/schedules/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `name` | `VARCHAR(160) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 资源显示名称 |
| `definition` | `JSON` | 否 | — | — | — | — | 计划定义与业务预算 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 是否允许新使用 |
| `revision` | `INTEGER` | 否 | — | — | `1` | — | 修订号 |
| `service_identity_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 后台服务身份内部键 |
| `next_run_at` | `DATETIME(6)` | 否 | — | — | — | — | 下次计划时间；UTC |
| `effective_at` | `DATETIME(6)` | 否 | — | — | — | — | 当前计划开始生效时间；UTC |
| `active_run_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 当前占用运行内部键；由应用维护 |
| `scan_cursor` | `JSON` | 是 | — | — | — | — | 已提交的扫描续作游标 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_schedule_uid`：`(uid)`。

逻辑引用：

- `service_identity_id` → `identity.id`。

二级索引：

- `ix_schedule_due`（普通）：`(enabled, next_run_at)`。
- `ix_schedule_service_identity_id`（普通）：`(service_identity_id)`。
- `ix_schedule_tenant`（普通）：`(tenant_id, created_at)`。
- `uq_schedule_uid`（唯一）：`(uid)`。

#### `schedule_trigger`：逻辑触发事实

逻辑触发事实

源码：[models.py](../src/agent_platform/modules/schedules/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `schedule_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 计划内部键 |
| `revision` | `INTEGER` | 否 | — | — | — | — | 修订号 |
| `trigger_key` | `VARCHAR(160) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 计划触发幂等键 |
| `input_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 输入内容摘要 |
| `scheduled_for` | `DATETIME(6)` | 是 | — | — | — | — | 计划触发时间；UTC |
| `window_start` | `DATETIME(6)` | 否 | — | — | — | — | 扫描窗口开始时间；UTC |
| `window_end` | `DATETIME(6)` | 否 | — | — | — | — | 扫描窗口结束时间；UTC |
| `status` | `VARCHAR(32) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 业务状态 |
| `run_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 运行内部键 |
| `details` | `JSON` | 否 | — | — | `dict()` | — | 脱敏详细事实 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_schedule_trigger_key`：`(schedule_id, trigger_key)`。
- `uq_schedule_trigger_time`：`(schedule_id, scheduled_for)`。
- `uq_schedule_trigger_uid`：`(uid)`。

逻辑引用：

- `run_id` → `run.id`。
- `schedule_id` → `schedule.id`。

二级索引：

- `ix_schedule_trigger_run_id`（普通）：`(run_id)`。
- `ix_trigger_history`（普通）：`(schedule_id, created_at)`。
- `uq_schedule_trigger_key`（唯一）：`(schedule_id, trigger_key)`。
- `uq_schedule_trigger_time`（唯一）：`(schedule_id, scheduled_for)`。
- `uq_schedule_trigger_uid`（唯一）：`(uid)`。

### 8.7 名单

#### `risk_list`：名单定义

名单定义

源码：[models.py](../src/agent_platform/modules/lists/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `code` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 租户内唯一的名单业务编码 |
| `name` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 资源显示名称 |
| `kind` | `VARCHAR(16) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 资源或执行类型 |
| `description` | `VARCHAR(2000) COLLATE utf8mb4_bin` | 否 | — | — | `''` | — | 资源说明 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 是否允许新使用 |
| `revision` | `INTEGER` | 否 | — | — | `1` | — | 修订号 |
| `data_revision` | `INTEGER` | 否 | — | — | `1` | — | 名单数据修订号 |
| `fields` | `JSON` | 否 | — | — | — | — | 公开字段定义 |
| `match_fields` | `JSON` | 否 | — | — | — | — | 联合匹配字段定义 |
| `contract_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 固定契约摘要 |
| `created_by` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 创建者内部键 |
| `updated_by` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 更新者内部键 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |
| `updated_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 更新时间；UTC |
| `deleted_at` | `DATETIME(6)` | 是 | — | — | — | — | 软删除时间；UTC；为空表示未删除 |

唯一约束：

- `uq_risk_list_tenant_code`：`(tenant_id, code)`。
- `uq_risk_list_uid`：`(uid)`。

逻辑引用：

- `created_by` → `identity.id`。
- `updated_by` → `identity.id`。

二级索引：

- `ix_risk_list_created_by`（普通）：`(created_by)`。
- `ix_risk_list_tenant_page`（普通）：`(tenant_id, deleted_at, created_at, id)`。
- `ix_risk_list_updated_by`（普通）：`(updated_by)`。
- `uq_risk_list_tenant_code`（唯一）：`(tenant_id, code)`。
- `uq_risk_list_uid`（唯一）：`(uid)`。

#### `risk_list_revision`：名单定义历史

名单定义历史

源码：[models.py](../src/agent_platform/modules/lists/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `list_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属名单内部键 |
| `revision` | `INTEGER` | 否 | — | — | — | — | 修订号 |
| `definition` | `JSON` | 否 | — | — | — | — | 固定名单定义 |
| `created_by` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 创建者内部键 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_risk_list_revision_identity`：`(tenant_id, list_id, revision)`。

逻辑引用：

- `created_by` → `identity.id`。
- `list_id` → `risk_list.id`。

二级索引：

- `ix_risk_list_revision_created_by`（普通）：`(created_by)`。
- `ix_risk_list_revision_list_id`（普通）：`(list_id)`。
- `uq_risk_list_revision_identity`（唯一）：`(tenant_id, list_id, revision)`。

#### `risk_list_entry`：名单成员

名单成员

源码：[models.py](../src/agent_platform/modules/lists/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `list_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属名单内部键 |
| `values` | `JSON` | 否 | — | — | — | — | 规范化名单成员字段值 |
| `match_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 规范化联合键摘要 |
| `active_match_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 活动成员匹配摘要；软删除后为空 |
| `revision` | `INTEGER` | 否 | — | — | `1` | — | 修订号 |
| `reason` | `VARCHAR(2000) COLLATE utf8mb4_bin` | 否 | — | — | `''` | — | 人工操作原因 |
| `source` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | `''` | — | 固定来源事实 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 是否允许新使用 |
| `expires_at` | `DATETIME(6)` | 是 | — | — | — | — | 失效时间；UTC |
| `created_by` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 创建者内部键 |
| `updated_by` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 更新者内部键 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |
| `updated_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 更新时间；UTC |
| `deleted_at` | `DATETIME(6)` | 是 | — | — | — | — | 软删除时间；UTC；为空表示未删除 |

唯一约束：

- `uq_risk_list_entry_active_key`：`(tenant_id, list_id, active_match_digest)`。
- `uq_risk_list_entry_uid`：`(uid)`。

逻辑引用：

- `created_by` → `identity.id`。
- `list_id` → `risk_list.id`。
- `updated_by` → `identity.id`。

二级索引：

- `ix_risk_list_entry_created_by`（普通）：`(created_by)`。
- `ix_risk_list_entry_list_id`（普通）：`(list_id)`。
- `ix_risk_list_entry_page`（普通）：`(tenant_id, list_id, deleted_at, created_at, id)`。
- `ix_risk_list_entry_updated_by`（普通）：`(updated_by)`。
- `uq_risk_list_entry_active_key`（唯一）：`(tenant_id, list_id, active_match_digest)`。
- `uq_risk_list_entry_uid`（唯一）：`(uid)`。

### 8.8 Kafka

#### `kafka_topic_subscription`：稳定 Topic 订阅

稳定 Topic 订阅

源码：[models.py](../src/agent_platform/modules/kafka_triggers/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `connection_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 连接内部键 |
| `connection_revision` | `INTEGER` | 否 | — | — | — | — | 固定连接修订号 |
| `topic` | `VARCHAR(200) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin` | 否 | — | — | — | — | 外部Topic名称；区分大小写 |
| `source_id` | `VARCHAR(80) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 跨入口公开来源标识 |
| `consumer_group` | `VARCHAR(200) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 外部消费者组标识 |
| `initial_position` | `VARCHAR(16) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 首次消费起点模式 |
| `partition_offsets` | `JSON` | 否 | — | — | `dict()` | — | 固定分区消费起点集合 |
| `service_identity_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 后台服务身份内部键 |
| `revision` | `INTEGER` | 否 | — | — | `1` | — | 修订号 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_kafka_subscription_source`：`(tenant_id, connection_id, topic)`。
- `uq_kafka_topic_subscription_consumer_group`：`(consumer_group)`。
- `uq_kafka_topic_subscription_source_id`：`(source_id)`。
- `uq_kafka_topic_subscription_uid`：`(uid)`。

逻辑引用：

- `connection_id` → `data_connection.id`。
- `service_identity_id` → `identity.id`。

二级索引：

- `ix_kafka_subscription_tenant`（普通）：`(tenant_id, id)`。
- `ix_kafka_topic_subscription_connection_id`（普通）：`(connection_id)`。
- `ix_kafka_topic_subscription_service_identity_id`（普通）：`(service_identity_id)`。
- `uq_kafka_subscription_source`（唯一）：`(tenant_id, connection_id, topic)`。
- `uq_kafka_topic_subscription_consumer_group`（唯一）：`(consumer_group)`。
- `uq_kafka_topic_subscription_source_id`（唯一）：`(source_id)`。
- `uq_kafka_topic_subscription_uid`（唯一）：`(uid)`。

#### `kafka_trigger`：逐策略触发器

逐策略触发器

源码：[models.py](../src/agent_platform/modules/kafka_triggers/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `name` | `VARCHAR(160) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 资源显示名称 |
| `subscription_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | Topic订阅内部键 |
| `policy_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 策略内部键 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 是否允许新使用 |
| `revision` | `INTEGER` | 否 | — | — | `1` | — | 修订号 |
| `service_identity_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 后台服务身份内部键 |
| `message_schema` | `JSON` | 是 | — | — | — | — | 消息正文结构；null沿用标准消息协议 |
| `routing_rule` | `JSON` | 是 | — | — | — | — | 消息字段路由条件；null匹配全部 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_kafka_trigger_policy`：`(subscription_id, policy_id)`。
- `uq_kafka_trigger_uid`：`(uid)`。

逻辑引用：

- `policy_id` → `policy.id`。
- `service_identity_id` → `identity.id`。
- `subscription_id` → `kafka_topic_subscription.id`。

二级索引：

- `ix_kafka_trigger_policy_id`（普通）：`(policy_id)`。
- `ix_kafka_trigger_service_identity_id`（普通）：`(service_identity_id)`。
- `ix_kafka_trigger_subscription`（普通）：`(subscription_id, enabled, id)`。
- `ix_kafka_trigger_tenant`（普通）：`(tenant_id, created_at, id)`。
- `uq_kafka_trigger_policy`（唯一）：`(subscription_id, policy_id)`。
- `uq_kafka_trigger_uid`（唯一）：`(uid)`。

#### `kafka_trigger_revision`：触发器历史

触发器历史

源码：[models.py](../src/agent_platform/modules/kafka_triggers/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `trigger_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 消息触发器内部键 |
| `revision` | `INTEGER` | 否 | — | — | — | — | 修订号 |
| `definition` | `JSON` | 否 | — | — | — | — | 触发器公开配置快照 |
| `content_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 规范化内容摘要 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_kafka_trigger_revision`：`(trigger_id, revision)`。

逻辑引用：

- `trigger_id` → `kafka_trigger.id`。

二级索引：

- `uq_kafka_trigger_revision`（唯一）：`(trigger_id, revision)`。

#### `kafka_inbox`：物理消息原文台账

物理消息原文台账

源码：[models.py](../src/agent_platform/adapters/kafka/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 操作者内部键 |
| `source_id` | `VARCHAR(80) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 跨入口公开来源标识 |
| `subscription_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | Topic订阅内部键 |
| `routing_mode` | `VARCHAR(16) COLLATE utf8mb4_bin` | 否 | — | — | `LEGACY` | `LEGACY` | 消息路由模式 |
| `topic` | `VARCHAR(200) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 外部Topic名称；区分大小写 |
| `partition` | `INTEGER` | 否 | — | — | — | — | 消息分区编号 |
| `offset` | `BIGINT` | 否 | — | — | — | — | 消息分区内偏移量 |
| `payload_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 载荷内容摘要 |
| `status` | `VARCHAR(24) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 业务状态 |
| `run_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 运行内部键 |
| `error_code` | `VARCHAR(80) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 机器错误码 |
| `record_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 物理消息内容摘要 |
| `raw_value` | `LONGBLOB` | 是 | — | — | — | — | 原始消息值字节 |
| `raw_key` | `LONGBLOB` | 是 | — | — | — | — | 原始消息键字节 |
| `raw_headers` | `JSON` | 是 | — | — | — | — | 原始消息头 |
| `value_is_null` | `TINYINT(1)` | 是 | — | — | — | — | 原始消息值是否为墓碑 |
| `payload_size` | `BIGINT` | 是 | — | — | — | — | 消息原文大小；字节 |
| `metadata_size` | `BIGINT` | 是 | — | — | — | — | 消息元数据大小；字节 |
| `storage_status` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | `UNAVAILABLE` | `UNAVAILABLE` | 原文持久化状态 |
| `broker_timestamp` | `BIGINT` | 是 | — | — | — | — | 消息代理时间；UTC |
| `scenario` | `VARCHAR(120) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 业务场景标识 |
| `policy_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 策略内部键 |
| `allowed_scenarios` | `JSON` | 是 | — | — | — | — | 允许的策略场景集合 |
| `message_max_bytes` | `INTEGER` | 是 | — | — | — | — | 消息正文大小上限；字节 |
| `submit_attempts` | `INTEGER` | 否 | — | — | `0` | `0` | 提交尝试次数 |
| `next_attempt_at` | `DATETIME(6)` | 是 | — | — | — | — | 下次尝试时间；UTC |
| `updated_at` | `DATETIME(6)` | 是 | — | — | — | — | 更新时间；UTC |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_kafka_inbox_tenant_id`：`(tenant_id, source_id, topic, partition, offset)`。
- `uq_kafka_inbox_uid`：`(uid)`。

逻辑引用：

- `actor_id` → `identity.id`。
- `subscription_id` → `kafka_topic_subscription.id`。

二级索引：

- `ix_kafka_inbox_actor_id`（普通）：`(actor_id)`。
- `ix_kafka_inbox_run`（普通）：`(run_id)`。
- `ix_kafka_inbox_subscription_id`（普通）：`(subscription_id)`。
- `ix_kafka_inbox_tenant_policy`（普通）：`(tenant_id, policy_id, created_at, id)`。
- `ix_kafka_inbox_tenant_state`（普通）：`(tenant_id, status, created_at, id)`。
- `uq_kafka_inbox_tenant_id`（唯一）：`(tenant_id, source_id, topic, partition, offset)`。
- `uq_kafka_inbox_uid`（唯一）：`(uid)`。

#### `kafka_message_route`：逐策略处理分支

逐策略处理分支

源码：[models.py](../src/agent_platform/modules/kafka_triggers/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `message_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 物理消息内部键 |
| `trigger_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 消息触发器内部键 |
| `trigger_name` | `VARCHAR(160) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 固定触发器名称 |
| `trigger_revision` | `INTEGER` | 否 | — | — | — | — | 固定触发器修订号 |
| `policy_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 策略内部键 |
| `scenario` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 业务场景标识 |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 操作者内部键 |
| `status` | `VARCHAR(24) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 业务状态 |
| `run_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 运行内部键 |
| `error_code` | `VARCHAR(80) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 机器错误码 |
| `submit_attempts` | `INTEGER` | 否 | — | — | `0` | — | 提交尝试次数 |
| `next_attempt_at` | `DATETIME(6)` | 是 | — | — | — | — | 下次尝试时间；UTC |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |
| `updated_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 更新时间；UTC |

唯一约束：

- `uq_kafka_message_route`：`(message_id, trigger_id)`。
- `uq_kafka_message_route_uid`：`(uid)`。

逻辑引用：

- `actor_id` → `identity.id`。
- `message_id` → `kafka_inbox.id`。
- `policy_id` → `policy.id`。
- `run_id` → `run.id`。
- `trigger_id` → `kafka_trigger.id`。

二级索引：

- `ix_kafka_message_route_actor_id`（普通）：`(actor_id)`。
- `ix_kafka_message_route_policy_id`（普通）：`(policy_id)`。
- `ix_kafka_message_route_run_id`（普通）：`(run_id)`。
- `ix_kafka_message_route_trigger_id`（普通）：`(trigger_id)`。
- `ix_kafka_route_due`（普通）：`(status, next_attempt_at, id)`。
- `ix_kafka_route_policy`（普通）：`(tenant_id, policy_id, status, created_at)`。
- `ix_kafka_route_run`（普通）：`(tenant_id, run_id)`。
- `ix_kafka_route_trigger`（普通）：`(tenant_id, trigger_id, message_id)`。
- `uq_kafka_message_route`（唯一）：`(message_id, trigger_id)`。
- `uq_kafka_message_route_uid`（唯一）：`(uid)`。

#### `kafka_route_attempt`：分支接受尝试

分支接受尝试

源码：[models.py](../src/agent_platform/modules/kafka_triggers/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `message_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 物理消息内部键 |
| `route_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 消息策略分支内部键 |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 操作者内部键 |
| `attempt` | `INTEGER` | 否 | — | — | — | — | 执行尝试序号 |
| `status` | `VARCHAR(24) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 业务状态 |
| `error_code` | `VARCHAR(80) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 机器错误码 |
| `input_evidence` | `JSON` | 是 | — | — | — | — | 当次接受的版本摘要及安全字段诊断；仅data.read可见 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_kafka_route_attempt`：`(route_id, attempt)`。
- `uq_kafka_route_attempt_uid`：`(uid)`。

逻辑引用：

- `actor_id` → `identity.id`。
- `message_id` → `kafka_inbox.id`。
- `route_id` → `kafka_message_route.id`。

二级索引：

- `ix_kafka_route_attempt_actor_id`（普通）：`(actor_id)`。
- `ix_kafka_route_attempt_message_id`（普通）：`(message_id)`。
- `uq_kafka_route_attempt`（唯一）：`(route_id, attempt)`。
- `uq_kafka_route_attempt_uid`（唯一）：`(uid)`。

#### `kafka_message_operation`：人工恢复与运行关联

人工恢复与运行关联

源码：[models.py](../src/agent_platform/adapters/kafka/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `message_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 物理消息内部键 |
| `route_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 消息策略分支内部键 |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 操作者内部键 |
| `idempotency_key` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 请求幂等键 |
| `command_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 命令摘要 |
| `action` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 操作类型 |
| `status` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 业务状态 |
| `run_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 运行内部键 |
| `source_run_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 来源运行内部键 |
| `version_mode` | `VARCHAR(20) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 版本选择模式 |
| `error_code` | `VARCHAR(80) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 机器错误码 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_kafka_message_operation_message_id`：`(message_id, actor_id, idempotency_key)`。
- `uq_kafka_message_operation_uid`：`(uid)`。

逻辑引用：

- `actor_id` → `identity.id`。
- `message_id` → `kafka_inbox.id`。
- `route_id` → `kafka_message_route.id`。
- `run_id` → `run.id`。
- `source_run_id` → `run.id`。

二级索引：

- `ix_kafka_message_operation_actor_id`（普通）：`(actor_id)`。
- `ix_kafka_message_operation_message`（普通）：`(message_id, created_at, id)`。
- `ix_kafka_message_operation_route_id`（普通）：`(route_id)`。
- `ix_kafka_message_operation_run`（普通）：`(run_id)`。
- `ix_kafka_message_operation_source_run_id`（普通）：`(source_run_id)`。
- `uq_kafka_message_operation_message_id`（唯一）：`(message_id, actor_id, idempotency_key)`。
- `uq_kafka_message_operation_uid`（唯一）：`(uid)`。

#### `kafka_message_attempt`：单策略记录接受尝试

单策略记录接受尝试

源码：[models.py](../src/agent_platform/adapters/kafka/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `message_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 物理消息内部键 |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 操作者内部键 |
| `attempt` | `INTEGER` | 否 | — | — | — | — | 执行尝试序号 |
| `status` | `VARCHAR(24) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 业务状态 |
| `error_code` | `VARCHAR(80) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 机器错误码 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_kafka_message_attempt_message_id`：`(message_id, attempt)`。
- `uq_kafka_message_attempt_uid`：`(uid)`。

逻辑引用：

- `actor_id` → `identity.id`。
- `message_id` → `kafka_inbox.id`。

二级索引：

- `ix_kafka_message_attempt_actor_id`（普通）：`(actor_id)`。
- `uq_kafka_message_attempt_message_id`（唯一）：`(message_id, attempt)`。
- `uq_kafka_message_attempt_uid`（唯一）：`(uid)`。

#### `kafka_outbox`：Kafka outbox 结果输出

Kafka outbox 结果输出

源码：[models.py](../src/agent_platform/adapters/kafka/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `destination_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 输出目标公开标识 |
| `run_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 运行内部键 |
| `event_id` | `VARCHAR(80) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 稳定外部事件标识 |
| `topic` | `VARCHAR(200) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 外部Topic名称；区分大小写 |
| `payload` | `JSON` | 否 | — | — | — | — | 固定业务载荷 |
| `status` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | `PENDING` | — | 业务状态 |
| `token` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 尝试隔离令牌 |
| `attempt` | `INTEGER` | 否 | — | — | `0` | — | 执行尝试序号 |
| `lease_until` | `DATETIME(6)` | 是 | — | — | — | — | 当前租约截止时间；UTC |
| `sent_at` | `DATETIME(6)` | 是 | — | — | — | — | 外部发送确认时间；UTC |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_kafka_outbox_tenant_id`：`(tenant_id, destination_id, run_id)`。

逻辑引用：

- `run_id` → `run.id`。

二级索引：

- `ix_kafka_outbox_delivery`（普通）：`(destination_id, status, lease_until)`。
- `ix_kafka_outbox_run_id`（普通）：`(run_id)`。
- `uq_kafka_outbox_tenant_id`（唯一）：`(tenant_id, destination_id, run_id)`。

### 8.9 新结果投递

#### `result_delivery`：新结果投递意图

新结果投递意图

源码：[models.py](../src/agent_platform/modules/deliveries/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `run_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 运行内部键 |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 操作者内部键 |
| `policy_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 策略内部键 |
| `policy_version` | `INTEGER` | 是 | — | — | — | — | 固定策略版本号 |
| `output_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 策略内输出标识 |
| `kind` | `VARCHAR(16) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 资源或执行类型 |
| `event_id` | `VARCHAR(80) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 稳定外部事件标识 |
| `target` | `JSON` | 否 | — | — | — | — | 固定输出配置与连接快照 |
| `payload` | `JSON` | 否 | — | — | — | — | 固定业务载荷 |
| `redis_command` | `JSON` | 是 | — | — | — | — | 固定Redis命令 |
| `payload_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 载荷内容摘要 |
| `status` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | `PENDING` | — | 业务状态 |
| `attempt` | `INTEGER` | 否 | — | — | `0` | — | 执行尝试序号 |
| `max_attempts` | `INTEGER` | 否 | — | — | — | — | 最大尝试次数 |
| `token` | `VARCHAR(64) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 尝试隔离令牌 |
| `lease_until` | `DATETIME(6)` | 是 | — | — | — | — | 当前租约截止时间；UTC |
| `next_attempt_at` | `DATETIME(6)` | 否 | — | — | — | — | 下次尝试时间；UTC |
| `deadline` | `DATETIME(6)` | 否 | — | — | — | — | 执行截止时间；UTC |
| `expires_at` | `DATETIME(6)` | 是 | — | — | — | — | 失效时间；UTC |
| `error_code` | `VARCHAR(80) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 机器错误码 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |
| `sent_at` | `DATETIME(6)` | 是 | — | — | — | — | 外部发送确认时间；UTC |

唯一约束：

- `uq_result_delivery_tenant_id`：`(tenant_id, run_id, output_id)`。
- `uq_result_delivery_uid`：`(uid)`。

逻辑引用：

- `actor_id` → `identity.id`。
- `policy_id` → `policy.id`。
- `run_id` → `run.id`。

二级索引：

- `ix_result_delivery_actor_id`（普通）：`(actor_id)`。
- `ix_result_delivery_due`（普通）：`(status, next_attempt_at, lease_until)`。
- `ix_result_delivery_policy`（普通）：`(tenant_id, policy_id, created_at)`。
- `ix_result_delivery_policy_id`（普通）：`(policy_id)`。
- `ix_result_delivery_run`（普通）：`(tenant_id, run_id)`。
- `ix_result_delivery_run_id`（普通）：`(run_id)`。
- `uq_result_delivery_tenant_id`（唯一）：`(tenant_id, run_id, output_id)`。
- `uq_result_delivery_uid`（唯一）：`(uid)`。

#### `result_delivery_attempt`：投递尝试

投递尝试

源码：[models.py](../src/agent_platform/modules/deliveries/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `delivery_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 投递意图内部键 |
| `attempt` | `INTEGER` | 否 | — | — | — | — | 执行尝试序号 |
| `status` | `VARCHAR(20) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 业务状态 |
| `started_at` | `DATETIME(6)` | 否 | — | — | — | — | 开始时间；UTC |
| `ended_at` | `DATETIME(6)` | 是 | — | — | — | — | 结束时间；UTC |
| `error_code` | `VARCHAR(80) COLLATE utf8mb4_bin` | 是 | — | — | — | — | 机器错误码 |
| `receipt` | `JSON` | 是 | — | — | — | — | 固定外部确认回执 |

唯一约束：

- `uq_result_delivery_attempt_delivery_id`：`(delivery_id, attempt)`。
- `uq_result_delivery_attempt_uid`：`(uid)`。

逻辑引用：

- `delivery_id` → `result_delivery.id`。

二级索引：

- `ix_result_delivery_attempt_delivery_id`（普通）：`(delivery_id)`。
- `uq_result_delivery_attempt_delivery_id`（唯一）：`(delivery_id, attempt)`。
- `uq_result_delivery_attempt_uid`（唯一）：`(uid)`。

#### `result_delivery_retry`：人工补投幂等回执

人工补投幂等回执

源码：[models.py](../src/agent_platform/modules/deliveries/models.py)。物理主键：`(id)`。

本表数字行键仅供内部使用；公开身份由父资源 UUID 与版本/序号等业务键定位。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 操作者内部键 |
| `delivery_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 投递意图内部键 |
| `idempotency_key` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 请求幂等键 |
| `request_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 规范化请求摘要 |
| `response` | `JSON` | 否 | — | — | — | — | 固定公开响应 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |

唯一约束：

- `uq_result_delivery_retry_tenant_id`：`(tenant_id, actor_id, idempotency_key)`。

逻辑引用：

- `actor_id` → `identity.id`。
- `delivery_id` → `result_delivery.id`。

二级索引：

- `ix_result_delivery_retry_actor_id`（普通）：`(actor_id)`。
- `ix_result_delivery_retry_delivery_id`（普通）：`(delivery_id)`。
- `uq_result_delivery_retry_tenant_id`（唯一）：`(tenant_id, actor_id, idempotency_key)`。

### 8.10 同库 MySQL 结果

#### `risk_policy_result`：同库 MySQL 结果

同库 MySQL 结果

源码：[target_model.py](../src/agent_platform/adapters/delivery/target_model.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 稳定公开资源UUID；不作为内部关联键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `event_id` | `VARCHAR(80) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 稳定外部事件标识 |
| `run_id` | `BINARY(16)` | 否 | — | — | — | — | 平台运行公开UUID；结果事件公开标识 |
| `policy_id` | `BINARY(16)` | 是 | — | — | — | — | 平台策略公开UUID；结果事件公开标识 |
| `policy_version` | `INTEGER` | 是 | — | — | — | — | 固定策略版本号 |
| `request_id` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 请求幂等标识；不等同业务编号 |
| `execution_status` | `VARCHAR(24) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 执行状态 |
| `payload` | `JSON` | 否 | — | — | — | — | 固定业务载荷 |
| `payload_digest` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 载荷内容摘要 |
| `completed_at` | `DATETIME(6)` | 否 | — | — | — | — | 完成时间；UTC |

唯一约束：

- `uq_risk_policy_result_event`：`(tenant_id, event_id)`。
- `uq_risk_policy_result_uid`：`(uid)`。

逻辑引用：无。

二级索引：

- `uq_risk_policy_result_event`（唯一）：`(tenant_id, event_id)`。
- `uq_risk_policy_result_uid`（唯一）：`(uid)`。

### 8.11 外部应用与固定运行授权

#### `application`：外部应用与独占服务主体

外部应用配置

源码：[models.py](../src/agent_platform/modules/applications/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 应用稳定公开UUID |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `name` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 应用显示名称 |
| `description` | `VARCHAR(1000) COLLATE utf8mb4_bin` | 否 | — | — | `''` | — | 应用职责说明 |
| `service_identity_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 独占service主体内部键 |
| `owner_identity_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 人工负责人内部键 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 是否允许当前请求与新外部动作 |
| `revision` | `INT` | 否 | — | — | `1` | — | 管理CAS修订 |
| `authz_revision` | `INT` | 否 | — | — | `1` | — | scope和资源授权修订；旧JWT失效 |
| `scopes` | `JSON` | 否 | — | — | `list()` | — | 允许的有限scope集合 |
| `budgets` | `JSON` | 否 | — | — | — | — | 类型化跨进程预算 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |
| `last_used_at` | `DATETIME(6)` | 是 | — | — | — | — | 最近调用时间；UTC |

唯一约束：

- `uq_application_service_identity_id`：`(service_identity_id)`。
- `uq_application_uid`：`(uid)`。

逻辑引用：

- `owner_identity_id` → `identity.id`。
- `service_identity_id` → `identity.id`。

二级索引：

- `ix_application_owner_identity_id`（普通）：`(owner_identity_id)`。
- `ix_application_tenant_created`（普通）：`(tenant_id, created_at, id)`。
- `uq_application_service_identity_id`（唯一）：`(service_identity_id)`。
- `uq_application_uid`（唯一）：`(uid)`。

#### `application_credential`：应用凭据元数据

应用凭据元数据

源码：[models.py](../src/agent_platform/modules/applications/models.py)。物理主键：`(id)`。

`id` 是数据库内部数字键；对外 `id` 使用 `uid` 的 UUID 字符串，内部关联不使用公开 UUID。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 凭据公开UUID |
| `application_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属应用内部键 |
| `api_key_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 唯一秘密摘要所在ApiKey内部键 |
| `name` | `VARCHAR(120) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 凭据用途名称 |
| `fingerprint` | `VARCHAR(16) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 非秘密指纹用于核验 |
| `enabled` | `TINYINT(1)` | 否 | — | — | `True` | — | 凭据是否允许新的开放请求 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 创建时间；UTC |
| `expires_at` | `DATETIME(6)` | 是 | — | — | — | — | 当前凭据截止；空表示长期有效 |
| `legacy_expires_at` | `DATETIME(6)` | 是 | — | — | — | — | 简化前的到期时间，仅作历史保留 |
| `revoked_at` | `DATETIME(6)` | 是 | — | — | — | — | 撤销时间；UTC |
| `last_used_at` | `DATETIME(6)` | 是 | — | — | — | — | 最近调用时间；UTC |

唯一约束：

- `uq_application_credential_api_key_id`：`(api_key_id)`。
- `uq_application_credential_uid`：`(uid)`。

逻辑引用：

- `api_key_id` → `api_key.id`。
- `application_id` → `application.id`。

二级索引：

- `ix_application_credential_application`（普通）：`(application_id, expires_at)`。
- `uq_application_credential_api_key_id`（唯一）：`(api_key_id)`。
- `uq_application_credential_uid`（唯一）：`(uid)`。

#### `application_policy_grant`：具体策略及结果字段授权

具体策略及结果字段授权

源码：[models.py](../src/agent_platform/modules/applications/models.py)。物理主键：`(id)`。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部物理行键 |
| `application_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 应用内部键 |
| `policy_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 策略内部键 |
| `can_execute` | `TINYINT(1)` | 否 | — | — | `False` | — | 是否可接受执行 |
| `can_read` | `TINYINT(1)` | 否 | — | — | `False` | — | 是否可读本应用运行 |
| `allowed_output_paths` | `JSON` | 否 | — | — | `list()` | — | 有界JSON Pointer叶子路径 |

唯一约束：

- `uniq_application_policy_grant`：`(application_id, policy_id)`。

逻辑引用：

- `application_id` → `application.id`。
- `policy_id` → `policy.id`。

二级索引：

- `ix_application_policy_grant_policy_id`（普通）：`(policy_id)`。
- `uniq_application_policy_grant`（唯一）：`(application_id, policy_id)`。

#### `run_access_context`：运行固定授权上限

运行固定授权上限

源码：[models.py](../src/agent_platform/modules/applications/models.py)。物理主键：`(run_id)`。

`run_id` 共享父运行内部数字主键；公开访问先解析 `run.uid`，不增加第二套运行身份或状态。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `run_id` | `BIGINT UNSIGNED` | 否 | 是 | — | — | — | 共享Run内部主键 |
| `tenant_id` | `VARCHAR(64) COLLATE utf8mb4_bin` | 否 | — | — | — | — | 可信租户命名空间 |
| `application_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 接受应用内部键 |
| `credential_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 签发来源；普通轮换不取消既有运行 |
| `policy_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 接受时固定目标策略内部键 |
| `authz_revision` | `INT` | 否 | — | — | — | — | 接受时授权修订，仅用于追溯 |
| `scopes` | `JSON` | 否 | — | — | — | — | 请求scope接受上限 |
| `allowed_output_paths` | `JSON` | 否 | — | — | — | — | 接受时字段上限 |
| `fixed_projection` | `JSON` | 否 | — | — | — | — | 接受时有限输出类型边界，不含bundle |
| `budgets` | `JSON` | 否 | — | — | — | — | 接受时固定预算 |
| `deadline` | `DATETIME(6)` | 否 | — | — | — | — | 接受时固定截止；重试不延长 |

唯一约束：无。

逻辑引用：

- `application_id` → `application.id`。
- `credential_id` → `application_credential.id`。
- `policy_id` → `policy.id`。
- `run_id` → `run.id`。

二级索引：

- `ix_run_access_application_policy`（普通）：`(application_id, policy_id, run_id)`。
- `ix_run_access_context_credential_id`（普通）：`(credential_id)`。
- `ix_run_access_context_policy_id`（普通）：`(policy_id)`。

#### `application_rate_bucket`：跨实例持久令牌桶

跨实例持久令牌桶

源码：[models.py](../src/agent_platform/modules/applications/models.py)。物理主键：`(key)`。

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `key` | `VARCHAR(200) COLLATE utf8mb4_bin` | 否 | 是 | — | — | — | 固定global/tenant/application用途键 |
| `tokens` | `DECIMAL(18, 12)` | 否 | — | — | — | — | 剩余令牌，按受控容量封顶 |
| `updated_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 最近补充时间；UTC |

唯一约束：无。

逻辑引用：无。

二级索引：无。

### 8.12 HTTP与入站WebSocket触发器

使用单一Workflow、接入应用引用和独立实例修订。接受锁顺序为应用 → 触发器 → Workflow，实例关联与Run同事务提交；每条事件在接受时固定发布版本。完整契约见[触发器模块](../src/agent_platform/modules/workflow_triggers/README.md)。

#### `workflow_trigger`：Workflow入站触发器

| 字段 | MySQL类型 | 可空 | 逻辑引用 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | — | 内部主键 |
| `uid` | `BINARY(16)` | 否 | — | 公开触发器UUID |
| `tenant_id` | `VARCHAR(64)` | 否 | — | 可信租户 |
| `creation_key` | `VARCHAR(64)` | 否 | — | 租户操作者创建幂等摘要 |
| `creation_input_digest` | `VARCHAR(64)` | 否 | — | 首次创建参数摘要 |
| `kind` | `VARCHAR(24)` | 否 | — | HTTP或WEBSOCKET |
| `name` | `VARCHAR(160)` | 否 | — | 实例名称 |
| `description` | `VARCHAR(1000)` | 否 | — | 实例说明 |
| `policy_id` | `BIGINT UNSIGNED` | 否 | policy.id | 固定Workflow内部键 |
| `application_id` | `BIGINT UNSIGNED` | 否 | application.id | 认证接入应用内部键 |
| `enabled` | `BOOL` | 否 | — | 是否接受新事件 |
| `revision` | `INTEGER` | 否 | — | 配置CAS修订 |
| `created_at` | `DATETIME(6)` | 否 | — | 创建时间UTC |
| `updated_at` | `DATETIME(6)` | 否 | — | 最后修改时间UTC |

主键：`id`。索引：`ix_workflow_trigger_application_id`、`ix_workflow_trigger_directory`、`ix_workflow_trigger_policy_id`。

#### `workflow_trigger_run`：Workflow触发器运行归属

| 字段 | MySQL类型 | 可空 | 逻辑引用 | 说明 |
| --- | --- | --- | --- | --- |
| `run_id` | `BIGINT UNSIGNED` | 否 | run.id | 共享运行内部键 |
| `trigger_id` | `BIGINT UNSIGNED` | 否 | workflow_trigger.id | 触发器内部键 |
| `trigger_revision` | `INTEGER` | 否 | — | 接受时修订 |

主键：`run_id`。索引：`ix_workflow_trigger_run_history`。

## 9. 第三方 SDK 状态表

本节核对锁定 `langgraph-checkpoint-mysql==3.0.0` 初始化后的状态结构。SDK 状态表不加入平台 Base，项目不复制其内部 SQL。通过锁定 SDK 的 `setup()` 完成初始化，网页首次设置、部署命令和组件状态页共用[SDK 结构服务](../src/agent_platform/bootstrap/sdk_schema.py)。结构服务在同库锁内调用官方迁移，Worker 再通过[持久化适配器](../src/agent_platform/adapters/agent_runtime/persistence.py)读写对话状态。

### 9.1 Checkpointer：3 张状态表

`checkpoints` 保存图状态与父 checkpoint 关系：

| 字段 | 最终类型 | 可空/含义 |
| --- | --- | --- |
| `thread_id` | VARCHAR(150) | 主键成员，SDK 执行线程身份 |
| `checkpoint_ns` | VARCHAR(2000) | 非空、默认空串，子图命名空间 |
| `checkpoint_ns_hash` | BINARY(16) | 主键成员，命名空间摘要；普通列，由 SDK 维护 |
| `checkpoint_id` | VARCHAR(150) | 主键成员，当前 checkpoint 身份 |
| `parent_checkpoint_id` | VARCHAR(150) | 可空，父 checkpoint 身份 |
| `type` | VARCHAR(150) | 可空，序列化类型 |
| `checkpoint` | JSON | 非空，图 checkpoint 正文 |
| `metadata` | JSON | 非空、默认空对象，SDK 元数据 |

主键为 `(thread_id,checkpoint_ns_hash,checkpoint_id)`；附加普通索引 `checkpoints_thread_id_idx(thread_id)`、`checkpoints_checkpoint_id_idx(checkpoint_id)`。

`checkpoint_blobs` 保存各 channel/version 的序列化大对象：

| 字段 | 最终类型 | 可空/含义 |
| --- | --- | --- |
| `thread_id` | VARCHAR(150) | 主键成员，SDK 线程 |
| `checkpoint_ns` | VARCHAR(2000) | 非空、默认空串，命名空间 |
| `checkpoint_ns_hash` | BINARY(16) | 主键成员，命名空间摘要 |
| `channel` | VARCHAR(150) CHARACTER SET utf8mb4 | 主键成员，非空、默认空串。SDK 写入时显式传入通道名称，读取时与 JSON_TABLE 虚拟列采用相同排序规则 |
| `version` | VARCHAR(150) | 主键成员，channel 版本 |
| `type` | VARCHAR(150) | 非空，序列化类型 |
| `blob` | LONGBLOB | 可空，序列化字节 |

主键为 `(thread_id,checkpoint_ns_hash,channel,version)`；附加普通索引 `checkpoint_blobs_thread_id_idx(thread_id)`。

`checkpoint_writes` 保存 checkpoint 的待定任务写入：

| 字段 | 最终类型 | 可空/含义 |
| --- | --- | --- |
| `thread_id` | VARCHAR(150) | 主键成员，SDK 线程 |
| `checkpoint_ns` | VARCHAR(2000) | 非空、默认空串，命名空间 |
| `checkpoint_ns_hash` | BINARY(16) | 主键成员，命名空间摘要 |
| `checkpoint_id` | VARCHAR(150) | 主键成员，checkpoint 身份 |
| `task_id` | VARCHAR(150) | 主键成员，SDK 任务身份 |
| `idx` | INTEGER | 主键成员，任务写入序号 |
| `channel` | VARCHAR(150) | 非空，写入 channel |
| `type` | VARCHAR(150) | 可空，序列化类型 |
| `blob` | LONGBLOB | 非空，写入正文 |
| `task_path` | VARCHAR(2000) | 非空、默认空串，SDK 任务路径 |

主键为 `(thread_id,checkpoint_ns_hash,checkpoint_id,task_id,idx)`；附加普通索引 `checkpoint_writes_thread_id_idx(thread_id)`。

以上 namespace hash 不是租户授权凭证；租户/所有者校验、服务端 checkpoint 身份构造和单写入者证明仍由项目服务执行。不要手工修改这些表以“修复”审批或绕过 writer 锁。

### 9.2 Store：1 张状态表

`store`：

| 字段 | 类型 | 键/可空/含义 |
| --- | --- | --- |
| `prefix` | VARCHAR(500) | 主键成员，SDK 编码后的 namespace |
| `key` | VARCHAR(150) | 主键成员，namespace 内对象键 |
| `value` | JSON | 非空，长期记忆/状态正文 |
| `created_at` | TIMESTAMP | SDK 建表定义未显式 NOT NULL，默认 CURRENT_TIMESTAMP |
| `updated_at` | TIMESTAMP | SDK 建表定义未显式 NOT NULL，默认 CURRENT_TIMESTAMP；SDK 更新对象时维护 |

主键为 `(prefix,key)`；附加普通索引 `store_prefix_idx(prefix)`。当前 Store 表没有独立 `expires_at` 列，记忆生命周期由项目格式、状态和有界清理逻辑管理；不能给 SDK 表自行新增字段后认为已实现兼容 TTL。

## 10. 非关系型数据边界

| 存储 | 当前设计 | 权威与保留边界 |
| --- | --- | --- |
| Celery Redis Broker | rule/agent/control 队列及传输协议状态 | 不存业务权威结果；不能删除队列代替取消/恢复 |
| 可选名单 Redis 缓存 | 受租户/修订及 TTL/容量预算约束的派生缓存 | MySQL 名单和固定运行证据为准，不是另一份权威名单 |
| Redis 结果目标 | string/hash/list/set/zset/stream；自定义映射及内部防重回执 | 与平台不共事务，noeviction/回执保留是防重前提；灾难恢复不能宣称全局 exactly-once |
| 来源 Kafka | broker Topic、分区、group committed offset | 平台保存 source/初始位置和完整接入事实，不负责 Topic 管理或任意 offset 重置 |
| Kafka 结果目标 | key=run_id，稳定 event_id 的结果事件 | 至少一次，下游业务按 event_id 去重 |
| 浏览器认证与偏好 | access只在内存；refresh为受保护HttpOnly Cookie；本地存储只保存非秘密偏好/协调信息 | 清除旧sessionStorage票据，跨标签协调不广播秘密；不保存权威配置历史，秘密不写入Vite变量 |

业务配置历史统一使用现有 MySQL 版本表。本文没有设计另一套 Redis/Git/文件快照权威源。

## 11. 首次建表与结构核验

最新 MySQL 和 SQL Server 结构分别见 `sql/schema.sql` 和 `sql/sqlserver/schema.sql`。完整结构由统一 ORM 生成，历史升级按[启动迁移说明](../sql/README.md)执行。业务配置历史独立于结构升级回执。

历史备份的38表DDL和164条原DML另行拆分，保留旧版本事实。其数据恢复保留原语句字节及顺序，仅用必要普通SET固定UTC/原SQL_MODE并临时处理先子后父关系，结束恢复会话原值；本轮未执行真实历史数据。

全新部署依次准备一个应用空库、创建全部项目表（含结果表）、显式初始化管理员及 SDK 状态。完整命令和顺序见[上线文档第 5 节](deployment-guide.md#5-首次上线步骤)。

初始化完成后核对：

- 76 张项目表（含 `risk_policy_result`）和所需 SDK 状态表在同一库建立，并检查 v1 至 v8 的连续回执。
- 主键、唯一约束、索引、类型、可空性和默认值与本文及 ORM 模型一致。
- 应用、结果写入与 SDK 指向同一数据库，运行账号具备所需业务权限。
- 管理员可正常登录，规则可产生运行与证据，Agent 能读写 checkpoint/Store。
- Kafka 仅在启用明确触发器后接入；一份消息的全部策略分支可独立查询和恢复。
- 数据库完整备份及匹配凭据密钥已安全保管，并在独立环境验证可恢复。

本节的项目结构以当前 ORM 及其生成的单库建表 SQL 为准。SDK 字典依据锁定版本 3.0.0。本地验证不代表生产部署或容量结论。

该记录与此前结构微测量分别说明，不能作为生产恢复或容量承诺。

## Kafka 消息 Schema 与输入映射补充

触发器 message_schema 与不可变修订 definition 同事务保存。策略映射固定触发器修订、Schema正文和摘要，存入原有策略候选/发布版本 JSON，不新建一套业务配置历史。分支尝试 input_evidence 记录本次接受所选版本和安全路径，不能将一次幂等复用描述为新建运行。新增字段仅维护最新 ORM 与完整建表 SQL；启动不自动改造既有库。2026-11-02 的隔离新库结构检查覆盖当时的 63 张表、698 列。

### 8.13 独立投递目标

Workflow 的 outputs 存储 destination_id 和协议类型；接受正式运行时，通过租户范围内的行锁冻结当前版本到 run.delivery_snapshot。配置和认证更新创建独立的新版本及加密连接，历史版本不可改写。停用或软删除阻止新运行投递，不追溯取消已接受的运行。所有外部发送仍由原投递队列执行，主流程与投递结果分别记录。

#### `delivery_destination`：独立投递目标

源码：[destination_models.py](../src/agent_platform/modules/deliveries/destination_models.py)。

| 字段 | MySQL 类型 | 可空 | 含义 |
| --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 内部物理行键 |
| `uid` | `BINARY(16)` | 否 | 稳定公开资源UUID |
| `tenant_id` | `VARCHAR(64)` | 否 | 可信租户命名空间 |
| `name` | `VARCHAR(160)` | 否 | 目标名称 |
| `description` | `VARCHAR(2000)` | 否 | 目标说明 |
| `kind` | `VARCHAR(16)` | 否 | 投递协议类型 |
| `enabled` | `BOOL` | 否 | 是否允许新运行投递 |
| `revision` | `INTEGER` | 否 | 并发控制修订 |
| `active_version` | `INTEGER` | 否 | 当前配置版本 |
| `deleted_at` | `DATETIME(6)` | 是 | 软删除时间；UTC |
| `created_at` | `DATETIME(6)` | 否 | 创建时间；UTC |
| `updated_at` | `DATETIME(6)` | 否 | 修改时间；UTC |

唯一约束：uid、(tenant_id, name)；目录索引：(tenant_id, kind, enabled, id)。revision 用于 CAS，active_version 为配置版本；启停不会增加配置版本。

#### `delivery_destination_version`：投递目标不可变配置版本

源码：[destination_models.py](../src/agent_platform/modules/deliveries/destination_models.py)。

| 字段 | MySQL 类型 | 可空 | 含义 |
| --- | --- | --- | --- |
| `id` | `BIGINT UNSIGNED` | 否 | 内部物理行键 |
| `tenant_id` | `VARCHAR(64)` | 否 | 可信租户命名空间 |
| `destination_id` | `BIGINT UNSIGNED` | 否 | 投递目标内部键 |
| `version` | `INTEGER` | 否 | 配置版本 |
| `connection_id` | `BIGINT UNSIGNED` | 否 | 专属加密连接内部键 |
| `config` | `JSON` | 否 | 公开协议配置；不含认证正文 |
| `created_at` | `DATETIME(6)` | 否 | 创建时间；UTC |

唯一约束：(destination_id, version)；专属连接索引：(tenant_id, connection_id) 和 (connection_id)。destination_id → delivery_destination.id，connection_id → data_connection.id；不创建物理外键。config 只含公开协议参数和操作请求号，认证正文由专属连接加密保存。

### 8.14 助手协作与 A2A

以下字段按 MySQL 方言列出。SQL Server 使用相同逻辑引用，允许空值的唯一索引仅覆盖非空行。状态转换与锁顺序见[助手协作](a2a-bots.md)。模型位于 [bots/models.py](../src/agent_platform/modules/bots/models.py)。

#### `bot_profile` 角色配置

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `owner_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 拥有者 → `identity.id` |
| `profile_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 已发布智能体 → `agent_profile.id` |
| `agent_revision` | `INTEGER` | 否 | — | — | — | — | 固定发布修订 |
| `revision` | `INTEGER` | 否 | — | — | `1` | — | 配置修订 |
| `name` | `VARCHAR(80)` | 否 | — | — | — | — | 名称 |
| `description` | `TEXT` | 否 | — | — | — | — | 职责 |
| `soul_prompt` | `TEXT` | 否 | — | — | — | — | 角色指令 |
| `avatar` | `VARCHAR(12)` | 否 | — | — | — | — | 头像 |
| `color` | `VARCHAR(20)` | 否 | — | — | — | — | 标识颜色 |
| `enabled` | `BOOL` | 否 | — | — | — | — | 启用 |
| `archived` | `BOOL` | 否 | — | — | `False` | — | 已归档 |
| `partners` | `JSON` | 否 | — | — | — | — | 允许协作的角色编号 |
| `external` | `BOOL` | 否 | — | — | — | — | 开放接入 |
| `applications` | `JSON` | 否 | — | — | — | — | 允许接入的应用编号 |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 公开编号 |
| `tenant_id` | `VARCHAR(64)` | 否 | — | — | — | — | 可信租户 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 记录时间 UTC |

- 索引 `ix_bot_owner (owner_id, tenant_id, archived)`
- 索引 `ix_bot_profile_profile_id (profile_id)`
- 唯一约束 `uq_bot_profile_uid (uid)`

#### `bot_memory` 角色记忆

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `topic` | `VARCHAR(60)` | 否 | — | — | — | — | 主题 |
| `content` | `TEXT` | 否 | — | — | — | — | 事实 |
| `source` | `VARCHAR(120)` | 否 | — | — | — | — | 来源 |
| `active` | `BOOL` | 否 | — | — | — | — | 有效 |
| `revision` | `INTEGER` | 否 | — | — | `1` | — | 编辑修订 |
| `bot_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属角色 → `bot_profile.id` |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 公开编号 |
| `tenant_id` | `VARCHAR(64)` | 否 | — | — | — | — | 可信租户 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 记录时间 UTC |

- 索引 `ix_bot_memory_bot_id (bot_id)`
- 唯一约束 `uq_bot_memory_uid (uid)`

#### `bot_chat` 角色会话

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `scope_key` | `VARCHAR(64)` | 否 | — | — | — | — | 主页键或会话作用域摘要 |
| `title` | `VARCHAR(120)` | 否 | — | — | — | — | 标题 |
| `application_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 外部应用 → `application.id` |
| `session_key` | `VARCHAR(120)` | 是 | — | — | — | — | 协议会话标识 |
| `input_digest` | `VARCHAR(64)` | 是 | — | — | — | — | 外部任务原始请求摘要 |
| `thread_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 当前引擎会话 → `agent_thread.id` |
| `last_run_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 最近运行 → `run.id` |
| `bot_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属角色 → `bot_profile.id` |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 公开编号 |
| `tenant_id` | `VARCHAR(64)` | 否 | — | — | — | — | 可信租户 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 记录时间 UTC |

- 索引 `ix_bot_chat_application_id (application_id)`
- 索引 `ix_bot_chat_last_run_id (last_run_id)`
- 索引 `ix_bot_chat_thread_id (thread_id)`
- 唯一约束 `uq_bot_chat_bot_id (bot_id, scope_key)`
- 唯一约束 `uq_bot_chat_uid (uid)`

#### `bot_turn` 角色运行关联

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `chat_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 会话 → `bot_chat.id` |
| `run_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 运行 → `run.id` |
| `chain_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 调用链 → `bot_chain.id` |
| `path` | `JSON` | 否 | — | — | — | — | 有向角色路径 |
| `request_key` | `VARCHAR(64)` | 否 | — | — | — | — | 本轮请求摘要 |
| `input_digest` | `VARCHAR(64)` | 否 | — | — | — | — | 内容摘要 |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 公开编号 |
| `tenant_id` | `VARCHAR(64)` | 否 | — | — | — | — | 可信租户 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 记录时间 UTC |

- 索引 `ix_bot_turn_chain_id (chain_id)`
- 索引 `ix_bot_turn_chat_id_id (chat_id, id)`
- 唯一约束 `uq_bot_turn_chat_id (chat_id, request_key)`
- 唯一约束 `uq_bot_turn_run_id (run_id)`
- 唯一约束 `uq_bot_turn_uid (uid)`

#### `bot_item` 任务项

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `chat_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属会话 → `bot_chat.id` |
| `title` | `VARCHAR(120)` | 否 | — | — | — | — | 任务 |
| `done_means` | `TEXT` | 否 | — | — | — | — | 完成标准 |
| `state` | `VARCHAR(20)` | 否 | — | — | — | — | 当前状态 |
| `revision` | `INTEGER` | 否 | — | — | `1` | — | 状态修订 |
| `question` | `TEXT` | 否 | — | — | `''` | — | 待确认问题 |
| `context` | `TEXT` | 否 | — | — | `''` | — | 决策背景 |
| `choices` | `JSON` | 否 | — | — | `list()` | — | 快捷答案 |
| `run_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 绑定的当前运行 → `run.id` |
| `attempt` | `INTEGER` | 是 | — | — | — | — | 等待中的运行批次 |
| `bot_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属角色 → `bot_profile.id` |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 公开编号 |
| `tenant_id` | `VARCHAR(64)` | 否 | — | — | — | — | 可信租户 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 记录时间 UTC |

- 索引 `ix_bot_item_chat_id (chat_id)`
- 索引 `ix_bot_item_run_id (run_id)`
- 索引 `ix_bot_item_state (bot_id, state)`
- 索引 `ix_bot_item_state_id (state, id)`
- 唯一约束 `uq_bot_item_uid (uid)`

#### `bot_item_event` 任务时间线

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `item_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 任务 → `bot_item.id` |
| `actor_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 执行身份 → `identity.id` |
| `state` | `VARCHAR(20)` | 否 | — | — | — | — | 事件状态 |
| `note` | `TEXT` | 否 | — | — | — | — | 备注或决策 |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 公开编号 |
| `tenant_id` | `VARCHAR(64)` | 否 | — | — | — | — | 可信租户 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 记录时间 UTC |

- 索引 `ix_bot_item_event_actor_id (actor_id)`
- 索引 `ix_bot_item_event_item_id (item_id)`
- 唯一约束 `uq_bot_item_event_uid (uid)`

#### `bot_chain` 协作链

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `used` | `INTEGER` | 否 | — | — | `0` | — | 已分配消息数 |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 公开编号 |
| `tenant_id` | `VARCHAR(64)` | 否 | — | — | — | — | 可信租户 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 记录时间 UTC |

- 唯一约束 `uq_bot_chain_uid (uid)`

#### `bot_a2a_message` 协作消息

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `source_chat_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 发起会话 → `bot_chat.id` |
| `target_chat_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 目标会话 → `bot_chat.id` |
| `chain_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 调用链 → `bot_chain.id` |
| `parent_id` | `BIGINT UNSIGNED` | 是 | — | — | — | — | 被答复的原消息 → `bot_a2a_message.id` |
| `request_key` | `VARCHAR(64)` | 否 | — | — | — | — | 消息幂等摘要 |
| `path` | `JSON` | 否 | — | — | — | — | 调用路径 |
| `hop_depth` | `INTEGER` | 否 | — | — | — | — | 调用深度 |
| `kind` | `VARCHAR(20)` | 否 | — | — | — | — | 通信类型 |
| `content` | `TEXT` | 否 | — | — | — | — | 协作正文 |
| `failures` | `INTEGER` | 否 | — | — | `0` | — | 回报连续失败次数 |
| `retry_at` | `DATETIME(6)` | 是 | — | — | — | — | 回报下次尝试时间 UTC |
| `pending` | `BOOL` | 否 | — | — | — | — | 等待回报 |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 公开编号 |
| `tenant_id` | `VARCHAR(64)` | 否 | — | — | — | — | 可信租户 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 记录时间 UTC |

- 索引 `ix_bot_a2a_message_chain_id (chain_id)`
- 索引 `ix_bot_a2a_message_target_chat_id (target_chat_id)`
- 索引 `ix_bot_pending (pending, id)`
- 唯一约束 `uq_bot_a2a_message_parent_id (parent_id)`
- 唯一约束 `uq_bot_a2a_message_source_chat_id (source_chat_id, request_key)`
- 唯一约束 `uq_bot_a2a_message_uid (uid)`

#### `external_a2a_agent` 远端角色

| 字段 | MySQL 类型 | 可空 | 主键 | 自增 | 应用默认 | 数据库默认 | 含义 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `name` | `VARCHAR(80)` | 否 | — | — | — | — | 远端名称 |
| `card_url` | `TEXT` | 否 | — | — | — | — | 卡片地址 |
| `endpoint` | `TEXT` | 否 | — | — | — | — | 固定同源端点 |
| `encrypted_token` | `TEXT` | 否 | — | — | — | — | 加密凭据 |
| `enabled` | `BOOL` | 否 | — | — | `True` | — | 可调用 |
| `bot_id` | `BIGINT UNSIGNED` | 否 | — | — | — | — | 所属角色 → `bot_profile.id` |
| `id` | `BIGINT UNSIGNED` | 否 | 是 | 是 | — | — | 内部行键 |
| `uid` | `BINARY(16)` | 否 | — | — | `new_id()` | — | 公开编号 |
| `tenant_id` | `VARCHAR(64)` | 否 | — | — | — | — | 可信租户 |
| `created_at` | `DATETIME(6)` | 否 | — | — | `utcnow()` | — | 记录时间 UTC |

- 索引 `ix_external_a2a_agent_bot_id (bot_id)`
- 唯一约束 `uq_external_a2a_agent_uid (uid)`
