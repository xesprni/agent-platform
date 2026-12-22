"""工具选择与资源范围：供Agent和策略节点复用，不承载可信身份。"""
from typing import Final, Literal

from pydantic import Field, model_validator

from agent_platform.modules.connections.tool_bindings import DatabaseExecutionBinding, DorisBinding
from agent_platform.modules.lists.contracts import ListLimits
from agent_platform.shared.schemas import StrictModel


class ListResourceScope(StrictModel):
    """名单范围由固定 Profile 授予；空选不授权，tenant 仅指当前可信租户。"""

    mode: Literal["selected", "tenant"] = "selected"
    list_ids: list[str] = Field(default_factory=list, max_length=ListLimits.MAX_PROFILE_LISTS)

    @model_validator(mode="after")
    def validate_scope(self) -> "ListResourceScope":
        """拒绝含糊范围和重复标识，不能用模型传入的租户或通配符扩权。"""
        if len(set(self.list_ids)) != len(self.list_ids) or any(
            not identifier.strip() or len(identifier) > 36 for identifier in self.list_ids
        ):
            raise ValueError("名单标识不得为空、重复或超过36个字符")
        if self.mode == "tenant" and self.list_ids:
            raise ValueError("当前租户名单范围不同时指定名单标识")
        return self

    def permits(self, list_id: str) -> bool:
        """仅判断固定范围；调用方仍须验证实时身份和对象租户。"""
        return self.mode == "tenant" or list_id in self.list_ids


class SkillManagementLimits:
    """Skill 管理选择与分页上限；不改变运行 Skill 绑定数量。"""

    MAX_SELECTED: Final = 100
    PAGE_DEFAULT: Final = 25
    PAGE_MAX: Final = 100


class SkillResourceScope(StrictModel):
    """固定管理范围独立于运行技能绑定；缺省空选不授予维护能力。"""

    mode: Literal["selected", "tenant"] = "selected"
    skill_ids: list[str] = Field(default_factory=list, max_length=SkillManagementLimits.MAX_SELECTED)

    @model_validator(mode="after")
    def validate_scope(self) -> "SkillResourceScope":
        """禁止重复/空标识与含糊的租户加指定列表组合。"""
        if len(set(self.skill_ids)) != len(self.skill_ids) or any(
            not identifier.strip() or len(identifier) > 36 for identifier in self.skill_ids
        ):
            raise ValueError("Skill 标识不得为空、重复或超过36个字符")
        if self.mode == "tenant" and self.skill_ids:
            raise ValueError("当前租户 Skill 管理范围不同时指定 Skill 标识")
        return self

    def permits(self, skill_id: str) -> bool:
        """只校验固定范围，实际租户及当前身份仍由工具服务校验。"""
        return self.mode == "tenant" or skill_id in self.skill_ids

    def intersect(self, other: "SkillResourceScope") -> "SkillResourceScope":
        """调用侧只能收紧固定配置，交集用于结果与回执摘要。"""
        if self.mode == "tenant":
            return other.model_copy(deep=True)
        return SkillResourceScope(skill_ids=[value for value in self.skill_ids if other.permits(value)])


class ResourcePermissions(StrictModel):
    """维护默认仅所选策略；tenant维护不扩大policy_ids授权的历史读取。"""

    policy_scope: Literal["selected", "tenant"] = "selected"
    policy_ids: list[str] = Field(default_factory=list, max_length=100)
    connection_ids: list[str] = Field(default_factory=list, max_length=100)
    list_scope: ListResourceScope = Field(default_factory=ListResourceScope)
    skill_scope: SkillResourceScope = Field(default_factory=SkillResourceScope)


class ToolBindingLimits:
    """共用工具选择和连接绑定的固定容量。"""

    MAX_BUILTINS: Final = 64
    MAX_CONNECTIONS: Final = 10


class ToolBindings(StrictModel):
    """固定内置工具和外部数据库绑定；不包含MCP或会话信息。"""

    builtin: list[str] = Field(default_factory=list, max_length=ToolBindingLimits.MAX_BUILTINS)
    doris_connections: list[DorisBinding] = Field(default_factory=list, max_length=ToolBindingLimits.MAX_CONNECTIONS)
    database_connections: list[DatabaseExecutionBinding] = Field(default_factory=list, max_length=ToolBindingLimits.MAX_CONNECTIONS)


class ToolConfiguration(StrictModel):
    """单次工具执行使用的最小固定授权投影，不是Agent配置。"""

    tools: ToolBindings = Field(default_factory=ToolBindings)
    permissions: ResourcePermissions = Field(default_factory=ResourcePermissions)
