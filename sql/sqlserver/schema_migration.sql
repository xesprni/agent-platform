CREATE TABLE schema_migration (
	version INTEGER NOT NULL,
	name VARCHAR(64) NOT NULL,
	checksum VARCHAR(64) NOT NULL,
	engine VARCHAR(16) NOT NULL,
	executed_at DATETIME2(6) NOT NULL,
	PRIMARY KEY (version)
);
