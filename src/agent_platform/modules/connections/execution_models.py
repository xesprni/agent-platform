"""外部命令发送前的持久身份；观察事实不与外部数据库承诺原子事务。"""

from datetime import datetime

from sqlalchemy import JSON, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.connections.execution_schemas import (
    ExecutionReceiptStatus as ExecutionReceiptStatus,
)
from agent_platform.modules.policies.schemas import JsonObject


class DatabaseExecutionReceipt(Base):
    """按租户、运行与调用唯一；SQL/参数只保存摘要，秘密从不进入回执。"""

    __tablename__ = "database_execution_receipt"
    __table_args__ = (
        UniqueConstraint("tenant_id", "run_id", "tool_call_id"),
        Index("ix_database_execution_effect", "tenant_id", "run_id", "effect_digest", "status"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "外部数据库命令回执",
        },
    )

    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    uid: Mapped[str] = mapped_column(
        PublicUUID(),
        unique=True,
        nullable=False,
        default=new_id,
        comment="稳定公开资源UUID；不作为内部关联键",
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户命名空间")
    actor_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="操作者内部键",
    )
    run_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "run.id"},
        index=True,
        comment="运行内部键",
    )
    tool_call_id: Mapped[str] = mapped_column(String(160), comment="运行内工具调用标识")
    input_digest: Mapped[str] = mapped_column(String(64), comment="输入内容摘要")
    effect_digest: Mapped[str] = mapped_column(String(64), comment="外部副作用摘要")
    attempt: Mapped[int] = mapped_column(Integer, comment="执行尝试序号")
    attempt_token: Mapped[str] = mapped_column(String(64), comment="当前尝试隔离令牌")
    connection_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "data_connection.id"},
        comment="连接内部键",
    )
    connection_revision: Mapped[int] = mapped_column(Integer, comment="固定连接修订号")
    status: Mapped[str] = mapped_column(
        String(24), default=ExecutionReceiptStatus.PENDING, comment="业务状态"
    )
    result: Mapped[JsonObject | None] = mapped_column(JSON, nullable=True, comment="固定结果正文")
    error_code: Mapped[str | None] = mapped_column(String(64), comment="机器错误码")
    source_error_code: Mapped[int | None] = mapped_column(Integer, comment="外部来源错误码")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
    observed_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="事实观测时间；UTC"
    )
