# PolicyRunner

`PolicyRunner(connectors, executor, options).evaluate(plan, inputs, context, snapshots)` 使用依赖完成事件与有界信号量调度节点，无关慢分支不阻塞已经就绪的下游。trace 永远按编译拓扑顺序输出，聚合不依赖完成时间。

SnapshotStore 是持久化端口，应用层实现必须验证有效 run attempt token。相同固定操作、连接版本、参数、租户/身份/权限、时间锚共享取数。数据先写快照再读回，之后才可消费。故障重试沿用原输入、版本和时间锚；网络失败由运行级有限重试，Runner 不重复重试放大负载。

数据质量明确区分 OK/MISSING/STALE/ERROR；未知或过旧水位不能成为正常零值。被实际消费的缺失/陈旧证据同样固定，避免重试改变降级决策。必需节点失败阻止成功结论。`when=false` 仅跳过当前节点；普通绑定消费非 OK 上游仍报不可用，`quality.required=false` 不会自动把该数据转成 null。

条件分支使用成对的 `branch/merge`：按配置顺序首次命中，全部为假时选默认出口。未选路径在绑定、快照与外部 I/O 前跳过；汇合只读取所选路径映射。支持结构嵌套与串联，跨互斥路径依赖在编译时拒绝。正常黑名单拒绝仍是正常策略结果；失败分类、兜底及投递遵循原服务契约。

结果返回 `EvaluationOutcome(result,trace,bundle_digest)`；失败 `EvaluationError` 包含 code 与 trace，服务层应保存失败终态审计。取消/deadline 阻止结果返回，实际终态写入仍由服务层检查 token/deadline。ZEN 异步取消不保证 Rust 计算立即停止。

回放使用 `RunnerOptions(replay=True)`，SnapshotStore 指向原运行已固定数据，可信上下文保留原 actor/权限/时间锚作为快照身份。回放操作者的当前访问授权由外层独立校验。缺少原快照返回 SNAPSHOT_MISSING，绝不外查补齐。

验证：`uv run pytest tests/unit/test_policy_execution.py`。生产租约、重复派发、故障恢复和最终事务还需应用层真实 MySQL 测试。
