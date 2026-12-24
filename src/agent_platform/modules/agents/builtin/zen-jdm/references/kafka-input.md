# Kafka 消息 Schema 与画布输入映射

## 使用顺序

1. 在管理台创建策略和停用的 Kafka 触发器，绑定数据连接、Topic、策略，并明确首次消费起点。停用状态可绑定未发布策略；启用仍要求已发布策略。不要为定义 Schema 提前消费消息。
2. 在触发器中声明消息 `value` 的 JSON Schema。根必须是对象，填写字段类型、嵌套结构、必填和说明；保存会产生触发器新修订。它既服务于字段选择，也参与执行前校验。
3. 在策略画布打开“Kafka 消息输入”，选择本策略的触发器及所见 Schema。为四个标准字段和 `data` 业务字段选择消息来源，按需要显式合并规范化输入类型。同一策略有多个触发器时分别配置。
4. 粘贴不含敏感数据的样例，查看自动映射预览。预览只构造请求，不消费 Kafka、不创建运行，也不执行规则或发送结果。`execution_status=NOT_RUN` 不能解释为策略执行成功。
5. 保存候选，完整检查并使用规范化输入模拟，走既有人工审核与发布流程，再启用触发器。实际消息需同时满足固定 Schema、映射和请求契约。

映射属于整个策略，不属于单个上下文节点。多个 `context` 节点仍分别通过普通 `bindings` 选择规范化 `request` 字段，不会各自重读或重新转换 Kafka 消息。

## 三种输入定义

| 定义 | 所属资源 | 作用 |
| --- | --- | --- |
| `message_schema` | 触发器修订 | 声明 Kafka value 的原始结构并在执行前校验 |
| `kafka_inputs` | 策略候选与发布版本 | 按触发器将消息字段映射为标准执行请求 |
| `input_schema` | 策略候选与发布版本 | 声明规范化 request 的结构，包含展开的业务字段 |

不要用原始消息 Schema 覆盖策略 `input_schema`。后续规则集/JDM 的输入由业务节点 `bindings` 再次显式选取；JDM 不直接接触 Kafka、凭据或 Broker。

## 标准字段与 JSON Pointer

`request_id`、`business_id`、`subject_id`、`event_time` 均需显式映射。前三项是字符串；`event_time` 是带时区的日期时间字符串，平台会归一化为 UTC。`scenario` 来自可信触发器，正文不能指定策略、租户或执行身份。`business_id` 不从事件 ID、用户 ID 或其他字段猜测补齐。

映射源采用 JSON Pointer，例如 `/order/amount`；画布提供字段选择。对象字段名中的 `/` 和 `~` 分别编码为 `~1` 和 `~0`。数组可映射整体，也可指定 `/items/0/id` 这样的非负下标；不支持通配、负下标、脚本或表达式。空 Pointer `""` 只可用于业务字段，表示把整个消息对象放入例如 `data.payload`。

`data` 的键为目标业务字段，值为来源 Pointer。例如 `{"amount":"/order/amount"}` 产生 `data.amount`，后续节点可写 `{"value":"request.amount"}` 或 `{"value":"request.data.amount"}`。标准字段及 `data` 本身是保留目标名，不得作为自定义业务键覆盖。

每个显式映射的路径都必须存在，即使消息 Schema 未将该字段列为必填。可空值必须符合声明；不会自动应用 `default`、转字符串或补业务值。配置了映射但校验失败时，不回退为标准消息协议。

## 可验证的合成示例

- [消息正文](../examples/kafka-message.json)：合成订单消息，金额为 `1000`。
- [消息 Schema](../examples/kafka-schema.json)：对应的嵌套字段、类型与日期格式。
- [策略包](../examples/kafka-policy.json)：当前策略格式 `schema_version=2`，消息映射子契约 `schema_version=1`，规则集将金额原样输出。

示例中的触发器 UUID `00000000-0000-4000-8000-000000000001` 与修订 `1` 仅用于离线验证，不是已存在的生产资源。使用时从授权来源工具读取真实触发器、精确修订、Schema 和摘要，整体替换该来源引用；不能仅换 UUID 而保留不匹配的 Schema。示例里的 ZEN 表达式与通用表达式示例一致，只复制输入，不定义决策阈值或业务决策。

示例映射关系：

| 消息来源 | 标准请求/业务字段 | 后续节点路径 |
| --- | --- | --- |
| `/eventId` | `request_id` | `request.request_id` |
| `/order/id` | `business_id` | `request.business_id` |
| `/userId` | `subject_id` | `request.subject_id` |
| `/time` | `event_time` | `request.event_time` |
| `/order/amount` | `data.amount` | `request.amount` |
| `/order` | `data.order` | `request.order.id` 等 |

给定示例消息，纯规则结果应为 `{"business_id":"EXAMPLE-ORDER-001","amount":1000}`。这一结果用于校验字段传递；实际接入仍需真实绑定、版本、权限和部署环境。

## Agent 工具步骤

在工具目录已授权时，先读取当前候选，再用 `rules.kafka_input_sources.list` 分页发现绑定到本策略的触发器，用 `rules.kafka_input_sources.get` 读取明确修订的 Schema 与字段目录。目录不会自动启用触发器或连接 Broker；触发器创建与 Schema 编辑仍在管理台进行。

用 `rules.patch_draft` 的 `upsert_kafka_input` 动作保存一个映射，参数键为 `mapping`；移除使用 `remove_kafka_input` 与 `trigger_id`。两者都使用所见候选修订，不接受任意 JSON 路径写入。映射包含 `trigger_id`、`source_revision`、`source_schema`、`source_schema_digest`、`request` 和 `data`；Schema 正文和摘要必须匹配真实来源修订。

`rules.kafka_inputs.preview` 使用未保存映射、人工样例和规范化 `input_schema` 做静态预览。预览成功后仍要保存、检查和模拟。新增工具必须在 Agent 的固定授权工具列表中显式启用；拥有本 Skill 不等于获得这些工具，也不等于获得 Skill 管理权限或人工批准能力。以工具实际 schema 为准填写候选身份和修订，不能从正文制造执行身份。

## 修订、失败与兼容

触发器 Schema 修改只影响后续首次接入的消息。已经接入的分支保留当时的触发器修订；映射同时保留画布选字段时的来源 Schema。执行前校验这两个固定契约，兼容变化可继续通过，不会仅因启停或改名增加了修订号就拒绝。画布提示 Schema 更新时，需要显式采用并重新检查、审核发布映射。

一个 Topic 的多个策略共用一份原文，各分支独立接受与执行；校验拒绝不等于原文保存失败，不阻塞其他策略。查看精确分支尝试中的版本和字段诊断，原始值只在有原文权限时读取。不能用新版 Schema 重算后把结果称为历史诊断。

没有该触发器映射时继续使用标准评估消息协议；历史触发器未声明消息 Schema 时保持原行为。已接受分支复用原运行。重新处理沿原运行的规范化输入及既有原版/当前版选择；快照回放不再次解析消息、不读取最新映射或补采数据。

当前消息 Schema 支持有限 JSON Schema 2020-12 结构：明确类型、对象 properties/required/additionalProperties 布尔值、数组 items/长度、标量 enum/const、数值范围和字符串长度、date-time，以及标题/说明。引用、组合/条件 Schema、正则、动态属性和其他未开放关键字会被拒绝。额外字段是否允许由 additionalProperties 决定，省略时允许。不能假设任意 JSON Schema 扩展都会执行。
