# Kafka 触发器与多策略接入

本模块管理“Kafka 数据连接 + Topic + 策略”的显式绑定。仅登记数据连接不会采集消息；只有存在启用触发器，消费者才建立该 Topic 订阅，且接收事务再次核验绑定。一个 Topic 可以触发多个不同策略，原文只保存在 `kafka_inbox` 一份。

## 入口与职责

- `KafkaTriggerService`：创建、CAS 编辑、启停与公开不可变修订；配置与独立服务身份、审计同事务提交。
- `KafkaSubscriptionService`：稳定消费组、公开连接修订、实时身份/来源校验与首次分区位置。`list_enabled` 返回 `SubscriptionScanPage`，即使整页失效也以 `next_cursor` 续扫。
- `KafkaIngressService.receive(ReceiveKafkaCommand)`：来源检查、唯一原文与完整命中分支同事务保存，返回 `STORED / NO_ROUTE`。
- `KafkaRouteService`：从持久分支有界恢复策略提交，各分支分别接受 RunService 运行；不直接执行策略或访问外部数据源。
- `KafkaRouteReader`：读取单策略状态、尝试和运行投影。
- `KafkaInputSourceService`：按候选策略读取来源目录及精确修订、核验来源快照并纯预览映射；复用 `MessageSchemaContract/KafkaInputMapper`，不创建运行或访问 Kafka。
- HTTP：`api/kafka_triggers/router.py`；受管理 SDK 和进程位于 `adapters/kafka/managed_*`、`entrypoints/kafka_triggers/__main__.py`，其运行配置见适配器说明。

## 数据流和不变量

```text
有启用触发器的订阅 → 有界 Kafka consumer
  → 连接/订阅锁内匹配 → 一份原文 + 全部固定分支原子提交
  → 仅 STORED 可确认该分区 offset + 1
  → 分支扫描 → RunService 接受运行 → 既有 control/Worker 执行
```

`STORED` 只表示完整接入事实可恢复，不能显示为策略成功。一条策略失败不回滚其他策略；`RECEIVED / SUBMIT_RETRY_WAIT / ACCEPTED / REJECTED` 属于接受阶段，Run 的执行终态另读。消息的 `PARTIAL` 是接受与拒绝混合的汇总，不是独立策略状态。

首次接收锁定启用触发器集合，保存目标策略、场景、触发器修订和执行身份。重读同源坐标核对身份及完整字节摘要，返回原分支，不补发后来新增的策略。配置编辑只影响未来首次接入的消息。停用先拿到订阅锁时不再匹配，接收先提交时已合法保存的分支仍继续处理。

策略由绑定决定，正文 `scenario` 不再拥有路由权；原文不修改。`request_id / business_id / subject_id / event_time / data` 仍按既有评估协议校验，事件时间须含时区，不推测业务编号。分支首次成功接受运行时固定当前已发布版本；之后重试不换版本。

## 配置示例

自定义业务消息配置顺序：创建停用触发器（可绑定未发布策略）→ 在触发器定义消息 Schema → 在策略画布“Kafka 消息输入”选来源及字段 → 样例纯预览 → 保存、审核发布策略 → 启用触发器。标准字段全部显式选择，业务字段支持嵌套值、对象、数组与整正文。运行前同时验证触发器固定 Schema、映射固定 Schema 和策略规范化输入；规则从 `request.amount` 或 `request.data.amount` 取映射值。

下面为示意请求，不是生产凭据或已执行配置：

```json
{
  "name": "订单风险触发器",
  "connection_id": "登记的Kafka连接ID",
  "connection_revision": 1,
  "topic": "order-risk-events",
  "policy_id": "目标已发布策略ID",
  "initial_position": "LATEST",
  "enabled": true
}
```

首次数据源/Topic 订阅必须选择 LATEST 或 EARLIEST；已有订阅继续消费原位置，不因新增策略重置。LATEST 指消费者首次成功初始化时的 broker 末尾，不保证等同页面点击时间。各分区首次位置先持久保存，重启不能重新计算 latest。最多保存512个分区、同 Topic 最多100个策略；批量/客户端预算由运行配置控制。

同一订阅与策略不能重复创建。公开连接修订固定，切换须先停用全部触发器，通过订阅 CAS 修改，保留 source_id、消费组和位置。Broker 地址变化或 Topic 重建请新建数据源，避免新数据复用旧坐标。凭据由既有连接服务实时解析，当前代次未验证固定修订则拒绝，不保存另一份秘密。

## API、权限与恢复

`/admin/riskcenter/kafka/triggers` 提供目录、创建、详情、PATCH、enabled 和 revisions；`/admin/riskcenter/kafka/subscriptions` 提供公开订阅查询和停用后的修订切换。读需要 read，变更需要 read + edit，创建/启用另需 execute。后台身份不包含审核、发布或身份管理权限。

消息详情通过 `/admin/riskcenter/kafka/messages/{id}/routes` 分页查看各策略；尝试位于 `/routes/{route_id}/attempts`。恢复调用 `/routes/{route_id}/{retry,reprocess,replay}`，body 复用消息操作命令，要求 read + execute + data.read：

- retry 只补该分支的首次接受，已接受时重读原 run。
- reprocess 基于该分支正式终态运行，明确原版本/当前版，新建正式执行。
- replay 仅允许同分支已关联运行，消费历史快照，不重采集、不外发。

操作回执与派生 run 同事务提交，同幂等键换分支/参数为冲突。新模式经旧整消息 POST 操作会返回 `MESSAGE_ROUTE_REQUIRED`。历史单策略记录和旧回执按原协议可读可恢复，不伪造触发器。

消息目录的 policy/trigger/status 在同一分支内匹配，通过 EXISTS 保持物理消息和原文体积只统计一次。总消息数与策略任务数分别表达；待处理消息数与有拒绝分支的消息数可能重叠。

## 错误与验证

- `KAFKA_INITIAL_POSITION_REQUIRED`：首次订阅未选择消费起点。
- `KAFKA_TRIGGER_CONFLICT`：该 Topic 与策略已绑定。
- `REVISION_CONFLICT`：触发器/订阅或预期凭据代次变化。
- `KAFKA_SOURCE_CONFLICT`：同坐标身份或原文字节发生变化，不覆盖也不确认位置。
- `KAFKA_ROUTING_INCOMPLETE`：异常历史数据缺完整分支，禁止确认，需核验。
- `MESSAGE_SUBMIT_EXHAUSTED`：该分支自动提交预算耗尽，可按原规则人工确认恢复。
- `MESSAGE_ROUTE_REQUIRED / MESSAGE_ROUTE_NOT_FOUND / MESSAGE_RUN_MISMATCH`：拒绝未选分支或混用关系标识。

平台持久化使用 SQLAlchemy ORM 和当前统一建表 SQL。不要在启动或请求中建表，不删除历史事实回退。验证使用隔离 MySQL/Kafka，`tests/integration/test_kafka_triggers.py` 覆盖接收前零误落表、并发启停、原子回滚、多策略独立恢复、固定起点、精确证据与权限；真实 broker 验证见 `test_external_adapters.py`，跳过不能算成功。精确命令和结果在 Trellis 任务 `research/backend-validation.md`。

## 钱包提现订单输入

策略的 Kafka 输入映射可用 `cashier_withdraw_v1_site` 固定钱包站点。来源修订声明 `CashierWithdrawOrderPO` 的字段类型，固定路径依次为 `request_id=/orderId`、`business_id=/orderId`、`subject_id=/userId`、`event_time=/createTime`，自定义 `data` 映射留空。接受前核对站点与 Java 正 Long 玩家 ID，跨站订单成为输入拒绝。支持带时区的 Instant、数值秒和创建时间缺失时的 `createTimeStamp` 毫秒值。

策略输入 `wallet_order` 仅包含回执所需字段。金额从 Kafka 原文字面量按十进制计算 `amount × usdtRate`。缺少金额或非 USDT 订单缺少汇率时，`amount_usdt` 返回空字符串。原币为 USDT 且未提供汇率时保留原金额。订单账户详情和环境上下文不进入策略输入及钱包回执。

## 数字主键与公开资源身份

订阅、触发器和分支的同库关联使用数字主键，公开 API 和消费者配置继续使用独立 UUID。source_id 与 consumer_group 从订阅公开 UUID 构造，不从自增值派生。后台目录续扫按数字主键排序，返回最后候选行的公开 UUID；下一页仅解析该候选身份，不因整页无效配置停止扫描。修订正文和审计载荷只保存公开资源标识。创建先 flush 服务身份和订阅，再建立子行，仍由原用例统一提交。

## 目录运行观测与消息计数

触发器列表及详情增加 consumed_messages、runtime_status。按当前页 trigger_id 批量统计租户内 KafkaMessageRoute 的唯一消息数，复用唯一键保证重投/重试/重新处理不重复计数；不扫描或返回消息正文。历史配置修订不写入这两个实时投影字段。

受管理 Kafka 输入进程在成功 poll（包括空轮询）后上报 RUNNING，启动/消费错误报告 ERROR，退出或轮转清理自己的报告。Redis 有序集合按租户、订阅公开 UUID、订阅修订隔离，每个进程使用随机报告身份；多副本任一有效 RUNNING 优先，单副本错误不覆盖其他健康副本。报告有效期 90 秒，停用配置优先显示 STOPPED，过期或遥测不可用显示 UNKNOWN。无明文连接、凭据、异常正文或消息内容进入缓存；遥测故障不影响接收、位点确认或策略调度。部署此更新需要重启 Kafka 输入进程才会产生心跳；不需数据库结构升级。

## 有界消息字段路由

routing_rule 作为触发器修订内容保存，null 兼容原全匹配。每组最多16条件，ALL/ANY，不执行脚本/正则；JSON Pointer 最长256，比较值最多4096字节，IN 最多64标量。匹配和预览共用 MessageRouteMatcher。缺失字段不会误中 NE；布尔不等同数字；比较输入保留 JSON 类型。原始 JSON 按消息预算解析一次，拒绝重复键、非有限数与过深/非法输入；预览样例上限1MiB。

/kafka/topic-routes 在一个事务中创建同一来源/Topic 的最多100条规则；复用原来源锁、容量、服务身份、策略校验、修订与审计，任何一条失败全部回滚；禁止同一 Workflow 重复绑定。/kafka/routing-preview 仅读取当前租户可见 Workflow 元数据，并对用户样例做条件和 Schema 预览，不落消息/Run，不连接 Broker。

接收在来源锁内计算完整命中集合，之后按原原子路径保存分支；旧消息重投仍使用原集合。所有启用规则均未命中时，保存唯一原文台账 IGNORED / KAFKA_NO_MATCHING_ROUTE 并审计，返回 FILTERED 允许 SDK 确认位点。此明确终态重投不重新匹配；其他零分支异常仍拒绝确认。消息目录支持未命中状态、Topic/来源筛选，台账和统计不因多个规则重复计算物理消息。路由调试不等同 Workflow 执行成功；Schema 不符仍由各 Workflow 输入边界拒绝。

## Topic 直接配置 Kafka 连接

Topic 配置页直接填写 bootstrap_servers、安全协议、SASL 机制与用户名/密码、Topic 和 consumer_group，不再从数据库连接目录选择。支持 PLAINTEXT、SSL、SASL_PLAINTEXT、SASL_SSL，以及 PLAIN、SCRAM-SHA-256/512。Broker 必须是无认证信息的 host:port（含方括号 IPv6），最多20个；TLS沿用消费驱动的证书验证。消费组使用用户输入的原值，保留平台现有全局唯一组约束。

POST /kafka/direct-topics 将 Topic 专属 Kafka 连接、加密凭据、共享订阅、全部路由及审计作为一笔事务提交，复用 ConnectionService.create_in_transaction 的权限与加密边界。连接仅是内部复用存储，不进入数据库管理页面。随机 operation_id 固定此次登记的公开连接 UUID，网络结果未知通过 /kafka/direct-topics/operations/{operation_id} 只读核验；重复提交唯一键冲突，不覆盖原配置。公开响应与配置修订不含用户名、密码或密文。

GET /kafka/subscriptions/{id}/connection 只读返回地址、安全协议、消费组、认证是否配置等元数据。PATCH /kafka/direct-topics/routes/{id} 以订阅和路由双 CAS 原子修改，密码留空不发送 credential，保留原加密认证；修改连接/认证必须有 connections.manage 且停止此 Topic 全部路由。修改时创建新的内部连接快照，保留原连接历史、预算、订阅来源身份和分区位点。已有 Topic 和消费组不可重置；有初始化位点或持久消息后禁止变更 Broker 地址，需新建 Topic 配置。创建新的来源与路由同样要求 read/edit/execute/connections.manage，不放宽原权限。

### 分区批次与恢复

每分区按拉取顺序最多 32 条一事务，批首复验服务身份和凭据代次，共享锁固定订阅、连接和规则。所有子批持久化后每分区一次确认，失败时不跨过未确认记录，重读按源坐标校验。分区撤销会使本轮确认失效，旧单条接收实现保留逐条检查。注册表在批间按 `AGENT_PLATFORM_KAFKA_INGRESS_RECONCILE_SECONDS`（默认 5 秒）独立计时以避免并发关闭 SDK。路由扫描在同事务内跳过锁定行并处理，每条独立提交后唤醒。

共享配置锁允许同一分区交接期间两个消费者并发提交相同坐标。原文唯一键冲突时回滚整批，再开启一次新事务，重新检查配置、摘要和已冻结分支。再次失败则向上传播，入口不提交位点。验证见 `tests/integration/test_kafka_triggers.py`。
