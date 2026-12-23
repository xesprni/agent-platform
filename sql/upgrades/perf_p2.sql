-- 仅供已完成 perf_p1.sql 的停写应用库，执行后按 sql/README.md 运行 ORM 回填。
ALTER TABLE policy_change
    ADD COLUMN schema_version INTEGER COMMENT '候选固定格式版本；旧未声明为空' AFTER base_version;
CREATE INDEX ix_change_policy_schema_created ON policy_change (tenant_id, policy_id, schema_version, created_at, id);
CREATE INDEX ix_change_schema_created ON policy_change (tenant_id, schema_version, created_at, id);
