# 历史查询、回放与确定性报告


## 标识与投影

历史列表与报告输入、证据引用、报告 `id` 及父运行身份均使用公开 UUID；ORM 的运行、策略、候选和报告关联使用数字键。分页按 `created_at/run.id` 稳定排序，公开游标仍携带 UUID 与查询摘要，续页时在原授权范围内解析一次数字排序位置。并列时间的顺序由内部行键决定，不按随机 UUID 字典序推断先后。

`ReportRunMetadata.internal_id` 仅供有界批量事实/快照查询，并排除序列化；统计正文和摘要继续使用公开引用。单页父引用通过联表或集合查询投影，不能将 ORM 数字键直接交给旧 `from_attributes` DTO。


## 职责与入口

`HistoryQueryService` 复用 Run ORM，读取单策略、明确 created_at 半开窗口内的 RULE/SIMULATION 样本。`AgentHistoryGateway` 经 BuiltinToolRegistry/AgentToolFactory 提供 history.list、history.trace、history.replay、history.report。可信 Actor、固定 Profile、会话范围和父 RunClaim 独立注入；模型不能提交身份、计数、标签、准确率或收益。

列表最多100条，按 created_at/id 升序以limit+1查询，游标绑定策略/种类/窗口，只读摘要列。查询窗口最多31天。trace缺失保持null、已裁剪保留标志，超过256KiB明确拒绝。所有查询需要READ和DATA_READ，回放还需要EXECUTE；空策略集合不表示全租户。RunService的可见性条件始终保留私有Agent模拟/回放的owner限制。

## 实时授权与恢复

每次工具调用和缓存返回均先复核父run fencing、真实Profile/Thread/AgentRun关联、实时身份与接受权限交集、Profile可见性及启停。策略范围取固定Profile与可信会话policy_context的交集，后续草稿不隐式修改旧运行范围。工具调用标识绑定原始参数摘要，同键不同输入返回TOOL_IDEMPOTENCY_CONFLICT。

ANALYSIS窗口只来自真实ScheduleTrigger→Schedule→Run：同租户、同服务身份、ACCEPTED状态、正修订且不晚于当前计划；新协议schedule_context还需与真实触发一致。暂停或修改未来计划不取消已经接受的窗口。无关联拒绝，不解析提示文字猜授权。

## 固定回放

HistoryReplayQuery指定候选时，candidate_change_id、expected_candidate_revision、expected_candidate_digest必须完整；会话绑定候选时不能切换其他候选。ReplayService.accept在同次候选读取中验证修订/摘要并固定子Run，网关与PENDING回执同事务提交；编译结束后再核验fence，失效则一起回滚。人工旧evaluate入口仍保留可选精确约束兼容。

执行在事务外复用原Compiler/Runner、输入、as_of和快照，绝不重新采集。恢复同call只执行固定child ID，不重新选候选。完成后再次复核实时授权，COMPLETED仅表示获得终态证据，不意味着评估成功。缺快照返回SNAPSHOT_MISSING，取消或父fence失效不提交成功回执。

## 确定性报告与事务

ReportQuery只包含已有replay_run_ids、单策略/源created_at窗口/种类和可选决策键路径。ReportFactProjection通过可信范围读取固定事实；ReportStatisticsService是纯计算器，ReportRunFact不能作为模型或HTTP入参。最多100个样本，拒绝重复源、跨范围、未终态与不同固定候选，保留多个真实基线；原版复核用每个源的bundle/policy_version，不拿当前发布版本替代。

计算在父锁事务外进行；最终复核身份/Profile/源范围/候选上下文与父fence，在同一短事务保存HistoryAnalysisReport、AgentToolReceipt和审计。tenant/actor/request_key唯一；工具请求键绑定父run与SDK call_id，同键返回原报告，不更新已提交正文。取消、撤权或fence失效时不提交报告和回执。模型最终文字不能覆写artifact，报告存在不替代候选CheckEvidence或人工审核。

只有两侧成功且有真实结果才计算整体JSON变化；决策字段是受限对象键路径，缺键未知、真实null可比较。JSON布尔值与数字不混同。无真实标签时accuracy/benefit固定null，结论仅为行为差异与证据不足。正文仅包含摘要和证据引用，不复制原始业务结果或快照payload。

## 质量、精度与资源预算

固定data字段来自operation_ref对应的operations.features；feature字段来自config.features。字段证据核对固定bundle、owner和字段名。data节点的候选回放合法复用原快照时保留源bundle摘要：只接受同租户、同窗口及可信范围内真实source_run_id关联的源摘要，不能接受任意历史摘要。派生feature必须使用当前回放包摘要；回放执行器已经核验复用快照的组件、参数与字段契约，报告不重采集或改写来源身份。缺失/重复/未知trace逐节点标UNKNOWN，缺图或不认识的图版本不填零。缺schema_version沿用已有legacy1图解释，字段仍标旧契约未知；裁剪trace不抹掉已知节点，遗漏节点逐项未知。

耗时用DATETIME(6)的整数微秒差转换为端到端毫秒，按成功/失败/超时等状态分别统计。单样本和总毫秒最多3位小数、均值最多6位、比率最多12位；分子分母保持整数原值。该规范避免MySQL JSON收短二进制浮点尾数导致首次返回、回执与正文摘要不一致。失败率仅FAILED+TIMED_OUT为分子，CANCELLED仍保留在状态和全样本分母。回放复用快照，其耗时差异不表示生产提速。

ReportLimits集中定义预算：每批最多10个Run、每侧256节点/1024字段、单结果256KiB、参与比较的结果集合8MiB、每侧快照键256项、报告正文1MiB。超大单结果不传回应用，标不可比较；结果集合/报告正文超限拒绝并要求缩小样本。

ORM先投影octet_length，再通过CASE约束实际JSON取值；只读取graph.nodes、有限trace/result和inputs.source_run_id，绝不批量加载完整bundle/inputs。图片段和operation字段名各有256KiB上限；operation只投影JSON_KEYS，不读SQL和连接配置。SQL Server 每条字段查询最多包含 64 个操作引用，减少位置参数和编译内存占用。每片都核对可见性，合并时累计每条运行的 UTF-8 字节数。任一片超限或合并后超限，整条运行的字段契约标为未知。快照按run分区row_number最多返回257条，用额外一条标记裁剪，不读取payload。父fence沿用RunService单父Run读取。这些预算限制传输/反序列化，不声称消除MySQL JSON解析或目标run快照键扫描成本。

## 读取与发现

- GET /admin/riskcenter/history/reports/{report_id}：HistoryReportDocument，仅本人、同租户且父Profile当前仍可见/启用。已结束父运行无需仍持租约。
- GET /admin/riskcenter/history/agent-runs/{run_id}/reports：本人真实Agent运行的HistoryReportPage，最多10条摘要，附truncated及limit；不加载statistics正文，用户无需从模型文字猜报告链接。
- 原计划报告追加artifacts与artifacts_truncated，保留result/drafts；最多10个HistoryReportReference，摘要集合最多16KiB。
- GET /admin/riskcenter/schedules/{schedule_id}/triggers/{trigger_id}/reports/{report_id}：READ/EDIT/DATA_READ计划管理身份读取真实Trigger→Run→report关联产物，仍核验Profile可见/启用，不放宽普通Run、report或私有thread权限。

没有报告HTTP写入口。读取与创建有审计。权限/身份撤销、来源或窗口错误、重复source、不同候选、未终态、摘要损坏均明确失败，不以空报告冒充成功。

## 验证与边界

- test_history_report_statistics：手算分母、失败/未知、混合基线、无标签、数值精度和输出上限。
- test_history_report_projection：固定字段归属、重复/缺失trace、legacy图和跳过字段未知；源摘要仅适用于对应回放data，错误来源和沿用旧身份的派生feature保持未知。
- test_history_report_feature_replay：真实本机HTTP/MySQL/ZEN规则修改回放，验证只采集一次且原data与新feature字段均保持正确已知质量。
- test_history_reports：真实 MySQL 和 SQL Server 报告/回执原子性、跨身份/私有范围/窗口/候选、并发幂等、最终fence、SQL批次与列投影、快照键/摘要截断、HTTP只读、浮点往返及真实计划artifact。
- test_agent_history_tools：真实Profile/会话/父Run、恢复与权限、计划窗口、候选并发固定；源采集器计数替身配合真实快照/ZEN验证回放及报告零重采集，缺快照同样不取数。
- test_agent_history_chain：真实DeepAgents/MySQL Saver，脚本模型从list发现未知ID，随后trace/replay/report；验证五次模型调用、四次工具回执。
- test_history_query与test_history_contracts继续验证基础分页、窗口、私有模拟和严格DTO。

集成测试强制本机MySQL13306、随机隔离合成租户，不调用商业模型。结束停用该租户身份/计划并关闭池，保留审计证据。脚本模型只证明协议与持久化编排，不证明推理质量；浏览器/部署环境验收及A13独立检查由任务记录另行维护。
