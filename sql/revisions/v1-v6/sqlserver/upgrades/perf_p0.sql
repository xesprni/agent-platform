CREATE INDEX ix_agent_thread_active_run ON agent_thread (active_run_id);
CREATE INDEX ix_run_kind_status_deadline ON run (kind, status, deadline);
CREATE INDEX ix_run_status_lease ON run (status, lease_until, kind, id);
CREATE INDEX ix_run_access_deadline_tenant_app ON run_access_context (deadline, tenant_id, application_id, run_id);
