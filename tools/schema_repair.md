# 保留数据的显式结构维护

`schema_repair.py` 仅处理已确认的 `risk_policy_result` 缺失和 `alembic_version` 归档；其他结构漂移拒绝。它复用当前 ORM、结构检查器和临时 ORM 反射实体，不维护迁移版本。API、Worker 和普通 `schema create` 不调用它，后者仍拒绝非空库。

维护账号和服务停写由部署者提供；工具不会发现凭据、扩大权限或停止服务。计划中的目标不含凭据。归档 schema 必须明确且此前不存在；同一计划重入允许检查本次已创建的归档，但不覆盖不同内容。SDK 自有版本记录不移出。

## 操作顺序

以下为示意；维护连接只经环境提供，备份目录0700，文件0600。不要把真实 URL、文件内容或密钥写入终端与 Git。

1. 验证真实服务目标并停止全部写入者，保留其原始配置。
2. `python -m tools.schema_repair plan --url-env MAINTENANCE_URL --archive-schema <唯一归档schema> --output <plan.json>`。只读记录全部表结构、物理列序、行数、主键及正文摘要；未知表/视图、例程、触发器、事件、历史表依赖或没有主键时拒绝。
3. 使用 `MysqlClient(MysqlClientOptions(url=..., container=...)).dump_to(Path(...))` 完整备份；调用方预检独立恢复目标为空后，用其客户端的 `import_file` 恢复。官方客户端采用流式文件读写、明确单库、具名列 INSERT，失败保留不完整文件但不能当作证明。
4. `python -m tools.schema_repair prove-backup --url-env MAINTENANCE_URL --restore-url-env RESTORE_URL --dump <backup.sql> --output <proof.json>`。必须真实恢复到不同目标，所有表结构、列序、主键和数据均相等；SHA256 校验不能代替恢复。
5. `python -m tools.schema_repair apply --url-env MAINTENANCE_URL --plan <plan.json> --proof <proof.json> --writers-stopped --output <receipt.json>`。重新校验完整旧数据，精确建结果表；以原结构/数据归档旧版本表，验证成功才移除源表；最后严格检查当前结构和全部数据守恒。
6. 恢复原服务，另行通过正式创建/审核/发布的合成策略验证真实 HTTP→规则 Worker→投递→结果表链路。结构成功和服务存活均不能代替结果链路验收。

`verify --plan <plan.json> --output <verification.json>` 是维护窗口内只读复核。恢复服务后出现正常业务写入时旧基线自然变化，不能把此时的差异当作数据丢失，也不能反复 apply 忽略差异。

## 失败与资源边界

MySQL DDL 不是可整笔回滚的事务。断线、取消、超时或回执保存失败时应保留现场，先反射检查实际结果，再决定以同一计划重入；不自动回滚、覆盖源库或盲重发。结果表已存在时要求精确结构及空数据；已有原结果表则要求保持原摘要。归档存在不同内容时立即停止，源表不得移除。

指纹按主键排序，通过 ORM 流式读取，每批256行、每表最多200万行、最多128张表、整体300秒；超过预算失败，不生成截断成功证明。维护操作总预算600秒。备份客户端120秒超时；较大数据集需另行评审预算，不自动放宽。所有现有表必须有主键。当前工具对源库的视图/触发器/例程/事件保守拒绝，需要另行设计依赖与恢复证明。

连接池由 API 调用者释放；CLI 使用 NullPool 且最终释放。CLI 和客户端不输出底层异常原文，避免凭据或数据进入日志。文件证据只新建，绝不覆盖之前的计划与备份；失败重试使用新回执路径，原计划不变。

## 验证

- `pytest -q tests/unit/test_schema_export.py tests/unit/test_schema_repair.py`
- 明确隔离 MySQL 账号设置 `AGENT_PLATFORM_SCHEMA_REPAIR_TEST_ADMIN_URL`，可选 `AGENT_PLATFORM_SCHEMA_REPAIR_MYSQL_CONTAINER` 后执行 `pytest -q tests/integration/test_schema_repair.py`。它创建唯一测试 schema，包含真实完整备份恢复、业务/SDK 原值保留、补表后中断重入、重复 apply 和旧数据变化拒绝；不清理共享 schema，不针对真实业务库运行。
