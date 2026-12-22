# Agent风控维护工具

管理台“工具与MCP”按类别、名称或说明查找工具。内置工具与自定义连接在选择资源范围、保存并发布新修订后，由新会话或明确采用该修订的会话使用。[默认 Grafana MCP](deployment-guide.md#默认-grafana-mcp) 由部署统一提供，新运行无需逐个绑定，查询仍需人工确认。

## 新增20项

| 用途 | 工具 |
| --- | --- |
| 策略生命周期 | rules.create_policy、rules.list_versions、rules.list_drafts、rules.rollback、rules.delete_policy |
| 规则集维护 | rules.rulesets.list/get/upsert/delete |
| 图与绑定 | rules.patch_draft |
| 数据操作 | data_operations.list/get/upsert/delete/validate |
| 连接发现与检查 | connections.list/get/test |
| 数据库执行核验 | database.receipts.list/get |

斜杠表示多项独立工具。保留原28项，总目录48项；配置用点分名，SDK将所有点替换成下划线。目录提供输入schema、权限、副作用和人工确认说明。

## 授权与维护流程

默认策略维护范围selected使用permissions.policy_ids，空选不授权。显式tenant只扩大可信当前租户的策略维护，创建还需选择新建工具和编辑权限；固定会话目标继续进一步收权。历史分析仍使用明确选择的policy_ids和原计划窗口，切换范围保留原历史选择。

connection_ids授予发现/配置维护；database.execute另需database_connections固定账号连接、修订和预算。名单仍需list_scope。模型不能填写身份、凭据、连接串或租户。

1. rules.list/get读取策略，list_versions/list_drafts发现版本与候选；历史正文继续rules.get(version)。
2. 创建候选或读取明确候选revision，局部维护规则集、数据操作，再用patch_draft修改相关图、schema及固定绑定。
3. data_operations.validate静态检查，rules.check/diff检查整包、真实证据及差异。
4. 真实模拟用rules.simulate并提供业务编号；取数必须满足已发布基线及当前授权。
5. submit_review提交人工审核；人工批准精确内容后，publish经人工确认发布。

写入使用expected_revision，冲突重新读取评估，不自动覆盖；绑定会话仅从固定上下文及本run已提交回执推进。保存使旧检查/批准失效。v2不完整草稿可逐步维护，包完整时原服务可补合法默认值。被引用组件删除拒绝，先显式解除引用，不静默级联或补业务阈值。

## 静态检查、线上动作和未知结果

validate返回VALID/INVALID及execution_status=NOT_RUN，没有访问源端、生成模拟run或采集业务数据，不能当真实质量证据。新SQL/HTTP草稿仍须先完成人工治理，原模拟限制保持。connections.test验证指定修订可用性，需要connection.manage；不代表业务查询或数据质量通过。失败或取消只在预算内尝试清理，清理超时不能据此认定源端资源已关闭。

rollback只回到已审核历史版本，要求当前版本及原因；delete_policy使用明确期望生效版本（发布前可显式null）和原因，软删保留历史。回退/删除/发布强制人工确认，定时分析模式不能调用。

database.receipts仅读取当前可信Agent运行内已持久化的私人执行事实及固定账号绑定，不访问源端、不重发SQL。UNKNOWN/PENDING/ACCEPTED不等于回滚或完成，不能换调用标识自动重发未知写入。停用连接不抹除事实，当前身份、Profile和运行仍须有效。

本轮真实依赖与前端验证分别记录在Trellis任务rule-policy-data-tools的verification.md，不把静态检查或合成UI响应当源端验收。
