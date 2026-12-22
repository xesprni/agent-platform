# Kafka 触发器输入与结果输出

Kafka 输入通过平台触发器限定数据源、Topic 和目标策略。同一数据源/Topic 的多个策略共享稳定订阅和一份原文，各策略分别保留接受、尝试、运行及恢复证据。仅登记 Kafka 数据连接不会开始接收，也不会将其全部消息写入台账。

## 受管理输入

先在平台登记 Kafka 数据连接并创建触发器，明确 Topic、策略和首次订阅起点。组合容器默认启动接入进程。若要拆分部署，在组合容器中设置 `AGENT_PLATFORM_KAFKA_INGRESS_ENABLED=false`，并用以下命令启动独立进程。

```sh
AGENT_PLATFORM_KAFKA_INGRESS_ENABLED=true python -m agent_platform.entrypoints.kafka_triggers
```

上述命令是部署示例；进程仍需要正常的平台 MySQL 与密钥配置。来源地址、安全协议和秘密由 ConnectionService/DatabaseCredentialResolver 从登记连接解析，不能通过消息正文指定 tenant、actor、broker 或任意连接串。连接公开修订固定，秘密代次每轮重验；停用、软删或轮换使旧客户端排空，清理未确认时不提前归还额度。

未配置策略消息映射时，输入保持评估请求的业务字段，例如：

```json
{"request_id":"order-20261028-01","business_id":"ORDER-001","subject_id":"customer-1","event_time":"2026-10-28T08:00:00Z","data":{"amount":100}}
```

策略与场景由触发器指定。历史正文可以保留 scenario 字段，但它没有改变路由的权限。新增触发器只参与后续首次接入的消息，不给已保存原文自动补执行。

自定义业务消息可在停用触发器声明 `message_schema`，再在策略画布配置 `kafka_inputs` 字段映射，审核发布后启用。消息先通过到达时触发器 Schema 和策略固定来源 Schema，再映射为上述请求并验证策略 `input_schema`。配置错误不会回退旧协议；完整示例、纯预览和既有 Skill 升级方式见 [内置 Skill](../../modules/agents/builtin/zen-jdm/references/kafka-input.md)。

### 持久接收与确认

顺序为：读取启用订阅 → SDK 拉取对应 Topic → 短事务再次核对订阅、连接和匹配触发器 → 原子保存单份原文与全部处理任务 → 明确提交该分区 offset+1。接收回执 STORED 表示完整任务已持久化，区别于策略接受或执行成功；NO_ROUTE 不保存原文且不确认位置。事务或 broker 确认失败时回退本批尚未安全处理的预取坐标，重读以 MySQL 源坐标去重，绝不覆盖旧原文。

输入进程同时启动 MySQL 分支恢复循环，因此 Kafka 确认后进程退出仍可接受各策略运行，不要求 broker 再投递。每个策略独立采用既有提交次数、deadline 和退避预算；某一策略暂时失败不阻止其他策略。策略首次成功接受时固定已发布版本，恢复沿用历史事实。人工重试、重新处理和快照回放见[消息模块](../../modules/messages/README.md)及触发器模块说明。

### 起点与资源预算

首次 Topic 订阅必须显式选择 LATEST 或 EARLIEST。LATEST 是消费者首次成功初始化分区时的末尾，EARLIEST 是 broker 当前最早保留位置；不是按事件时间查询历史。每个分区首次起点先存 MySQL，再 seek；重启或重平衡优先使用已提交 offset，否则使用已保存起点，不会重新计算 latest。位置已经被保留期清除时明确报 KAFKA_OFFSET_UNAVAILABLE，不自动跳到最新或最早。新增分区同样初始化有界持久起点。

参数前缀为 AGENT_PLATFORM_KAFKA_INGRESS_：

| 参数后缀 | 默认与用途 |
| --- | --- |
| ENABLED | false，显式启动受管理进程 |
| MAX_CONSUMERS | 16，每进程客户端上限，非 broker 物理 TCP 数量 |
| CATALOG_PAGE_SIZE | 50，有界候选游标，过滤空页仍继续扫描 |
| BATCH_SIZE / SUBMIT_BATCH_SIZE | 50 / 50，拉取及 MySQL 分支恢复批量 |
| POLL_TIMEOUT_MS / TICK_SECONDS | 200 / 1，轮询等待及循环间隔 |
| TIME_SLICE_SECONDS | 30，容量不足时按订阅轮转，位置仍由 broker/MySQL 保留 |
| STOP_TIMEOUT_SECONDS | 10，有界等待实际关闭，超时保留 draining 与额度 |
| START_TIMEOUT_SECONDS | 30，包含首次分区初始化的单客户端总启动预算 |
| MAX_FETCH_BYTES | 16MiB，SDK 拉取额度，实际保存/执行预算仍由消息服务裁决 |

同一来源跨修订和秘密代次共同计数，并同时遵守连接自身 Kafka 租约容量、来源连接/并发及进程客户端上限。超出容量等待时间片，不按策略建立额外消费组。每轮最多建立一个 SDK，避免整页慢来源阻塞已有订阅；存量检查与关闭则在有界范围内并行。容量是单进程约束，不宣称跨机器全局配额。已保存原文超限、二进制、墓碑与 header 的事实继续遵守消息模块预算，不能截断后伪称完整。

## 旧输入迁移

旧 python -m agent_platform.entrypoints.kafka 入口不再接受 AGENT_PLATFORM_KAFKA_INPUT_TOPIC。配置旧输入会在建立 broker 客户端前报 KAFKA_TRIGGER_MIGRATION_REQUIRED。先停止旧输入写入者，再登记平台连接与触发器，明确消费起点并启动受管理进程；不允许新旧入口并行无条件消费。

旧 source_id、身份、集群、消费组与位置只能在明确核验后接续，系统不会猜测映射或自动重放既有历史。集群/Topic 重建必须使用新来源身份，不能让新 offset 覆盖旧事实。本模块不提供 Topic 管理、跨集群迁移或重置位置工具，也不删除旧消息和运行证据。

## 旧 Kafka 结果输出

python -m agent_platform.entrypoints.kafka 继续提供旧 outbox 结果输出，环境变量采用 AGENT_PLATFORM_KAFKA_ 前缀。保持 ENABLED、BOOTSTRAP_SERVERS、OUTPUT_TOPIC 和独立 SERVICE_TOKEN；如原配置同时有输入，迁移后移除 INPUT_TOPIC。受管理输入不需要该服务 token。

输出服务身份每次领取和发送前实时认证，需要 read；默认仅发送本身份提交的 RULE 终态，PUBLISH_ALL_TENANT_RUNS=true 才扩展至该租户。服务 token 不等于 broker 用户密码，不能交给消息或页面。安全协议及 SASL/TLS 参数继续使用既有 KafkaSettings。

补偿扫描不可变 RULE 终态，插入唯一 outbox，事务外等待 broker ack 后持 token 标记 SENT。每轮最多 BATCH_SIZE，DELIVERY_LEASE_SECONDS 必须长于 REQUEST_TIMEOUT_MS。结果包含固定事件及 policy/run 摘要，不包含输入、trace 或凭据；新 outputs 三目标与旧扫描的排除规则保持不变。

Kafka 输出仍是至少一次：broker 已确认但 MySQL 尚未记账时，重启可重发同一 event_id="risk-result:<run_id>"，Kafka key 为 run_id；下游以稳定 event_id 去重，producer 幂等模式不替代跨系统业务去重。改变目的地可能重新导出授权历史，必须按运营范围配置。

## 验证

消费者单元测试验证未持久接收/NO_ROUTE/取消/提交失败均不提前确认、分区起点跨重启固定、凭据换代、重平衡边界、目录空页续扫、容量轮转及 draining 未释放额度。真实 MySQL/Kafka 测试独立创建随机租户和 Topic，验证零接入、多策略分支、跨重启 offset、最新起点与旧 outbox ack 窗口。

```sh
.venv/bin/pytest tests/unit/test_managed_kafka_consumer.py -q
AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP=127.0.0.1:29092 .venv/bin/pytest tests/integration/test_external_adapters.py -q
```

地址仅是独立本机验收示例，数据库与密钥通过受保护环境注入；未配置真实 Kafka 的跳过不能算作验证成功。实际执行结果记录在任务 research/consumer-validation.md。
