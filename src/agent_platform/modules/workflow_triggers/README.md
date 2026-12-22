# 任务与触发器管理

一级导航位于工作空间与连接资源之间：定时任务、Kafka消费触发器、HTTP API触发器、WebSocket触发器。触发器只决定何时、由哪个实例调用哪一个Workflow；脚本、Skill、策略、Agent和MCP等工具的串联仍在Workflow中配置、发布与追踪。

## 现有调度与Kafka

定时任务沿用`/schedules`、ScheduleService及其逻辑时间、重叠/漏轮处理和触发历史。新建页面仅提供Workflow执行目标，可选择当前发布版本或固定版本。已有Agent分析、扫描及回放计划仍可读取和管理，未删除历史记录或修改旧内部协议。列表批量读取关联Workflow名称，不逐行查询。

Kafka消费触发器沿用`/kafka-triggers`、Topic订阅、消息台账和KafkaRouteService。每个实例只有一个policy_id，即一个Workflow；同一消息可以分别命中多个实例，但消息正文不能改选实例的Workflow。原消费位置、固定修订、消息去重和恢复机制保留。

## HTTP和入站WebSocket

本模块新增两个实例目录：`/http-triggers`和`/websocket-triggers`，管理接口共用`/admin/riskcenter/workflow-triggers`，通过kind=HTTP或WEBSOCKET分页。实例固定一个Workflow和一个接入应用，配置只保存公开引用，不签发或复制应用秘密。更换绑定需创建新实例，原运行归属不转移。

创建需要applications.manage，使用operation_id按租户及操作者幂等；同标识不同正文409。资料/启停修改使用expected_revision。新实例默认暂停，启用要求Workflow已发布且未暂停、接入应用启用。管理目录/详情和触发历史使用原read权限；运行详情与逐节点证据继续走原运行权限。

调用地址：

- HTTP：POST `/rpc-api/riskcenter/workflow-triggers/{id}/invoke`
- WebSocket：连接`/rpc-api/riskcenter/workflow-triggers/{id}/ws`

均使用接入应用的长期Bearer凭据。HTTP必须提供Authorization和JSON正文。WebSocket支持Authorization请求头；浏览器不能设置该头时，连接后5秒内发送：

```json
{"type":"authenticate","access_token":"<应用长期凭据>"}
```

凭据不放URL，不接受管理Cookie或管理令牌代替应用凭据。收到ready后发送与HTTP相同的事件正文：

```json
{
  "request_id":"调用方唯一请求标识",
  "business_id":"实际业务编号",
  "subject_id":"事件主体",
  "event_time":"2026-12-04T00:00:00Z",
  "data":{}
}
```

事件字段沿用ExternalEvaluationCommand，data提供Workflow的业务输入。HTTP返回202运行摘要和Location；WebSocket返回type=accepted及同一运行摘要。两者表示已持久接受，最终结果通过原/rpc-api/riskcenter/evaluations/{run_id}查询；管理后台使用/runs/{run_id}查看逐节点追踪。WebSocket不持有事务等待整个Workflow结束，断开不会取消已接受运行。

单个WS会话最多100条事件，空闲60秒关闭；每帧重新认证并扣除原应用/租户/全入口共享预算，凭据禁用后下一帧即拒绝。文本大小沿应用预算，认证帧1024字节；单进程最多32个连接，等待额度0.25秒。重连后使用原request_id核验或幂等重试。

## 事务、幂等与来源事实

ApplicationEvaluationService继续拥有正式接受事务、应用身份、共享速率与并发预算、Workflow固定发布版本和RunAccessContext。本模块通过EvaluationAcceptanceGate窄接口，在应用锁之后锁定并复核触发器，再由原RunService接受；触发器状态更新使用同一行锁。暂停先提交则拒绝新事件，接受先提交则已接受运行继续执行。

request_id仍在同一应用及Workflow场景内幂等，同一实例重试返回原Run，不同实例不能认领同一request_id对应的运行。WorkflowTriggerRun与Run同事务保存实例、接受修订和运行归属；HTTP/WEBSOCKET来源由可信入口固定，不能由正文填写。Workflow自身暂停拒绝新接受，不破坏原幂等回执或已接受运行。

HTTP和WS共用原应用结果投影及后台发送前复验，不重新引入scope、逐字段授权或新的凭据体系。新入口也不绕过Workflow审核发布和工具自身授权/人工确认。

## 部署与验证

新表为workflow_trigger与workflow_trigger_run，模型已登记bootstrap.models。完整schema.sql及manifest.json来自当前ORM，升级后运行结构检查。API及Worker需使用同一代码版本。

Vite的/rpc-api/riskcenter代理已开启WS升级；部署反代需转发Upgrade/Connection并设置匹配的读取超时，见docs/deployment-guide.md。测试包括前端TriggerPages.test.tsx、真实MySQL的tests/integration/test_workflow_triggers.py，及现有Kafka/计划/应用接入回归。WS集成通过真实ASGI协议及独立生命周期数据库池验证；本地还通过真实Vite→API网络升级验证认证拒绝。Kafka测试注入标准化接入记录，不将其描述为新建现场Broker的验收。
