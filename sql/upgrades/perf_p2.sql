ALTER TABLE policy_change ADD schema_version INTEGER COMMENT '候选固定格式版本；旧未声明为空';
CREATE INDEX ix_change_policy_schema_created ON policy_change (tenant_id, policy_id, schema_version, created_at, id);
CREATE INDEX ix_change_schema_created ON policy_change (tenant_id, schema_version, created_at, id);
