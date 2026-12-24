SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;

CREATE TABLE access_operation (
	id BIGINT NOT NULL IDENTITY,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	operation_id BINARY(16) NOT NULL,
	actor_id BIGINT NOT NULL,
	action NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	request_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	resource_id BINARY(16) NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_access_operation PRIMARY KEY (id),
	CONSTRAINT uq_access_operation_tenant_id UNIQUE (tenant_id, operation_id)
);

CREATE INDEX ix_access_operation_actor_id ON access_operation (actor_id);

CREATE TABLE access_role (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	code NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	name NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	description NVARCHAR(1000) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	kind NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL,
	permission_ceiling NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	protected BIT NOT NULL,
	revision INTEGER NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_access_role PRIMARY KEY (id),
	CONSTRAINT uq_access_role_tenant_id UNIQUE (tenant_id, code),
	CONSTRAINT uq_access_role_uid UNIQUE (uid)
);

CREATE INDEX ix_access_role_tenant_id ON access_role (tenant_id);

CREATE TABLE access_role_permission (
	id BIGINT NOT NULL IDENTITY,
	role_id BIGINT NOT NULL,
	permission_code NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	CONSTRAINT pk_access_role_permission PRIMARY KEY (id),
	CONSTRAINT uniq_access_role_permission UNIQUE (role_id, permission_code)
);

CREATE TABLE agent_asset (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	kind NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	name NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	description NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	revision INTEGER NOT NULL,
	enabled BIT NOT NULL,
	encrypted_credential NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	deleted_at DATETIME2(6) NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_agent_asset PRIMARY KEY (id),
	CONSTRAINT uq_agent_asset_uid UNIQUE (uid)
);

CREATE INDEX ix_agent_asset_tenant_kind ON agent_asset (tenant_id, kind);

CREATE TABLE agent_asset_revision (
	id BIGINT NOT NULL IDENTITY,
	asset_id BIGINT NOT NULL,
	revision INTEGER NOT NULL,
	config NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_agent_asset_revision PRIMARY KEY (id),
	CONSTRAINT uq_agent_asset_revision_asset_id UNIQUE (asset_id, revision)
);

CREATE TABLE agent_event (
	id BIGINT NOT NULL IDENTITY,
	run_id BIGINT NOT NULL,
	sequence INTEGER NOT NULL,
	type NVARCHAR(40) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	payload NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_agent_event PRIMARY KEY (id),
	CONSTRAINT uq_agent_event_run_id UNIQUE (run_id, sequence)
);

CREATE TABLE agent_message (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	thread_id BIGINT NOT NULL,
	run_id BIGINT NOT NULL,
	role NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	content NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_agent_message PRIMARY KEY (id),
	CONSTRAINT uq_agent_message_uid UNIQUE (uid)
);

CREATE INDEX ix_agent_message_run_id ON agent_message (run_id);

CREATE INDEX ix_agent_message_thread_created ON agent_message (thread_id, created_at);

CREATE INDEX ix_agent_message_thread_id ON agent_message (thread_id, id);

CREATE TABLE agent_model_request_usage (
	id BIGINT NOT NULL IDENTITY,
	run_id BIGINT NOT NULL,
	call_index INTEGER NOT NULL,
	reserved_tokens BIGINT NOT NULL,
	reported_input_tokens BIGINT NULL,
	reported_output_tokens BIGINT NULL,
	reported_total_tokens BIGINT NULL,
	settled BIT NOT NULL,
	outcome NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	started_at DATETIME2(6) NOT NULL,
	finished_at DATETIME2(6) NULL,
	CONSTRAINT pk_agent_model_request_usage PRIMARY KEY (id),
	CONSTRAINT uniq_agent_model_request_call UNIQUE (run_id, call_index)
);

CREATE TABLE agent_profile (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	owner_id BIGINT NOT NULL,
	visibility NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT 'tenant',
	name NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	description NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL,
	revision INTEGER NOT NULL,
	active_revision INTEGER NULL,
	deleted_at DATETIME2(6) NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_agent_profile PRIMARY KEY (id),
	CONSTRAINT uq_agent_profile_uid UNIQUE (uid)
);

CREATE INDEX ix_agent_profile_owner_id ON agent_profile (owner_id);

CREATE INDEX ix_agent_profile_tenant_id ON agent_profile (tenant_id);

CREATE TABLE agent_profile_revision (
	id BIGINT NOT NULL IDENTITY,
	profile_id BIGINT NOT NULL,
	revision INTEGER NOT NULL,
	schema_version INTEGER NOT NULL DEFAULT '4',
	config NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	dependency_bindings NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	published BIT NOT NULL,
	creator_id BIGINT NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_agent_profile_revision PRIMARY KEY (id),
	CONSTRAINT uq_agent_profile_revision_profile_id UNIQUE (profile_id, revision)
);

CREATE INDEX ix_agent_profile_revision_creator_id ON agent_profile_revision (creator_id);

CREATE TABLE agent_run (
	run_id BIGINT NOT NULL,
	thread_id BIGINT NOT NULL,
	request_key NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	input_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	profile_revision INTEGER NOT NULL,
	resume_payload NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	event_sequence INTEGER NOT NULL,
	writer_stopped BIT NOT NULL,
	model_calls INTEGER NOT NULL DEFAULT '0',
	tool_calls INTEGER NOT NULL DEFAULT '0',
	tokens_reserved INTEGER NOT NULL DEFAULT '0',
	execution_seconds DECIMAL(18, 6) NOT NULL DEFAULT '0.000000',
	tool_catalog NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	budget_deadline DATETIME2(6) NULL,
	worker_host NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	worker_pid INTEGER NULL,
	worker_process_started_at DATETIME2(6) NULL,
	worker_attempt INTEGER NULL,
	worker_registered_at DATETIME2(6) NULL,
	checkpoint_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	recovery_requested BIT NOT NULL DEFAULT '0',
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_agent_run PRIMARY KEY (run_id),
	CONSTRAINT uq_agent_run_thread_id UNIQUE (thread_id, request_key)
);

CREATE INDEX ix_agent_run_thread_id ON agent_run (thread_id);

CREATE TABLE agent_thread (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	actor_id BIGINT NOT NULL,
	profile_id BIGINT NOT NULL,
	title NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	creation_key_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	creation_input_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	profile_revision INTEGER NULL,
	policy_id BIGINT NULL,
	policy_context NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	active_run_id BIGINT NULL,
	checkpoint_generation INTEGER NOT NULL DEFAULT '0',
	purge_state NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT 'ACTIVE',
	purge_phase NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	purge_cursor BIGINT NULL,
	purge_reason NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	purge_requested_at DATETIME2(6) NULL,
	purge_completed_at DATETIME2(6) NULL,
	purge_claim_token NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	purge_lease_until DATETIME2(6) NULL,
	purge_error_code NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_agent_thread PRIMARY KEY (id),
	CONSTRAINT uq_agent_thread_uid UNIQUE (uid)
);

CREATE INDEX ix_agent_thread_active_run ON agent_thread (active_run_id);

CREATE INDEX ix_agent_thread_actor_id ON agent_thread (actor_id);

CREATE INDEX ix_agent_thread_owner ON agent_thread (tenant_id, actor_id, created_at);

CREATE INDEX ix_agent_thread_policy_id ON agent_thread (policy_id);

CREATE INDEX ix_agent_thread_profile_id ON agent_thread (profile_id);

CREATE INDEX ix_agent_thread_purge_due ON agent_thread (purge_state, purge_lease_until);

CREATE UNIQUE INDEX uq_agent_thread_creation_key ON agent_thread (tenant_id, actor_id, profile_id, creation_key_digest) WHERE creation_key_digest IS NOT NULL;

CREATE TABLE agent_thread_purge_target (
	id BIGINT NOT NULL IDENTITY,
	thread_id BIGINT NOT NULL,
	kind NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	target_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	CONSTRAINT pk_agent_thread_purge_target PRIMARY KEY (id),
	CONSTRAINT uq_agent_thread_purge_target_thread_id UNIQUE (thread_id, kind, target_key)
);

CREATE TABLE agent_tool_receipt (
	id BIGINT NOT NULL IDENTITY,
	run_id BIGINT NOT NULL,
	tool_call_id NVARCHAR(160) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	input_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	result NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_agent_tool_receipt PRIMARY KEY (id),
	CONSTRAINT uq_agent_tool_receipt_run_id UNIQUE (run_id, tool_call_id)
);

CREATE TABLE api_key (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	identity_id BIGINT NOT NULL,
	token_hash NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_api_key PRIMARY KEY (id),
	CONSTRAINT uq_api_key_token_hash UNIQUE (token_hash),
	CONSTRAINT uq_api_key_uid UNIQUE (uid)
);

CREATE INDEX ix_api_key_identity_id ON api_key (identity_id);

CREATE TABLE application (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	name NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	description NVARCHAR(1000) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	service_identity_id BIGINT NOT NULL,
	owner_identity_id BIGINT NOT NULL,
	enabled BIT NOT NULL,
	revision INTEGER NOT NULL,
	authz_revision INTEGER NOT NULL,
	scopes NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	budgets NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	last_used_at DATETIME2(6) NULL,
	CONSTRAINT pk_application PRIMARY KEY (id),
	CONSTRAINT uq_application_service_identity_id UNIQUE (service_identity_id),
	CONSTRAINT uq_application_uid UNIQUE (uid)
);

CREATE INDEX ix_application_owner_identity_id ON application (owner_identity_id);

CREATE INDEX ix_application_tenant_created ON application (tenant_id, created_at, id);

CREATE TABLE application_credential (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	application_id BIGINT NOT NULL,
	api_key_id BIGINT NOT NULL,
	name NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	fingerprint NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	expires_at DATETIME2(6) NULL,
	legacy_expires_at DATETIME2(6) NULL,
	revoked_at DATETIME2(6) NULL,
	last_used_at DATETIME2(6) NULL,
	CONSTRAINT pk_application_credential PRIMARY KEY (id),
	CONSTRAINT uq_application_credential_api_key_id UNIQUE (api_key_id),
	CONSTRAINT uq_application_credential_uid UNIQUE (uid)
);

CREATE INDEX ix_application_credential_application ON application_credential (application_id, expires_at);

CREATE TABLE application_policy_grant (
	id BIGINT NOT NULL IDENTITY,
	application_id BIGINT NOT NULL,
	policy_id BIGINT NOT NULL,
	can_execute BIT NOT NULL,
	can_read BIT NOT NULL,
	allowed_output_paths NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	CONSTRAINT pk_application_policy_grant PRIMARY KEY (id),
	CONSTRAINT uniq_application_policy_grant UNIQUE (application_id, policy_id)
);

CREATE INDEX ix_application_policy_grant_policy_id ON application_policy_grant (policy_id);

CREATE TABLE application_rate_bucket (
	[key] NVARCHAR(200) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	tokens DECIMAL(18, 12) NOT NULL,
	updated_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_application_rate_bucket PRIMARY KEY ([key])
);

CREATE TABLE audit_record (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	actor_id BIGINT NULL,
	category NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT 'business',
	outcome NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT 'success',
	trace_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	application_id BINARY(16) NULL,
	action NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	resource_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	payload NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_audit_record PRIMARY KEY (id),
	CONSTRAINT uq_audit_record_uid UNIQUE (uid)
);

CREATE INDEX ix_audit_category_resource_time ON audit_record (tenant_id, category, resource_id, created_at, id);

CREATE INDEX ix_audit_category_time ON audit_record (tenant_id, category, created_at, id);

CREATE INDEX ix_audit_record_actor_id ON audit_record (actor_id);

CREATE INDEX ix_audit_record_resource_id ON audit_record (resource_id);

CREATE INDEX ix_audit_tenant_time ON audit_record (tenant_id, created_at);

CREATE TABLE auth_session (
	credential_epoch INTEGER NOT NULL,
	auth_time DATETIME2(6) NOT NULL,
	auth_methods NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	last_seen_at DATETIME2(6) NOT NULL,
	expires_at DATETIME2(6) NOT NULL,
	revoked_at DATETIME2(6) NULL,
	user_agent NVARCHAR(256) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	ip NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	identity_id BIGINT NOT NULL,
	CONSTRAINT pk_auth_session PRIMARY KEY (id),
	CONSTRAINT uq_auth_session_uid UNIQUE (uid)
);

CREATE INDEX ix_auth_session_identity_id ON auth_session (identity_id);

CREATE INDEX ix_auth_session_owner_expiry ON auth_session (tenant_id, identity_id, expires_at);

CREATE TABLE auth_throttle (
	bucket_hash NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	window_start DATETIME2(6) NOT NULL,
	attempts INTEGER NOT NULL,
	CONSTRAINT pk_auth_throttle PRIMARY KEY (bucket_hash)
);

CREATE INDEX ix_auth_throttle_window_start ON auth_throttle (window_start);

CREATE TABLE bot_a2a_message (
	source_chat_id BIGINT NOT NULL,
	target_chat_id BIGINT NOT NULL,
	chain_id BIGINT NOT NULL,
	parent_id BIGINT NULL,
	request_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	path NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	hop_depth INTEGER NOT NULL,
	kind NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	content NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	failures INTEGER NOT NULL,
	retry_at DATETIME2(6) NULL,
	pending BIT NOT NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_bot_a2a_message PRIMARY KEY (id),
	CONSTRAINT uq_bot_a2a_message_source_chat_id UNIQUE (source_chat_id, request_key),
	CONSTRAINT uq_bot_a2a_message_uid UNIQUE (uid)
);

CREATE INDEX ix_bot_a2a_message_chain_id ON bot_a2a_message (chain_id);

CREATE INDEX ix_bot_a2a_message_target_chat_id ON bot_a2a_message (target_chat_id);

CREATE INDEX ix_bot_pending ON bot_a2a_message (pending, id);

CREATE UNIQUE INDEX uq_bot_a2a_message_parent_id ON bot_a2a_message (parent_id) WHERE parent_id IS NOT NULL;

CREATE TABLE bot_chain (
	used INTEGER NOT NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_bot_chain PRIMARY KEY (id),
	CONSTRAINT uq_bot_chain_uid UNIQUE (uid)
);

CREATE TABLE bot_chat (
	scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	title NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	application_id BIGINT NULL,
	session_key NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	input_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	thread_id BIGINT NULL,
	last_run_id BIGINT NULL,
	bot_id BIGINT NOT NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_bot_chat PRIMARY KEY (id),
	CONSTRAINT uq_bot_chat_bot_id UNIQUE (bot_id, scope_key),
	CONSTRAINT uq_bot_chat_uid UNIQUE (uid)
);

CREATE INDEX ix_bot_chat_application_id ON bot_chat (application_id);

CREATE INDEX ix_bot_chat_last_run_id ON bot_chat (last_run_id);

CREATE INDEX ix_bot_chat_thread_id ON bot_chat (thread_id);

CREATE TABLE bot_item (
	chat_id BIGINT NOT NULL,
	title NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	done_means NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	state NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	revision INTEGER NOT NULL,
	question NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	context NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	choices NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	run_id BIGINT NULL,
	attempt INTEGER NULL,
	bot_id BIGINT NOT NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_bot_item PRIMARY KEY (id),
	CONSTRAINT uq_bot_item_uid UNIQUE (uid)
);

CREATE INDEX ix_bot_item_chat_id ON bot_item (chat_id);

CREATE INDEX ix_bot_item_run_id ON bot_item (run_id);

CREATE INDEX ix_bot_item_state ON bot_item (bot_id, state);

CREATE INDEX ix_bot_item_state_id ON bot_item (state, id);

CREATE TABLE bot_item_event (
	item_id BIGINT NOT NULL,
	actor_id BIGINT NOT NULL,
	state NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	note NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_bot_item_event PRIMARY KEY (id),
	CONSTRAINT uq_bot_item_event_uid UNIQUE (uid)
);

CREATE INDEX ix_bot_item_event_actor_id ON bot_item_event (actor_id);

CREATE INDEX ix_bot_item_event_item_id ON bot_item_event (item_id);

CREATE TABLE bot_memory (
	topic NVARCHAR(60) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	content NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	source NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	active BIT NOT NULL,
	revision INTEGER NOT NULL,
	bot_id BIGINT NOT NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_bot_memory PRIMARY KEY (id),
	CONSTRAINT uq_bot_memory_uid UNIQUE (uid)
);

CREATE INDEX ix_bot_memory_bot_id ON bot_memory (bot_id);

CREATE TABLE bot_profile (
	owner_id BIGINT NOT NULL,
	profile_id BIGINT NOT NULL,
	agent_revision INTEGER NOT NULL,
	revision INTEGER NOT NULL,
	name NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	description NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	soul_prompt NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	avatar NVARCHAR(12) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	color NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL,
	archived BIT NOT NULL,
	partners NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	[external] BIT NOT NULL,
	applications NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_bot_profile PRIMARY KEY (id),
	CONSTRAINT uq_bot_profile_uid UNIQUE (uid)
);

CREATE INDEX ix_bot_owner ON bot_profile (owner_id, tenant_id, archived);

CREATE INDEX ix_bot_profile_profile_id ON bot_profile (profile_id);

CREATE TABLE bot_turn (
	chat_id BIGINT NOT NULL,
	run_id BIGINT NOT NULL,
	chain_id BIGINT NOT NULL,
	path NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	request_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	input_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_bot_turn PRIMARY KEY (id),
	CONSTRAINT uq_bot_turn_chat_id UNIQUE (chat_id, request_key),
	CONSTRAINT uq_bot_turn_run_id UNIQUE (run_id),
	CONSTRAINT uq_bot_turn_uid UNIQUE (uid)
);

CREATE INDEX ix_bot_turn_chain_id ON bot_turn (chain_id);

CREATE INDEX ix_bot_turn_chat_id_id ON bot_turn (chat_id, id);

CREATE TABLE connection_revision (
	id BIGINT NOT NULL IDENTITY,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	connection_id BIGINT NOT NULL,
	revision INTEGER NOT NULL,
	config NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_connection_revision PRIMARY KEY (id),
	CONSTRAINT uq_connection_revision_connection_id UNIQUE (connection_id, revision)
);

CREATE INDEX ix_connection_revision_tenant_id ON connection_revision (tenant_id);

CREATE TABLE data_connection (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	name NVARCHAR(160) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	kind NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	active_revision INTEGER NOT NULL,
	credential_generation INTEGER NOT NULL,
	credential_ciphertext NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	deleted_at DATETIME2(6) NULL,
	credential_revisions NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	enabled BIT NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_data_connection PRIMARY KEY (id),
	CONSTRAINT uq_data_connection_tenant_id UNIQUE (tenant_id, name),
	CONSTRAINT uq_data_connection_uid UNIQUE (uid)
);

CREATE INDEX ix_data_connection_tenant_id ON data_connection (tenant_id);

CREATE TABLE database_execution_receipt (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	actor_id BIGINT NOT NULL,
	run_id BIGINT NOT NULL,
	tool_call_id NVARCHAR(160) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	input_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	effect_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	attempt INTEGER NOT NULL,
	attempt_token NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	connection_id BIGINT NOT NULL,
	connection_revision INTEGER NOT NULL,
	status NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	result NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	error_code NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	source_error_code INTEGER NULL,
	created_at DATETIME2(6) NOT NULL,
	observed_at DATETIME2(6) NULL,
	CONSTRAINT pk_database_execution_receipt PRIMARY KEY (id),
	CONSTRAINT uq_database_execution_receipt_tenant_id UNIQUE (tenant_id, run_id, tool_call_id),
	CONSTRAINT uq_database_execution_receipt_uid UNIQUE (uid)
);

CREATE INDEX ix_database_execution_effect ON database_execution_receipt (tenant_id, run_id, effect_digest, status);

CREATE INDEX ix_database_execution_receipt_actor_id ON database_execution_receipt (actor_id);

CREATE INDEX ix_database_execution_receipt_connection_id ON database_execution_receipt (connection_id);

CREATE INDEX ix_database_execution_receipt_run_id ON database_execution_receipt (run_id);

CREATE TABLE delivery_destination (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL DEFAULT newid(),
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	name NVARCHAR(160) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	description NVARCHAR(2000) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT '',
	kind NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL DEFAULT 1,
	revision INTEGER NOT NULL DEFAULT 1,
	active_version INTEGER NOT NULL DEFAULT 1,
	deleted_at DATETIME2(6) NULL DEFAULT NULL,
	created_at DATETIME2(6) NOT NULL DEFAULT sysutcdatetime(),
	updated_at DATETIME2(6) NOT NULL DEFAULT sysutcdatetime(),
	CONSTRAINT pk_delivery_destination PRIMARY KEY (id),
	CONSTRAINT uniq_delivery_destination_tenant_name UNIQUE (tenant_id, name),
	CONSTRAINT uniq_delivery_destination_uid UNIQUE (uid)
);

CREATE INDEX idx_delivery_destination_directory ON delivery_destination (tenant_id, kind, enabled, id);

CREATE TABLE delivery_destination_version (
	id BIGINT NOT NULL IDENTITY,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	destination_id BIGINT NOT NULL,
	version INTEGER NOT NULL,
	connection_id BIGINT NOT NULL,
	config NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	created_at DATETIME2(6) NOT NULL DEFAULT sysutcdatetime(),
	CONSTRAINT pk_delivery_destination_version PRIMARY KEY (id),
	CONSTRAINT uniq_delivery_destination_version_destination UNIQUE (destination_id, version)
);

CREATE INDEX idx_delivery_destination_version_connection ON delivery_destination_version (tenant_id, connection_id);

CREATE INDEX idx_delivery_destination_version_connection_id ON delivery_destination_version (connection_id);

CREATE TABLE doris_grant (
	id BIGINT NOT NULL IDENTITY,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	connection_id BIGINT NOT NULL,
	database_name NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	tables NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	source_isolation NVARCHAR(30) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL,
	CONSTRAINT pk_doris_grant PRIMARY KEY (id),
	CONSTRAINT uq_doris_grant_tenant_id UNIQUE (tenant_id, connection_id, database_name)
);

CREATE INDEX ix_doris_grant_connection_id ON doris_grant (connection_id);

CREATE INDEX ix_doris_grant_tenant_id ON doris_grant (tenant_id);

CREATE TABLE external_a2a_agent (
	name NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	card_url NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	endpoint NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	encrypted_token NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL,
	bot_id BIGINT NOT NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_external_a2a_agent PRIMARY KEY (id),
	CONSTRAINT uq_external_a2a_agent_uid UNIQUE (uid)
);

CREATE INDEX ix_external_a2a_agent_bot_id ON external_a2a_agent (bot_id);

CREATE TABLE factor_recovery_code (
	id BIGINT NOT NULL IDENTITY,
	factor_id BIGINT NOT NULL,
	code_hash NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	consumed_at DATETIME2(6) NULL,
	CONSTRAINT pk_factor_recovery_code PRIMARY KEY (id),
	CONSTRAINT uq_factor_recovery_code_code_hash UNIQUE (code_hash)
);

CREATE INDEX ix_factor_recovery_code_factor_id ON factor_recovery_code (factor_id);

CREATE TABLE history_analysis_report (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	actor_id BIGINT NOT NULL,
	request_key NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	input_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	parent_run_id BIGINT NULL,
	policy_id BIGINT NOT NULL,
	candidate_change_id BIGINT NULL,
	candidate_revision INTEGER NULL,
	candidate_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	report_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	[statistics] NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_history_analysis_report PRIMARY KEY (id),
	CONSTRAINT uq_history_analysis_report_tenant_id UNIQUE (tenant_id, actor_id, request_key),
	CONSTRAINT uq_history_analysis_report_uid UNIQUE (uid)
);

CREATE INDEX ix_history_analysis_report_actor_id ON history_analysis_report (actor_id);

CREATE INDEX ix_history_analysis_report_candidate_change_id ON history_analysis_report (candidate_change_id);

CREATE INDEX ix_history_analysis_report_parent_run_id ON history_analysis_report (parent_run_id);

CREATE INDEX ix_history_analysis_report_policy_id ON history_analysis_report (policy_id);

CREATE INDEX ix_history_report_parent ON history_analysis_report (tenant_id, parent_run_id, created_at, id);

CREATE TABLE [identity] (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	username NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	display_name NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT '',
	revision INTEGER NOT NULL DEFAULT '1',
	is_admin BIT NOT NULL DEFAULT '0',
	credential_epoch INTEGER NOT NULL DEFAULT '1',
	credential_state NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT 'READY',
	authz_mode NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT 'legacy',
	service_purpose NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	locked_until DATETIME2(6) NULL,
	auth_failure_window_start DATETIME2(6) NULL,
	auth_failure_count INTEGER NOT NULL DEFAULT '0',
	last_login_at DATETIME2(6) NULL,
	kind NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	password_hash NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	permissions NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	theme_preferences NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	theme_revision INTEGER NOT NULL DEFAULT '0',
	CONSTRAINT pk_identity PRIMARY KEY (id),
	CONSTRAINT uq_identity_tenant_id UNIQUE (tenant_id, username),
	CONSTRAINT uq_identity_uid UNIQUE (uid)
);

CREATE INDEX ix_identity_tenant_id ON [identity] (tenant_id);

CREATE TABLE identity_challenge (
	purpose NVARCHAR(32) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	token_hash NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	credential_epoch INTEGER NOT NULL,
	expires_at DATETIME2(6) NOT NULL,
	remaining_attempts INTEGER NOT NULL,
	consumed_at DATETIME2(6) NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	identity_id BIGINT NOT NULL,
	CONSTRAINT pk_identity_challenge PRIMARY KEY (id),
	CONSTRAINT uq_identity_challenge_token_hash UNIQUE (token_hash),
	CONSTRAINT uq_identity_challenge_uid UNIQUE (uid)
);

CREATE INDEX ix_identity_challenge_expiry ON identity_challenge (expires_at);

CREATE INDEX ix_identity_challenge_identity_id ON identity_challenge (identity_id);

CREATE TABLE identity_role (
	id BIGINT NOT NULL IDENTITY,
	identity_id BIGINT NOT NULL,
	role_id BIGINT NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	CONSTRAINT pk_identity_role PRIMARY KEY (id),
	CONSTRAINT uniq_identity_role UNIQUE (identity_id, role_id)
);

CREATE INDEX ix_identity_role_role_id ON identity_role (role_id);

CREATE INDEX ix_identity_role_tenant_id ON identity_role (tenant_id);

CREATE TABLE kafka_inbox (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	actor_id BIGINT NOT NULL,
	source_id NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	subscription_id BIGINT NULL,
	routing_mode NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT 'LEGACY',
	topic NVARCHAR(200) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	partition INTEGER NOT NULL,
	offset BIGINT NOT NULL,
	payload_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	status NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	run_id BIGINT NULL,
	error_code NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	record_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	raw_value VARBINARY(max) NULL,
	raw_key VARBINARY(max) NULL,
	raw_headers NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	value_is_null BIT NULL,
	payload_size BIGINT NULL,
	metadata_size BIGINT NULL,
	storage_status NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT 'UNAVAILABLE',
	broker_timestamp BIGINT NULL,
	scenario NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	policy_id BIGINT NULL,
	allowed_scenarios NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	message_max_bytes INTEGER NULL,
	submit_attempts INTEGER NOT NULL DEFAULT '0',
	next_attempt_at DATETIME2(6) NULL,
	updated_at DATETIME2(6) NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_kafka_inbox PRIMARY KEY (id),
	CONSTRAINT uq_kafka_inbox_tenant_id UNIQUE (tenant_id, source_id, topic, partition, offset),
	CONSTRAINT uq_kafka_inbox_uid UNIQUE (uid)
);

CREATE INDEX ix_kafka_inbox_actor_id ON kafka_inbox (actor_id);

CREATE INDEX ix_kafka_inbox_run ON kafka_inbox (run_id);

CREATE INDEX ix_kafka_inbox_subscription_id ON kafka_inbox (subscription_id);

CREATE INDEX ix_kafka_inbox_tenant_policy ON kafka_inbox (tenant_id, policy_id, created_at, id);

CREATE INDEX ix_kafka_inbox_tenant_state ON kafka_inbox (tenant_id, status, created_at, id);

CREATE TABLE kafka_message_attempt (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	message_id BIGINT NOT NULL,
	actor_id BIGINT NOT NULL,
	attempt INTEGER NOT NULL,
	status NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	error_code NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_kafka_message_attempt PRIMARY KEY (id),
	CONSTRAINT uq_kafka_message_attempt_message_id UNIQUE (message_id, attempt),
	CONSTRAINT uq_kafka_message_attempt_uid UNIQUE (uid)
);

CREATE INDEX ix_kafka_message_attempt_actor_id ON kafka_message_attempt (actor_id);

CREATE TABLE kafka_message_operation (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	message_id BIGINT NOT NULL,
	route_id BIGINT NULL,
	actor_id BIGINT NOT NULL,
	idempotency_key NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	command_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	action NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	status NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	run_id BIGINT NULL,
	source_run_id BIGINT NULL,
	version_mode NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	error_code NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_kafka_message_operation PRIMARY KEY (id),
	CONSTRAINT uq_kafka_message_operation_message_id UNIQUE (message_id, actor_id, idempotency_key),
	CONSTRAINT uq_kafka_message_operation_uid UNIQUE (uid)
);

CREATE INDEX ix_kafka_message_operation_actor_id ON kafka_message_operation (actor_id);

CREATE INDEX ix_kafka_message_operation_message ON kafka_message_operation (message_id, created_at, id);

CREATE INDEX ix_kafka_message_operation_route_id ON kafka_message_operation (route_id);

CREATE INDEX ix_kafka_message_operation_run ON kafka_message_operation (run_id);

CREATE INDEX ix_kafka_message_operation_source_run_id ON kafka_message_operation (source_run_id);

CREATE TABLE kafka_message_route (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	message_id BIGINT NOT NULL,
	trigger_id BIGINT NOT NULL,
	trigger_name NVARCHAR(160) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	trigger_revision INTEGER NOT NULL,
	policy_id BIGINT NOT NULL,
	scenario NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	actor_id BIGINT NOT NULL,
	status NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	run_id BIGINT NULL,
	error_code NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	submit_attempts INTEGER NOT NULL,
	next_attempt_at DATETIME2(6) NULL,
	created_at DATETIME2(6) NOT NULL,
	updated_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_kafka_message_route PRIMARY KEY (id),
	CONSTRAINT uq_kafka_message_route UNIQUE (message_id, trigger_id),
	CONSTRAINT uq_kafka_message_route_uid UNIQUE (uid)
);

CREATE INDEX ix_kafka_message_route_actor_id ON kafka_message_route (actor_id);

CREATE INDEX ix_kafka_message_route_policy_id ON kafka_message_route (policy_id);

CREATE INDEX ix_kafka_message_route_run_id ON kafka_message_route (run_id);

CREATE INDEX ix_kafka_message_route_trigger_id ON kafka_message_route (trigger_id);

CREATE INDEX ix_kafka_route_due ON kafka_message_route (status, next_attempt_at, id);

CREATE INDEX ix_kafka_route_policy ON kafka_message_route (tenant_id, policy_id, status, created_at);

CREATE INDEX ix_kafka_route_run ON kafka_message_route (tenant_id, run_id);

CREATE INDEX ix_kafka_route_trigger ON kafka_message_route (tenant_id, trigger_id, message_id);

CREATE TABLE kafka_outbox (
	id BIGINT NOT NULL IDENTITY,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	destination_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	run_id BIGINT NOT NULL,
	event_id NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	topic NVARCHAR(200) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	payload NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	status NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	token NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	attempt INTEGER NOT NULL,
	lease_until DATETIME2(6) NULL,
	sent_at DATETIME2(6) NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_kafka_outbox PRIMARY KEY (id),
	CONSTRAINT uq_kafka_outbox_tenant_id UNIQUE (tenant_id, destination_id, run_id)
);

CREATE INDEX ix_kafka_outbox_delivery ON kafka_outbox (destination_id, status, lease_until);

CREATE INDEX ix_kafka_outbox_run_id ON kafka_outbox (run_id);

CREATE TABLE kafka_route_attempt (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	message_id BIGINT NOT NULL,
	route_id BIGINT NOT NULL,
	actor_id BIGINT NOT NULL,
	attempt INTEGER NOT NULL,
	status NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	error_code NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	input_evidence NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_kafka_route_attempt PRIMARY KEY (id),
	CONSTRAINT uq_kafka_route_attempt UNIQUE (route_id, attempt),
	CONSTRAINT uq_kafka_route_attempt_uid UNIQUE (uid)
);

CREATE INDEX ix_kafka_route_attempt_actor_id ON kafka_route_attempt (actor_id);

CREATE INDEX ix_kafka_route_attempt_message_id ON kafka_route_attempt (message_id);

CREATE TABLE kafka_topic_subscription (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	connection_id BIGINT NOT NULL,
	connection_revision INTEGER NOT NULL,
	topic NVARCHAR(200) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	source_id NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	consumer_group NVARCHAR(200) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	initial_position NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	partition_offsets NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	service_identity_id BIGINT NOT NULL,
	revision INTEGER NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_kafka_topic_subscription PRIMARY KEY (id),
	CONSTRAINT uq_kafka_subscription_source UNIQUE (tenant_id, connection_id, topic),
	CONSTRAINT uq_kafka_topic_subscription_consumer_group UNIQUE (consumer_group),
	CONSTRAINT uq_kafka_topic_subscription_source_id UNIQUE (source_id),
	CONSTRAINT uq_kafka_topic_subscription_uid UNIQUE (uid)
);

CREATE INDEX ix_kafka_subscription_tenant ON kafka_topic_subscription (tenant_id, id);

CREATE INDEX ix_kafka_topic_subscription_connection_id ON kafka_topic_subscription (connection_id);

CREATE INDEX ix_kafka_topic_subscription_service_identity_id ON kafka_topic_subscription (service_identity_id);

CREATE TABLE kafka_trigger (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	name NVARCHAR(160) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	message_schema NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	routing_rule NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL DEFAULT NULL,
	subscription_id BIGINT NOT NULL,
	policy_id BIGINT NOT NULL,
	enabled BIT NOT NULL,
	revision INTEGER NOT NULL,
	service_identity_id BIGINT NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_kafka_trigger PRIMARY KEY (id),
	CONSTRAINT uq_kafka_trigger_policy UNIQUE (subscription_id, policy_id),
	CONSTRAINT uq_kafka_trigger_uid UNIQUE (uid)
);

CREATE INDEX ix_kafka_trigger_policy_id ON kafka_trigger (policy_id);

CREATE INDEX ix_kafka_trigger_service_identity_id ON kafka_trigger (service_identity_id);

CREATE INDEX ix_kafka_trigger_subscription ON kafka_trigger (subscription_id, enabled, id);

CREATE INDEX ix_kafka_trigger_tenant ON kafka_trigger (tenant_id, created_at, id);

CREATE TABLE kafka_trigger_revision (
	id BIGINT NOT NULL IDENTITY,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	trigger_id BIGINT NOT NULL,
	revision INTEGER NOT NULL,
	definition NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	content_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_kafka_trigger_revision PRIMARY KEY (id),
	CONSTRAINT uq_kafka_trigger_revision UNIQUE (trigger_id, revision)
);

CREATE TABLE mfa_enrollment (
	session_id BIGINT NOT NULL,
	encrypted_secret NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	credential_epoch INTEGER NOT NULL,
	expires_at DATETIME2(6) NOT NULL,
	remaining_attempts INTEGER NOT NULL,
	consumed_at DATETIME2(6) NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	identity_id BIGINT NOT NULL,
	CONSTRAINT pk_mfa_enrollment PRIMARY KEY (id),
	CONSTRAINT uq_mfa_enrollment_uid UNIQUE (uid)
);

CREATE INDEX ix_mfa_enrollment_identity_id ON mfa_enrollment (identity_id);

CREATE INDEX ix_mfa_enrollment_session_id ON mfa_enrollment (session_id);

CREATE TABLE mfa_factor (
	encrypted_secret NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL,
	last_used_step INTEGER NOT NULL,
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	identity_id BIGINT NOT NULL,
	CONSTRAINT pk_mfa_factor PRIMARY KEY (id),
	CONSTRAINT uq_mfa_factor_identity_id UNIQUE (identity_id),
	CONSTRAINT uq_mfa_factor_uid UNIQUE (uid)
);

CREATE INDEX ix_mfa_factor_identity_id ON mfa_factor (identity_id);

CREATE TABLE policy (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	name NVARCHAR(160) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	scenario NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	business_domain NVARCHAR(32) COLLATE Latin1_General_100_BIN2_UTF8 NULL DEFAULT NULL,
	description NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	check_requirements NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	active_version INTEGER NULL,
	rollout_publication_id BIGINT NULL,
	paused BIT NOT NULL DEFAULT '0',
	lifecycle_revision INTEGER NOT NULL DEFAULT '1',
	deleted_at DATETIME2(6) NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_policy PRIMARY KEY (id),
	CONSTRAINT uq_policy_tenant_id UNIQUE (tenant_id, scenario),
	CONSTRAINT uq_policy_uid UNIQUE (uid)
);

CREATE INDEX idx_policy_tenant_business_domain ON policy (tenant_id, business_domain);

CREATE INDEX ix_policy_rollout_publication_id ON policy (rollout_publication_id);

CREATE INDEX ix_policy_tenant_id ON policy (tenant_id);

CREATE TABLE policy_change (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	policy_id BIGINT NOT NULL,
	revision INTEGER NOT NULL,
	status NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	origin NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT 'HUMAN_UI',
	base_version INTEGER NULL,
	schema_version INTEGER NULL,
	bundle NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	content_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	check_report NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	created_by BIGINT NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_policy_change PRIMARY KEY (id),
	CONSTRAINT uq_policy_change_uid UNIQUE (uid)
);

CREATE INDEX ix_change_policy_schema_created ON policy_change (tenant_id, policy_id, schema_version, created_at, id);

CREATE INDEX ix_change_schema_created ON policy_change (tenant_id, schema_version, created_at, id);

CREATE INDEX ix_policy_change_created_by ON policy_change (created_by);

CREATE INDEX ix_policy_change_policy_id ON policy_change (policy_id);

CREATE INDEX ix_policy_change_tenant_id ON policy_change (tenant_id);

CREATE TABLE policy_review (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	change_id BIGINT NOT NULL,
	revision INTEGER NOT NULL,
	content_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	base_version INTEGER NULL,
	report_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	decision NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT 'APPROVE',
	reason NVARCHAR(2000) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	reviewer_id BIGINT NOT NULL,
	reviewed_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_policy_review PRIMARY KEY (id),
	CONSTRAINT uq_policy_review_change_id UNIQUE (change_id, revision),
	CONSTRAINT uq_policy_review_uid UNIQUE (uid)
);

CREATE INDEX ix_policy_review_reviewer_id ON policy_review (reviewer_id);

CREATE TABLE policy_version (
	id BIGINT NOT NULL IDENTITY,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	policy_id BIGINT NOT NULL,
	version INTEGER NOT NULL,
	bundle NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	content_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	change_id BIGINT NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_policy_version PRIMARY KEY (id),
	CONSTRAINT uq_policy_version_policy_id UNIQUE (policy_id, version)
);

CREATE INDEX ix_policy_version_change_id ON policy_version (change_id);

CREATE INDEX ix_policy_version_tenant_id ON policy_version (tenant_id);

CREATE TABLE publication (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	policy_id BIGINT NOT NULL,
	change_id BIGINT NULL,
	version INTEGER NOT NULL,
	previous_version INTEGER NULL,
	rollout_action NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	rollout_bps INTEGER NULL,
	idempotency_key NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	request_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	content_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	mirror_status NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	mirror_attempted_at DATETIME2(6) NULL,
	commit_sha NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_publication PRIMARY KEY (id),
	CONSTRAINT uq_publication_tenant_id UNIQUE (tenant_id, idempotency_key),
	CONSTRAINT uq_publication_uid UNIQUE (uid)
);

CREATE INDEX ix_publication_change_id ON publication (change_id);

CREATE INDEX ix_publication_mirror_status ON publication (mirror_status);

CREATE INDEX ix_publication_policy_id ON publication (policy_id);

CREATE INDEX ix_publication_tenant_id ON publication (tenant_id);

CREATE TABLE refresh_credential (
	id BIGINT NOT NULL IDENTITY,
	session_id BIGINT NOT NULL,
	generation INTEGER NOT NULL,
	token_hash NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	issued_at DATETIME2(6) NOT NULL,
	expires_at DATETIME2(6) NOT NULL,
	consumed_at DATETIME2(6) NULL,
	CONSTRAINT pk_refresh_credential PRIMARY KEY (id),
	CONSTRAINT uq_refresh_credential_session_id UNIQUE (session_id, generation),
	CONSTRAINT uq_refresh_credential_token_hash UNIQUE (token_hash)
);

CREATE INDEX ix_refresh_credential_session_id ON refresh_credential (session_id);

CREATE TABLE result_delivery (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	run_id BIGINT NOT NULL,
	actor_id BIGINT NOT NULL,
	policy_id BIGINT NULL,
	policy_version INTEGER NULL,
	output_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	kind NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	event_id NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	last_attempt_at DATETIME2(6) NULL,
	destination_uid NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	target NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	payload NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	redis_command NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	payload_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	status NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	attempt INTEGER NOT NULL,
	max_attempts INTEGER NOT NULL,
	token NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	lease_until DATETIME2(6) NULL,
	next_attempt_at DATETIME2(6) NOT NULL,
	deadline DATETIME2(6) NOT NULL,
	expires_at DATETIME2(6) NULL,
	error_code NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	created_at DATETIME2(6) NOT NULL,
	sent_at DATETIME2(6) NULL,
	CONSTRAINT pk_result_delivery PRIMARY KEY (id),
	CONSTRAINT uq_result_delivery_tenant_id UNIQUE (tenant_id, run_id, output_id),
	CONSTRAINT uq_result_delivery_uid UNIQUE (uid)
);

CREATE INDEX ix_result_delivery_actor_id ON result_delivery (actor_id);

CREATE INDEX ix_result_delivery_created ON result_delivery (tenant_id, created_at, id);

CREATE INDEX ix_result_delivery_destination ON result_delivery (tenant_id, destination_uid, created_at, id);

CREATE INDEX ix_result_delivery_due ON result_delivery (status, next_attempt_at, lease_until);

CREATE INDEX ix_result_delivery_next ON result_delivery (next_attempt_at, status, id);

CREATE INDEX ix_result_delivery_policy ON result_delivery (tenant_id, policy_id, created_at);

CREATE INDEX ix_result_delivery_policy_id ON result_delivery (policy_id);

CREATE INDEX ix_result_delivery_run ON result_delivery (tenant_id, run_id);

CREATE INDEX ix_result_delivery_run_id ON result_delivery (run_id);

CREATE TABLE result_delivery_attempt (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	delivery_id BIGINT NOT NULL,
	attempt INTEGER NOT NULL,
	status NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	started_at DATETIME2(6) NOT NULL,
	ended_at DATETIME2(6) NULL,
	error_code NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	receipt NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	CONSTRAINT pk_result_delivery_attempt PRIMARY KEY (id),
	CONSTRAINT uq_result_delivery_attempt_delivery_id UNIQUE (delivery_id, attempt),
	CONSTRAINT uq_result_delivery_attempt_uid UNIQUE (uid)
);

CREATE INDEX ix_result_delivery_attempt_delivery_id ON result_delivery_attempt (delivery_id);

CREATE TABLE result_delivery_retry (
	id BIGINT NOT NULL IDENTITY,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	actor_id BIGINT NOT NULL,
	delivery_id BIGINT NOT NULL,
	idempotency_key NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	request_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	response NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_result_delivery_retry PRIMARY KEY (id),
	CONSTRAINT uq_result_delivery_retry_tenant_id UNIQUE (tenant_id, actor_id, idempotency_key)
);

CREATE INDEX ix_result_delivery_retry_actor_id ON result_delivery_retry (actor_id);

CREATE INDEX ix_result_delivery_retry_delivery_id ON result_delivery_retry (delivery_id);

CREATE TABLE risk_list (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	code NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	name NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	kind NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	description NVARCHAR(2000) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL,
	revision INTEGER NOT NULL,
	data_revision INTEGER NOT NULL,
	fields NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	match_fields NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	contract_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_by BIGINT NOT NULL,
	updated_by BIGINT NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	updated_at DATETIME2(6) NOT NULL,
	deleted_at DATETIME2(6) NULL,
	CONSTRAINT pk_risk_list PRIMARY KEY (id),
	CONSTRAINT uq_risk_list_tenant_code UNIQUE (tenant_id, code),
	CONSTRAINT uq_risk_list_uid UNIQUE (uid)
);

CREATE INDEX ix_risk_list_created_by ON risk_list (created_by);

CREATE INDEX ix_risk_list_tenant_page ON risk_list (tenant_id, deleted_at, created_at, id);

CREATE INDEX ix_risk_list_updated_by ON risk_list (updated_by);

CREATE TABLE risk_list_entry (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	list_id BIGINT NOT NULL,
	[values] NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	match_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	active_match_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	revision INTEGER NOT NULL,
	reason NVARCHAR(2000) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	source NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL,
	expires_at DATETIME2(6) NULL,
	created_by BIGINT NOT NULL,
	updated_by BIGINT NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	updated_at DATETIME2(6) NOT NULL,
	deleted_at DATETIME2(6) NULL,
	CONSTRAINT pk_risk_list_entry PRIMARY KEY (id),
	CONSTRAINT uq_risk_list_entry_uid UNIQUE (uid)
);

CREATE INDEX ix_risk_list_entry_created_by ON risk_list_entry (created_by);

CREATE INDEX ix_risk_list_entry_list_id ON risk_list_entry (list_id);

CREATE INDEX ix_risk_list_entry_page ON risk_list_entry (tenant_id, list_id, deleted_at, created_at, id);

CREATE INDEX ix_risk_list_entry_updated_by ON risk_list_entry (updated_by);

CREATE UNIQUE INDEX uq_risk_list_entry_active_key ON risk_list_entry (tenant_id, list_id, active_match_digest) WHERE active_match_digest IS NOT NULL;

CREATE TABLE risk_list_revision (
	id BIGINT NOT NULL IDENTITY,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	list_id BIGINT NOT NULL,
	revision INTEGER NOT NULL,
	definition NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_by BIGINT NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_risk_list_revision PRIMARY KEY (id),
	CONSTRAINT uq_risk_list_revision_identity UNIQUE (tenant_id, list_id, revision)
);

CREATE INDEX ix_risk_list_revision_created_by ON risk_list_revision (created_by);

CREATE INDEX ix_risk_list_revision_list_id ON risk_list_revision (list_id);

CREATE TABLE risk_policy_result (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	event_id NVARCHAR(80) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	run_id BINARY(16) NOT NULL,
	policy_id BINARY(16) NULL,
	policy_version INTEGER NULL,
	request_id NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	execution_status NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	payload NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	payload_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	completed_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_risk_policy_result PRIMARY KEY (id),
	CONSTRAINT uq_risk_policy_result_event UNIQUE (tenant_id, event_id),
	CONSTRAINT uq_risk_policy_result_uid UNIQUE (uid)
);

CREATE TABLE role_delegation (
	id BIGINT NOT NULL IDENTITY,
	grantor_role_id BIGINT NOT NULL,
	target_role_id BIGINT NOT NULL,
	CONSTRAINT pk_role_delegation PRIMARY KEY (id),
	CONSTRAINT uniq_role_delegation UNIQUE (grantor_role_id, target_role_id)
);

CREATE INDEX ix_role_delegation_target_role_id ON role_delegation (target_role_id);

CREATE TABLE run (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	client_id BIGINT NOT NULL,
	actor_id BIGINT NOT NULL,
	kind NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	mode NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	scenario NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	request_id NVARCHAR(120) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	business_id NVARCHAR(160) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	request_trace_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	source_kind NVARCHAR(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT 'UNKNOWN',
	source_message_id BIGINT NULL,
	source_run_id BIGINT NULL,
	input_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	policy_id BIGINT NULL,
	policy_version INTEGER NULL,
	rollout_publication_id BIGINT NULL,
	rollout_decision NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	candidate_change_id BIGINT NULL,
	candidate_revision INTEGER NULL,
	bundle_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	delivery_snapshot NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL DEFAULT NULL,
	agent_profile_ref NVARCHAR(33) COLLATE Latin1_General_100_BIN2_UTF8 NULL DEFAULT '!',
	bundle NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	inputs NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	permissions NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	status NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	dispatch_state NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	attempt INTEGER NOT NULL,
	max_attempts INTEGER NOT NULL DEFAULT '3',
	attempt_token NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	lease_until DATETIME2(6) NULL,
	deadline DATETIME2(6) NULL,
	as_of_time DATETIME2(6) NOT NULL,
	next_attempt_at DATETIME2(6) NOT NULL,
	last_dispatch_at DATETIME2(6) NULL,
	result NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	fallback_result NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	trace NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	error NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	pause_payload NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	created_at DATETIME2(6) NOT NULL,
	completed_at DATETIME2(6) NULL,
	CONSTRAINT pk_run PRIMARY KEY (id),
	CONSTRAINT uq_run_tenant_id UNIQUE (tenant_id, client_id, kind, scenario, request_id),
	CONSTRAINT uq_run_uid UNIQUE (uid)
);

CREATE INDEX ix_run_actor_id ON run (actor_id);

CREATE INDEX ix_run_agent_profile ON run (tenant_id, agent_profile_ref, actor_id);

CREATE INDEX ix_run_business_lookup ON run (tenant_id, business_id, kind, scenario, created_at, id);

CREATE INDEX ix_run_client_id ON run (client_id);

CREATE INDEX ix_run_dispatch ON run (kind, status, next_attempt_at, last_dispatch_at);

CREATE INDEX ix_run_kind_status_created ON run (tenant_id, kind, status, created_at, id);

CREATE INDEX ix_run_kind_status_deadline ON run (kind, status, deadline);

CREATE INDEX ix_run_policy_created ON run (tenant_id, policy_id, created_at, id);

CREATE INDEX ix_run_policy_id ON run (policy_id);

CREATE INDEX ix_run_rollout_publication_id ON run (rollout_publication_id);

CREATE INDEX ix_run_status_lease ON run (status, lease_until, kind, id);

CREATE INDEX ix_run_tenant_created ON run (tenant_id, created_at, id);

CREATE TABLE run_access_context (
	run_id BIGINT NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	application_id BIGINT NOT NULL,
	credential_id BIGINT NOT NULL,
	policy_id BIGINT NOT NULL,
	authz_revision INTEGER NOT NULL,
	scopes NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	allowed_output_paths NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	fixed_projection NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	budgets NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	deadline DATETIME2(6) NOT NULL,
	CONSTRAINT pk_run_access_context PRIMARY KEY (run_id)
);

CREATE INDEX ix_run_access_application_policy ON run_access_context (application_id, policy_id, run_id);

CREATE INDEX ix_run_access_context_credential_id ON run_access_context (credential_id);

CREATE INDEX ix_run_access_context_policy_id ON run_access_context (policy_id);

CREATE INDEX ix_run_access_deadline_tenant_app ON run_access_context (deadline, tenant_id, application_id, run_id);

CREATE TABLE run_attempt (
	id BIGINT NOT NULL IDENTITY,
	run_id BIGINT NOT NULL,
	attempt INTEGER NOT NULL,
	token NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	status NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	started_at DATETIME2(6) NOT NULL,
	ended_at DATETIME2(6) NULL,
	environment NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	failure_evidence NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	CONSTRAINT pk_run_attempt PRIMARY KEY (id),
	CONSTRAINT uq_run_attempt_run_id UNIQUE (run_id, attempt)
);

CREATE TABLE run_snapshot (
	id BIGINT NOT NULL IDENTITY,
	run_id BIGINT NOT NULL,
	snapshot_key NVARCHAR(200) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	payload NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	attempt INTEGER NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_run_snapshot PRIMARY KEY (id),
	CONSTRAINT uq_run_snapshot_run_id UNIQUE (run_id, snapshot_key)
);

CREATE INDEX ix_run_snapshot_run_id ON run_snapshot (run_id);

CREATE TABLE schedule (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	creation_key_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	creation_input_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	name NVARCHAR(160) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	definition NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	enabled BIT NOT NULL,
	revision INTEGER NOT NULL,
	service_identity_id BIGINT NOT NULL,
	next_run_at DATETIME2(6) NOT NULL,
	effective_at DATETIME2(6) NOT NULL,
	active_run_id BIGINT NULL,
	scan_cursor NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_schedule PRIMARY KEY (id),
	CONSTRAINT uq_schedule_uid UNIQUE (uid)
);

CREATE INDEX ix_schedule_due ON schedule (enabled, next_run_at);

CREATE INDEX ix_schedule_service_identity_id ON schedule (service_identity_id);

CREATE INDEX ix_schedule_tenant ON schedule (tenant_id, created_at);

CREATE UNIQUE INDEX uq_schedule_creation_key ON schedule (tenant_id, creation_key_digest) WHERE creation_key_digest IS NOT NULL;

CREATE TABLE schedule_trigger (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL,
	schedule_id BIGINT NOT NULL,
	revision INTEGER NOT NULL,
	trigger_key NVARCHAR(160) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	input_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	scheduled_for DATETIME2(6) NULL,
	window_start DATETIME2(6) NOT NULL,
	window_end DATETIME2(6) NOT NULL,
	status NVARCHAR(32) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	run_id BIGINT NULL,
	details NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	CONSTRAINT pk_schedule_trigger PRIMARY KEY (id),
	CONSTRAINT uq_schedule_trigger_key UNIQUE (schedule_id, trigger_key),
	CONSTRAINT uq_schedule_trigger_uid UNIQUE (uid)
);

CREATE INDEX ix_schedule_trigger_run_id ON schedule_trigger (run_id);

CREATE INDEX ix_trigger_history ON schedule_trigger (schedule_id, created_at);

CREATE UNIQUE INDEX uq_schedule_trigger_time ON schedule_trigger (schedule_id, scheduled_for) WHERE scheduled_for IS NOT NULL;

CREATE TABLE tenant_security_policy (
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	revision INTEGER NOT NULL,
	options NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	CONSTRAINT pk_tenant_security_policy PRIMARY KEY (tenant_id)
);

CREATE TABLE workflow_trigger (
	id BIGINT NOT NULL IDENTITY,
	uid BINARY(16) NOT NULL DEFAULT newid(),
	tenant_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	creation_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	creation_input_digest NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	kind NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	name NVARCHAR(160) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	description NVARCHAR(1000) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL DEFAULT '',
	policy_id BIGINT NOT NULL,
	application_id BIGINT NOT NULL,
	enabled BIT NOT NULL DEFAULT 0,
	revision INTEGER NOT NULL DEFAULT 1,
	created_at DATETIME2(6) NOT NULL DEFAULT sysutcdatetime(),
	updated_at DATETIME2(6) NOT NULL DEFAULT sysutcdatetime(),
	CONSTRAINT pk_workflow_trigger PRIMARY KEY (id),
	CONSTRAINT uniq_workflow_trigger_creation_key UNIQUE (creation_key),
	CONSTRAINT uniq_workflow_trigger_uid UNIQUE (uid)
);

CREATE INDEX idx_workflow_trigger_application_id ON workflow_trigger (application_id);

CREATE INDEX idx_workflow_trigger_directory ON workflow_trigger (tenant_id, kind, created_at, id);

CREATE INDEX idx_workflow_trigger_policy_id ON workflow_trigger (policy_id);

CREATE TABLE workflow_trigger_run (
	run_id BIGINT NOT NULL,
	trigger_id BIGINT NOT NULL,
	trigger_revision INTEGER NOT NULL,
	CONSTRAINT pk_workflow_trigger_run PRIMARY KEY (run_id)
);

CREATE INDEX idx_workflow_trigger_run_history ON workflow_trigger_run (trigger_id, run_id);
