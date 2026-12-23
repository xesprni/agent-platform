"""SQL Server SDK 存储表。摘要只用于有界索引，读写时还需校验完整命名空间。"""

from datetime import datetime
from typing import Final

from sqlalchemy import BINARY, Index, Integer, PrimaryKeyConstraint, Unicode
from sqlalchemy.dialects.mssql import DATETIME2, VARBINARY
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

COLLATION: Final = "Latin1_General_100_BIN2_UTF8"


class StateBase(DeclarativeBase):
    """独立于平台逻辑引用，避免 ORM 跨 SDK 生命周期级联删除。"""


class CheckpointKey:
    """一个线程下的可变长度命名空间与检查点。"""

    thread_id: Mapped[str] = mapped_column(Unicode(150, collation=COLLATION), primary_key=True)
    namespace_hash: Mapped[bytes] = mapped_column(BINARY(32), primary_key=True)
    checkpoint_id: Mapped[str] = mapped_column(Unicode(100, collation=COLLATION), primary_key=True)
    namespace: Mapped[str] = mapped_column(Unicode(None, collation=COLLATION))
    encoding: Mapped[str] = mapped_column(Unicode(128))
    content: Mapped[bytes] = mapped_column(VARBINARY(None))


class SavedCheckpoint(CheckpointKey, StateBase):
    """每行是完整的有类型快照，恢复时无须回溯其他快照的 channel blob。"""

    __tablename__ = "lg_checkpoint"
    parent_id: Mapped[str | None] = mapped_column(Unicode(100, collation=COLLATION))
    attributes: Mapped[str] = mapped_column(Unicode(None))


class PendingWrite(CheckpointKey, StateBase):
    """允许图先写 pending writes 后写快照，按任务和写入序号保持幂等。"""

    __tablename__ = "lg_write"
    __table_args__ = (
        PrimaryKeyConstraint(
            "thread_id",
            "namespace_hash",
            "checkpoint_id",
            "task_id",
            "position",
            name="pk_lg_write",
        ),
    )
    task_id: Mapped[str] = mapped_column(Unicode(150, collation=COLLATION), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_path: Mapped[str] = mapped_column(Unicode(None))
    channel: Mapped[str] = mapped_column(Unicode(None))


class MemoryItem(StateBase):
    """命名空间与键的联合身份，保留创建和更新时刻供 SDK 搜索分页。"""

    __tablename__ = "lg_store"
    # 两个索引均支持按时间、摘要同时倒序的反向扫描。
    __table_args__ = (
        Index("ix_lg_store_updated", "updated_at", "identity_hash"),
        Index("ix_lg_store_namespace_updated", "namespace_hash", "updated_at", "identity_hash"),
    )
    namespace_hash: Mapped[bytes] = mapped_column(BINARY(32))
    identity_hash: Mapped[bytes] = mapped_column(BINARY(32), primary_key=True)
    namespace: Mapped[str] = mapped_column(Unicode(None, collation=COLLATION))
    item_key: Mapped[str] = mapped_column(Unicode(None, collation=COLLATION))
    content: Mapped[str] = mapped_column(Unicode(None))
    created_at: Mapped[datetime] = mapped_column(DATETIME2(precision=6))
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(precision=6))
