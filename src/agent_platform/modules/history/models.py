"""不可变的确定性历史报告；不存原始数据，仅保存统计与固定证据引用。"""

from datetime import datetime

from sqlalchemy import JSON, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.policies.schemas import JsonObject


class HistoryAnalysisReport(Base):
    """创建后只读；身份+请求键幂等，父Agent与计划读取采用独立授权路径。"""

    __tablename__ = "history_analysis_report"
    __table_args__ = (
        UniqueConstraint("tenant_id", "actor_id", "request_key"),
        Index("ix_history_report_parent", "tenant_id", "parent_run_id", "created_at", "id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "历史分析报告",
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
    request_key: Mapped[str] = mapped_column(String(120), comment="请求幂等键")
    input_digest: Mapped[str] = mapped_column(String(64), comment="输入内容摘要")
    parent_run_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "run.id"},
        comment="父运行内部键",
    )
    policy_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "policy.id"},
        comment="策略内部键",
    )
    candidate_change_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "policy_change.id"},
        comment="候选内部键；由应用维护",
    )
    candidate_revision: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="候选固定修订号"
    )
    candidate_digest: Mapped[str | None] = mapped_column(String(64), comment="候选固定内容摘要")
    report_digest: Mapped[str] = mapped_column(String(64), comment="固定报告摘要")
    statistics: Mapped[JsonObject] = mapped_column(JSON, comment="固定脱敏统计")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
