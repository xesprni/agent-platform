"""跨领域的严格 JSON 边界；不依赖策略、Agent 或持久化模型。"""

from typing import Final

from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter

JsonObject = dict[str, JsonValue]

# 只共享编译的类型契约，校验结果仍由每次调用独立生成。
JSON_OBJECT_ADAPTER: Final = TypeAdapter(JsonObject)
JSON_OBJECT_LIST_ADAPTER: Final = TypeAdapter(list[JsonObject])
STRING_LIST_ADAPTER: Final = TypeAdapter(list[str])
JSON_VALUE_LIST_ADAPTER: Final = TypeAdapter(list[JsonValue])


class StrictModel(BaseModel):
    """拒绝未知字段，避免预算和授权配置拼错后被静默忽略。"""

    model_config = ConfigDict(extra="forbid")
