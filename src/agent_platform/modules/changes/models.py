"""MySQL保存草稿、人工审核与不可变发布事实；历史Git列仅兼容既有记录。"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column, validates

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type


class ChangeOrigin(StrEnum):
    """可信入口提供的候选来源，模型和 HTTP 请求不能自行声明。"""

    HUMAN_UI = "HUMAN_UI"
    AGENT_CHAT = "AGENT_CHAT"
    AGENT_SCHEDULE = "AGENT_SCHEDULE"
    MCP_SERVICE = "MCP_SERVICE"
    API_SERVICE = "API_SERVICE"


class ReviewDecision(StrEnum):
    """人工审核决策，拒绝记录仍作为不可变审计保留。"""

    APPROVE = "APPROVE"
    REJECT = "REJECT"


class ChangeStatus(StrEnum):
    """只有精确内容的检查和审批才允许发布。"""

    DRAFT = "DRAFT"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    PUBLISHED = "PUBLISHED"
    ARCHIVED = "ARCHIVED"


class MirrorStatus(StrEnum):
    """退役镜像的历史状态；新发布不再要求Git导出。"""

    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    FAILED = "FAILED"
    SYNCED = "SYNCED"


class ConfigurationStorage(StrEnum):
    """配置正文、不可变版本和审计统一保存于MySQL。"""

    MYSQL = "mysql"


class Change(Base):
    """可编辑候选；任何修改递增 revision 并撤销原检查/审批。"""

    __tablename__ = "policy_change"
    __table_args__ = (
        Index("ix_change_schema_created", "tenant_id", "schema_version", "created_at", "id"),
        Index("ix_change_policy_schema_created", "tenant_id", "policy_id", "schema_version", "created_at", "id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "受管理候选",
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
    policy_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "policy.id"},
        index=True,
        comment="策略内部键",
    )
    revision: Mapped[int] = mapped_column(Integer, default=1, comment="修订号")
    status: Mapped[str] = mapped_column(String(24), default=ChangeStatus.DRAFT, comment="业务状态")
    origin: Mapped[str] = mapped_column(
        String(24), default=ChangeOrigin.HUMAN_UI, server_default="HUMAN_UI", comment="可信候选来源"
    )
    base_version: Mapped[int | None] = mapped_column(Integer, comment="候选基线版本号")
    schema_version: Mapped[int | None] = mapped_column(Integer, comment="候选固定格式版本；旧未声明为空")

    @validates("bundle")
    def _fixed_version(self, key: str, value: dict[str, Any]) -> dict[str, Any]:
        """按首次正文固定格式。历史缺省保持空，不推断为当前格式。"""
        version = value.get("schema_version")
        fixed = version if type(version) is int else None
        self.schema_version = fixed
        return value

    @validates("schema_version")
    def _immutable_format(self, key: str, version: int | None) -> int | None:
        """已知格式只能随新候选创建，存量投影由停写升级统一回填。"""
        if "schema_version" in self.__dict__ and self.schema_version != version:
            from agent_platform.shared.contracts import DomainError

            raise DomainError("POLICY_CONTRACT_UNSUPPORTED", "既有候选不可切换格式版本", 409)
        return version

    bundle: Mapped[dict[str, Any]] = mapped_column(JSON, comment="可编辑候选策略包")
    content_digest: Mapped[str] = mapped_column(String(64), comment="规范化内容摘要")
    check_report: Mapped[dict[str, Any] | None] = mapped_column(JSON, comment="固定检查报告")
    created_by: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="创建者内部键",
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class Review(Base):
    """由可信人工端点创建的审批，绑定 revision 与 digest。"""

    __tablename__ = "policy_review"
    __table_args__ = (
        UniqueConstraint("change_id", "revision"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "人工审核",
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
    change_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "policy_change.id"},
        comment="候选内部键",
    )
    revision: Mapped[int] = mapped_column(Integer, comment="修订号")
    content_digest: Mapped[str] = mapped_column(String(64), comment="规范化内容摘要")
    base_version: Mapped[int | None] = mapped_column(Integer, comment="候选基线版本号")
    report_digest: Mapped[str | None] = mapped_column(String(64), comment="固定报告摘要")
    decision: Mapped[str] = mapped_column(
        String(16), default=ReviewDecision.APPROVE, server_default="APPROVE", comment="人工审核决策"
    )
    reason: Mapped[str | None] = mapped_column(String(2000), comment="人工操作原因")
    reviewer_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="审核者内部键",
    )
    reviewed_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="审核时间；UTC"
    )


class Publication(Base):
    """MySQL发布幂等结果；镜像列仅保留旧值，不再参与执行或后台同步。"""

    __tablename__ = "publication"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "发布与回退回执",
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
    policy_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "policy.id"},
        comment="策略内部键",
    )
    change_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "policy_change.id"},
        comment="候选内部键",
    )
    version: Mapped[int] = mapped_column(Integer, comment="不可变版本号")
    previous_version: Mapped[int | None] = mapped_column(Integer, comment="操作前生效版本号")
    rollout_action: Mapped[str | None] = mapped_column(String(16), comment="灰度操作类型")
    rollout_bps: Mapped[int | None] = mapped_column(Integer, comment="操作后候选份额，单位为万分之一")
    idempotency_key: Mapped[str] = mapped_column(String(120), comment="请求幂等键")
    request_digest: Mapped[str] = mapped_column(String(64), comment="规范化请求摘要")
    content_digest: Mapped[str] = mapped_column(String(64), comment="规范化内容摘要")
    mirror_status: Mapped[str] = mapped_column(
        String(20),
        default=MirrorStatus.NOT_REQUIRED,
        index=True,
        comment="历史Git镜像状态；不参与新发布",
    )
    mirror_attempted_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True, comment="历史Git镜像尝试时间；UTC"
    )
    commit_sha: Mapped[str | None] = mapped_column(
        String(64), comment="历史Git提交标识；不参与新发布"
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
