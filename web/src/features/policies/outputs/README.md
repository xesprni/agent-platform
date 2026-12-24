# 策略结果输出编辑器

`PolicyOutputsEditor` 编辑唯一 PolicyBundle 草稿的 `outputs`，从策略编辑器“结果输出”进入。配置与策略一起保存、审核和发布；不会直接写外部目标。`ConnectionPicker` 只选择同类受管理连接的固定修订；Kafka/Redis 凭据在连接管理填写，策略正文只有引用。

支持多个 Kafka、Redis 或 MySQL 目标，分别配置正式运行来源、终态和重试预算。MySQL 使用固定专用结果表。无 `outputs` 的历史策略保持无输出，不新增字段改变旧摘要。输出默认值和类型由 `scripts/export_openapi.py` 生成到 `api/generated/outputDefaults.ts`，运行 `npm run api:generate` 同步，`api:check` 验证。

Redis 支持 String、Hash、List、Set、Sorted Set、Stream；Key 与 Hash/Stream 字段名支持模板，值/成员/分数支持字段路径或固定 JSON 值。例如 Key `workflow:{source.customer.id}`、值 `result.score`。路径只可引用 `source`、`result`、`event` 和数字下标，不允许表达式代码。模板与字段路径错误就地显示；未应用 JSON 文本和未完成映射阻止保存。Hash/Stream 至少一项映射，Sorted Set 必须有分数；TTL 默认 7 天，从投递意图生成时起算。

`RedisOutputFields` 管理类型相关映射，`OutputValueEditor` 管理路径/常量切换。业务校验最终由后端负责，缺失字段、错误类型和连接冲突返回明确拒绝，不静默写到替代 key。

验证：`npm run test -- src/features/policies/outputs` 覆盖自定义 key、来源/结果字段、Hash 映射、Sorted Set 分数和多个目标。


历史响应使用 `resultOutputReadSchema` / `bundleReadSchema`：仅兼容旧 MySQL 输出的非空 `connection_ref`，保留原引用、扩展字段和服务端内容摘要；不修改数据库或已发布正文。字段类型、Kafka/Redis 连接及目标映射仍校验。当前 JSON 应用与 `policyApi.save/createChange` 使用严格 `bundleSchema`；非法新提交在发请求前给出字段路径和原因，校验不替换提交正文。

已发布输出只读展示旧连接，隐藏要求编辑的通用错误。可编辑草稿提供“改为应用库输出”，只移除当前 MySQL 目标的旧引用，其他预算、范围、输出和连接快照保留。创建新草稿的确认弹窗列出旧输出编号及引用，默认不勾选纠正；明确选择后仅转换新请求副本，取消不修改来源。创建成功但刷新失败继续只读重试，不再次创建。

相关回归还包括 `features/policies/api.test.ts` 与 `PolicyOperations.test.tsx`：HTTP200历史详情/列表可读、原正文与摘要保留、当前保存/创建严格且不发非法请求、明确纠正与取消、创建后只读恢复。

在“结果输出”展开“输出消息结构”，选择投递目标即可查看、复制该版本的消息正文 JSON Schema。自定义 Kafka 目标直接展示策略的 `body_schema`。历史钱包 v1.0 展示从后端冻结契约生成的完整 Schema，包含订单号、决策、模块和元数据。平台通道按兜底状态展示 v1 或 v2 事件，策略 `result` 的业务约束保留独立的引用根。

“Kafka 消息映射”可编辑 `key`、`body`、`body_schema` 和可选摘要配置。历史钱包格式可显式复制到新草稿，原环境、连接、主题、来源、终态与重试预算随草稿保留。配置应用到草稿后，上方 Schema 随之更新；正式发送使用受理运行时固定的版本。参见[结果投递契约](../../../../../src/agent_platform/modules/deliveries/README.md)。
