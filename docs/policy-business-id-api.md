# 业务系统按业务 ID 查询策略执行

## 提交评估

所有新正式评估必须提供顶层 `business_id`，表示订单、申请等业务对象编号。它是1—160字符的字符串，保留大小写与前导零，拒绝空白、首尾空白及控制/不可见字符。`subject_id` 继续表达用户或账户；`request_id` 继续负责一次请求的幂等。

接口为 `POST /admin/riskcenter/risk/evaluations`，继续使用现有 Bearer 身份和 execute 权限。以下仅是协议示意，场景、事件时间和 data 必须替换为实际已发布策略要求的输入：

```json
{
  "request_id": "evaluation-order-0001-attempt-1",
  "business_id": "ORDER-0001",
  "scenario": "withdrawal_risk",
  "subject_id": "customer-001",
  "event_time": "2026-10-27T11:00:00Z",
  "data": {"amount": 1000}
}
```

返回202表示运行已受理，不能当作风控计算成功。普通运行响应包含 `business_id`、运行 ID、请求编号、场景、固定策略和版本、状态、结果/错误及时间。

重复传输同一次请求保持相同 request_id 和完整输入，返回原运行。对同一订单重新评估使用相同 business_id 和新的 request_id，产生独立记录。同 request_id 更换业务 ID 返回409幂等冲突。

## 最新执行详情

```http
GET /admin/riskcenter/risk/evaluations/latest?scenario=withdrawal_risk&business_id=ORDER-0001
Authorization: Bearer <既有访问令牌>
```

场景和业务 ID 都必填，按精确值匹配。返回最新提交的正式评估，包括排队、运行中、失败或取消；不会用更早成功结果代替。没有可见记录返回404/EVALUATION_NOT_FOUND。业务 ID 放查询参数时应进行 URL 编码。

## 执行历史

```http
GET /admin/riskcenter/risk/evaluations?scenario=withdrawal_risk&business_id=ORDER-0001&limit=30&offset=0
Authorization: Bearer <既有访问令牌>
```

响应结构为 `{"items": [...], "total": 2}`，按提交时间及运行 ID 倒序稳定排序。limit默认30、最大100，offset非负。无匹配返回空列表。查询只包括正式 RULE 执行，不包含模拟/离线回放；模拟和回放可在管理台运行目录按业务 ID 筛选。

两个查询均要求 read，租户来自可信身份，不能通过参数选择其他租户。响应不含原始输入、trace、取数快照或完整策略包；这些证据仍通过原运行详情下的独立 data.read 接口读取。已有按 run_id 查询接口继续有效。

## 其他入口

- Kafka消息使用同一正式评估字段，缺编号会保留消息原文并明确拒绝，不能以其他字段猜测补充。
- 定时规则参数提供 business_id；DATA_SCAN每个事件都提供自己的 business_id，缺失批次不推进游标。
- 人工/MCP/Agent模拟明确提供业务 ID。固定样例模拟必须使用样例定义 `inputs.business_id` 的相同值，不能为通过检查改变原期望结果。
- 回放和重新处理继承源运行的已知编号；源缺失时显式提供，只关联新运行。显式值与已知源不一致返回 BUSINESS_ID_MISMATCH。
- 已接受的历史运行缺编号时响应为null，不自动回填。新结果事件包含已保存编号，旧冻结投递载荷保持原样。

## 常见错误

| 条件 | 结果 |
| --- | --- |
| 正式请求缺字段、null、错误类型或非法字符串 | 422边界校验拒绝 |
| 内部新策略执行没有可解析编号 | BUSINESS_ID_REQUIRED |
| 回放/重处理指定不同于已知源的编号 | 409/BUSINESS_ID_MISMATCH |
| 相同请求键改变业务 ID 或其他输入 | 409/IDEMPOTENCY_CONFLICT |
| 最新查询无可见正式执行 | 404/EVALUATION_NOT_FOUND |
| 缺少读取或执行权限 | 403/FORBIDDEN |

本轮验证环境按用户授权直接升级了已发布配置和样例；这不是开放给业务系统的发布版本编辑能力。实际验证记录见[业务 ID 验收](validation/policy-business-id.md)。
