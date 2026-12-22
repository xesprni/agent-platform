"""内置工具单一分派：Agent与策略LLM共享业务网关，不负责模型循环。"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Final

from pydantic import BaseModel, TypeAdapter, ValidationError

from agent_platform.adapters.connectors.sql import DorisConnector
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.modules.agents.tools.connections import AgentConnectionGateway
from agent_platform.modules.agents.tools.database_receipts import AgentDatabaseReceiptGateway
from agent_platform.modules.agents.tools.execution_access import (
    AgentToolAccess,
    ToolExecutionAccess,
)
from agent_platform.modules.agents.tools.history import AgentHistoryGateway
from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry
from agent_platform.modules.agents.tools.rules import RuleToolGateway
from agent_platform.modules.agents.tools.skills import AgentSkillGateway
from agent_platform.modules.connections.data_query import DataQueryService
from agent_platform.modules.connections.doris_authorization import (
    DatabaseAccountAuthorizer,
    DorisAuthorizer,
)
from agent_platform.modules.connections.doris_schemas import (
    DatabaseToolContext,
    DescribeDorisTableQuery,
    DorisQueryCommand,
    DorisToolContext,
    DorisToolNames,
    ListDorisTablesQuery,
)
from agent_platform.modules.connections.execution import SqlExecutionService
from agent_platform.modules.connections.execution_schemas import SqlExecutionCommand
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.input_validation import InputValidation
from agent_platform.shared.schemas import JsonObject

if TYPE_CHECKING:
    from agent_platform.bootstrap.runtime import Runtime

def _validated_arguments[ToolArguments: BaseModel](schema: type[ToolArguments], payload: JsonObject) -> ToolArguments:
    """仅输入边界标记可修复校验；执行/回执之后的内部ValidationError必须继续抛出。"""
    try:
        return schema.model_validate(payload)
    except ValidationError as error:
        raise InputValidation.rejected(error, message="工具参数不符合协议，请检查必填项及字段类型") from None


class BuiltinToolDispatcher:
    """仅路由既有内置能力；调用方先校验选择/审批/预算，领域网关复验身份。"""

    MAX_CALL_ID_CHARS: Final = 160

    def __init__(self, database: Database, settings: Settings, runtime: Runtime,
                 claim: RunClaim, *, config: ToolConfiguration,
                 access: ToolExecutionAccess | None = None) -> None:
        self.claim = claim
        self.config = config.model_copy(deep=True)
        self.access = access or AgentToolAccess(database)
        self.rules = RuleToolGateway(
            database, settings, runtime.policy_runner, metrics=runtime.metrics, access=self.access
        )
        self.doris = DataQueryService(
            DorisAuthorizer(database, settings),
            DorisConnector(runtime.pools),
            DbSnapshotStore(database, claim),
            settings.secret_key.get_secret_value(),
        )
        self.history = AgentHistoryGateway(database, settings, metrics=runtime.metrics, access=self.access)
        self.skills = AgentSkillGateway(database, settings, access=self.access)
        self.connections = AgentConnectionGateway(database, settings, access=self.access)
        self.database_receipts = AgentDatabaseReceiptGateway(database, settings, access=self.access)
        self.database_execution = SqlExecutionService(
            database, DatabaseAccountAuthorizer(database, settings), runtime.connectors
        )

    async def execute(self, name: str, payload: JsonObject, call_id: str) -> JsonObject:
        """输入校验只在发送前转换；内部校验/未知结果原样交给受管调用边界。"""
        if name not in self.config.tools.builtin:
            raise DomainError("TOOL_NOT_ALLOWED", "当前固定配置未选择此工具", 403)
        if not call_id or len(call_id) > self.MAX_CALL_ID_CHARS:
            raise DomainError("INVALID_TOOL_CALL_ID", "工具调用标识缺失或过长")
        descriptor = BuiltinToolRegistry.require(name)
        if descriptor.family == "skills":
            return await self.skills.run(name, payload, call_id, self.claim, self.config)
        if descriptor.family == "history":
            return await self.history.run(name, payload, call_id, self.claim, self.config)
        if descriptor.family in {"rules", "data_operations"}:
            return await self.rules.run(
                name, payload, call_id, self.claim, self.config
            )
        if descriptor.family == "connections":
            return await self.connections.run(name, payload, call_id, self.claim, self.config)
        if descriptor.family == "database_receipts":
            return await self.database_receipts.run(name, payload, call_id, self.claim, self.config)
        if descriptor.family == "database":
            account_context = DatabaseToolContext(
                execution=(replace(self.claim.context, workload="agent.analysis")
                    if self.access.uses_agent_context else self.claim.context),
                tool_call_id=call_id,
                bindings=tuple(self.config.tools.database_connections),
            )
            result = await self.database_execution.execute(
                _validated_arguments(SqlExecutionCommand, payload), account_context
            )
            return result.model_dump(mode="json")
        if descriptor.family != "doris":
            raise DomainError("AGENT_TOOL_DENIED", "未装配此工具家族", 403)
        context = DorisToolContext(
            execution=(replace(self.claim.context, workload="agent.analysis")
                    if self.access.uses_agent_context else self.claim.context),
            tool_call_id=call_id,
            bindings=tuple(self.config.tools.doris_connections),
        )
        if name == DorisToolNames.LIST_TABLES:
            return await self.doris.list_tables(
                _validated_arguments(ListDorisTablesQuery, payload), context
            )
        if name == DorisToolNames.DESCRIBE_TABLE:
            return await self.doris.describe_table(
                _validated_arguments(DescribeDorisTableQuery, payload), context
            )
        return await self.doris.query(_validated_arguments(DorisQueryCommand, payload), context)

    def database_schema(self, schema: JsonObject) -> JsonObject:
        """向模型公开本轮固定绑定的ID，不读取最新草稿或暴露连接配置。

        枚举负责发现可用连接；执行仍由账号授权器逐次校验实时权限。即使只有
        一个绑定也不提供默认值或替换错误ID，避免模型指向另一数据库时误执行。
        """
        properties = TypeAdapter(JsonObject).validate_python(schema["properties"])
        connection = TypeAdapter(JsonObject).validate_python(properties["connection_id"])
        bindings = self.config.tools.database_connections
        connection_ids = sorted({binding.connection_id for binding in bindings})
        revisions = "；".join(
            f"{binding.connection_id}（固定修订 r{binding.revision}）" for binding in bindings
        )
        return TypeAdapter(JsonObject).validate_python({
            **schema,
            "properties": {
                **properties,
                "connection_id": {
                    **connection,
                    "enum": connection_ids,
                    "description": (
                        "必须原样选择枚举中的已绑定连接ID；不能填写连接名称、数据库名或地址。"
                        f"本次运行可用连接：{revisions or '无'}。"
                    ),
                },
            },
        })

