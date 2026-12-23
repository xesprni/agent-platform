"""登记连接及不可变配置版本；凭据独立加密且仅服务端解密。"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, ColumnElement, Integer, String, Text, UniqueConstraint, case
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type


class Connection(Base):
    """租户登记的数据来源；停用立即禁止后续新租约。"""

    __tablename__ = "data_connection"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "连接资源与秘密",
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
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, comment="可信租户命名空间")
    name: Mapped[str] = mapped_column(String(160), comment="资源显示名称")
    kind: Mapped[str] = mapped_column(String(16), comment="资源或执行类型")
    active_revision: Mapped[int] = mapped_column(Integer, default=1, comment="当前生效修订号")
    credential_generation: Mapped[int] = mapped_column(Integer, default=1, comment="凭据轮换代次")
    credential_ciphertext: Mapped[str | None] = mapped_column(Text, comment="受控凭据密文")
    deleted_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True, comment="软删除时间；UTC；为空表示未删除"
    )
    credential_revisions: Mapped[list[int] | None] = mapped_column(
        JSON, nullable=True, comment="当前凭据已验证的修订号；空值表示历史未记录"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否允许新使用")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )

    @classmethod
    def credential_configured(cls) -> ColumnElement[bool]:
        """目录仅返回凭据存在标记。SQL Server 不能直接投影 IS NOT NULL 谓词。"""
        return case((cls.credential_ciphertext.is_not(None), True), else_=False)


class ConnectionRevision(Base):
    """不含秘密的固定连接快照；旧版本随运行保留。"""

    __tablename__ = "connection_revision"
    __table_args__ = (
        UniqueConstraint("connection_id", "revision"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "公开连接修订",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, comment="可信租户命名空间")
    connection_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "data_connection.id"},
        comment="连接内部键",
    )
    revision: Mapped[int] = mapped_column(Integer, comment="修订号")
    config: Mapped[dict[str, Any]] = mapped_column(JSON, comment="不含秘密的固定配置正文")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
