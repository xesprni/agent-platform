# 规则执行与表达式适配

本模块隔离 ZEN SDK，平台 DAG 调度只依赖 `base.RuleExecutor` 和 `base.ExpressionEvaluator` 两个窄 Protocol。默认 `EmbeddedZenExecutor` 同时实现两者；`RuleResult` 是与 SDK/ORM 无关的 JSON 结果与 trace，旧的 `zen.RuleResult` 导入仍保持兼容。

`RuleExecutor.evaluate(plan, rule_ref, inputs, context)` 只求值固定 plan 中的规则，规则引用必须在该包内解析，不能读取 latest。`ExpressionEvaluator.expressions/condition` 提供特征与严格布尔条件能力。替换规则服务时可以只实现 RuleExecutor，不必重复实现 ZEN 表达式；通过 `PolicyRunner(executor=alternative, expressions=feature_engine)` 组合，省略参数使用默认 ZEN。

默认 ZEN 每进程按规范化 execution_digest 使用有界 LRU（原始 bundle_digest 仅作运行身份），加载完整包并固定嵌套引用；缓存淘汰不会中断仍持有实例的求值。SDK 异步求值受运行总 deadline 限制，不承诺已启动的 Rust 计算会立即中止；平台拒绝过期结果。表达式不允许字段声明顺序影响输入，条件返回非布尔时报 `CONDITION_TYPE_ERROR`。求值错误转换成脱敏 DomainError，完整证据只通过 data.read 访问。

验证使用 `tests/unit/test_policy_execution.py` 的真实 ZEN 固定版本、规则输出与 trace 测试，并以只实现 evaluate 的独立替代对象验证窄协议与默认条件能力可组合。替代对象只证明扩展边界，不宣称其他远程规则服务已接入。实际 SDK 版本保存在每次 RunAttempt.environment，而不是用当前锁文件推测历史环境。
