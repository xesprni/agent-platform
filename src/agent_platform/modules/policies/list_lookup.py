"""策略名单节点的类型投影与固定证据；实时查询不冒充历史特征水位。"""

from typing import Literal, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, JsonValue

from agent_platform.modules.lists.contracts import (
    ListFieldDefinition,
    ListFieldType,
    ListLimits,
    ListMatchResult,
    PolicyListBinding,
)
from agent_platform.shared.contracts import ExecutionContext


class ListLookup(Protocol):
    """Runner 仅持有名单查询能力，不能取得 ORM 实体或修改名单。"""

    async def lookup(
        self,
        binding: PolicyListBinding,
        values: dict[str, JsonValue],
        context: ExecutionContext,
    ) -> ListMatchResult:
        """以可信执行身份查询固定字段契约下的当前成员。"""
        ...


class ListLookupSnapshot(BaseModel):
    """一次实际消费的名单证据；后续名单变更不能覆盖本记录。"""

    model_config = ConfigDict(extra="forbid")
    snapshot_schema_version: Literal[1]
    tenant_id: str
    binding_digest: str
    input_digest: str
    as_of_time: AwareDatetime
    result: ListMatchResult


def field_schema(field: ListFieldDefinition, *, nullable: bool = False) -> dict[str, JsonValue]:
    """将名单标量类型投影为节点边界；未命中时成员信息可以为 null。"""
    kind = "string" if field.type == ListFieldType.DATETIME else field.type.value
    result: dict[str, JsonValue] = {"type": [kind, "null"] if nullable else kind}
    if field.type == ListFieldType.STRING:
        result["maxLength"] = ListLimits.MAX_TEXT_LENGTH
    elif field.type == ListFieldType.INTEGER:
        result["minimum"] = -ListLimits.MAX_SAFE_INTEGER
        result["maximum"] = ListLimits.MAX_SAFE_INTEGER
    elif field.type == ListFieldType.DATETIME:
        result["format"] = "date-time"
    return result


def list_input_schema(binding: PolicyListBinding) -> dict[str, JsonValue]:
    """名单输入必须且只能包含完整匹配键，不允许降为部分匹配。"""
    fields = {field.name: field for field in binding.fields}
    return {
        "type": "object",
        "properties": {name: field_schema(fields[name]) for name in binding.match_fields},
        "required": list(binding.match_fields),
        "additionalProperties": False,
    }


def list_output_schema(binding: PolicyListBinding) -> dict[str, JsonValue]:
    """普通未命中仍是正常结果，信息字段显式可空而非伪造缺失质量。"""
    properties: dict[str, JsonValue] = {
        "matched": {"type": "boolean"},
        "list_id": {"type": "string", "const": binding.list_id},
        "list_kind": {"type": "string", "const": binding.kind.value},
        "revision": {"type": "integer"},
        "data_revision": {"type": "integer"},
        "contract_digest": {"type": "string"},
        "query_digest": {"type": "string"},
        "queried_at": {"type": "string", "format": "date-time"},
        "entry_id": {"type": ["string", "null"]},
        "entry_revision": {"type": ["integer", "null"]},
        "reason": {"type": ["string", "null"]},
        "source": {"type": ["string", "null"]},
        "expires_at": {"type": ["string", "null"], "format": "date-time"},
        "values": {
            "type": "object",
            "properties": {
                field.name: field_schema(field, nullable=True) for field in binding.fields
            },
            "required": [field.name for field in binding.fields],
            "additionalProperties": False,
        },
    }
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
