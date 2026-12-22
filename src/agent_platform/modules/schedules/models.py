"""计划、逻辑触发和扫描游标都由 MySQL 权威保存，Beat 本地文件可重建。"""

from datetime import datetime

from sqlalchemy import JSON, Boolean, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.policies.schemas import JsonObject


class Schedule(Base):
    """调度修改、触发和游标推进都先锁定本行，revision 用于编辑 CAS。"""

    __tablename__ = "schedule"
    __table_args__ = (
        UniqueConstraint("tenant_id", "creation_key_digest", name="uq_schedule_creation_key"),
        Index("ix_schedule_due", "enabled", "next_run_at"),
        Index("ix_schedule_tenant", "tenant_id", "created_at"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "计划定义及游标",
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
    creation_key_digest: Mapped[str | None] = mapped_column(
        String(64), comment="创建者及幂等键摘要；未提供键的请求为空"
    )
    creation_input_digest: Mapped[str | None] = mapped_column(
        String(64), comment="幂等创建时的原始定义摘要；后续编辑不改变"
    )
    name: Mapped[str] = mapped_column(String(160), comment="资源显示名称")
    definition: Mapped[JsonObject] = mapped_column(JSON, comment="计划定义与业务预算")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否允许新使用")
    revision: Mapped[int] = mapped_column(Integer, default=1, comment="修订号")
    service_identity_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="后台服务身份内部键",
    )
    next_run_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="下次计划时间；UTC")
    effective_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="当前计划开始生效时间；UTC")
    active_run_id: Mapped[int | None] = mapped_column(
        internal_id_type(), comment="当前占用运行内部键；由应用维护"
    )
    scan_cursor: Mapped[JsonObject | None] = mapped_column(JSON, comment="已提交的扫描续作游标")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class ScheduleTrigger(Base):
    """定时键必须有 scheduled_for；手动键独立且不使用 NULL 唯一性作去重。"""

    __tablename__ = "schedule_trigger"
    __table_args__ = (
        UniqueConstraint("schedule_id", "trigger_key", name="uq_schedule_trigger_key"),
        UniqueConstraint("schedule_id", "scheduled_for", name="uq_schedule_trigger_time"),
        Index("ix_trigger_history", "schedule_id", "created_at"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "逻辑触发事实",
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
    schedule_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "schedule.id"},
        comment="计划内部键",
    )
    revision: Mapped[int] = mapped_column(Integer, comment="修订号")
    trigger_key: Mapped[str] = mapped_column(String(160), comment="计划触发幂等键")
    input_digest: Mapped[str] = mapped_column(String(64), comment="输入内容摘要")
    scheduled_for: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="计划触发时间；UTC"
    )
    window_start: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="扫描窗口开始时间；UTC")
    window_end: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="扫描窗口结束时间；UTC")
    status: Mapped[str] = mapped_column(String(32), comment="业务状态")
    run_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "run.id"},
        comment="运行内部键",
    )
    details: Mapped[JsonObject] = mapped_column(JSON, default=dict, comment="脱敏详细事实")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
