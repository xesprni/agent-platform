# ZEN 与 JDM 配置指南

## 原生格式

顶层 `nodes`、`edges` 都是数组。节点需要唯一 `id`、`name` 和受支持的 `type`。连线使用 `{"id":"e1","type":"edge","sourceId":"in","targetId":"expr"}`；`type` 固定为 `edge` 以兼容当前可视编辑器。输入、输出节点不用伪造业务 `kind`。

`expressionNode.content.expressions` 是 `{id,key,value}` 对象数组。`key` 为输出字段，`value` 为 ZEN 表达式文本；它不是 Python 或 JavaScript 语句。示例中的 `value` 读取输入对象的同名字段，输出为 `copy`。不要用模板插值替代表达式语法。

## 三个可验证示例

1. 将 `examples/expression.jdm.json` 保存为规则文件 `expression.jdm.json`。输入 `{"value":23}` 返回 `{"copy":23}`，用于验证字段传递。
2. 将 `examples/table.jdm.json` 保存为 `table.jdm.json`。`hitPolicy="first"` 按顺序选择首个命中行；输入列 `field="value"`，单元格条件 `"< 0"` 检查该输入；空条件作为兜底行。输入 `-3` 输出 `{"category":"NEGATIVE"}`，输入 `0` 输出 `{"category":"NON_NEGATIVE"}`。输出单元格是表达式，字符串必须保留内部双引号。符号分类仅用于演示，没有风控阈值含义。
3. 同时保存 `nested.jdm.json` 与 `expression.jdm.json`。前者 `decisionNode.content.key="expression.jdm.json"` 引用后者。输入 `{"value":47}` 返回 `{"copy":47}`。仅保存父规则而遗漏子文件会被检查拒绝。

## 连接到业务编排

下面只是业务图的节点片段，不能作为完整 JDM 文件上传：

```json
{
  "id": "evaluate",
  "kind": "ruleset",
  "config": {"rule_ref": "expression.jdm.json"},
  "bindings": {"value": "request.value"}
}
```

后续 `output` 节点可使用 `{"copy":"nodes.evaluate.copy"}` 获取结果。声明匹配的输入/输出 schema，并让 `rule_ref`、JDM 输入字段和绑定字段一致。缺失路径不是空值默认，不应靠忽略错误掩盖。

使用完整策略包时采用当前 `schema_version: 2`；上述节点片段不包含包版本、所有节点、规则字典及其他配置。不要把例子当作业务策略的完整替代。

## 先判断再查询

在业务画布使用“条件分支”`branch` 和配对“分支汇合”`merge`，实现黑名单命中直接拒绝、未命中才取后续数据。条件只读取本节点绑定的局部字段，按顺序首次命中；全部为假进入默认出口。汇合为每条路径配置相同结果字段，仅选中路径的绑定会被读取。具体字段、完整策略、嵌套和受管维护动作见 [条件分支与分支汇合](branching.md)。

不要给普通 output 同时绑定所有互斥路径，也不要靠 `quality.required=false` 把跳过结果当成 null；分支合并由专用 merge 负责。

## Kafka 消息作为输入

Kafka 消息结构在触发器的 `message_schema` 定义；画布“Kafka 消息输入”将选定字段映射到标准执行请求，映射随策略 `kafka_inputs` 发布。它发生在规则执行前，后续业务节点继续使用 `request.<字段>` 和普通 `bindings`。消息路径采用 JSON Pointer，例如 `/order/amount`；节点路径仍为 `request.amount`，两种语法不能混用。

按 [Kafka 输入指南](kafka-input.md) 区分消息 Schema、规范化 `input_schema`、预览和实际运行，并使用成套消息/Schema/策略示例。不要把纯 JDM `inputNode` 当作 Kafka 消费节点，也不要在 JDM 中连接 Broker。

## 可选执行兜底与对外投递

在画布“执行兜底”中启用并填写静态 JSON 对象，或通过 `rules.patch_draft` 的具名动作设置。以下只是结构示意，REVIEW 不是平台默认值，具体结果必须由用户确定并满足策略 `output_schema`：

```json
{"action":"set_fallback","value":{"result":{"decision":"REVIEW"}}}
```

该动作放入 `actions` 数组，与真实 `change_id`、`expected_revision` 一起提交。清除采用 `{"action":"clear_fallback"}`；不能传任意 JSON 路径或填 null 假装关闭。配置保存在策略包 `fallback`，经相同保存、检查、审核与发布，已接受运行仍使用旧固定版本。

仅最终执行失败或超时使用兜底；可重试阶段先执行原重试。规则未命中没有额外分支，空结果不自动视为失败。输入拒绝、权限拒绝或撤销、主动取消、快照完整性错误不兜底。决策表空条件默认行属于正常业务规则，与执行兜底是不同配置。

启用兜底的新策略对外结果事件使用 `schema_version: 2`：`result` 是可消费结果，`result_source` 为 EXECUTION/FALLBACK/NONE，`execution_result` 是原执行结果，`execution_status` 和 `error` 保留真实失败事实。API 的 `result` 仍为原执行结果，读取 `effective_result` 获取可消费结果；不能把两套协议中的同名字段混用。

投递仍使用已有 `outputs`，并遵守目标的 `statuses` 和 `sources`。若只选择 SUCCEEDED，失败/超时兜底不会送达；核对 FAILED/TIMED_OUT 及下游 v2 支持。Redis 的 `result.*` 读取可消费结果，`event.execution_result` 可查看原结果。补投复用固定事件，不重新执行规则或读取新配置。模拟/回放可以显示兜底，但真实失败结论仍保留且不外发；不要把兜底出现当作规则验证通过。

## 工具维护流程

按当前工具目录授权使用 `rules.list/get`、候选读取/创建、`rules.rulesets.list/get/upsert/delete`、`rules.patch_draft` 和数据操作工具。规则文件删除若仍被业务图或嵌套决策引用，应先处理引用；不能强行删后跳过检查。

保存时提供实际读取的候选修订。固定候选会话允许部分工具省略候选身份时，以当前 schema 为准；不要自行追 latest 或把冲突修订替换成猜测值。`data_operations.validate` 是静态检查，`execution_status=NOT_RUN` 不代表已成功取数。`rules.check`、`rules.simulate`、`rules.submit_review` 和 `rules.publish` 各自仍有权限、证据与人工门禁。

## 上游资料

- [GoRules ZEN 官方仓库](https://github.com/gorules/zen)：引擎和 JDM 的上游实现。
- [GoRules 规则组件说明](https://gorules.io/components)：决策表、表达式和条件路由的概念介绍。
- [GoRules JDM 编辑器仓库](https://github.com/gorules/jdm-editor)：可视编辑器的上游实现。

这些链接用于解释通用概念；最新上游已出现其他版本与能力。当前项目支持范围以包内平台边界、锁定依赖及实际检查为准，不照搬最新 README 中的功能或安装版本。
