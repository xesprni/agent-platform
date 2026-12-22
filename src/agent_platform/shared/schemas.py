"""跨领域的严格 JSON 边界；不依赖策略、Agent 或持久化模型。"""

from pydantic import BaseModel, ConfigDict, JsonValue

JsonObject = dict[str, JsonValue]


class StrictModel(BaseModel):
    """拒绝未知字段，避免预算和授权配置拼错后被静默忽略。"""

    model_config = ConfigDict(extra="forbid")
