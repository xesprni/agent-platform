-- SQL Server v7，仅在会话迁移锁内按 GO 分批执行。旧版聚集主键由引擎自动命名。
IF OBJECT_ID(N'lg_write', N'U') IS NOT NULL
BEGIN
    DECLARE @key sysname = (SELECT name FROM sys.key_constraints WHERE parent_object_id = OBJECT_ID(N'lg_write') AND type = 'PK');
    IF @key IS NOT NULL AND @key <> N'pk_lg_write'
    BEGIN
        DECLARE @drop nvarchar(500) = N'ALTER TABLE lg_write DROP CONSTRAINT ' + QUOTENAME(@key);
        EXEC sys.sp_executesql @drop;
    END;
    IF @key IS NULL OR @key <> N'pk_lg_write'
        ALTER TABLE lg_write ADD CONSTRAINT pk_lg_write PRIMARY KEY CLUSTERED
            (thread_id, namespace_hash, checkpoint_id, task_id, position);
END;
GO
IF OBJECT_ID(N'lg_store', N'U') IS NOT NULL AND COL_LENGTH(N'lg_store', N'namespace_hash') IS NULL
    ALTER TABLE lg_store ADD namespace_hash BINARY(32) NULL;
GO
-- 调用方重复执行本段并逐批提交，返回零后再收紧非空约束。
SET NOCOUNT ON;
DECLARE @changed int = 0;
IF OBJECT_ID(N'lg_store', N'U') IS NOT NULL AND COLUMNPROPERTY(OBJECT_ID(N'lg_store'), N'namespace_hash', 'AllowsNull') = 1
BEGIN
    UPDATE TOP (500) lg_store WITH (ROWLOCK)
        SET namespace_hash = HASHBYTES('SHA2_256', CONVERT(VARCHAR(MAX), namespace COLLATE Latin1_General_100_BIN2_UTF8))
        WHERE namespace_hash IS NULL;
    SET @changed = @@ROWCOUNT;
END;
SET NOCOUNT OFF;
SELECT @changed;
GO
IF OBJECT_ID(N'lg_store', N'U') IS NOT NULL AND COLUMNPROPERTY(OBJECT_ID(N'lg_store'), N'namespace_hash', 'AllowsNull') = 1
    ALTER TABLE lg_store ALTER COLUMN namespace_hash BINARY(32) NOT NULL;
GO
IF OBJECT_ID(N'lg_store', N'U') IS NOT NULL AND NOT EXISTS
    (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'lg_store') AND name = N'ix_lg_store_namespace_updated')
    CREATE INDEX ix_lg_store_namespace_updated ON lg_store (namespace_hash, updated_at, identity_hash);
