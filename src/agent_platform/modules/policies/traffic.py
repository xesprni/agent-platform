"""策略灰度契约。稳定分桶只依赖本轮不可变的版本、租户、策略与业务主体。"""

from enum import StrEnum
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent_platform.shared.json import digest


class TrafficLimits:
    """百分比以整数基点传输，调整比例不能隐式完成或终止发布。"""

    TOTAL_BPS: Final = 10_000
    ALGORITHM: Final = "subject-sha256-v1"


RolloutShare = Annotated[int, Field(strict=True, gt=0, lt=TrafficLimits.TOTAL_BPS)]


class RolloutAction(StrEnum):
    """发布事实中的灰度操作。"""

    START = "start"
    ADJUST = "adjust"
    STOP = "stop"
    PROMOTE = "promote"


class StartRolloutCommand(BaseModel):
    """仅为所见已批准修订创建灰度版本，首次上线须已有稳定基线。"""

    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    basis_points: RolloutShare
    idempotency_key: str = Field(min_length=1, max_length=120)


class UpdateRolloutCommand(BaseModel):
    """使用不可变回执的公开 UUID 做 CAS，重传保留原命令和幂等键。"""

    model_config = ConfigDict(extra="forbid")
    expected_revision_id: str = Field(min_length=1, max_length=36)
    action: Literal[RolloutAction.ADJUST, RolloutAction.STOP, RolloutAction.PROMOTE]
    basis_points: RolloutShare | None = None
    reason: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    idempotency_key: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def check_share(self) -> "UpdateRolloutCommand":
        """只有调整动作接收比例，防止将填错的终止动作解释为调量。"""
        if (self.action == RolloutAction.ADJUST) != (self.basis_points is not None):
            raise ValueError("调整流量须提供比例，停止和全量发布由动作决定比例")
        return self

    @property
    def target_share(self) -> int:
        """归一化为该操作完成后的候选基点数，晋级和停止分别固定在两端。"""
        if self.basis_points is not None:
            return self.basis_points
        return TrafficLimits.TOTAL_BPS if self.action == RolloutAction.PROMOTE else 0


class RolloutDecision(BaseModel):
    """首次受理写入的灰度证据；历史查询直接读取该快照。"""

    revision_id: str
    stable_version: int
    candidate_version: int
    basis_points: RolloutShare
    bucket: int = Field(ge=0, lt=TrafficLimits.TOTAL_BPS)

    @property
    def selected_version(self) -> int:
        """桶落在左闭右开区间 [0, basis_points) 时执行灰度版本。"""
        return self.candidate_version if self.bucket < self.basis_points else self.stable_version


def subject_bucket(tenant_id: str, policy_uid: str, version: int, subject_id: str) -> int:
    """按规范 JSON 数组的 SHA-256 高 64 位取模，同一轮调量只移动边界。"""
    fingerprint = digest([TrafficLimits.ALGORITHM, tenant_id, policy_uid, version, subject_id])
    return int(fingerprint[:16], 16) % TrafficLimits.TOTAL_BPS


class TrafficCounts(BaseModel):
    """按唯一已受理运行计数，失败及超时均取持久终态。"""

    accepted: int = 0
    failed: int = 0
    timed_out: int = 0


class RolloutOverview(BaseModel):
    """最近一轮灰度的权威状态与两个版本在该轮累计受理的运行。"""

    revision_id: str
    action: RolloutAction
    stable_version: int
    candidate_version: int
    basis_points: int
    stable: TrafficCounts
    candidate: TrafficCounts
