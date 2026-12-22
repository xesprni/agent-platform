# Workflow 执行节点

Workflow 复用现有版本化业务 DAG、检查/人工审核/发布、统一 Run、映射与 trace，不建立第二套状态库。现有 `/policies` 路由和业务接口保留兼容；前端入口显示为 Workflow，规则集是流程节点之一。

## 节点与数据流

- `tool`：从已登记内置工具目录选择一个工具，直接把本节点 bindings 解析出的对象作为参数，使用既有 BuiltinToolDispatcher 与业务网关。数据库绑定、资源范围、实时身份验证保持原协议，不接受模型或节点填写凭据。
- `policy`：引用策略公开 ID 和已发布 version。使用统一 RunService 接受独立 RULE 子运行，继承业务编号，固定原版本后由原 Worker 执行；返回 `{result, run_id}`。
- `agent`：引用 Agent 公开 ID 和已发布 revision。使用 ConversationService 创建独立幂等会话并发送消息，由原 DeepAgents Worker 执行；文本模式使用 task_template，JSON 模式同时传入完整映射对象。返回 `{result, run_id, thread_id}`，可在运行/会话页面继续追踪。

SQL/Doris/HTTP 数据读取、ZEN 决策表、LLM、转换、分支/汇合和输出继续使用原节点。MCP、Skill 和需要人工确认的工具沿用 Agent 的配置、工具授权及中断协议；本次没有新增绕过确认的直接 MCP 调用。工具节点目录会明确标示不可直接执行的审批工具。

例如 `request → tool → policy → agent → output`，参数映射形如 `nodes.tool.total`、`nodes.policy.result.score`、`nodes.agent.result`。每个执行节点必须声明对象 output_schema；编译检查图依赖与已声明字段类型，运行时再次验证输出。模板只允许 `{input}` 或已绑定的局部字段名。

## 执行与恢复

运行时通过端口注入图调度器，编译器不连接数据库或调用工具。工具执行前通过既有 RunSnapshot 日志原子预留发送权，完成日志及最终结果均固定；已有未决请求禁止自动补发。结果必须持久化并重读后才供后继消费。回放不初始化网络适配器，只读取节点配置和输入摘要精确匹配的原结果，缺失即失败。

子运行沿用原领取、心跳、取消、租约与 Agent 单写入者协议。内联领取原 Worker 避免父任务占满 Celery 池后子任务无法运行；重复派发仍由 claim 拒绝重复领取。父关系保存在既有 RunSnapshot，子截止时间收紧到父级；策略/Agent 调用链最大四层。Agent 人工等待保留在真实子运行中，父节点等待其完成，仍受父流程及节点超时约束。超时不等于外部动作回滚，已经结束的父流程不会因后续批准自动重跑。

逐节点 trace 包含实际映射输入、输出、耗时、错误和证据键，子运行编号与会话编号在节点输出保留。执行记录支持按 Workflow 筛选全部运行、正式执行、模拟和回放。

## 验证与部署边界

- `tests/unit/test_workflow_nodes.py`：编译拒绝、工具与 Agent 映射、节点 trace、纯证据回放、输入变化拒绝补发。执行端替身仅证明图层契约。
- `tests/integration/test_workflow_execution.py`：真实 MySQL、工具网关、DeepAgents、checkpoint 及策略子运行；仅模型传输使用确定性替身，不代表外部供应商验收。
- `web/src/features/workflows/WorkflowGraph.test.ts`：真实画布协议往返保留固定引用与映射。

本次不新增业务表，无数据库结构升级。需要同时更新 API、Worker 和前端，否则旧 Worker 不认识新节点；旧运行、草稿和已发布策略不自动改写。当前仅本地改造，测试环境尚未部署。

## 流程管理与状态控制

流程目录 `/policies` 使用 `business_domain` 表示归属业务。多个流程可归入同一域，保留各自的唯一执行场景 `scenario`。目录按业务域精确筛选，可与名称搜索组合并分页。旧版 API 的 `business` 参数继续按执行场景子串查询。历史记录缺少业务域时显示“未归类”，可在列表操作中设置归属。

状态由当前发布指针和暂停开关投影：无版本为 `UNPUBLISHED`（创建完成），有版本且运行开放为 `PUBLISHED`，有版本且暂停为 `PAUSED`。列表发布入口只选择 `APPROVED` 候选，调用原发布服务；草稿检查和人工审核没有快捷绕过路径。已暂停流程的“发布”恢复当前已审核版本；修改发布新版本本身不清除暂停开关。

`PATCH /policies/{id}/state` 要求 `publish` 权限、所见 `expected_active_version`、`expected_revision`、目标 `paused` 和操作原因。状态与 `policy.pause/resume` 审计在同一事务提交，与新执行接受使用相同父行锁。修订冲突应重读，不覆盖他人操作。暂停阻止新的正式API、Kafka、策略子流程与计划运行；已接受运行及同请求幂等读取不受影响，草稿模拟和历史回放仍可使用原快照。

`GET /policies/{id}/operations` 有界分页投影本流程及其候选的原审计事件，含动作、操作者、结果及时间，不返回审计原始载荷、候选正文或凭据。候选公开号是二进制存储，查询通过ORM表达式规范成审计文本资源号，避免漏掉草稿与审核日志。全程保持租户过滤，无逐行查人查询。

前端使用 `WorkflowDirectoryFilters`、`WorkflowStateActions`、`WorkflowPublishDialog` 与 `WorkflowOperationsDialog` 装配；状态动作绑定身份和所见修订，发布重试固定幂等键，写入成功而重读失败时只重读。目录列宽固定，名称、业务和说明单行省略，复用公共 `EllipsisText` 的悬停、键盘聚焦与触屏点击浮层查看全文；小屏使用表格横向滚动。

部署前执行状态增量，说明见 `sql/README.md`。验证入口：`tests/integration/test_workflow_management.py`、`web/src/features/policies/WorkflowManagement.test.tsx`。

## 入口投影

WorkflowCompositionReader通过GET /policies/{policy_id}/entrypoints只读投影当前租户的真实入口：Schedule.definition.parameters.policy_id、KafkaTrigger.policy_id及HTTP/WEBSOCKET WorkflowTrigger.policy_id。先校验Workflow归属，再分组计数和限量查询，每类最多20条，返回公开ID/名称/类型/启停；不暴露应用凭据、连接配置或请求参数。该接口不会创建触发器、发消息或执行流程，权限沿用read。无数据库结构变更。

### 客服知识检索节点

在画布添加知识库节点并选择资源修订，将问题文本绑定到 `query`。无论由触发器受理还是在草稿中人工模拟，节点都通过同一知识库服务在运行租户内执行。命中时输出 `matched`、`answer`、`reason` 和 `citations`，后续判断节点使用 `matched` 分流。未命中或存在歧义时走人工处理分支。资源已停用、引用不存在或执行账号无权读取时产生节点错误，Trace 可区分资源故障与业务未命中。历史回放使用原运行保存的答复及引用修订。

应用凭据触发时，Worker 复核已受理运行与应用、策略和服务身份的绑定，并以 `execute` 和 `data.read` 检索固定修订。应用凭据不能用于读取管理台知识库目录。运行重试会再次检查原命中的条目是否已撤下；已撤下的答复停止投递至后续节点。离线历史回放继续展示原始证据。
