"""节点工具目录适配；授权和业务执行均复用共享内置工具分派器。"""

import json
from typing import TYPE_CHECKING

from pydantic import TypeAdapter, ValidationError

from agent_platform.adapters.agent_runtime.grafana import GrafanaMCPClient
from agent_platform.adapters.policy_llm.skills import FixedSkillReader, SkillReadCommand
from agent_platform.modules.agents.grafana_mcp import GrafanaMCP
from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry
from agent_platform.modules.policies.llm.access import PolicyNodeAccess
from agent_platform.modules.policies.llm.eligibility import PolicyToolEligibility
from agent_platform.modules.policies.llm.runtime_contracts import ModelToolCall
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.shared.contracts import InputRejectedError
from agent_platform.shared.input_validation import InputValidation
from agent_platform.shared.schemas import JsonObject

if TYPE_CHECKING:
    from agent_platform.modules.agents.tools.builtin_dispatcher import BuiltinToolDispatcher


class PolicyToolDispatcher:
    """按固定选择、Skill 及运行接受时的只读 Grafana 授权装配，模型不能增加外部连接。"""

    def __init__(
        self,
        access: PolicyNodeAccess,
        shared: "BuiltinToolDispatcher",
        skills: FixedSkillReader,
        *,
        grafana: GrafanaMCPClient,
    ) -> None:
        self.access, self.shared, self.skills = access, shared, skills
        self.grafana = grafana
        self.grafana_available = False
        self.snapshots = DbSnapshotStore(
            access.database, access.claim, access.settings.payload_max_bytes
        )
        self.names = {BuiltinToolRegistry.require(name).wire_name: name for name in access.config.tools.builtin}

    async def schemas(self) -> list[JsonObject]:
        """目录绑定与发送前校验使用同一注册表，审批工具永不暴露。"""
        result: list[JsonObject] = []
        for wire, name in self.names.items():
            descriptor = PolicyToolEligibility.require(name)
            schema = TypeAdapter(JsonObject).validate_python(descriptor.schema.model_json_schema())
            if name == "database.execute":
                schema = self.shared.database_schema(schema)
            result.append({"type": "function", "function": {"name": wire,
                "description": descriptor.description, "parameters": schema}})
        if self.skills.plan.skills:
            result.append(self.skills.tool_schema())
        self.grafana_available = (
            self.access.config.max_tool_calls > 0 and await self.grafana.available(self.snapshots)
        )
        if self.grafana_available:
            for wire, description in GrafanaMCP.DESCRIPTIONS.items():
                result.append(
                    {
                        "type": "function",
                        "function": {
                            "name": wire,
                            "description": description,
                            "parameters": GrafanaMCP.schema(wire),
                        },
                    }
                )
        return result

    async def execute(self, call: ModelToolCall, call_id: str) -> JsonObject:
        """输入拒绝可作为明确反馈；其余故障保持原类型，不能推断工具未执行。"""
        await self.access.check()
        try:
            payload = TypeAdapter(JsonObject).validate_python(json.loads(call.arguments))
        except (ValueError, ValidationError) as error:
            raise InputRejectedError("LLM_TOOL_ARGUMENTS_INVALID", "工具参数必须为 JSON 对象") from error
        if self.grafana_available and call.name in GrafanaMCP.DESCRIPTIONS:
            # 父节点已持久预留此次工具步骤，重放路径不会进入分派器。
            query = self.grafana.parse(call.name, payload)
            return await self.grafana.execute(query, self.snapshots, self.access.check)
        if call.name == FixedSkillReader.TOOL_NAME and self.skills.plan.skills:
            try:
                command = SkillReadCommand.model_validate(payload)
            except ValidationError as error:
                raise InputValidation.rejected(error, message="Skill 读取参数无效") from None
            return self.skills.read(command)
        name = self.names.get(call.name)
        if name is None:
            raise InputRejectedError("LLM_TOOL_NOT_SELECTED", "模型请求的工具未在本节点选择")
        PolicyToolEligibility.require(name)
        return await self.shared.execute(name, payload, call_id)
