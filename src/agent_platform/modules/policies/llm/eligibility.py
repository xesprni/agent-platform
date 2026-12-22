"""策略内的工具资格唯一来源；不降低已有工具的人工审批和身份约束。"""

from pydantic import TypeAdapter

from agent_platform.modules.agents.tools.registry import BuiltinToolDescriptor, BuiltinToolRegistry
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.llm.contracts import PolicyToolCatalog, PolicyToolOption
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.schemas import JsonObject


class PolicyToolEligibility:
    """只接受当前目录中无需审批的内置工具；Skill 不能扩充选择。"""

    @staticmethod
    def require(name: str) -> BuiltinToolDescriptor:
        """保存和发送前共用；未知名称及强制审批均明确拒绝。"""
        descriptor = next((item for item in BuiltinToolRegistry.entries() if item.name == name), None)
        if descriptor is None:
            raise InputRejectedError("LLM_TOOL_UNKNOWN", "策略节点引用未登记的内置工具")
        if descriptor.forced_interrupt:
            raise DomainError("LLM_TOOL_APPROVAL_REQUIRED", "策略 LLM 节点不支持需要人工审批的工具", 403)
        return descriptor

    @classmethod
    def catalog(cls, actor: Actor, *, offset: int, limit: int) -> PolicyToolCatalog:
        """只读分页公开目录，权限提示不代替实际执行授权。"""
        actor.require(Permission.READ)
        entries = BuiltinToolRegistry.entries()
        options: list[PolicyToolOption] = []
        for item in entries[offset:offset + limit]:
            has_permissions = set(item.permissions).issubset(actor.permissions)
            reason = "需要人工审批，策略节点不可使用" if item.forced_interrupt else (
                None if has_permissions else "当前身份缺少工具所需权限"
            )
            options.append(PolicyToolOption(name=item.name, description=item.description,
                permissions=[str(permission) for permission in item.permissions], side_effect=item.side_effect,
                available=reason is None, unavailable_reason=reason,
                input_schema=TypeAdapter(JsonObject).validate_python(item.schema.model_json_schema())))
        return PolicyToolCatalog(items=options, total=len(entries), offset=offset, limit=limit)
