# 本机合成负载验证

本工具只用于开发环境，模式固定为 `embedded`：正式 RunService 接受、真实 MySQL 持久化、WorkerExecutor、Compiler/Runner、SQLConnector、HTTPConnector 和真实 ZEN。它不测 API HTTP、Celery/Broker、公网或生产表扫描，也不能用本机吞吐承诺生产 QPS。

## 使用

先确保开发环境已迁移到当前版本，且测量窗口没有其他测试并发。地址只从项目 Settings 读取，命令必须显式确认端口和数据库；允许的驱动仅 `mysql+asyncmy`，主机仅字面量 `127.0.0.1` / `::1`，拒绝 `localhost`、外部域名、所有 URL query/驱动选项。不接受命令行密码，不打印 URL 或环境变量。

```bash
# 2次预热、6次测量的真实小验收
.venv/bin/python -m tools.load_validation --platform-port 13306 --platform-database agent_platform --warmup 2 --measured 6

# 两组独立单因素实验，其他参数固定；每场景默认预热5次、测量30次
.venv/bin/python -m tools.load_validation --platform-port 13306 --platform-database agent_platform --matrix delay
.venv/bin/python -m tools.load_validation --platform-port 13306 --platform-database agent_platform --matrix rules
```

SQL 源与平台复用已显式确认的**同一物理 MySQL 实例**，但通过登记连接使用独立连接池。源查询只读取 `:sample`、固定来源标签与固定合成时间字面量，不读取平台业务表、不允许输入 SQL、不创建数据库/账号、不执行 DDL。这是协议、绑定、池、执行与持久化竞争的合成场景，不代表不同物理服务器的隔离或实际 SQL 聚合复杂度。HTTP 服务仅绑定本机随机端口，固定 JSON 和固定延迟，不转发；响应 `Connection: close`，因此该实验不测 HTTP keepalive 收益。

工具创建随机租户和无密码、无 API key 的临时身份，经正式连接登记、规则检查、人工身份审核发布服务产生合成策略。四个 Data 节点共享两次采集（SQL、HTTP各一次），每个 RuleSet 都是完整三节点 JDM，且都参与最后求和。采用显式 schema_version=2，使用逐字段类型、单位和来源时间质量校验；这是无窗口合成样本，不代表真实业务统计口径。每个运行核对持久快照、两类源返回值、全部规则输出与 engine_trace、最终求和、attempt=1、运行摘要，源池调用数和 HTTP 服务调用数还要独立闭合。

## 参数与硬上限

| 参数 | 默认 | 硬上限 |
| --- | ---: | ---: |
| warmup | 5 | 20 |
| measured | 30 | 200 |
| concurrency | 2 | 8 |
| delay-ms | 25 | 250 |
| rulesets | 8 | 32 |
| run-deadline-seconds | 10 | 30 |
| wall-seconds | 60 | 180 |

每个源池固定2连接、overflow=0、来源并发8；平台池沿用当前 Settings 并写 manifest。单实例配置的 max_attempts=1，只影响本工具接受的 Run，不修改共享环境或调度配置。矩阵只允许 `delay` 三点0/25/100ms，或 `rules` 三点1/8/32；总测量≤600，执行加清理预算≤300秒。无自动笛卡尔积或成功样本无限补齐。最多 concurrency 个工作任务在运行，任务取消不会触碰其他任务。

wall包括准备/预热/测量，超时停止提交并取消本次已知请求。连续三次普通非源错误停止；QUERY_TIMEOUT/POOL_TIMEOUT 首例即停止。提交前和样本后检查本进程指标，任一 diagnostics 非零、指标禁用/进程失效或已观察到池超时立即中止。SOURCE_CALLS 的 ERROR 首例以 SOURCE_ERROR 停止：这是工具保护来源的保守策略，覆盖被驱动包装成通用源错误的连接超时，不改产品的错误分类。另有单个50ms轮询任务在所有 worker 都等待时检查同一有界快照。中止通过 TaskGroup 取消并等待本场任务退出，不触碰无关任务。轮询与取消依赖事件循环协作，不能抢占同步原生计算；轮询不是额外数据库查询。

预热任何错误阻止测量；源/结果计数不符或测量期间代码hash改变同样标 aborted，不标完成。Ctrl-C运行finally。任何错误只输出受控分类，不把驱动异常正文写进报告。健康检查会产生少量快照复制开销；修复前七场景的旧指纹与时延保持原样，只代表当时实现，不能作为新版本零开销的证明。

## 证据、清理与异常

输出至新随机目录 `artifacts/performance/<experiment_id>/`，不覆盖旧实验。每次登记资源和接受请求后，原子刷新manifest；请求ID在提交前写入，以便接受commit成功但返回中断时按精确租户/request_id恢复。每个文件≤4MiB，samples最多220项（含预热）。

- `manifest.json`：参数、固定摘要、代码hash、允许清单环境/包版本、真实两端数据库版本、Worker环境、精确资源/运行ID、源/池前后计数、清理状态。
- `samples.json/csv`：阶段、状态、关联ID、时间、核验结果；不导出凭据、输入正文或 SQL。
- `metrics.json`：同一进程 O02 测量前后累计快照，**不对两份累计数求和**；没有control/Agent的指标不冒充已覆盖。
- `report.md`：中文口径和结果。报告不包含hostname或全环境。

finally分五步独立处理，每步4秒，总清理预算20秒：取消本次非终态Run、禁用本身份和登记连接、关闭Runtime池、HTTP服务、平台DB引擎。前项失败不跳过后项；清理失败标partial并保留精确manifest，不宣称清理成功。不删除任何Run、版本、快照或审计，不调用全局dispatch/recover。禁用连接由正式服务产生审计；测试身份通过ORM精确停用。

进程被SIGKILL不能运行finally，manifest会停在preparing/pending。**本期没有自动恢复清理命令**，需依据manifest的随机租户、精确身份与连接ID，由操作员停用残留；不能按名称模糊清理或删除审计。记录将长期保留，有意不进行全局保留期清扫。

## 统计口径

测量窗口不包含准备、预热和清理。status为测量过程中最后一次权威读取得到的状态；关闭窗口后清理得到的终态另存 `cleanup_status`，不回填测量吞吐。接受响应丢失时恢复ID并标 `ACCEPTED_UNOBSERVED`，保守列非终结，不伪造窗口内成功。offered=accepted+not_accepted；accepted=completed+nonterminal；planned=offered+not_offered；completed拆成功/失败/超时/取消。

吞吐分子明确为窗口内观察到的完成或成功数，分母为稳定时钟窗口秒数。service耗时包括服务接受、执行和证据核验；DB端到端为Run.completed_at-created_at，queue为首attempt.started_at-created_at，attempt为首attempt.ended_at-started_at。未知或倒退时钟为null，不用零。成功与全部终态分别统计，nearest-rank分位是 `sorted[ceil(p*n)-1]`；median标准中位数。小于100样本的p99只是接近最大观测，不能承诺SLA或外推最大容量。

## 代码分工与验证

`config.py`守卫目标/参数；`sources.py`拥有合成HTTP生命周期；`fixtures.py`构造合成包并登记发布；`runner.py`编排有界实验；`evidence.py`查权威运行与规则证据；`report.py`负责纯统计与有界原子导出。复用生产服务/Adapter，不另造业务状态机或ORM schema。

```bash
.venv/bin/python -m pytest tests/unit/test_load_validation.py -q
.venv/bin/ruff check tools/load_validation tests/unit/test_load_validation.py
.venv/bin/mypy tools/load_validation --follow-imports=silent --explicit-package-bases
```

离线测试不替代真实网络验收。实际测量结果和不足另见任务 `performance-v02-report.md`；尚未生成的场景不能视为通过。

当前策略包仅使用特征契约 v2。SQL/HTTP 原始响应明确返回固定合成样本时刻 `2026-10-23T00:00:00Z`，字段声明无统计窗口及一年有界新鲜度；该时间来自合成样本定义，不由平台采集时刻补填。超过声明预算必须更新样本和验证时钟，不可伪装为实时业务数据。SQL 的 sample 与 HTTP sample 单位为 count，`server_version` 为无量纲合成来源标签 `synthetic-mysql-protocol-v2`（兼容实验字段名，并非数据库真实版本）；所有直接消费者明确类型和单位。实验 manifest 的 schema_version=1 属于独立协议。
