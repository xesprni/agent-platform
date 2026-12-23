"""策略入口与已审核不可变版本；active_version 仅在发布事务切换。"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type


class Policy(Base):
    """场景在租户内唯一，所有新运行从此读取当前版本。"""

    __tablename__ = "policy"
    __table_args__ = (
        UniqueConstraint("tenant_id", "scenario"),
        Index("idx_policy_tenant_business_domain", "tenant_id", "business_domain"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "策略入口",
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
    scenario: Mapped[str] = mapped_column(String(120), comment="业务场景标识")
    business_domain: Mapped[str | None] = mapped_column(
        # MySQL 无 INSERT RETURNING，明确发送 NULL，避免响应读取时触发异步隐式刷新。
        String(32).evaluates_none(), server_default=text("NULL"), comment="Workflow 所属业务域"
    )
    description: Mapped[str] = mapped_column(Text, default="", comment="资源说明")
    check_requirements: Mapped[dict[str, Any] | None] = mapped_column(JSON, comment="发布检查要求")
    active_version: Mapped[int | None] = mapped_column(Integer, comment="当前生效版本号")
    rollout_publication_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "publication.id"},
        comment="当前灰度配置的不可变回执键",
    )
    paused: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0", comment="暂停新正式执行；保留当前发布版本"
    )
    lifecycle_revision: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", comment="暂停发布状态控制修订"
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True, comment="软删除时间；UTC；为空表示未删除"
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class PolicyVersion(Base):
    """冻结 bundle、摘要与审批来源；运行不跟随可变草稿。"""

    __tablename__ = "policy_version"
    __table_args__ = (
        UniqueConstraint("policy_id", "version"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "不可变策略版本",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, comment="可信租户命名空间")
    policy_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "policy.id"},
        comment="策略内部键",
    )
    version: Mapped[int] = mapped_column(Integer, comment="不可变版本号")
    bundle: Mapped[dict[str, Any]] = mapped_column(JSON, comment="不可变策略包正文")
    content_digest: Mapped[str] = mapped_column(String(64), comment="规范化内容摘要")
    change_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "policy_change.id"},
        comment="候选内部键",
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
