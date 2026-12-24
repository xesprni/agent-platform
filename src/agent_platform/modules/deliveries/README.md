# 策略结果投递

本模块负责正式策略结果到 Kafka、Redis 和同库 MySQL 结果表的持久投递。策略计算状态仍由 RunService 管理；计算成功不代表外部投递成功。`DeliveryIntentService.stage` 在运行终态事务内冻结各目标事件/Redis 命令；`DeliveryService` 管理租约、尝试、查询和人工补投；独立 `DeliveryWorker` 对 Kafka/Redis 在事务外借用共享 PoolRegistry 客户端，MySQL 使用注入的应用 ORM 会话。

## Kafka 消息映射与 JSON Schema

每个 Kafka 目标可在 `outputs[].kafka` 定义消息键 `key`、正文模板 `body` 和最终正文的 JSON Schema `body_schema`。完整映射随策略版本保存在 MySQL。展示、发送前校验和历史回放都读取该版本。未设置映射的普通 Kafka 目标使用原平台事件。

模板保留 JSON 对象和数组结构。`{"$path":"event.business_id"}` 从固定运行读取业务单号，`source` 是规范化输入，`result` 是有效执行结果或兜底结果。`$path` 配合 `$cases` 按字符串枚举选择分支，`$literal` 可传递含保留键的原始 JSON。`sha256` 使用两个独立 JSON Pointer，把指定子树的规范 JSON 摘要写入预留的空字符串字段。`body_schema` 使用与 Kafka 输入一致的有界 JSON Schema 2020-12 对象声明。静态映射最多 512 个节点、16 层、64 KiB。实际正文还受目标的 `max_bytes` 约束。

终态事务先固定最终的键和正文，再交给 worker 投递，重试复用相同字节。字段缺失、无匹配分支或违反消息 Schema 分别记录 `OUTPUT_FIELD_MISSING`、`OUTPUT_CASE_MISSING`、`OUTPUT_SCHEMA_MISMATCH`；只影响本目标。消息键独立于正文，支持按消费方的分区契约选取。

### 历史订单 v1.0

申请目标使用 `wallet_withdraw_risk_result_event`。钱包读取必填字符串 `payload.withdraw_order_id` 关联原订单；该映射把同一订单号写入 `payload.order_id`、顶层 `idempotency_key` 和 Kafka 消息键。`payload.riskResult` 与模块信号同时把 `PASS` 转为 `REVIEW`，拒绝仍为 `REJECT`，评分和命中原因来自本次执行或策略兜底。申请策略可将 `fallback.business_id_field` 设为 `withdraw_order_id`，使失败及超时的已持久化兜底结果也携带原订单号。

已发布的 `wallet_withdraw_v1_environment` 版本使用冻结的 v1.0 资源展开其消息契约，保留历史错误码和投递键。新草稿可显式复制当前格式，再编辑和发布独立映射。兼容资源只解释这一历史版本。参见[消息映射](wallet_withdraw_v1.json)、[完整 JSON Schema](wallet_withdraw_v1.schema.json) 和 [Kafka 序列化与重试测试](../../../../tests/unit/test_wallet_withdraw_kafka.py)。

## 配置与入口

策略包新增 `outputs`，空数组保持无新输出。输出和连接快照随策略草稿审核发布，一经接受 run 后不随当前配置变化。一个策略最多20个目标；各目标独立状态和预算。配置示意（连接必须已在平台登记，以下不是生产地址配置）：

```json
{
  "id": "workflow-cache",
  "kind": "redis",
  "connection_ref": "cache",
  "redis": {
    "data_type": "hash",
    "key_template": "workflow:{source.subject_id}",
    "fields": {
      "score": {"path": "result.score"},
      "run_id": {"path": "event.run_id"}
    },
    "ttl_seconds": 604800
  }
}
```

`kind` 为 kafka/redis/mysql。Kafka/Redis 必须引用对应的受管连接；Kafka 配置 `topic`。MySQL 不填写 `connection_ref`，直接写应用库的固定结果表；配置示意为 `{"id":"workflow-record","kind":"mysql"}`。`sources` 空数组表示所有正式来源，支持 UNKNOWN/HTTP/KAFKA/SCHEDULE/REPROCESS；`statuses` 默认成功、失败、超时和取消。SIMULATION、REPLAY 及 Agent 派生模式不外发。新配置不扫描或补发历史终态。

组合容器默认启动 `result_delivery`，会领取符合条件的待投递事件。拆分时在组合容器中设置 `AGENT_PLATFORM_DELIVERY_ENABLED=false`。以下独立命令仍可直接运行。

```sh
python -m agent_platform.entrypoints.result_delivery
```

环境变量 `AGENT_PLATFORM_DELIVERY_BATCH_SIZE` 默认50、上限500，`AGENT_PLATFORM_DELIVERY_TICK_SECONDS` 默认1秒。每次只领取一个目标，避免整批排队耗尽租约。PoolRegistry 增加 `result.delivery` 用途，默认每进程20连接预算；自定义 `AGENT_PLATFORM_POOL_WORKLOAD_CONNECTIONS` 时必须显式包含该用途。客户端按进程/循环复用，每次借用重新校验租户、连接启停、固定修订和凭据兼容代次。worker 退出关闭池。

## 执行兜底结果事件

策略包可选 `fallback: {"result": {...}}`。只有运行终态已固定的 `fallback_result` 才能外发，投递模块不重新判断执行错误、不读取最新策略生成结果。配置属于已审核发布的策略版本，补投沿用原正文和摘要。

未配置 fallback 的包保持 v1 原事件，不新增字段或回填历史。配置了 fallback 的新包采用结果事件 v2（与策略包版本独立）：`result` 为可消费结果，`result_source` 为 EXECUTION/FALLBACK/NONE，`execution_result` 为原结果。`execution_status`、`error` 保留真实失败/超时证据；兜底不是计算成功。新包成功时也用 v2，来源为 EXECUTION。启用前下游须适配该协议。

受管理投递和旧无 outputs 的 Kafka outbox 复用 `result_event_fields`；两条通路仍互斥。Kafka 和同库 MySQL 保存完整固定事件，Redis 的 `result.*` 从可消费结果映射，原结果可通过 `event.execution_result` 选择。新增字段包含在原 payload 预算中；超限仍是独立目标失败。

来源/状态筛选不变：只订阅 SUCCEEDED 的目标不会收到 FAILED/TIMED_OUT 兜底；模拟、回放和 Agent 派生模式不外发。投递错误不会再次触发策略兜底。API 的 result 仍为原结果、effective_result 为可消费结果，调用方不能将 API 与 v2 事件的 result 语义混淆。

## Redis 字段映射与幂等

支持 string/hash/list/set/zset/stream。模板仅接受 `{source.customer.id}`、`{result.score}`、`{event.run_id}` 等受限路径；source 为本次已固定业务输入，result 为本次结果，event 为统一结果事件。路径可用数字下标，不执行表达式。绑定必须选择 `{"path":"result.score"}` 或 `{"literal":42}`。null 可以作为固定值；key/field 占位符必须是非空标量。

String/List/Set/ZSet 使用 `value`，默认整个 result；Hash/Stream 必填 `fields`，字段名也支持占位符；ZSet 必须配置有限数值 `score`。字符串原样写，其他值编码为规范 JSON。映射在终态事务中一次性冻结，缺字段、重复渲染字段、非法key、非有限分数等只使该目标 FAILED，不阻碍其他目标和运行终态。映射失败的固定命令不能通过补投重新解释；修改策略后需显式重新处理。

同一个自定义 key 的不同事件按实际投递顺序操作：String 覆盖，Hash 合并字段，List 追加，Set 加入，ZSet 更新成员，Stream 追加。不保证跨run业务事件时间排序。String 新值使用本事件到期时间；集合为保留其他事件元素采用当前期限与本事件期限的较大值。重复同事件不再次变更 key 或 TTL。

默认 TTL 7天，可配置1秒至1年，自投递意图生成时固定绝对 `expires_at`；自动/人工补投不延长，已过期不会重新创建旧结果。Lua 的原子执行不代表错误回滚：固定脚本先检查key类型/参数，写入内部 RESERVED 回执，再执行业务写入并确认DONE；中间异常保留 UNKNOWN，再次看到 RESERVED 时禁止重复追加。禁止用户提供Lua或任意Redis命令。

内部回执使用保留前缀 `__ap_delivery:`；用户key和字段渲染不能使用此保留前缀。目标需独立 Redis 端点（不支持Cluster），`maxmemory-policy=noeviction`，账号需要 INFO、相关数据命令以及 EVAL 权限。每次写入前读取 INFO 校验这些依赖；内部回执不得由外部清理器删除。权限不允许检查时明确拒绝，不能声称已保证追加去重。Redis整库丢失/恢复也必须保持数据与回执一致，平台不承诺跨灾难恢复 exactly-once。

## MySQL 同库结果表

`adapters/delivery/target_model.py` 的 PolicyResult 继承统一 Base，并加入 load_models。`risk_policy_result` 保存租户、event_id/run_id、策略版本、业务请求ID、状态、完整结果事件及摘要；唯一 `(tenant_id,event_id)`。同事件同摘要幂等返回，异摘要拒绝覆盖。

MySQL sink 注入应用 Database.sessions，使用独立短事务；与平台配置、版本、审计和 SDK 共用 AGENT_PLATFORM_DATABASE_URL，不再选择外部连接。计算终态和结果投递仍是两个事实，同库不意味着合并两者事务。提交确认丢失后，按固定事件读取/插入并由唯一约束防重。

结果表随完整 SQL 或显式空库初始化一起创建；不保留独立结果库配置、迁移链和版本表。API/Worker 不临时建表。旧外部 MySQL 投递快照保留原文，恢复时返回 MYSQL_OUTPUT_LEGACY_TARGET，禁止静默改投应用库；通过新策略修订和新运行采用当前合同。已接受旧运行仍可正常提交终态；其旧 MySQL 输出记录失败且不写同库结果，其他合法输出不受阻碍。

## 回执、权限与恢复

- GET `/admin/platform/deliveries`：按策略/运行/类型/状态分页，小字段投影，不下载payload。
- GET `/admin/platform/deliveries/{id}`：固定载荷、目标配置及Redis命令，要求 read + data.read。
- GET `/admin/platform/deliveries/{id}/attempts`：逐次状态、错误码和安全目标确认元信息，不返回token。
- POST `/admin/platform/deliveries/{id}/retry`：`idempotency_key/reason`，要求 read + execute；只重试固定目标，不创建策略run。同键返回第一次接受回执；已发送、已过期、仍活动及不可核验的Redis预留拒绝。

状态为 PENDING/SENDING/RETRY_WAIT/SENT/FAILED/UNKNOWN/EXPIRED。未知网络结果仅在幂等协议保护下有限恢复；Redis RESERVED 未知禁止人工盲目补试，需核对目标后按业务选择重新处理。自动重试受固定max_attempts/deadline约束，人工补投新建一次有限预算但不延长Redis原到期时间。领取、结束及过期恢复使用数据库时钟，迟到token不能覆盖新尝试。

目标返回确认后，worker 使用同一领取令牌保存原始回执。平台 MySQL 死锁、锁等待超时、连接池超时或断线时，仅重新执行保存回执的短事务。每次保存都复核租约，已完成或已接管时立即结束。保存尝试默认最多 3 次，受 15 秒确认预算限制；可用 `AGENT_PLATFORM_DELIVERY_CONFIRMATION_ATTEMPTS` 设置 1 至 5 次，`AGENT_PLATFORM_DELIVERY_CONFIRMATION_BACKOFF_SECONDS` 设置线性退避基数，默认 0.05 秒。持续落库失败由宿主报告，数据库保留最后一次成功提交的状态。若该状态仍为 SENDING，租约到期后沿用原有的恢复与去重规则。

Kafka保持至少一次，event_id=`risk-result:<run_id>`、平台默认消息以 run_id 为键，下游按 event_id 去重；自定义消息使用策略键与业务幂等字段。旧Kafka扫描排除非空outputs运行，避免新旧机制重复生成；旧outbox事实仍保留。Kafka/MySQL统一事件不自动包含原文或trace；Redis只外发配置显式选择的源/结果字段。

## 验证

`tests/unit/test_result_output_contracts.py` 覆盖模板、缺字段、巨大数值、字段冲突及schema往返。`tests/integration/test_result_delivery.py` 使用真实MySQL/Redis/Kafka，覆盖六种Redis类型、确认丢失去重、WRONGTYPE零写入、脚本写后故障UNKNOWN、绝对TTL、MySQL唯一事件、事务整体回滚、租约fencing及目标故障隔离。故障注入明确只改变专属测试事件，禁止将模拟错误宣称真实远端宕机。

`tests/unit/test_delivery_confirmation.py` 用 Kafka 和平台回执存储的替身覆盖死锁、提交确认断线、租约失效和退出期间的落库，检查每次领取只发送一次，保留相同回执。

旧Kafka、旧bundle及连接生命周期回归分别见 `test_external_adapters.py`、`test_legacy_bundle_execution.py`、`test_connection_lifecycle.py`。本任务验证结果记录在 Trellis 子任务 research/validation.md。

## 内部关联与跨系统身份

平台投递、尝试和补投使用数字主键及父键；公开详情、列表和尝试 ID 来自独立 UUID。`DeliveryIntentService.stage` 为异步方法，在原终态事务中通过 ORM 解析公开关联并冻结事件，不进行外部 I/O，不额外提交。租约内的数字领取身份只供服务端 fencing；SinkRequest、Redis 幂等标记、Kafka key 与 event_id 保持公开 UID。同库结果表使用自增 `id` 和独立 `uid`，确认 `receipt.result_id` 返回目标 `uid`；其 run_id/policy_id 仍是平台公开 UUID，保留事件公开标识，部署合库不改变载荷身份。

## 结果投递与通知

控制台“结果投递与通知”的 Kafka、HTTP、WebSocket 页面独立创建、编辑、启停、软删除/恢复投递目标，提供名称检索、分页、操作日志及目标投递记录。直接配置 Broker/安全协议/SASL/Topic，或完整 HTTP(S)/WS(S) 地址及 none/Basic/Bearer/自定义认证头；不选择数据库连接，不跳回 Workflow 配置。认证只写入加密凭据，不回显或进入浏览器持久存储。读取需 read，管理需 edit+connections.manage。

GET/POST `/admin/platform/delivery-destinations`；GET/PATCH `/{id}`；POST `/{id}/enabled|delete|restore`；GET `/{id}/history`。管理以 revision CAS，配置修改生成不可变 active_version 和新专属连接。客户端保存未知结果按 operation_id 读取核验，不重发；启停/删除同样只读核对预期状态。通用连接目录排除目标专属连接，通用修改入口拒绝变更，避免覆盖历史凭据。

Workflow 新外部输出只保存 `destination_id` 与 kind、运行来源/终态条件；目标地址、认证和重试预算在目标页面维护。发布时校验目标租户、类型和可用状态，接受运行的同一事务内锁定目标并冻结配置到 `run.delivery_snapshot`，不改写编排包及摘要。修改目标后不需重新发布 Workflow；新接受运行使用新版，已接受/待投递/补投使用原版。停用或删除后，新运行主流程继续执行，对应投递意图记录 FAILED/DESTINATION_DISABLED；旧接受事实照常投递。旧内嵌连接配置、Redis/应用库 MySQL 输出保持兼容，可在草稿显式转换独立目标引用。旧 `/deliveries/channels` 汇总接口暂留兼容，不是新管理页的数据源。

HTTP/WebSocket 目标引用受管理 HTTP(S) 服务连接的固定修订与凭据，path 只允许同服务下的路径，禁止绝对URL、协议相对路径、查询、片段及重定向。HTTP 回调 POST 固定 JSON 结果，携带稳定的 Idempotency-Key 与 X-Event-ID；2xx 确认接收，408/429/5xx按原有截止时间及次数预算重试，其他拒绝终止。传输结果不确定保留 UNKNOWN，由人工核验后补投。响应正文不加载或写入回执。

WebSocket 为出站客户端，将 HTTP(S) 服务地址转换为 WS(S)，复用秘密请求头/Basic Auth；不使用环境代理，不跟随握手重定向，WSS验证证书并支持受管连接CA。发送同一结果事件后，接收端必须返回 `{"event_id":"<原事件ID>","status":"accepted"}` 才记 SENT，ACK最大4096字节；错误事件ID、断线或丢失ACK保留UNKNOWN，停止自动重发。接收方应以 event_id 去重，平台不宣称跨系统恰好一次。

两个新协议继续复用终态事务内投递意图、租约、逐次尝试、失败重试和补投，不重新执行 Workflow。path=null 不进入旧配置序列化，避免改变历史 bundle 摘要。输出来源枚举增加 WEBSOCKET。

实际投递由既有独立进程执行：`python -m agent_platform.entrypoints.result_delivery`。每个投递进程的连接池须显式配置有界 result.delivery 用途额度，默认20；若环境覆盖 AGENT_PLATFORM_POOL_WORKLOAD_CONNECTIONS，需同时保留此用途，否则发送前拒绝分配。API/Workflow Worker 与该投递进程分开启动，升级需重启消费者进程。

独立目标操作历史由 DestinationHistoryReader 读取，先校验目标租户，再按相同租户和资源范围查询审计并外关联 Identity.username；不按记录逐条查身份。分页采用 created_at DESC、id DESC 稳定排序，返回公开审计UUID、可空操作人名称、动作、UTC标准时间及公开信息。已有无时区数据库时间通过 UtcDatetime 规范化，前端按北京时间展示；账号缺失仍保留操作记录。

## 消息目录筛选与投递时间

DeliveryQuery 新增 message、start_at、end_at，与目标、Workflow及原运行/状态筛选取交集；消息条件要求data.read，最长256字并转义SQL LIKE通配符。列表一次联查Workflow名称、最后一次尝试时间，仅为有数据权限的身份投影最多1200字result预览，不下载整个payload或Redis命令。send_time取sent_at或最后尝试，未尝试为空；时间筛选对空值使用创建时间，边界要求明确时区且开始不晚于结束。公开时间用UTC标准模型规范化，分页/计数应用相同条件。

Kafka发送异常中明确的MessageSizeTooLargeError/RecordListTooLargeError是Broker或客户端拒绝，记录FAILED/KAFKA_MESSAGE_TOO_LARGE；传输/ACK未知仍保留UNKNOWN，不将不确定发送宣称未发送。人工重试使用原冻结载荷和event_id，不重跑Workflow。

### HTTP 成功响应证据

HttpCallbackSink 在2xx确认后通过 HttpResponseReceipt 有界采集响应头与正文，回执新增 response_headers（name/value数组）、response_body、response_body_bytes、response_body_truncated、response_body_read_error。响应头敏感凭据值脱敏，正文最多64KiB、读取最多0.5秒并受剩余投递deadline约束。读取失败保留成功确认并标记不完整；旧JSON回执无需迁移，不伪造历史响应。详情与尝试继续沿用 data.read 权限。

应用触发的终态结果使用独立投递租约。借用外部连接前以及池等待结束后均核验租户、来源运行与身份、投递 ID、SENDING 状态、令牌、数据库时钟期限和冻结的目标连接。已提交结果可以在 Workflow 计算期限结束后投递。原应用、服务身份或策略授权被撤销时，后续外部发送仍会拒绝；已生成的结果和历史回执保留。凭据解析继续执行连接自身的停用与修订核验。在线执行仍受原运行的截止时间及取数权限约束。

### 有界并行与检索

`AGENT_PLATFORM_DELIVERY_CONCURRENCY` 默认 16，各槽独立领取和确认。跳过过期或禁止重发的行算作进展，只有空队列或错误才按 tick 等待。取消时仍遵循回执确认和结果未知协议。投递路径按实际 Redis 连接池缓存成功的 INFO 检查 60 秒，期间改动淘汰策略可能延迟发现，运维必须持续保持 noeviction。管理端检查无缓存。

投递意图从冻结目标维护 destination_uid，在领取事务维护 last_attempt_at。任意子串匹配仍覆盖完整消息，先按租户、时间、目标等条件筛选。正文检索在一次请求专属的 REPEATABLE READ 快照中按创建时间和主键倒序，每批至多 512 个候选主键，只返回匹配标志。总数覆盖全部命中，仅保存请求页的主键并单独取预览，不限制候选总量。任意子串匹配仍需要逐批检查所有候选正文，宽时间范围会延长只读事务及连接占用，可通过目标和时间条件缩小范围。
