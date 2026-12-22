# Agent 规则工具网关

`RuleToolGateway(database, settings, runner)` 只暴露 `RULE_TOOL_SCHEMAS` 中的具名工具。模型只能提供 schema 声明的业务参数；tool_call_id、RunClaim 与 AgentConfig 由可信运行工厂注入。没有 approve 工具，publish 必须读取真实人工审核记录。

每次调用，包括读取已有回执，都执行当前运行 token/租约/deadline 的 fencing，重新读取账号 enabled/permissions，与 RunClaim 的原权限取交集，并校验固定 Profile 的策略维护范围。默认 selected 下空 policy_ids 不授予任何策略；显式 tenant 只扩大当前可信租户的维护，history仍使用原policy_ids。Agent没有人工批准入口。

`AgentToolReceipt` 的唯一键为 run_id/tool_call_id。原9项规则工具在正常固定配置下保留历史规范化参数摘要；rules.list仅在调用侧额外收紧维护范围时将有效范围纳入摘要，避免旧宽页的items或total泄露，窄范围新调用仍可稳定重放。新增工具摘要绑定原始参数及有效资源范围，可信会话补全不改变摘要；历史正文不改写，不查询当前目录替换旧成功。同一 ID 改参返回 TOOL_IDEMPOTENCY_CONFLICT；相同调用恢复时复用已保存结果。非模拟工具在同一事务中锁 run、执行 `RuleService(..., autocommit=False)` 和保存回执；任何错误使副作用与回执一起回滚。发布/回退额外使用由 run_id/tool_call_id 摘要生成的稳定幂等键。

模拟先原子保存固定子 SIMULATION run 与 PENDING 回执，然后释放父事务，通过 SimulationService 和正式 Runner 执行真实取数；最后再次 fencing 并写 COMPLETED 回执。重放复用同一子 run 与快照，不重新创建运行。取消父 run 或撤权后，已有回执同样不能绕过权限。外部数据操作不持有父 run 数据库锁。

工具参数：

| 工具 | 参数 |
| --- | --- |
| rules.list | offset、limit |
| rules.get | policy_id、互斥可选 change_id/version |
| rules.create_draft | policy_id、bundle、可选 base_version |
| rules.save_draft | change_id、expected_revision、bundle |
| rules.check | change_id、expected_revision、可选fixed_sample_runs/replay_run_ids |
| rules.submit_review | change_id、expected_revision |
| rules.diff / rules.publish | change_id |
| rules.simulate | change_id、expected_revision、business_id、inputs |

离线历史回放由 ReplayService 与 `/admin/riskcenter/replays` 提供；规则工具目录目前不新增独立 replay 工具。工具输入边界与返回值均为已验证 JSON，异常使用脱敏 DomainError，不输出底层 SQL 或凭据。

`tests/integration/test_core.py` 验证并发重复工具调用只创建一个草稿、同 ID 改参冲突、人工审核不可伪造、Profile 范围、实时撤权、重复发布及模拟复用固定子 run。测试使用真实 MySQL 行锁与唯一约束。

## 模拟取数权限

模拟返回 trace，因此 HTTP/MCP/Agent 统一要求 execute + data.read，执行已有模拟也不能绕过该权限。Agent还须获得固定策略维护范围与connection_ids，连接授权比较实际 ConnectionSnapshot.id，不能把bundle字典别名当连接ID。

新模拟必须显式提供业务编号，不从 inputs、主体或工具调用 ID 推测；统一接受服务保存实列并设置根输入 `request.business_id`。旧模拟调用只有已存在相同原参数摘要的持久回执时才能重读固定子运行，缺编号不能产生新模拟。固定样例门禁比较完整输入，因此样例定义的 inputs 也必须包含与模拟使用值一致的 business_id，不能忽略该字段放宽证据匹配。

`AgentSimulationAccess` 限制所有 SQL/HTTP/Doris DataOperation 必须与候选 base_version 已人工发布的操作及连接快照完全相同。没有发布基线或新查询返回 SIMULATION_OPERATION_NOT_APPROVED；新分析查询应使用受授权的 Doris 工具，纳入正式数据操作必须先完成人工治理。特征、规则、输出变化仍可在既有获批取数基础上模拟。

Doris 另按 Profile binding 和实时 Grant 检查数据库、表、列、固定连接 revision 与预算。由于正式 Runner 执行的是原操作 SQL，模拟禁止原 SQL 包含星号，避免“校验器安全展开而执行器仍运行原 SELECT *”的差异。数据读取前、结果返回前及缓存回执复用都会再授权。

真库测试覆盖未授权连接别名拒绝、实际已批准 SQL 查询执行、任意新 SQL 拒绝、Doris 已批准查询仍受当前表列/星号限制及缓存撤权。`test_agent_rule_lifecycle.py` 通过实际 DeepAgents 图、MySQL Saver/Store 和规则工具完成创建草稿/检查/送审/人工批准/恢复发布，并验证新旧 run 使用不同固定版本；只有模型网络传输是确定性的测试替身。


## 内置注册表与历史工具

`BuiltinToolRegistry` 将真实 Rule/Doris/History schema 装配为具名描述符；配置发布、管理目录、SDK wire 名和工具工厂共用该注册表。新增工具必须登记实际网关、权限提示和副作用/强制中断属性，未知名称直接拒绝，不会回退成另一类工具。目录提示不替代各网关的 fixed scope 与 live 身份/Profile/资产授权。

`database.execute` 另属 `database` 类别，使用 `SqlExecutionCommand`，SDK 名为 `database_execute`，声明可能产生源端副作用。工厂只解析参数并注入固定账号绑定、运行上下文和 SDK 调用 ID，再调用 `SqlExecutionService`；不创建第二套连接或回执服务。账号模式不读取旧 Doris 表列 Grant；旧 Doris 工具继续原协议。执行未知异常原样传播以停止图，描述明确要求先核验回执/源端，不自动重发。详细绑定、预算与恢复行为见 [Agent 模块说明](../README.md#固定依赖与会话采用配置)。

历史能力为 `history.list`、`history.trace`、`history.replay`、`history.report`，复用 `AgentHistoryGateway` 的分页窗口、固定轨迹、精确回放和确定性报告；没有自动批准工具。详细契约见 [history README](../../history/README.md)。v4可为已选内置工具增加人工中断；rules.publish、rules.rollback、rules.delete_policy与全部外部MCP始终强制人工确认。定时ANALYSIS在目录与真实入口均禁止这三项线上策略动作。

## 名单工具

`AgentListGateway` 提供 `lists.list/get/create/update/delete`、`lists.entries.list/get/create/update/delete` 和 `lists.match`。字段发现、严格联合精确匹配和 CRUD 复用 `ListService`，工具不复制业务状态或执行任意 SQL/Redis 命令。名单工具不强制新增人工中断；有权的人员或 Agent 保存后立即影响新查询，原运行快照不变。

Profile 的 `permissions.list_scope` 为 `selected`（仅 list_ids，空选不授权）或明确的 `tenant`（当前可信租户全部名单，含新建）。`lists.create` 只允许 tenant 范围。旧配置缺字段解释为空范围，不改写历史正文或自动选择工具。目录/定义需要 read，成员原文与匹配需要 data.read，修改另需 edit；身份、Profile/线程、父运行 fence 和固定范围在每次调用及回执重用前实时核验。

名单副作用、审计及 AgentToolReceipt 同一 ORM 短事务提交，同 call 改参返回 TOOL_IDEMPOTENCY_CONFLICT。相同调用恢复复用原结果，新的调用才查询当前名单。事务内查询不等待 Redis；正式策略的独立实时缓存仍由名单查询服务负责。Agent `rules.simulate` 同样检查 list_scope，不能借候选名单节点扩大取数范围。

验证入口为 `test_agent_list_scope.py`（协议/旧配置不扩权）及 `test_agent_list_tools.py`（真实本机 MySQL 的并发幂等、范围、撤权与回滚）。

## 策略、规则集与数据操作维护

策略维护阶段补齐20项工具；当前完整目录另含下述 Skill 工具：

| 组 | 新增工具 | 说明 |
| --- | --- | --- |
| 策略生命周期 | rules.create_policy、rules.list_versions、rules.list_drafts、rules.rollback、rules.delete_policy | 创建不发布；目录返回摘要；回退/软删复用既有版本、CAS、原因和审计。 |
| 候选图 | rules.patch_draft | 具名动作一次保存图/schema/连接或名单绑定；不提供任意JSON指针。 |
| 规则集 | rules.rulesets.list/get/upsert/delete | 只维护指定候选内JDM，删除仍被图或嵌套decision引用时拒绝并给出位置。 |
| 数据操作 | data_operations.list/get/upsert/delete/validate | 复用DataOperation定义及权威固定连接；validate静态检查，execution_status=NOT_RUN。 |
| 连接 | connections.list/get/test | 授权范围内非秘密发现及固定修订；test要求connection.manage，事务外探测并复核。 |
| 执行事实 | database.receipts.list/get | 仅当前run私人事实及固定账号修订，不接受模型指定run_id，不重新执行SQL。 |

新能力不会自动进入旧Profile。permissions.policy_scope缺失时解释为selected，policy_ids同时是所选维护范围及独立history授权；显式tenant允许维护当前可信租户新建策略，但仍可用policy_ids单独选择历史范围。创建策略工具只能在tenant维护且无其他策略会话绑定时执行。创建后由模型显式使用返回ID，服务端不自动切换会话。

组件业务位于changes/CandidateComponentService，Gateway中的CandidateToolAdapter只处理协议和本次触及资源授权。绑定连接只接受alias/id/revision并读取权威快照；引用操作时检查snapshot.id，新增来源节点同样检查其连接/名单。不会把connection_ids当数据库账号执行修订绑定。

组件工具的change_id/expected_revision可在固定候选会话省略；SDK侧schema也允许省略。Gateway只用接受时上下文及本run已提交顶层id/revision回执补全，再转换成严格业务Command。其他编辑者推进修订返回REVISION_CONFLICT，不能追latest。无绑定会话必须显式给出修订。保存保留未触及显式业务配置，同时遵循RuleService既有合法默认规范化；当前v2不完整草稿可以逐步补齐，旧协议不能借此进入执行。

同一模型批次的多个写工具可能都携带同一旧修订。当前候选仍等于本run成功回执推进的修订时，后续旧参数由`CandidateRevisionArgumentMismatch`区分，公开码仍为REVISION_CONFLICT，但以安全ToolMessage提示读取候选并重新评估剩余修改。原CAS不变，不自动替换参数或重放成功操作。真实外部修改、没有本轮推进证据、模型指定未来修订、身份/范围/fence失败继续拒绝。真实SDK/ORM回归见`tests/integration/test_agent_candidate_revision_feedback.py`。

例如以下为工具业务参数示意，change_id引用已读候选，revision须为实际所见值：

```json
{
  "change_id": "已读取的候选ID",
  "expected_revision": 3,
  "actions": [{
    "action": "set_input_schema",
    "value": {"type": "object", "properties": {"amount": {"type": "number"}}}
  }]
}
```

推荐流程为发现策略/候选→局部维护→data_operations.validate（静态）→rules.check（完整检查）→rules.simulate（允许的已发布取数基线）→送审→人工批准→确认发布。新SQL/HTTP不经该模拟旁路执行；数据库账号工具的分析执行也不自动成为策略模拟证据。

组件写入、旧检查/批准失效、审计和Agent回执使用同一ORM事务。CANDIDATE_COMPONENT_IN_USE/CANDIDATE_REFERENCE_INVALID说明引用保护；POLICY_SCOPE_FORBIDDEN/CONNECTION_SCOPE_FORBIDDEN/LIST_SCOPE_FORBIDDEN说明固定范围不足。validate的VALID仅表示静态定义有效，NOT_RUN不能当成功取数。UNKNOWN/PENDING回执保留原事实，停用连接不抹除旧执行结果。

协议验证见test_agent_policy_tools_contract；真实MySQL与SDK链路见test_agent_policy_component_tools，包括tenant创建、selected/跨租户、防传入配置扩权、CAS/并发、回执失败回滚、修订推进、真实审核版本回退/软删历史、旧fence、撤权及ANALYSIS拒绝。

## Skill 生命周期管理

`AgentSkillGateway` 提供 `skills.list/get/create/update/delete/list_versions`。正文、附属文件、元数据和启停复用 `AgentAssetService`；软删保留历史，更新 CAS 产生新修订，省略 files 保留原附属文件。get 省略 revision 读取当前资产，显式 revision 只返回对应历史 config；list_versions 分页返回摘要，list 不加载整包正文。

`permissions.skill_scope` 为 selected（skill_ids，空选不授权）或显式 tenant（当前可信租户全部 Skill，允许创建）。管理范围与 AgentConfig.skills 的运行绑定独立；工具不自动绑定新资产、发布 Agent 或替换当前运行固定修订。旧配置缺少 scope 时只在解析中解释为空授权，不改历史正文及 digest。发布时验证创建工具必须有 tenant 范围，指定资产必须同租户且未删除；停用资产可维护以便重新启用。

每次工具执行及成功回执复用前核验固定工具选择、调用侧与固定管理范围交集、父运行 fence、实时身份和 Profile/线程归属。列表授权过滤先于 total 与分页；读取需要 read，写入另需 edit。工具名、原参数和有效范围进入调用摘要，同 call 改参或改范围返回 TOOL_IDEMPOTENCY_CONFLICT。业务修改、审计和 AgentToolReceipt 使用同一 ORM 短事务，回执失败不留下提前提交的资产。

`AgentAssetService(..., autocommit=False)` 参与调用者事务，仅 flush；默认 True 保持原 HTTP 提交行为。部署安装的受信 `create_builtin_skill(..., asset_uid=...)` 入口复用包验证与审计；普通 HTTP 和 Agent 参数不开放自选 UID。安装用例负责可信管理员、稳定标识及并发唯一冲突恢复。

验证入口：`test_agent_skill_scope.py`、`test_agent_skill_tools.py`、全目录工厂输入契约测试和前端 `AgentSkillScope`/`AgentToolCatalog`。运行这些测试的实际结果由任务验证报告记录，不以此说明替代执行证据。

## 普通拒绝反馈与执行阶段

新调用选错固定策略/候选时，动作仍拒绝，但以 `InputRejectedError` 反馈模型继续解释或改回固定目标。已绑定候选的会话不能调用 `rules.create_draft` 创建新候选；需要新草稿时应由用户在页面创建或选择可编辑草稿并进入对应会话，不能提示编辑已发布/归档对象。普通创建基线、明确不存在的模型查找目标、缺真实人工批准等写前拒绝沿同一反馈边界处理，发布/回退的人工中断和真实审核不变。

规则和历史网关先核验可信身份与固定授权。已有回执的同类拒绝、模拟/回放接受后的复验均恢复为原控制错误，不能把已接受子运行或成功事实说成未执行。固定策略/候选引用缺失、隐式生效指针缺失、真实外部修订冲突仍停止；模型明确指定的不存在历史版本可以反馈。历史报告只有在来源仍完整可见、但查询窗口/类型不匹配时才提示修改条件；固定来源丢失或撤权不降级为输入拒绝。工具反馈仅允许模型作出下一步判断，不自动重放、换绑或替换 CAS。

验证见 `test_agent_context_rejection_feedback.py` 和 `test_agent_rule_precondition_feedback.py`：真实 SDK/ORM 拒绝后继续、前序成功不重复、原候选不变，以及已有回执、接受后复验和固定事实丢失的成对负例。

## 共用工具执行授权

`execution_access.ToolExecutionAccess` 将固定工具/资源投影和实时身份授权从具体
Agent会话中分离。Rule、History、List、Skill、Connection和DatabaseReceipt
网关接受构造参数 `access`，业务服务、ORM事务和工具回执仍由同一网关执行。
`ToolConfiguration` 只包含工具绑定和资源范围，不承载模型、记忆、Profile或身份。

默认 `AgentToolAccess` 读取真实Agent固定配置，继续调用
`AgentProfileAccess.require_run`；普通运行不能通过传入一个窄配置绕过它。
策略节点须由装配层提供自己的可信适配，固定选择从接受时节点取得，当前授权
在每次调用和回执复用前核验。适配不得从模型参数选择、不得隐式创建Profile。

`uses_agent_context` 只在真实Agent适配为真。普通策略输入即使包含
`policy_context` 也只是业务字段，不用于补全候选、收窄历史范围或控制工具目标。
数据库业务修改与 `AgentToolReceipt` 沿原事务原子提交；窄授权不改变幂等规则。

`child_accepted(session,claim,child)` 在首次子模拟/回放接受后且父回执提交前执行，
供策略适配检查可信祖先链和收紧预算。钩子失败回滚整笔接受，不先执行子运行。
默认Agent实现不改变现有行为。父子关联由既有回执的run_id及结果中的子run_id保存，
不能把模型传入的父运行ID当作可信关系。

验证入口：`test_tool_execution_projection` 单元测试、`test_policy_tool_execution_projection`
真实MySQL集成测试（含子运行拒绝时的事务回滚），以及
现有Agent策略组件、历史、Skill和名单工具集成回归。测试注入的FixtureToolAccess
仅证明复用边界，生产策略适配的权限和无审批筛选须在LLM节点测试中独立验证。

`builtin_dispatcher.BuiltinToolDispatcher` 是内置工具唯一家族分派入口。
AgentToolFactory保留SDK参数适配、MCP及审批装配，普通内置调用转给dispatcher；
策略LLM同样使用该dispatcher并注入自己的ToolExecutionAccess。`execute`再次检查
固定工具选择和call ID，再路由既有网关/SqlExecutionService/DataQueryService。
`database_schema`只公开固定绑定连接ID与修订，不把可见但未绑定的连接授予执行。
Agent的数据库工作负载保持agent.analysis；普通策略保留可信claim工作负载。

Agent/策略工具触发模拟时，LLM节点必须匹配人工发布基线。即使没有data操作，
也比较完整LLM节点（包括输入绑定/输出Schema）、模型及Skill固定依赖；变化报
SIMULATION_LLM_NOT_APPROVED。普通人工模拟入口仍走自己的权限与治理路径。
