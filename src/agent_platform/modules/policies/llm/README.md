# 策略 LLM 节点

此模块为主策略 DAG 提供无会话的模型执行能力。`PolicyLlmConfig` 定义固定模型、提示词、输出、工具/Skill选择及预算；`PolicyLlmExecution.evaluate` 接收编译计划、节点局部输入与独立可信执行上下文。`PolicyRunner` 保持调度职责，原生 ZEN JDM 仍只做纯计算。

配置示意（模型及 Skill 别名必须对应真实资产版本，不可直接拿此示意发布）：

```json
{"kind":"llm","id":"analysis","bindings":{"message":"request.message"},"config":{"llm":{"model_ref":"fixed_model","model_id":"registered-model","task_template":"{message}","tools":{"builtin":["rules.list"]},"permissions":{"policy_ids":["真实策略UUID"]}}}}
```

`assets.py` 批量核验精确资产修订、摘要、租户、当前存活状态及模型端点/能力，凭据仅在发送前经资产服务解析。`PolicyNodeAccess` 从接受运行的固定包生成窄 `ToolConfiguration`，不制造 Agent Profile。既有 Agent 适配仍要求真实 Profile/线程。`PolicyToolEligibility` 统一判定可选内置工具的资格。工具由 `BuiltinToolDispatcher` 复用原网关和业务事务，数据库账号实际权限不另加只读约束。

节点不接受自定义 MCP 绑定。[默认 Grafana MCP](../../../../../docs/deployment-guide.md#默认-grafana-mcp) 按运行固定授权，工具上限大于零时自动装配。目录发现和查询都计入节点预算，发送前复验身份和 `data.read`。模型请求与工具结果由原步骤日志固定，恢复和回放复用已完成证据。

`adapters/policy_llm` 根据固定模型配置选择 Chat Completions 或 Anthropic Messages。Messages 使用 `x-api-key`、`anthropic-version` 及原生工具和 JSON Schema 格式。两种协议均复用进程 HTTP 客户端，关闭重试，限定响应字节和请求总时间。固定 Skill 使用 `SkillPresentationPlan` 和 SDK 文本分页工具；不依赖 LangGraph 的宿主上下文，也不提供文件写入或脚本执行。`policy_llm_max_concurrency` 控制进程物理模型请求并发，默认8；节点期限包括等待配额和工具时间。

`DbLlmJournal` 在父 run 锁和 fencing 下原子预留唯一发送权，RunSnapshot 分别保存不可变 pending/done；无完成记录即 `LLM_OUTCOME_UNKNOWN`，不会自动重发。实际用量缺失时保留输入字节估计和最大输出预留；所有模型、工具与子调用上界共同计入节点预算。每节点最多8MiB步骤记录，单记录和最终输出最多1MiB。trace超过2KiB的单项正文以明确省略标记和摘要代替，完整正文仍在步骤证据。

最终快照保存固定组件/输入/授权身份、原包摘要、结果、轨迹及支撑记录摘要。完整写入重读后才消费。恢复可从已完成步骤纯重建投影；回放通过 `SnapshotBatchReader` 批量核验并复制支撑记录，不解析当前模型凭据、构造模型或执行工具。缺证据、摘要不符、权限撤销、超预算和未知执行分别返回安全错误码。子模拟/回放沿已有父工具回执关系限制祖先重复策略和最多4层，预留子图完整预算且不乐观退款；回放子运行不预留物理模型调用额度。

验证：`tests/unit/test_policy_llm_contract.py` 覆盖静态协议、模板、预算和传输；`tests/integration/test_policy_llm_execution.py` 在隔离 MySQL 下验证模型/工具循环、Skill文本包、真实账号DDL/DML、并发发送权、取消、旧attempt、防重、撤权和回放。商业模型质量不由协议替身测试证明。
