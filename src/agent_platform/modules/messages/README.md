# Kafka 消息台账与恢复

本模块负责逐条 Kafka 输入的持久接收、提交事实、人工恢复和消息/运行关联。运行算法、Worker 状态、快照与版本校验仍由 `RunService` / `ReplayService` 管理；Kafka adapter 只提供认证来源和 broker 元数据。平台读写使用 SQLAlchemy ORM，结构由迁移 `k27a01b6c901` 维护。

## 入口与数据流

`KafkaInputService.accept(InputRecord)` 每次验证服务身份，再调用 `KafkaMessageService.receive` 保存原始 value/key、有序重复 headers、broker 毫秒时间、摘要及公开场景范围。null 与空字节不混淆。原文字段默认延迟加载，列表只读元数据。

第二个短事务锁定消息，通过 `RunService.accept_evaluation` 原子保存/复用 run、消息关联、提交尝试和审计。数据库异常或取消整笔回滚；首事务的 RECEIVED 记录仍在。相同源坐标重读复用消息，不同坐标的相同业务请求分别保存消息但可以共用 run。run 已接受而关联尚未提交的退出不会留下孤立运行。

新消息的评估正文必须在顶层提供 `business_id`，用于订单、申请等业务对象关联，不能从 request_id/subject_id 推测。缺失、空白、非法类型或超限与其他非法评估输入一样持久拒绝，保留完整原文，不创建无编号运行。相同业务编号允许不同 request_id 的多次评估。

只有持久 ACCEPTED/REJECTED 才返回可提交 offset 的回执；RECEIVED/SUBMIT_RETRY_WAIT 不能推进。暂时未发布、版本不可读等错误保存后继续由 Kafka 重读恢复。服务身份撤销或数据库不可用停止推进，不伪造拒绝回执。

`RunOrigin` 由可信入口注入，HTTP/KAFKA/SCHEDULE/REPROCESS 与 UNKNOWN 分开；不增加客户端可填写来源字段。`GenericRunCommand` 原摘要契约不变。历史来源缺失保持 UNKNOWN。

## 预算与错误

- `AGENT_PLATFORM_KAFKA_MESSAGE_STORAGE_MAX_BYTES` 默认16 MiB，含 value/key/headers，最大16 MiB。另限制1000个header及每个header名1024字节。
- `AGENT_PLATFORM_KAFKA_MESSAGE_MAX_BYTES` 仍是业务处理限额。超过处理限额但在保存预算内，保留完整原文并拒绝执行；超过保存预算保留真实长度/摘要及 TOO_LARGE，绝不保存截断正文冒充原文。
- `AGENT_PLATFORM_KAFKA_MESSAGE_SUBMIT_MAX_ATTEMPTS` 默认20次，`AGENT_PLATFORM_KAFKA_MESSAGE_SUBMIT_DEADLINE_SECONDS` 默认3600秒；它们是平台运行参数（Settings），并非模型字段。自动恢复每次固定5秒退避，达到预算持久拒绝为 `MESSAGE_SUBMIT_EXHAUSTED` 并允许人工新确认再试一次。过期/次数耗尽不删除历史尝试；人工失败回执不自动重发。
- 永久非法 JSON、超限、越权场景不会循环自动重试。数据库暂时不可用时记录可能保持 RECEIVED，恢复后重新处理；无法写库期间不保证即时写入错误诊断。
- JSON 边界直接校验解码后的原始值，拒绝 NaN/Infinity、浮点溢出和孤立 Unicode 代理字符。不能先用 DTO 的 JSON 序列化校验，因为其可能将非有限数归一化为 null，而后续 ORM 仍持有原非法值，导致毒消息持续阻塞分区。
- `KAFKA_SOURCE_CONFLICT` 表示同坐标的身份/字节元数据变化，入口停止并要求排查 source_id；不能覆盖原事实。

## 人工操作

`MessageOperations.execute` 要求 read + execute + data.read，身份由 HTTP 注入。消息行锁串行化同消息操作，幂等范围为消息/当前操作者/请求键；同键异参数返回冲突，同键失败返回同一 FAILED 回执。

- RETRY：重试尚未接受的消息或预算耗尽记录。已接受只关联首个 run；永久拒绝不得自动修复原文。
- REPROCESS：来源必须是本消息首个正式终态 run，新建正式运行。默认 ORIGINAL 固定原发布版本；CURRENT 在锁定策略后固定当前发布版本。使用当前操作者权限、新 as_of/deadline，重新取数。内部 request_id 使用操作ID，原业务 request_id 保留在 inputs，历史 run/证据不修改。
- REPLAY：仅允许本消息已关联运行，复用 ReplayService，原版本或显式候选均只消费历史快照。接受 run 和关联原子提交，已有 control/Worker 的 REPLAY 队列实际执行。响应的 ACCEPTED 不是运行完成，也不外发结果。

REPROCESS/REPLAY 均继承源运行明确保存的业务编号；可选 `business_id` 用于为无编号历史源关联新的运行，不能修改源记录，且与已知源编号不一致时拒绝。未填写该可选字段时，旧人工操作回执仍按原摘要重读，不重复产生副作用。

新操作、INITIAL 首运行与提交尝试分别保存。`KafkaMessageAttempt` 是接受阶段尝试；`RunAttempt` 是 Worker 运行尝试；二者不能合并计数。

## API 与页面

公开 HTTP 为 `/admin/riskcenter/kafka/messages`：列表、`/{id}` 摘要、`/{id}/payload` 原文、`/{id}/operations`、`/{id}/attempts`，以及 POST `retry/reprocess/replay`。`GET /admin/riskcenter/runs/{id}/messages` 验证运行可见性后反查关联消息。

列表支持 policy_id、unclassified、status、source_id、created_from/to、limit/offset。时间需要时区、范围不能倒置；未归类与指定策略互斥。旧消息通过固定首 run 的策略展示归属，但不回填历史原文。列表与 total 使用一致过滤并稳定排序，默认30条/最大100条。

`/statistics` 用同筛选返回消息总数、积压、拒绝、缺失原文、保存字节和最早积压时间。只聚合元数据，不加载原文；可供容量/积压告警，未实现自动清理或归档。原文独立 data.read 授权，不能从列表绕过。base64 是完整字节权威表示，UTF8不可解码时 value_text 为null。

## 验证

`tests/integration/test_kafka_messages.py` 使用真实 MySQL 验证同坐标并发、不同消息共run、null/空字节/重复header、过滤/权限、暂时失败、同事务退出恢复、预算与人工重试、原/当前版本、异步Worker快照回放及错误来源拒绝。

`tests/integration/test_external_adapters.py` 使用真实 Kafka 验证 offset 重启恢复和结果至少一次协议。输入的重启测试传递真实 broker 的 key/headers/timestamp，证明元数据摘要在同坐标恢复时保持一致。另回归 test_run_workloads 与 test_legacy_bundle_execution，证明新来源上下文不改变旧摘要和回放预算。

运行示例（仅隔离验收环境）：

```sh
source /tmp/ap-kafka-delivery-validation.env
.venv/bin/pytest tests/integration/test_kafka_messages.py tests/integration/test_external_adapters.py -q --tb=short
```

没有配置真实 Kafka 时相关 broker 测试会跳过，不能当作已验证收发。新模块的测试、命令和实际结果见任务验证记录。

## 受管理触发器消息

新受管理输入按[触发器模块](../kafka_triggers/README.md)接入。`KafkaMessageService.receive_locked` 在调用方事务内共用原文保存预算与源坐标校验；原文及全部命中策略任务同时提交后，由新入口的独立 `STORED` 回执确认 Kafka。前文旧 `InputReceipt` 的 ACCEPTED/REJECTED 确认规则继续适用于历史适配路径，不能混用两种回执。

新消息 `routing_mode=TRIGGER`、`subscription_id` 明确，父行不保存唯一策略/首运行。详情通过 `routes` 查看各策略记录，按 route_id 重试/重新处理/回放；旧整消息 POST 与旧内部 process/process_locked 均拒绝处理新模式。单份原文列表不展开成重复消息，策略/触发器/状态必须命中同一分支，统计另给 `total_routes/pending_routes/rejected_routes`，并区分物理消息数。

## 内部身份与公开投影

消息、分支、尝试和操作使用数据库自增数字主键，同库 message/route/run/actor 关联均使用数字键；HTTP、审计资源引用和操作回执继续返回独立 UUID。公开 UID 只在资源边界解析，非法值返回不存在，不交给数字列隐式转换。`receive_locked` 返回事务内 `KafkaInbox`，调用方使用其数字 `id` 创建完整分支；公开 `receive` 仍返回 `uid`。目录通过有界批量投影关联 UID，不逐行取数，也不读取运行 bundle 或消息原文。后台身份停用后的拒绝审计引用原真实身份，审计上下文没有执行权限。
