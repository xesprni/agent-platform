-- 先停所有写入进程。新增列后需执行同目录说明中的 ORM 回填再启用新服务。
ALTER TABLE run
    ADD COLUMN agent_profile_ref VARCHAR(33) COMMENT '固定快照的去连字符Profile标识；空值仅表示旧无绑定运行' DEFAULT '!' AFTER delivery_snapshot,
    DROP INDEX ix_run_tenant_created;
ALTER TABLE result_delivery
    ADD COLUMN last_attempt_at DATETIME(6) COMMENT '最近一次实际投递尝试开始时间；UTC' AFTER event_id,
    ADD COLUMN destination_uid VARCHAR(36) COMMENT '冻结目标公开标识' AFTER last_attempt_at;
CREATE INDEX ix_audit_category_resource_time ON audit_record (tenant_id, category, resource_id, created_at, id);
CREATE INDEX ix_audit_category_time ON audit_record (tenant_id, category, created_at, id);
CREATE INDEX ix_result_delivery_created ON result_delivery (tenant_id, created_at, id);
CREATE INDEX ix_result_delivery_destination ON result_delivery (tenant_id, destination_uid, created_at, id);
CREATE INDEX ix_result_delivery_next ON result_delivery (next_attempt_at, status, id);
CREATE INDEX ix_run_agent_profile ON run (tenant_id, agent_profile_ref, actor_id);
CREATE INDEX ix_run_kind_status_created ON run (tenant_id, kind, status, created_at, id);
CREATE INDEX ix_run_policy_created ON run (tenant_id, policy_id, created_at, id);
CREATE INDEX ix_run_tenant_created ON run (tenant_id, created_at, id);
