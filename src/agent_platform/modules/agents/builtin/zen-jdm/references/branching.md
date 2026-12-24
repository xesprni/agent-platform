# 条件分支与分支汇合

外层业务画布使用 `branch` 与配对 `merge` 决定后续取数是否发生。分支按声明顺序首次命中，未命中进入默认出口；汇合只读取所选路径。原生 JDM 的 `switchNode` 只控制规则文件内部路径，不能阻止外层已执行的查询。

## 输入与节点

使用可信请求字段或上游数据节点的布尔业务信号，不依赖已下线的名单功能。完整示例见 [条件短路](../examples/branching-policy.json) 与 [嵌套条件](../examples/branching-nested-policy.json)。其中 `matched` 与 `needs_review` 是示意条件；真实决策条件应来自可信业务数据，不能允许不可信请求自行决定是否审核。

示例输入：`{"merchant_id":"example-merchant","device_id":"example-device","matched":true,"needs_review":false}`。

1. `precheck` 读取 `request.matched`。
2. `eligibility_branch` 将 `matched` 绑定到 `nodes.precheck.matched`，配置条件出口 `blocked` 和默认出口 `continue`。
3. 命中时进入 `reject` 生成 REJECT/REVIEW_SIGNAL；未命中时访问 `signals`，再进入 `normal_result`。
4. `result_merge` 对应 `eligibility_branch`，各出口映射相同的 `decision` 与 `reason` 字段，再送往输出。

业务图声明 `control_flow_version:1`。控制边含 `source_case`，不能只按起点、终点识别不同出口：

```json
{"source":"eligibility_branch","target":"signals","source_case":"continue"}
```

每个汇合的 `branch_ref` 指向配对分支，`case_id` 必须完整覆盖所有条件和默认出口；字段只能来自本路径或合法公共上游。嵌套汇合先完成内层，外层未选时整个内层跳过。条件必须返回布尔值，求值错误不能当作 false。

## 受管维护

先读取候选全文及真实 `expected_revision`，用 `rules.patch_draft` 批量提交相关动作：

```json
{"action":"set_control_flow_version","value":1}
```

配合 `upsert_node`、`add_edge`、`remove_edge` 修改完整节点和边。调整出口时同步更新边和汇合映射，移除节点时处理消费者。数据操作和连接继续使用既有组件工具并固定真实连接修订；示例连接 UUID 与 `signals.example.invalid` 仅为离线占位，实际使用前必须替换。

`value:null` 仅用于已移除所有分支配置后撤销控制版本，不用于绕过图校验。每批最多50项；冲突后重读草稿并核对差异。完整候选修改后执行 `rules.check`，按原审核发布流程生效。

## 执行与回放

匹配路径可正常返回 REJECT，属于成功执行；异常仍遵守原失败治理。查看轨迹中的分支选择与 SKIPPED 原因，结合来源调用次数证明查询被跳过。

| 示例情况 | signals 调用次数 |
| --- | --- |
| matched=true | 0 |
| matched=false，普通示例 | 1 |
| matched=false，嵌套示例 needs_review=true | 0 |
| matched=false，嵌套示例 needs_review=false | 1 |

重试和回放复用固定请求及原始证据，不补采原来未执行的路径。候选修改导致选择新路径但无原始数据快照时，应返回 `SNAPSHOT_MISSING`，不得偷偷查询当前数据。模拟继续遵守已批准数据操作与固定资源边界。
