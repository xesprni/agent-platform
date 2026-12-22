"""管理厂商接入预设、既有连接归类和租户登记数量。厂商目录不保存凭据。"""

from collections import Counter
from importlib.resources import files
from typing import Final, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.modules.agents.models import AgentAsset, AgentAssetRevision
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JsonObject

ModelWireProtocol = Literal["openai", "openai-compatible", "anthropic"]
CUSTOM: Final = "custom"


class ModelProviderPreset(BaseModel):
    """用于建立连接的公开模板。数量仅统计本租户有效登记，包括已停用连接。"""

    model_config = ConfigDict(extra="forbid", frozen=True, json_schema_serialization_defaults_required=True)
    id: str
    name: str
    provider: ModelWireProtocol
    base_url: str | None
    model_hint: str
    docs_url: str | None
    console_url: str | None
    region_hint: str | None = None
    auth_hint: str = "使用该平台签发的 API Key，通过 Authorization: Bearer 认证。"
    connection_count: int = 0


class ModelProviderList(BaseModel):
    """完整厂商目录，一次读取即可在管理页面选择模板。"""

    items: list[ModelProviderPreset]


def load_presets() -> dict[str, ModelProviderPreset]:
    """从包内静态资源加载经官方文档核对的端点，不向供应商发起网络请求。"""
    source = files(__package__).joinpath("model_provider_presets.json").read_bytes()
    presets = TypeAdapter(list[ModelProviderPreset]).validate_json(source)
    return {item.id: item for item in presets}


PRESETS: Final = load_presets()
ENDPOINTS: Final = {p.base_url: p.id for p in PRESETS.values() if p.base_url} | {
    "https://api.deepseek.com/v1": "deepseek",
    "https://dashscope-intl.aliyuncs.com/compatible-mode/v1": "alibaba",
    "https://dashscope-us.aliyuncs.com/compatible-mode/v1": "alibaba",
    "https://api.moonshot.ai/v1": "moonshot",
    "https://api.minimax.io/v1": "minimax",
}


def inferred_preset(preset_id: object, provider: object, endpoint: object) -> str:
    """旧修订按精确匹配的协议与官方地址推断。未知端点统一归入自定义。"""
    if isinstance(preset_id, str) and preset_id in PRESETS:
        return preset_id
    if isinstance(endpoint, str):
        known = ENDPOINTS.get(endpoint.rstrip("/"))
        if known and (PRESETS[known].provider == "anthropic") == (provider == "anthropic"):
            return known
    return CUSTOM


def public_model_config(config: JsonObject) -> JsonObject:
    """追加可用于显示的厂商归属，保留历史 JSON 和版本摘要。"""
    return {
        **config,
        "preset_id": inferred_preset(
            config.get("preset_id"), config.get("provider"), config.get("base_url")
        ),
    }


def validate_model_preset(config: JsonObject) -> None:
    """显式选择的厂商必须匹配模型协议。原生 Messages 使用含版本的 API 基址。"""
    selected = config.get("preset_id")
    protocol = config.get("provider")
    if selected is not None and (not isinstance(selected, str) or selected not in PRESETS):
        raise DomainError("MODEL_PROVIDER_UNKNOWN", "厂商模板不存在", 422)
    if (
        isinstance(selected, str)
        and selected != CUSTOM
        and ((PRESETS[selected].provider == "anthropic") != (protocol == "anthropic"))
    ):
        raise DomainError("MODEL_PROVIDER_PROTOCOL_MISMATCH", "所选厂商模板与连接协议不符", 422)
    if protocol == "anthropic" and not urlsplit(str(config["base_url"])).path.rstrip("/").endswith(
        "/v1"
    ):
        raise DomainError(
            "MODEL_PROVIDER_ENDPOINT_INVALID", "Anthropic Messages 基址必须以 /v1 结尾", 422
        )


def credential_target(config: JsonObject) -> tuple[object, str, str, int | None]:
    """用与 HTTP 客户端一致的规则规范化目的端；路径变更仍受固定版本端点保护。"""
    try:
        url = httpx.URL(str(config["base_url"]))
        return config.get("provider"), url.scheme, url.host, url.port
    except httpx.InvalidURL as exc:
        raise DomainError("INVALID_ENDPOINT", "模型连接地址不合法", 422) from exc


async def list_model_providers(session: AsyncSession, actor: Actor) -> ModelProviderList:
    """只按当前未删除模型资产的三个公开字段分组，不加载版本正文和凭据。"""
    actor.require(Permission.READ)
    labels = [
        AgentAssetRevision.config[key].as_string() for key in ("preset_id", "provider", "base_url")
    ]
    counts = Counter[str]()
    rows = await session.execute(
        select(*labels, func.count())
        .select_from(AgentAsset)
        .join(
            AgentAssetRevision,
            (AgentAssetRevision.asset_id == AgentAsset.id)
            & (AgentAssetRevision.revision == AgentAsset.revision),
        )
        .where(
            AgentAsset.tenant_id == actor.tenant_id,
            AgentAsset.kind == "model",
            AgentAsset.deleted_at.is_(None),
        )
        .group_by(*labels)
    )
    for preset_id, protocol, endpoint, count in rows:
        counts[inferred_preset(preset_id, protocol, endpoint)] += count
    return ModelProviderList(
        items=[
            preset.model_copy(update={"connection_count": counts[preset.id]})
            for preset in PRESETS.values()
        ]
    )
