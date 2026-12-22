"""物理模型请求的最小观测账本；与预算同行事务，不保存提示词、输出或秘密。"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, Boolean, Integer, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base
from agent_platform.bootstrap.identifiers import internal_id_type


class ModelRequestOutcome(StrEnum):
    """RESERVED不证明已发送；最终观察状态也不等于供应商计费结论。"""

    RESERVED = "RESERVED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"
    UNKNOWN = "UNKNOWN"


class AgentModelRequestUsage(Base):
    """call_index 来自持久模型计数，恢复继续递增；旧运行不回填。"""

    __tablename__ = "agent_model_request_usage"
    __table_args__ = (
        UniqueConstraint("run_id", "call_index", name="uniq_agent_model_request_call"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "物理模型请求用量",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    run_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "run.id"},
        comment="运行内部键",
    )
    call_index: Mapped[int] = mapped_column(Integer, comment="运行内模型请求序号")
    reserved_tokens: Mapped[int] = mapped_column(BigInteger, comment="本次预留令牌数")
    reported_input_tokens: Mapped[int | None] = mapped_column(
        BigInteger, comment="供应商报告的输入令牌数"
    )
    reported_output_tokens: Mapped[int | None] = mapped_column(
        BigInteger, comment="供应商报告的输出令牌数"
    )
    reported_total_tokens: Mapped[int | None] = mapped_column(
        BigInteger, comment="供应商报告的总令牌数"
    )
    settled: Mapped[bool] = mapped_column(Boolean, default=False, comment="用量预留是否已结算")
    outcome: Mapped[str] = mapped_column(
        String(16), default=ModelRequestOutcome.RESERVED, comment="观测结果状态"
    )
    started_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="开始时间；UTC")
    finished_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="结束时间；UTC")
