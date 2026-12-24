# 有界进程观测

本模块负责低基数计数、秒直方图、进程快照分片、Prometheus 文本导出及离线汇总。采集与导出不读取业务表、不发送网络请求，也不决定权限或决策结果。指标与日志均属于受控运维数据。

## 入口与数据流

`Runtime` 显式拥有 `ProcessMetrics`，注入 PoolRegistry、PolicyRunner；API 的 MetricsDep、MCPRuleTools、WorkerExecutor 和 Agent 工具工厂传递同一窄 `MetricsRecorder`。Database 不携带遥测，业务模块未注入时使用 NullMetrics。API/MCP/Worker 在本事件循环调用 `start_metrics()`；宿主先结束业务任务，再 `close()` 输出最终快照。强杀丢失尚未导出的进程增量，不能据此推算权威全量。

`MetricsRecorder.observe(Observation(...))` 无 I/O，只接收固定 enum 和具名标签类。标签禁止 tenant/actor/run/node/field/connection/trace ID、版本、URL、SQL、输入、模型输出及异常正文。非法标签/数值记固定诊断，不生成新时序；配置关闭不分配时序。来源工作负载中未知值折叠为 `other`，不能将任意字符串写入标签。

```python
from agent_platform.shared.observability.contracts import (
    MetricName,
    Observation,
    Outcome,
    SourceKind,
    SourceLabels,
    Workload,
)

# 示意：实际取数由 PoolRegistry 在真实租约退出处记录，业务不应再重复调用。
recorder.observe(
    Observation(
        name=MetricName.SOURCE_SECONDS,
        labels=SourceLabels(
            source_kind=SourceKind.SQL, workload=Workload.ONLINE, outcome=Outcome.SUCCESS
        ),
        value=0.025,
    )
)
```

## 当前接入与口径

| 指标 | 单位与真实记录点 |
| --- | --- |
| source_calls_total / source_call_seconds | 进入源租约后的调用次数/秒，包括驱动拿取、探活和读取；不声称纯 SQL 执行耗时。返回、错误和取消分开。外层 deadline 在池内只表现为 cancelled，不能凭异常文本猜 timeout。凭据校验/建池前拒绝不属于该计数。 |
| pool_wait_seconds | 同一租约的来源门禁与池信号量等待秒；成功、超时、取消分开。 |
| node_quality_total / node_seconds | Runner 真实最终节点次数/秒，只按节点类型及整个节点质量；nullable 字段缺失而节点 OK 仍记 OK。 |
| field_quality_total | 每次节点执行实际产生的字段证据条数，标签仅节点类型、字段质量、degraded/normal；不记录字段名。允许为空的缺失与从降级源计算出的 OK 字段都可保持 degraded，不能由节点 OK 推断字段完整。 |
| publication_conflicts_total | RuleService publish/rollback 的明确 BASE_VERSION/REVISION/IDEMPOTENCY 冲突尝试；API、MCP、Agent Gateway 共服务。失败尝试即事实，不要求成功提交；重复成功回执不计，重新实际冲突算新的尝试。权限拒绝、通用409、工具回执冲突不冒充发布冲突。 |
| run_first_queue_seconds | RunService 首次成功 claim，数据库领取时间减接受 created_at；首次领取后不再重复计。 |
| run_ready_wait_seconds | 成功领取 QUEUED/RETRY_WAIT 时从 next_attempt_at 到领取时间，排除未到期退避；租约恢复没有就绪时间，不猜测。领取指标 outcome=unknown，表示当时未发生最终结果。 |
| run_terminals_total / run_end_to_end_seconds | 新终态次数/从接受到终态秒；独立 complete/fail/cancel/expire_owned/claim 内到期、control 派发到期/租约回收，以及 AgentWorker 的消息共事务完成，在成功提交后记录。含排队/退避/人工等待。临时重试、重复领取、过期令牌、重复取消和迟到诊断补充不再计终态。 |
| dispatch_selected_total | 成功提交派发标记后选中的次数，重派同一个 Run 可再计；outcome=unknown，不能解释为 Broker 已接收。 |
| broker_send_calls_total / broker_send_call_seconds | Celery send_task 实际调用次数/秒，正常返回、异常、取消分别记；正常返回不等于 Broker 持久确认，也不代表 Worker 已领取。 |
| ready_unclaimed_sample / never_dispatch_attempted_sample / redispatch_due_sample | control 对 RULE/AGENT/SCHEDULE/REPLAY 的就绪未领取、未曾提交派发标记、已派发但到重派窗口的有界样本。已标记但实际发送失败属于后者，不能冒充“未派发”。 |
| queue_sample_truncated | 同 kind 的 QUEUED/RETRY_WAIT 任一分支超过样本上限时为1；与其他队列 gauge 一起解读。 |
| checkpoint_calls_total / checkpoint_call_seconds | Worker 的真实 SDK get/list/put/put_writes/delete 次数与活动秒，包含 SDK 锁、序列化、池和数据库等待；不记录 checkpoint/thread/task 或内容。setup 部署迁移、Store 长期记忆操作不计入 checkpoint 指标。 |
| tool_calls_total / tool_call_seconds | Agent GuardedExecution 完整入口次数/秒，含授权、预算和并发等待；固定 rules/doris/mcp/files/other 家族。ToolMessage.status=error 显式记 error；异常/取消/TimeoutError 原样传播并计对应类别，DomainError 4xx 记 rejected。 |

RunService 的 `RunMetricReceipt` 只承载少量不可变 Observation；`complete_in_transaction()` 返回收据，事务拥有者提交后调用 `receipt.emit(recorder)`，回滚则丢弃。没有 Session event hook，也不在事务内先增计数。示例测试中的 before_commit 故障监听仅用于验证真实数据库回滚，不属于产品实现。

同步 API ReplayService 与异步 Worker REPLAY 均注入实际 recorder；回放读取固定快照，指标接入不会增加外部取数。Agent ConversationService 的取消复用 RunService 的独立提交；人工恢复终止返回 RunMetricReceipt，AgentRecoveryService 外层成功提交后 emit，CLI 显式装配 CONTROL Runtime。

**覆盖仍为 process_partial**：声明表示对应宿主具备实际记录点，不能当作历史回填、所有进程已收集或集群精确总量。API/MCP 不声明 Worker 的工具/checkpoint 指标；部署迁移直接构造持久工厂可使用 NullMetrics。强杀、未正常退出的列表 iterator、未接宿主或未保存日志仍可能缺测。一般工具计数描述尝试（包括拒绝和重复回执读取），不是去重后的外部副作用数量。SDK/HITL 在 GuardedExecution 外拒绝的调用没有进入此入口，不属于其工具尝试计数。

### 控制采样和 SDK 列表边界

每个 control Worker 默认每30秒尝试一次采样（`AGENT_PLATFORM_WORKER_QUEUE_SAMPLE_INTERVAL_SECONDS`，5–300秒）；整轮查询默认2秒总预算（`AGENT_PLATFORM_WORKER_QUEUE_SAMPLE_TIMEOUT_SECONDS`，0.1–5秒），与 tick 周期独立。尝试开始即推进下次时间，失败不在下个 tick 立即重试；超时取消当前查询并退出采样会话，继续业务派发。失败、取消或超时不会用零值刷新旧 gauge，也不会改变旧观察时间。外部取消整个控制任务仍向上传播。

队列采样每轮执行8个 ORM 投影查询；每种 kind/status 等值过滤，按 next_attempt_at 读取最多250条加1条截断探测，总读取≤2008行。查询对应 ix_run_dispatch 的 `(kind,status,next_attempt_at)` 前缀；不读取 bundle/输入、不 count 全表、不保存 ID。deadline 在有界内存过滤，避免数据库为跳过过期项继续扩大扫描范围。两种状态分别取最旧前缀，合计只描述已观察下界，不是均匀样本或全局最旧500条。过期项占满前缀时可出现 `ready=0,truncated=1`，不能解释为空队列；未截断才覆盖该次读取快照内的完整就绪集合。全部查询成功才更新 gauges；采样错误不阻断业务派发，旧值按时间变 stale。此为跨租户内部运维摘要，不提供用户可读接口。

ObservedAsyncMySaver 保持锁版 SDK 签名并只委托公共方法。alist 逐次 anext 及最终 aclose 的活动时间相加，排除消费者处理条目的间隔；正常耗尽计 success，提前 aclose/取消计 cancelled，异常原样传播。调用者必须及时关闭提前停止消费的 iterator；适配器不缓存列表，也不新增后台清理任务。列表返回 None/空集合等合法读取结果不被猜成错误。

旧记录缺失观测为未知，不扫描历史回填；不创建指标表或新增迁移。应用 created_at 与数据库时钟发生倒退导致负延迟时不记录该延迟，不伪造零值；终态计数仍保留。

## 配置、生命周期与资源上限

- `AGENT_PLATFORM_METRICS_ENABLED=true`；`AGENT_PLATFORM_METRICS_INTERVAL_SECONDS=30`，范围 1–300 秒；`AGENT_PLATFORM_METRICS_MAX_SERIES=256`，范围 1–2048。均为部署配置，不能由请求或模型指定。
- 每进程仅固定标签聚合，15 个不重叠秒桶（最后为 >60 秒），不保留逐次样本。新增时序超过额度只丢新时序，已有时序继续计数；诊断独立且饱和。线程短锁保护累计/快照；fork 后旧实例拒绝使用，子进程须重建 Runtime。
- JSON 编码在 registry 锁外，周期输出 I/O 在线程执行；仅一个串行导出任务，无积压队列。输出失败安全累计 export_failures，不输出异常正文；完全失去日志介质的失败本身无法保证被采集。
- logger 为 `agent_platform.metrics`，消息体是纯 JSON。未配置宿主 handler 时安装只输出消息体的 handler；配置过宿主日志时保留其 handler，收集端须提取 message 字段为 JSONL。周期只在 Worker 事件循环运行期间推进，任务间循环暂停不能当持续存活探测。
- 每条 JSON ≤64KiB、一次快照≤1MiB，超过预算输出 complete=false；合并器不把该标记当空快照。快照携带 schema、instance UUID、PID、role、sequence、起止时间和 instrumented 声明。

## API 的 Prometheus 接口

API 在容器的 `8080` 端口提供 `GET /metrics`，允许 Prometheus 通过内部网络匿名抓取。正常响应为 HTTP 200，使用 Prometheus 文本格式 0.0.4，返回当前进程在请求时的累计值。`/health/ready` 检查组合模式的 Worker 角色、数据库、Redis、当前 ORM schema 和认证密钥，任何依赖不可用时返回 503。独立 API 模式没有本机 Worker 角色约束。

业务指标使用上表名称加 `agent_platform_` 前缀，例如 `agent_platform_source_calls_total`；秒直方图提供累计 `_bucket`、`_sum` 和 `_count`。仅已观察到的本进程业务序列有样本。接口还提供 `agent_platform_metrics_enabled`（1 表示启用，0 表示关闭）及 `agent_platform_metrics_diagnostics_total{reason="…"}` 诊断计数。关闭采集后仍可抓取状态，不输出业务样本。

同一响应还包含按路由聚合的 HTTP 请求计数（`agent_platform_http_requests_total`）、延迟直方图（`agent_platform_http_request_duration_seconds`）和审计写入失败计数（`agent_platform_audit_write_failures_total`）。

Prometheus 按 API Pod 单独抓取，推荐每个 Pod 运行一个 Uvicorn 进程；重启会重置进程累计值。服务发现与采集配置见[部署指南](../../../../docs/deployment-guide.md)。跨进程排查仍可使用下面的结构化日志和离线报告。

## 离线报告

将 `metrics_snapshot_chunk` 的纯 JSON 消息体保存为本地文件：

```sh
.venv/bin/python tools/observability_report.py /tmp/metrics.jsonl /tmp/metrics-report
```

输出 `report.json` 和中文 `report.md`，含输入 SHA256。拒绝覆盖已有目录；文件写入失败可能留下不完整目录，处理后需选择新输出路径。工具不执行日志、不连接数据库或网络、不展示原始错误内容。

输入最多20MiB/100000行，最多32实例、64组待拼分片，采集时间跨度≤24小时；不同桶/schema、畸形或标签污染拒收。完整快照按实例取最高 sequence，计数和直方图累计不能倒退；跨实例按 role 和固定标签汇总。重复/乱序不会重复加总；缺片、超额和坏摘要显式计入覆盖不足。gauge 保留各实例值和观察时间，超过90秒 stale，不求集群总和。

报告是输入覆盖进程生命周期的最新累计，**不是24小时内增量或集群总量**。没有足够证据时区分 UNINSTRUMENTED、DISABLED、NO_OBSERVATIONS，不能以0替代未知。固定桶不报告精确 p95/p99；V02 负载实验由独立 harness 及其实际报告给出，本模块不提供生产 QPS 承诺。

## 验证

- `tests/unit/test_observability.py`：有限标签/内存/数值、并发/fork、快照复制、分片、合并、旧快照、gauge、CLI。
- `tests/unit/test_observability_lifecycle.py`：周期与最终导出、失败导出不侵入业务、池等待/取消的实际租约计数。
- `tests/integration/test_observability_runtime.py`：loopback 真 HTTP/httpx 的成功/错误/取消/deadline；真 MySQL 的 API/MCP 发布冲突与幂等成功。
- `tests/integration/test_run_metrics.py`：真 MySQL commit 故障、重试/重复/超时、真实 ZEN Worker、Agent 消息事务回滚、真实授权 Gateway 冲突。
- `tests/integration/test_control_metrics.py`：control 终态和选择的提交/回滚，8条有界查询、实际索引列、截断/过期前缀/零样本；验证索引存在与查询形状，不冒充优化器 EXPLAIN。
- `tests/integration/test_control_broker_metrics.py`：独立 Redis key 前缀的实际 Celery send/receive，不启动消费者或写入普通业务队列。
- `tests/integration/test_replay_metrics.py`：真实 SQL 只取一次，同步 API 和异步 Worker 回放的生命周期/节点观测、重复调用不重计。
- `tests/unit/test_agent_metrics.py` / `tests/integration/test_checkpoint_metrics.py`：SDK 代理委托、异常与取消传播、活动秒和关闭；真实 LangGraph/MySQL 保存/读取/pending writes/列表/删除，以及 ProcessWorker recorder 装配。
- `tests/unit/test_control_dispatch.py` / `tests/unit/test_field_metrics.py`：发送异常与取消、采样失败不阻断派发、真实 Runner 字段降级和节点质量分离。
- C05 `test_policy_execution.py` 另验证节点标签与实际 elapsed_ms 的秒换算。专项通过不能替代全平台或生产容量验收。

匿名无凭据、未建立业务会话的 404、405、422、429 以 `security.http.rejected` 结构化日志和既有 HTTP 状态计数观测，日志系统应保留安全事件。开放 API 受理事务在提交前发生数据库错误且已回滚时，受理事实和业务审计均不落库，以 `security.application.acceptance_rolled_back` 记录身份、应用、脱敏路径和追踪标识。独立事务仅保存同一追踪标识的 `HTTP_503` 拒绝记录（`failure`），不重复保存路径副本。提交或回滚自身失败按 `ACCEPTANCE_RESULT_UNKNOWN` 独立落库（`unknown`）。其余带身份、业务会话、未知副作用和服务器错误仍由独立审计事务保存。脱敏路径超过 64 字符时优先用服务端路由模板定位动作，模板或回退路径最多取 64 字符，原脱敏路径最多保留 160 字符。
