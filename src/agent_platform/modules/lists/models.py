"""名单权威 ORM；字段与成员用 JSON 存储，定义历史不可变。"""

from datetime import datetime

from pydantic import JsonValue
from sqlalchemy import JSON, Boolean, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type


class ManagedList(Base):
    """名单行锁串行化修改与 data_revision；元数据修订独立于成员修改。"""

    __tablename__ = "risk_list"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_risk_list_tenant_code"),
        Index("ix_risk_list_tenant_page", "tenant_id", "deleted_at", "created_at", "id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "名单定义",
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
    code: Mapped[str] = mapped_column(String(64), comment="租户内唯一的名单业务编码")
    name: Mapped[str] = mapped_column(String(120), comment="资源显示名称")
    kind: Mapped[str] = mapped_column(String(16), comment="资源或执行类型")
    description: Mapped[str] = mapped_column(String(2000), default="", comment="资源说明")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否允许新使用")
    revision: Mapped[int] = mapped_column(Integer, default=1, comment="修订号")
    data_revision: Mapped[int] = mapped_column(Integer, default=1, comment="名单数据修订号")
    fields: Mapped[list[dict[str, JsonValue]]] = mapped_column(JSON, comment="公开字段定义")
    match_fields: Mapped[list[str]] = mapped_column(JSON, comment="联合匹配字段定义")
    contract_digest: Mapped[str] = mapped_column(String(64), comment="固定契约摘要")
    created_by: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="创建者内部键",
    )
    updated_by: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="更新者内部键",
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="更新时间；UTC"
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="软删除时间；UTC；为空表示未删除"
    )


class ManagedListRevision(Base):
    """精确定义修订与摘要在业务事务中保存，不能用当前定义冒充历史。"""

    __tablename__ = "risk_list_revision"
    __table_args__ = (
        UniqueConstraint("tenant_id", "list_id", "revision", name="uq_risk_list_revision_identity"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "名单定义历史",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户命名空间")
    list_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "risk_list.id"},
        comment="所属名单内部键",
    )
    revision: Mapped[int] = mapped_column(Integer, comment="修订号")
    definition: Mapped[dict[str, JsonValue]] = mapped_column(JSON, comment="固定名单定义")
    created_by: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="创建者内部键",
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class ManagedListEntry(Base):
    """未删除成员占据唯一键；软删除释放占位但保留原键、正文和修订。"""

    __tablename__ = "risk_list_entry"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "list_id", "active_match_digest", name="uq_risk_list_entry_active_key"
        ),
        Index("ix_risk_list_entry_page", "tenant_id", "list_id", "deleted_at", "created_at", "id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "名单成员",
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
    list_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "risk_list.id"},
        comment="所属名单内部键",
    )
    values: Mapped[dict[str, JsonValue]] = mapped_column(JSON, comment="规范化名单成员字段值")
    match_digest: Mapped[str] = mapped_column(String(64), comment="规范化联合键摘要")
    active_match_digest: Mapped[str | None] = mapped_column(
        String(64), comment="活动成员匹配摘要；软删除后为空"
    )
    revision: Mapped[int] = mapped_column(Integer, default=1, comment="修订号")
    reason: Mapped[str] = mapped_column(String(2000), default="", comment="人工操作原因")
    source: Mapped[str] = mapped_column(String(120), default="", comment="固定来源事实")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否允许新使用")
    expires_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="失效时间；UTC")
    created_by: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="创建者内部键",
    )
    updated_by: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="更新者内部键",
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="更新时间；UTC"
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="软删除时间；UTC；为空表示未删除"
    )
