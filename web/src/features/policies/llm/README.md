# 策略主画布 LLM 卡片

本模块只编辑 `PolicyBundle` 草稿，不发送模型请求。`NodeInspector` 装配 `LlmNodeEditor`，所有已应用变更经 `onChange` 回到同一个策略草稿；保存、检查、模拟及发布沿用原策略流程。

- 模型/Skill 目录由资源模块公开 API 分页读取。选择资产和精确修订后，通过版本接口读取完整公开快照，再显式绑定。绑定只包含 `asset_id/revision/digest/config`，不复制凭据或 `created_at`。
- `draft.ts` 以资产 ID 和修订生成别名。复制节点可共享不可变快照；更换一个节点的修订不会覆盖其他节点引用。移除卡片引用不自动删除可能被其他节点使用的快照。
- `LlmToolFields` 读取专用 `/policy-llm/tools` 分页目录，禁用需审批及当前不可用项。`default_mcp` 单独提示部署级 Grafana 查询及预算，不提供自定义 MCP 选择。页外或已下架的既有选择保留并可移除，后端检查仍是执行资格权威。
- 数据库与 Doris 绑定复用 Agent 模块公开的窄编辑器，不构造 Agent 配置。资源范围与 Skill 内容绑定独立。数据库账号模式仅固定连接修订和预算，保持账号实际权限语义。
- 系统提示词和任务模板写入草稿；`{input}` 注入完整绑定 JSON，其他占位符引用绑定后的顶层字段。文本结果为 `{ "text": "..." }`；JSON Schema 配置在节点 `output_schema`。
- 表单使用共享 UI。低频目录首次展开才请求，收起后保留实例。未应用的版本选择和 JSON 由 `PolicyDraftInputs` 保护；输出模式切换取消保留原文。版本响应检查资产/修订身份，请求在选项变化或卸载时取消。
- 默认配置、整数预算和文本长度来自 `api:generate` 导出的后端 `PolicyLlmConfig`。请求边界的 Zod 类型在 `api/llmContracts.ts`，共用工具结构在 `api/toolBindingContracts.ts`。

例如，在“选择输入”中添加 `amount -> request.amount`。进入“执行配置”后选择模型连接，默认展示当前版本，也可展开切换历史版本。如果该版本只有一个模型，先显示其 ID，确认绑定后一起填入。多个模型需要再选择模型 ID。新建 Skill 节点时直接展开技能选择器，原有的技能可按顺序查看、调整或移除。资源选择可以取消，确认后才写入草稿。

在任务模板中输入“审核金额”，用“插入字段”选择 `{amount}`。Agent 和模型共用该控件，支持在光标处插入、替换选中文字和直接输入。服务端只允许局部变量，保留名称 `input` 代表完整输入。需要结构化结果的模型可切换到 JSON Schema 并应用完整 schema。配置进入草稿后仍需检查及发布。

请求失败允许重试，已固定快照不被当前目录覆盖。JSON 应用失败保留编辑原文；能力不匹配和绑定缺失就地提示。现有权限边界负责运行数据读取，`runs/LlmEvidence` 只读展示模型/工具/Skill 步骤、结果未知、usage 未知和历史复用事实，不触发外部 I/O。

验证：`pnpm --dir web exec vitest run src/features/policies/llm src/features/runs/LlmEvidence.test.tsx` 覆盖精确版本、工具禁用/保留、JSON 切换、图复制与引用、证据未知状态；复用组件同时运行原 Agent 绑定/范围交互测试。静态检查使用 `typecheck`、`lint`、`build`、`api:check`。
