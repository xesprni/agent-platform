"""同库结果表 ORM；与全部项目模型共用结构入口，保留不可变投递事件。"""

from datetime import datetime

from sqlalchemy import JSON, Integer, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.policies.schemas import JsonObject


class PolicyResult(Base):
    """一个逻辑结果事件只有一个不可变正文；相同标识不同摘要拒绝覆盖。"""

    __tablename__ = "risk_policy_result"
    __table_args__ = (
        UniqueConstraint("tenant_id", "event_id", name="uq_risk_policy_result_event"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "策略结果记录",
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
    event_id: Mapped[str] = mapped_column(String(80), comment="稳定外部事件标识")
    run_id: Mapped[str] = mapped_column(PublicUUID(), comment="运行公开UUID；保留事件证据引用")
    policy_id: Mapped[str | None] = mapped_column(
        PublicUUID(), comment="策略公开UUID；保留事件证据引用"
    )
    policy_version: Mapped[int | None] = mapped_column(Integer, comment="固定策略版本号")
    request_id: Mapped[str] = mapped_column(String(120), comment="请求幂等标识；不等同业务编号")
    execution_status: Mapped[str] = mapped_column(String(24), comment="执行状态")
    payload: Mapped[JsonObject] = mapped_column(JSON, comment="固定业务载荷")
    payload_digest: Mapped[str] = mapped_column(String(64), comment="载荷内容摘要")
    completed_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="完成时间；UTC")
