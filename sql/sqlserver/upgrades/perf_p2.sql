ALTER TABLE policy_change ADD schema_version INTEGER NULL;
CREATE INDEX ix_change_policy_schema_created ON policy_change (tenant_id, policy_id, schema_version, created_at, id);
CREATE INDEX ix_change_schema_created ON policy_change (tenant_id, schema_version, created_at, id);
