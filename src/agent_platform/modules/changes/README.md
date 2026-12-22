# 策略变更与MySQL配置历史

`RuleService(session, settings)` 统一管理草稿、编译检查、人工送审/批准、发布和回滚。HTTP、Agent 与 MCP 应调用此服务，不复制状态转换。策略目录和不可变版本模型属于 `modules/policies/models.py`；编译器由独立引擎模块提供。

## 状态与事务

草稿通过 `expected_revision` 乐观锁保存。合法 bundle 先填充 schema 默认值再计算摘要，保证审批、版本与引擎摘要一致；未完成草稿可保存，但编译检查不能通过。每次保存递增 revision 并清空检查报告、恢复 DRAFT。检查报告明确区分 PASSED、FAILED 和 NOT_RUN；未选择样本不显示回放成功。

`submit_review` 要求当前摘要与策略门禁的必需检查全部通过。`approve` 要求真实 human actor 和独立 review 能力，不接受服务身份或模型填写批准信息。Review 绑定 change/revision/digest/base_version/report_digest 与人工决策，工具目录不应暴露 approve。

`publish` 先预编译，再按 policy→change 顺序锁定；最终验证批准、摘要、检查报告和 active_version 基线，写入新不可变版本、发布记录与审计并原子切换指针。并发发布同一基线仅一个成功；冲突不自动 rebase。相同幂等键的成功发布可安全重读。回滚只选择已发布版本，要求预期当前版本和原因，保留历史版本/结果。

默认用例提交事务。工具副作用幂等收据需要原子性时，构造 `RuleService(..., autocommit=False)`：所有提交变为 flush，内部读取释放步骤不回滚外层事务。调用方持有工具收据/运行锁并统一提交；编译最好在锁前预检，事务内重验精确内容。

## MySQL配置历史

规则、Skill和Agent配置历史统一保存在MySQL：`PolicyVersion`保存已审核的完整规则包与摘要，`AgentAssetRevision`保存Skill原正文与摘要，`AgentProfileRevision`保存原配置、发布时固定的依赖清单与最终摘要。详情、历史、diff和回退复用现有服务；没有额外的镜像表、同步队列或磁盘权威副本。配置保存与发布不依赖Git命令或仓库。

一次规则发布将不可变版本、Publication、审核关联、active_version与审计在同一事务中提交。回退只移动已审核版本指针并保存新的Publication和审计，不覆盖旧版本；相同幂等键不会重复创建发布事实。Skill保存产生新的修订，Agent发布固定模型/MCP依赖，后续编辑不改变旧Skill正文或已发布Profile摘要。

运行时Git写入器、`git_mirror_path`配置和control同步任务已退役。新Publication响应与规则工具发布结果提供`storage: "mysql"`，不再输出Git镜像状态或commit。为保留业务历史，Publication的`mirror_status`、`mirror_attempted_at`、`commit_sha`继续保留，旧值不回写；新记录的内部镜像状态为`NOT_REQUIRED`。旧工具回执按既有幂等契约原样重读，不伪造为本次新执行。已有Git文件由部署方自行归档，本次不删除，亦不再读写。

## 验证

`tests/integration/test_core.py` 验证审核后修改作废、服务身份拒绝批准、并发发布CAS、固定旧运行版本、回退、外层工具事务回滚，以及新工具回执的MySQL存储标识和旧回执幂等兼容。API路径、请求模型见`/openapi.json`。

`tests/integration/test_mysql_configuration_history.py`在无Git命令的空PATH下访问本机隔离MySQL，验证三类配置的精确版本、摘要、新连接池重读、固定依赖、diff、回退、同键幂等和跨租户拒读，并注入发布事务失败证明版本/Publication/指针/审计整体回滚。退役Git的五项专属用例已删除，原日志保留为历史证据；新行为用例的计数及完整回归以当前任务验证记录为准。

## 候选内组件与目录

`CandidateComponentService(session, settings, autocommit=False)`提供规则集和数据操作的
有界目录、单项读取、upsert、delete，以及具名图/schema/绑定patch。契约在
`component_schemas.py`，纯JSON编辑和引用分析分别在`component_document.py`与
`component_references.py`。它们维护原候选，不建立全局规则/数据操作目录或第二套版本模型。

读取需要READ；修改需要READ/EDIT、同租户及明确`expected_revision`。服务先按原
policy→change锁序取得候选，再编辑原JSON副本，最终调用一次`RuleService.save`。
允许当前v2不完整草稿逐步补齐；未触及显式业务配置保留，补齐后仍沿用原保存服务的
合法默认规范化。旧协议、已发布/归档候选及已删除策略不可借此修改。

规则集和数据操作删除会检查图与嵌套JDM消费者。仍有引用时返回
`CANDIDATE_COMPONENT_IN_USE`和有界消费者位置，不自动删除消费者。
patch最多50项，支持schema、节点/边、权威连接、名单绑定、Kafka输入映射和执行兜底动作，不支持任意JSON Pointer。
节点移除时关联边与消费者绑定必须在同批显式处理；本次新悬空引用返回
`CANDIDATE_REFERENCE_INVALID`，整批不写入。旧未触及的不完整引用不阻止继续编辑。

`set_fallback` 的 value 包含 `result` 和可选的 `business_id_field`。后者把运行受理的业务编号写入指定结果字段。`clear_fallback` 不带 value 并移除字段。
两者仍通过相同 CAS、保存和审核发布，不更改已接受运行的固定版本。
`RuleService._normalize_bundle` 在未完成图的容错之外调用统一兜底校验：即使图仍在编辑，
显式配置的兜底也必须是符合 output_schema 的有限 JSON 对象，否则返回 `INVALID_FALLBACK`，
正文、修订和既有检查事实不变。没有配置的旧草稿继续按原规则保存。

连接和名单依赖分别经`ConnectionService.snapshots`和`ListService.validate_bindings`
批量确认，各使用一次有界ORM查询；动作循环不发数据库/网络请求。连接只接收固定
id/revision并由服务端解析，名单复用权威字段契约。Agent额外资源范围由工具入口
检查，不能把连接别名当授权ID。

以下仅示意可信应用调用；调用方需在同一个外层事务保存工具回执，actor不从模型参数取得：

```python
async with database.sessions.begin() as session:
    result = await CandidateComponentService(session, settings).upsert_ruleset(
        UpsertRuleSetCommand(
            change_id=change_id,
            expected_revision=expected_revision,
            rule_ref="risk_table",
            content=jdm_document,
        ),
        actor,
    )
    # result顶层id/revision表明本事务推进的确切候选；这里追加调用方工具回执。
```

`validate_operation(OperationQuery, actor)`只做静态预检，复用完整编译器的数据操作及
特征校验器；返回`VALID/INVALID`和固定的`execution_status=NOT_RUN`，不取数、不建run、
不清除/生成候选检查报告，也不能替代真实样例证据。完整图、JDM及数据流检查仍由
`RuleService.check`负责；静态有效不意味着来源数据存在或质量已通过。

`PolicyDirectoryReader`将版本/候选的范围过滤与分页条件统一供HTTP/Agent使用。
`versions/drafts`只投影摘要，正文读取仍走精确版本/候选入口；
`version_records/draft_records`保留原HTTP完整正文协议。可信
`selected_policy_ids=frozenset()`表示空授权；`None`仅供已经授予租户目录范围的入口。
目录默认排除归档候选和已删除父策略；精确历史版本仍可受权读取。

验证入口为`test_candidate_components.py`：单元测试覆盖图引用、嵌套JDM/结果目标、
具名动作边界和编译器拒绝；同名真实MySQL测试覆盖局部保持、默认规范化、CAS竞争、
外层回滚、静态零取数、目录权限，以及50动作仅两条依赖查询和批量状态边界。

## 策略目录删除

`DELETE /admin/riskcenter/policies/{id}` 要求 READ/EDIT、同租户和 `{expected_active_version,reason}`。
`expected_active_version` 必须显式出现，尚未发布时传 null；它只对生效指针做 CAS，
不证明所有草稿都未改变。原因限制5–2000字符。确认成功返回原策略投影及 `deleted_at`，
不清空 active_version、不增加版本、不改候选/审核/发布/运行与固定快照。

默认策略目录与候选目录排除已删父策略，策略目录 `include_deleted=true` 可查归档入口；
精确详情、版本、diff及旧运行证据继续沿原权限可读。相同 CAS 重复删除返回同一删除事实，
不重复审计。不存在/跨租户仍为404，CAS过期返回 `REVISION_CONFLICT`，新的修改、
检查、送审、审核、发布/回退和运行接受返回 `POLICY_DELETED`。

删除与候选写入/发布同用 policy→change 锁序；检查/编译前及最终持锁提交前复验入口。
RULE/SIMULATION/REPLAY/reprocess及计划最终接受均锁父策略。已成功的发布/运行幂等回执
先返回原事实，已接受RULE继续原固定版本；删除不撤销已在途外部调用。目录软删不复用
开发旧数据清理或线程purge，也不对被引用的资源做级联硬删除。

迁移 `r27a04e9f004` 串接 `l27a03d8e903`，仅为 Policy/AgentProfile/AgentAsset
增加可空DATETIME(6)列。验证见 `tests/integration/test_resource_soft_delete.py`，测试创建
随机隔离租户，不删除已有default资源。

## 必需检查与精确审核

策略创建命令可声明 `check_requirements`，创建后固定，本版不开放降低门禁的 PATCH：

```json
{
  "name": "提现策略",
  "scenario": "withdrawal",
  "check_requirements": {
    "fixed_samples_required": true,
    "historical_replay_required": true,
    "fixed_samples": [{"id":"ordinary", "inputs":{"business_id":"order-001","amount":100}, "expected_result":{"decision":"ALLOW"}}],
    "minimum_replay_samples": 1,
    "minimum_replay_coverage": 1.0
  }
}
```

这只是 schema 示例，期望输出必须符合策略自身输出定义。新建策略时，每条固定样例的 `inputs.business_id` 必须满足模拟运行的编号要求，模拟时沿用该值才能匹配样例证据。历史配置保留原文，可通过已有的业务编号维护流程补齐。默认门禁仅要求编译，未运行的样例/历史回放始终显示 NOT_RUN。配置强制样例时至少有一条固定定义；最多50条样例和100个历史运行，整体配置受平台 JSON 大小限制。

`POST /admin/riskcenter/changes/{id}/check` 接受 `expected_revision`、`fixed_sample_runs: {样例ID: 模拟run_id}` 与 `replay_run_ids: [回放run_id]`。先经 simulate 和 replays 接口生成真实证据，再提交引用；证据不是模型自报结果。`EvidenceChecker` 一次批量读本租户运行，验证 policy、candidate_change_id、candidate_revision 与 bundle_digest 完全匹配。提供证据还要求 data.read。保存或人工拒绝递增 revision，旧证据随之失效。

固定样例要求 SIMULATION 成功、输入与定义完全匹配、结果与期望 JSON 完全匹配；执行成功但断言不符仍为 FAILED。回放要求来源样本唯一、执行成功、达到最低样本数与数据节点覆盖率；没有数据节点时数据覆盖为 NOT_APPLICABLE，不伪造取数。回放允许来源为已结束的 RULE 或 SIMULATION（沿用 ReplayService 契约），这些仍是历史执行证据，不能冒充已核实业务标签或收益指标。

Agent 调用 `rules.check` 时，证据引用不匹配或样例 ID 未定义会在写入报告前被拒绝。模型在同一次运行中收到原调用 ID、错误码和修正指引，可核对候选 revision 与样例定义，使用匹配的模拟或回放 run_id 再次发起检查。已有检查报告和此前成功的工具回执保留。

报告绑定候选 revision、内容摘要、base_version、门禁配置摘要和证据引用。PASSED/FAILED/NOT_RUN/NOT_APPLICABLE 与 required 标记分别表达检查结果和是否必须通过；`passed` 仅由全部必需项计算。送审后不可重新 check 替换报告，需先保存新 revision。人工批准固定 Review 的 base_version、report_digest、decision=APPROVE；发布重新核对这些值。旧数据库审核记录缺少报告摘要时不再足以发布，必须保存新 revision 并重检/重审。

`POST /admin/riskcenter/changes/{id}/reject {expected_revision, reason}` 仅 human + review，可拒绝 IN_REVIEW。服务保留旧 revision 的 REJECT 审核记录和原因，将候选递增 revision 回 DRAFT 并清空报告；不能把拒绝记录当批准。服务身份以及 Agent/MCP 工具均无批准/拒绝入口。

`Change.origin` 由可信入口派生：人工 HTTP 为 HUMAN_UI，Agent 对话/调试为 AGENT_CHAT，定时分析为 AGENT_SCHEDULE，对外 MCP 为 MCP_SERVICE，服务 HTTP 为 API_SERVICE。客户端没有设置此字段的业务参数。

新增真库验证覆盖强制检查缺失、样例输出失败、前一 revision 证据拒绝、实际快照回放通过、报告被替换后发布拒绝、人工拒绝审计保留及重新送审。检查失败不能被写成完整验收通过。

## 标识边界

`RuleService.get_policy/get`仅接收公开UUID；已解析的同库策略父键使用`get_policy_by_id/require_policy_by_id`，两者都保留可信租户条件。先flush父行再建立数字外键，flush仍属于同一用例事务；审批、版本、发布和审计不可拆开提交。候选和发布的公开响应通过`project_change/project_publication`显式投影，审批摘要、配置JSON和多态审计资源字段保持公开身份。
