SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;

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
