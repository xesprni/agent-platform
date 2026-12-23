CREATE TABLE lg_checkpoint (
	parent_id NVARCHAR(100) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
	attributes NVARCHAR(max) NOT NULL,
	thread_id NVARCHAR(150) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	namespace_hash BINARY(32) NOT NULL,
	checkpoint_id NVARCHAR(100) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	namespace NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	encoding NVARCHAR(128) NOT NULL,
	content VARBINARY(max) NOT NULL,
	PRIMARY KEY (thread_id, namespace_hash, checkpoint_id)
);

CREATE TABLE lg_store (
	namespace_hash BINARY(32) NOT NULL,
	identity_hash BINARY(32) NOT NULL,
	namespace NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	item_key NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	content NVARCHAR(max) NOT NULL,
	created_at DATETIME2(6) NOT NULL,
	updated_at DATETIME2(6) NOT NULL,
	PRIMARY KEY (identity_hash)
);

CREATE INDEX ix_lg_store_namespace_updated ON lg_store (namespace_hash, updated_at, identity_hash);

CREATE INDEX ix_lg_store_updated ON lg_store (updated_at, identity_hash);

CREATE TABLE lg_write (
	task_id NVARCHAR(150) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	position INTEGER NOT NULL,
	task_path NVARCHAR(max) NOT NULL,
	channel NVARCHAR(max) NOT NULL,
	thread_id NVARCHAR(150) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	namespace_hash BINARY(32) NOT NULL,
	checkpoint_id NVARCHAR(100) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	namespace NVARCHAR(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
	encoding NVARCHAR(128) NOT NULL,
	content VARBINARY(max) NOT NULL,
	CONSTRAINT pk_lg_write PRIMARY KEY (thread_id, namespace_hash, checkpoint_id, task_id, position)
);
