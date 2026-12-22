"""A11 管理命令和有界查询；不复用运行配置 DTO 重写历史原文。"""

from typing import Final, Literal

from pydantic import Field

from agent_platform.modules.policies.schemas import StrictModel
from agent_platform.modules.runs.models import RunStatus


class CopyAgentCommand(StrictModel):
    """明确来源修订与摘要；复制产生新的未发布、停用 Profile。"""

    source_revision: int = Field(ge=1)
    expected_source_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    name: str = Field(min_length=1, max_length=120)
    visibility: Literal["private", "tenant"] = "private"


class SetAgentEnabledCommand(StrictModel):
    """启停与编辑共用 revision CAS；reason 进入审计，不影响旧运行快照。"""

    expected_revision: int = Field(ge=1)
    enabled: bool
    reason: str = Field(min_length=5, max_length=2000)


class AgentDiffQuery(StrictModel):
    """比较两个明确修订；数组下标保持顺序，不排序归一化。"""

    from_revision: int = Field(ge=1)
    to_revision: int = Field(ge=1)


class AgentRunHistoryQuery(StrictModel):
    """本人 Profile 运行元数据分页，不返回输入/结果/事件正文。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=100)
    status: RunStatus | None = None
    profile_revision: int | None = Field(default=None, ge=1)


class AgentUsageLimits:
    """只限制单页模型请求明细，不限制完整账本摘要的聚合范围。"""

    ATTEMPT_PAGE_SIZE: Final = 100


class AgentUsageQuery(StrictModel):
    """本人运行的请求明细按call_index稳定分页，摘要始终覆盖全部账本。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(
        default=AgentUsageLimits.ATTEMPT_PAGE_SIZE, ge=1, le=AgentUsageLimits.ATTEMPT_PAGE_SIZE
    )


class DeleteAgentCommand(StrictModel):
    """按所见配置修订软删除Profile，不重写历史或释放writer。"""

    expected_revision: int = Field(ge=1)
    reason: str = Field(min_length=5, max_length=2000)


class DeleteAssetCommand(StrictModel):
    """三类资产共享删除CAS，正文修订和凭据保留。"""

    expected_revision: int = Field(ge=1)
    reason: str = Field(min_length=5, max_length=2000)
