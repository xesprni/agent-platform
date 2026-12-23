# 持久化计划与扫描

`ScheduleService` 负责计划 CRUD、预览、定时/手动触发、历史；`ScheduleClock` 只计算逻辑时刻；`DataScanRunner` 执行有界扫描。API 挂在 `/admin/riskcenter/schedules`，持久化统一使用 SQLAlchemy ORM。依赖 `RunService`、规则发布服务、连接注册表与 Agent 会话服务，不持有模型客户端。


## 标识与固定关联

计划和触发分别具有数字内部键及公开 UUID；服务身份、活动运行及触发运行列引用数字父键。公开参数、definition JSON、`schedule_context`、触发 request_id、报告和审计资源保持 UUID。创建先 flush 服务身份，再创建计划；触发与运行仍由同一短事务提交，没有新增 commit 边界。

计划与历史响应显式批量投影公开服务身份和运行 UUID。DATA_SCAN 接受时从公开计划 UUID 定位一次内部键，循环中的锁、占用判断及游标推进复用该数字身份；事件幂等摘要继续使用公开计划 UUID。

创建计划的 POST 可携带 `idempotency_key`（1 至 120 个字符）。同一租户、同一创建者用原键和相同定义重试时，返回原计划的当前修订；同键异参返回 HTTP 409 和 `IDEMPOTENCY_CONFLICT`。MySQL 在计划、独立服务身份和创建审计的同一事务内保存唯一键摘要与初始定义摘要。编辑或暂停计划后，原键仍能重读。旧调用省略键时每次创建独立计划。

带候选的定时回放在接受运行时固定候选关联、修订和策略快照，报告与审核证据按这次运行的确切修订读取。日历预览、创建和编辑遇到没有有效日期的 cron 表达式时，返回 HTTP 422 和 `CRON_SEARCH_EXHAUSTED`。


## 触发与事务

每个计划创建独立服务身份，只授予创建者已有的读取、编辑、执行和数据读取权限，永不授予审核/发布。触发时重新检查身份；计划行锁、触发唯一键、固定版本 run 的接受在一个短事务中提交。模型调用和数据源查询不进入事务。active 模式在接受时解析当前已发布版本，fixed 模式始终使用指定版本。

interval 使用 UTC；五段 cron 使用 IANA 时区。DST 不存在时刻跳过，重复本地时刻仅执行 fold=0。停机后仅补最近一轮，旧轮记录 `SKIPPED_MISFIRE` 和时间范围；超长 cron 漏轮范围不伪造精确数量。前次 run 未终态时记录 `SKIPPED_OVERLAP`。暂停计划不取消在途 run。手动触发要求独立幂等键，相同键不同内容报 `IDEMPOTENCY_CONFLICT`；修改使用 expected_revision 防止覆盖。

请求示例（示意 ID 须换成当前租户的已发布策略）：

```json
{"name":"每分钟评估","target_kind":"RULE_EVALUATION","schedule_type":"interval","interval_seconds":60,"parameters":{"policy_id":"published-policy-id","business_id":"validation-order-001","payload":{"amount":100}},"timeout_seconds":120,"max_attempts":3,"version_mode":"active"}
```

## DATA_SCAN 的完整性

数据操作绑定 `cursor_event_time`、`cursor_event_id`、`window_end`。输出 rows 中每条包含event_time（ISO 值带时区，MySQL DATETIME 按 UTC 解释）、稳定 event_id、独立的 business_id、subject_id 和业务 data（JSON 对象或对象 JSON 字符串），必须按 `(event_time,event_id)` 严格递增。批次和总批数有上限。扫描先持久化源快照，整批事件校验通过后逐条幂等接受固定策略 run，全部接受后才在 fencing 校验下推进游标；缺业务编号明确拒绝且不推进该批游标，不能借用 event_id。崩溃恢复使用原快照，不重复生成事件 run。游标推进表示输入已被可靠接受，不代表事件评估已全部成功。

启用的 RULE_EVALUATION 在创建、修改、恢复和新运行受理前均要求 `parameters.business_id`，其值进入运行实列及 `request.business_id`。上例编号是明确的合成验证对象，真实配置需填写对应订单或申请编号。无编号旧计划允许暂停，不能继续接受新评估；REPLAY 继承源运行已存编号，源缺失则需在参数中明确提供，显式编号与已知源冲突时拒绝。业务编号可重复关联多次评估，计划/事件的 request_id 仍单独负责幂等。

默认 `source_consistency=watermark`，必须配置 operation.quality.watermark_path，且源提供的完整摄入水位覆盖 window_end 才可推进。只有业务上保证不会出现早于游标的迟到数据的源才能显式使用 append_only。事件读取必须实现严格游标过滤与 LIMIT，不能以“最大已见时间”冒充完整水位。来源未达到水位或数据乱序时报明确错误，不推进游标。

AGENT_ANALYSIS 每次创建独立分析会话并固定 Profile，服务身份与工具快照均禁止自动发布。REPLAY 读取原输入/数据快照，不进行外部取数。运行失败、重试、租约接管遵循 RunService 的统一状态机。

计划 REPLAY 只接受租户共享的规则或普通模拟来源，拒绝 `AGENT_SIMULATION` / `AGENT_REPLAY`，包括创建者自己的私有来源。独立服务身份不能继承个人会话权限，也不能将私有证据转换为公开结果。创建/编辑和每次触发均验证，违规返回 `REPLAY_SOURCE_UNAVAILABLE`，已保存计划触发记录为 `BLOCKED`。

## 分析报告与人工处理

`GET /admin/riskcenter/schedules/{schedule_id}/triggers/{trigger_id}/report` 是计划管理者查看定时分析的专用入口，必须同时具有当前租户的 `read`、`edit` 和 `data.read`。管理权限沿用现有计划编辑规则，不能只凭 `run_id` 读取：服务会验证该触发属于指定计划、运行属于计划独立服务身份且为 `AGENT/ANALYSIS`。跨租户、混用触发 ID、无运行记录或非分析目标统一返回 `SCHEDULE_REPORT_NOT_FOUND`（404）；缺权限返回 403。

响应字段为 `schedule_id`、`trigger_id`、`schedule_revision`、`run_id`、`status`、`result`、`error_code`、`drafts` 与 `drafts_truncated`。`result` 是 Agent 最终报告，未完成时为 `null`；不会把待审批或失败写成已有报告。`drafts` 从该运行持久化工具回执关联草稿，只返回当前 `id/policy_id/revision/status`，按创建顺序最多 100 条，超限显式标记。管理者通过正常草稿/审核/发布入口完成后续操作；报告读取不产生批准，也不恢复 Agent 发布。

每次成功读取在同一事务记录 `schedule.report.read`，包含操作者、计划、触发和运行 ID，不复制报告内容。此入口不开放原始输入、工具 trace、快照、聊天消息、checkpoint 或失败详情；通用 `/admin/riskcenter/runs` 和会话入口继续按照原服务身份隔离。计划后续修改不改变历史触发的归属，旧分析报告仍可通过原触发查看。

## 验证

`tests/unit/test_schedule_clock.py` 覆盖时区、DST、漏轮和水位配置；`tests/integration/test_schedules.py` 使用实际 MySQL、Redis 和 Celery prefork 验证并发唯一触发、漏轮、重叠、撤权、固定版本、扫描崩溃恢复、broker 失败补投和强杀后 fencing。运行方式见 Worker README。测试使用隔离租户，结束后禁用其计划。

`tests/integration/test_schedule_reports.py` 通过实际 MySQL 与 ASGI HTTP 验证报告/草稿引用、实时撤权、跨租户与混用触发拒绝、读取审计，以及通用 run/trace/snapshots/cancel 仍不可见。该测试通过真实规则工具和运行完成服务产生事实，不调用外部模型，不作为模型推理验收。


## 有界整笔事务重试

`ScheduleTransactionRunner` 为每次尝试建立新的 AsyncSession.begin；create/update/set_enabled/trigger/report 和 tick 的每个单计划步骤均通过该入口，失败事务退出回滚后才退避。仅 MySQL 原始错误码 1213（死锁）和 1205（锁等待超时）允许重试，其他连接/权限/约束/业务错误直接失败。默认总尝试 3 次（含第一次），线性短退避为 0.025、0.05 秒；部署可用 `AGENT_PLATFORM_SCHEDULE_TRANSACTION_ATTEMPTS`（1–5）和 `AGENT_PLATFORM_SCHEDULE_RETRY_BACKOFF_SECONDS`（0–1 秒）调整，不能无限重试。

重试闭包仅包含 ORM 和确定性计算。已逐一检查目标解析、AgentProfile.snapshot、ConnectionService.snapshot 和 ConversationService.accept_scheduled：读取固定配置并在同事务接受，不调用网络 probe、模型、通知或 Broker。新增外部 I/O 必须移出闭包；不能将这套机制用于任意应用方法。失败事务生成的内部 ID 全部随事务回滚；外部幂等键和 CAS 预期修订不变。tick 对单个计划重试，已成功提交的前序计划不重新执行。

`tests/integration/test_schedule_transactions.py` 使用两条合成计划行在真实 MySQL 形成相反锁序，实际触发死锁并证明新 Session 重试；1205/1213 在真实持久化之后注入，证明触发、Run 和审计整笔回滚且最终仅一份。另覆盖耗尽次数、非锁错误不重试和 CAS 冲突；1205 注入不冒充真实源服务器锁等待超时实测。

### 扫描子批

每页按最多 32 个事件划分子批。每个子批在独立事务复核活动计划、父运行租约和服务身份，批量核验事件幂等键，按同一已发布版本的内容摘要校验策略，复用共享锁及冻结投递配置。任一事件失败会回滚整个子批。整页完成后才单独锁定计划并比较原游标，重跑跳过已提交且输入摘要一致的事件。验证见 `tests/unit/test_backend_runtime.py` 与 `tests/integration/test_schedules.py`。
