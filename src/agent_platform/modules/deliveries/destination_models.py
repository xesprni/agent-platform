"""独立投递目标与不可变配置版本；凭据只由内部连接加密存储。"""

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.policies.schemas import JsonObject


class DeliveryDestination(Base):
    __tablename__ = "delivery_destination"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uniq_delivery_destination_tenant_name"),
        UniqueConstraint("uid", name="uniq_delivery_destination_uid"),
        Index("idx_delivery_destination_directory", "tenant_id", "kind", "enabled", "id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "独立投递目标",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    uid: Mapped[str] = mapped_column(
        PublicUUID(),
        default=new_id,
        server_default=text("(UUID_TO_BIN(UUID()))"),
        comment="稳定公开资源UUID",
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户命名空间")
    name: Mapped[str] = mapped_column(String(160), comment="目标名称")
    description: Mapped[str] = mapped_column(
        String(2000), default="", server_default=text("''"), comment="目标说明"
    )
    kind: Mapped[str] = mapped_column(String(16), comment="投递协议类型")
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("1"), comment="是否允许新运行投递"
    )
    revision: Mapped[int] = mapped_column(
        Integer, default=1, server_default=text("1"), comment="并发控制修订"
    )
    active_version: Mapped[int] = mapped_column(
        Integer, default=1, server_default=text("1"), comment="当前配置版本"
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6),
        nullable=True,
        server_default=text("NULL"),
        comment="软删除时间；UTC",
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6),
        default=utcnow,
        server_default=text("CURRENT_TIMESTAMP(6)"),
        comment="创建时间；UTC",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6),
        default=utcnow,
        server_default=text("CURRENT_TIMESTAMP(6)"),
        comment="修改时间；UTC",
    )


class DeliveryDestinationVersion(Base):
    __tablename__ = "delivery_destination_version"
    __table_args__ = (
        UniqueConstraint(
            "destination_id", "version", name="uniq_delivery_destination_version_destination"
        ),
        Index("idx_delivery_destination_version_connection", "tenant_id", "connection_id"),
        Index("idx_delivery_destination_version_connection_id", "connection_id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "投递目标不可变配置版本",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户命名空间")
    destination_id: Mapped[int] = mapped_column(
        internal_id_type(), info={"reference": "delivery_destination.id"}, comment="投递目标内部键"
    )
    version: Mapped[int] = mapped_column(Integer, comment="配置版本")
    connection_id: Mapped[int] = mapped_column(
        internal_id_type(), info={"reference": "data_connection.id"}, comment="专属加密连接内部键"
    )
    # 平台禁止 JSON NOT NULL，检查约束保持 ORM 的非空业务不变量。
    config: Mapped[JsonObject] = mapped_column(
        JSON,
        nullable=True,
        comment="公开协议配置；不含认证正文",
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6),
        default=utcnow,
        server_default=text("CURRENT_TIMESTAMP(6)"),
        comment="创建时间；UTC",
    )
