"""维护窗口的有界 ORM 数据指纹；只输出摘要，不记录业务正文或连接凭据。

调用方必须先停写。逐表读取不是跨连接全库快照，不能代替停写或备份；
恢复验证按字段名和类型编码，保留二进制、JSON、时间及 Decimal 的区别。
"""

import asyncio
import hashlib
import json
import math
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Final

from pydantic import BaseModel, ConfigDict
from sqlalchemy import MetaData, Table, inspect, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlalchemy.orm import registry

from agent_platform.bootstrap.schema import SchemaError, table_signature


class FingerprintLimits:
    """维护读取预算；超过预算拒绝，不以截断内容生成成功摘要。"""

    BATCH_SIZE: Final = 256
    MAX_TABLES: Final = 128
    MAX_ROWS_PER_TABLE: Final = 2_000_000
    TIMEOUT_SECONDS: Final = 300


class TableFingerprint(BaseModel):
    """无业务正文的结构、物理列序、主键集合及完整内容摘要。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    structure: str
    column_order: tuple[str, ...]
    rows: int
    primary_keys: str
    content: str


class DatabaseFingerprint(BaseModel):
    """按表名索引的全库摘要；相等意味着已检查表的结构和数据完全一致。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    tables: dict[str, TableFingerprint]


def canonical_value(value: object) -> object:
    """生成带类型标记的稳定值，未知类型失败，避免隐式 str 丢失类型边界。"""
    if value is None:
        return ["null"]
    if isinstance(value, bool):
        return ["bool", value]
    if isinstance(value, int):
        return ["int", str(value)]
    if isinstance(value, float):
        if not math.isfinite(value):
            raise SchemaError("指纹不支持非有限浮点值")
        return ["float", value.hex()]
    if isinstance(value, str):
        return ["str", value]
    if isinstance(value, bytes):
        return ["bytes", value.hex()]
    if isinstance(value, Decimal):
        return ["decimal", str(value)]
    if isinstance(value, (datetime, date, time)):
        return [type(value).__name__, value.isoformat()]
    if isinstance(value, timedelta):
        return ["timedelta", value.days, value.seconds, value.microseconds]
    if isinstance(value, list):
        return ["list", [canonical_value(item) for item in value]]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return ["dict", [[key, canonical_value(value[key])] for key in sorted(value)]]
    raise SchemaError("指纹遇到不支持的数据类型")


def digest_bytes(value: object) -> bytes:
    """编码单行或结构；换行只作为完整 JSON 记录的边界。"""
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


async def fingerprint_table(engine: AsyncEngine, table: Table) -> TableFingerprint:
    """通过临时 ORM 映射流式读取；主键保证稳定顺序，未声明主键时拒绝。"""
    if not table.primary_key.columns:
        raise SchemaError(f"表 {table.name} 没有主键，拒绝自动指纹")
    mapping = registry()

    class MaintenanceFingerprintRow:
        """仅当前读取会话使用的反射实体。"""

    mapping.map_imperatively(MaintenanceFingerprintRow, table)
    columns = sorted(table.columns, key=lambda item: item.name)
    primary = list(table.primary_key.columns)
    keys_digest = hashlib.sha256()
    content_digest = hashlib.sha256()
    count = 0
    try:
        async with async_sessionmaker(engine)() as session:
            result = await session.stream(
                select(MaintenanceFingerprintRow, *(column.is_(None) for column in columns))
                .order_by(*primary)
                .execution_options(yield_per=FingerprintLimits.BATCH_SIZE)
            )
            try:
                async for values in result:
                    row = values[0]
                    # JSON null 与 SQL NULL 都反序列化为 None，必须另存 SQL 空值标记。
                    null_flags = values[1:]
                    count += 1
                    if count > FingerprintLimits.MAX_ROWS_PER_TABLE:
                        raise SchemaError(f"表 {table.name} 超出维护行数预算")
                    keys_digest.update(
                        digest_bytes(
                            [canonical_value(getattr(row, column.name)) for column in primary]
                        )
                    )
                    content_digest.update(
                        digest_bytes(
                            [
                                [
                                    column.name,
                                    bool(is_null),
                                    canonical_value(getattr(row, column.name)),
                                ]
                                for column, is_null in zip(columns, null_flags, strict=True)
                            ]
                        )
                    )
            finally:
                await result.close()
    finally:
        mapping.dispose()
    return TableFingerprint(
        structure=hashlib.sha256(digest_bytes(table_signature(table, engine.dialect))).hexdigest(),
        column_order=tuple(column.name for column in table.columns),
        rows=count,
        primary_keys=keys_digest.hexdigest(),
        content=content_digest.hexdigest(),
    )


async def snapshot_database(engine: AsyncEngine) -> DatabaseFingerprint:
    """只读全部表且拒绝视图；整体有 deadline，调用方负责连接池释放及停写。"""
    async with asyncio.timeout(FingerprintLimits.TIMEOUT_SECONDS):
        async with engine.connect() as connection:

            def reflect(sync):
                inspector = inspect(sync)
                if inspector.get_view_names():
                    raise SchemaError("维护指纹不支持含视图的数据库")
                names = inspector.get_table_names()
                if len(names) > FingerprintLimits.MAX_TABLES:
                    raise SchemaError("数据库超出维护表数预算")
                metadata = MetaData()
                metadata.reflect(sync, only=names)
                return metadata

            metadata = await connection.run_sync(reflect)
        tables = {}
        for name, table in sorted(metadata.tables.items()):
            tables[name] = await fingerprint_table(engine, table)
        return DatabaseFingerprint(tables=tables)
