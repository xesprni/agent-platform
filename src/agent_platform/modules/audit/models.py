"""关键状态与审计同事务提交，禁止凭据进入审计 payload。"""

from datetime import datetime
from hashlib import sha256
from typing import Any, Final

from sqlalchemy import JSON, Index, String
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column, validates

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type


class AuditLimits:
    """审计索引列容量与脱敏路径取证上限。"""

    RESOURCE_ID_CHARS: Final = 64
    REJECTION_PATH_CHARS: Final = 160

    @classmethod
    def fits_resource(cls, value: str) -> bool:
        """SQL Server 的 NVARCHAR 容量按 UTF-16 码元计，补充平面字符占两个。"""
        return (
            len(value) <= cls.RESOURCE_ID_CHARS
            and len(value.encode("utf-16-le")) <= cls.RESOURCE_ID_CHARS * 2
        )


class AuditRecord(Base):
    """租户内可追踪的业务动作。"""

    __tablename__ = "audit_record"
    __table_args__ = (
        Index("ix_audit_category_time", "tenant_id", "category", "created_at", "id"),
        Index("ix_audit_category_resource_time", "tenant_id", "category", "resource_id", "created_at", "id"),
        Index("ix_audit_tenant_time", "tenant_id", "created_at"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "业务与安全审计",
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
    actor_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="操作者内部键",
    )
    category: Mapped[str] = mapped_column(
        String(20),
        default="business",
        server_default="business",
        comment="business/security事件类别",
    )
    outcome: Mapped[str] = mapped_column(
        String(20),
        default="success",
        server_default="success",
        comment="success/failure/rejected事件结果",
    )
    trace_id: Mapped[str | None] = mapped_column(String(64), comment="脱敏请求追踪标识")
    application_id: Mapped[str | None] = mapped_column(
        PublicUUID(), comment="外部应用公开UUID；匿名事件可空"
    )
    action: Mapped[str] = mapped_column(String(80), comment="操作类型")
    resource_id: Mapped[str] = mapped_column(
        String(AuditLimits.RESOURCE_ID_CHARS), index=True, comment="多态资源公开标识"
    )

    @validates("resource_id")
    def bound_resource(self, key: str, value: str) -> str:
        """短标识原样保存。超长业务标识用完整摘要区分相同前缀，HTTP 已优先选择路由模板。"""
        if AuditLimits.fits_resource(value):
            return value
        return sha256(value.encode()).hexdigest()

    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, comment="固定业务载荷")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
