"""LLM 卡片的工具目录；模型和 Skill 沿用已有资产版本接口。"""

from typing import Annotated

from fastapi import APIRouter, Query

from agent_platform.api.dependencies import ActorDep, SettingsDep
from agent_platform.modules.policies.llm.contracts import LlmLimits, PolicyToolCatalog
from agent_platform.modules.policies.llm.eligibility import PolicyToolEligibility

router = APIRouter(prefix="/admin/riskcenter/policy-llm", tags=["策略 LLM"])


@router.get("/tools", response_model=PolicyToolCatalog)
async def tools(
    actor: ActorDep,
    settings: SettingsDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=LlmLimits.CATALOG_MAX_PAGE)] = LlmLimits.CATALOG_PAGE,
) -> PolicyToolCatalog:
    """返回无需审批工具的可用性；强制审批项展示明确原因且不可执行。"""
    catalog = PolicyToolEligibility.catalog(actor, offset=offset, limit=limit)
    catalog.default_mcp = settings.default_mcp_name
    return catalog
