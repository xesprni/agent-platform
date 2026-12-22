"""Agent数据库执行回执只读工具：只核验当前run事实，绝不重新执行SQL。"""

from typing import Final

from pydantic import BaseModel, Field

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.modules.agents.tools.execution_access import (
    ToolExecutionAccess,
)
from agent_platform.modules.agents.tools.read_access import ManagedReadToolAccess
from agent_platform.modules.connections.execution_reader import (
    DatabaseExecutionReceiptReader,
    ExecutionReceiptReadScope,
)
from agent_platform.modules.connections.execution_schemas import (
    DatabaseExecutionReceiptPage,
    DatabaseExecutionReceiptView,
    ExecutionLimits,
    GetDatabaseExecutionReceiptQuery,
    ListDatabaseExecutionReceiptsQuery,
)
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.contracts import DomainError, ToolFeedbackError


class DatabaseReceiptToolNames:
    """稳定工具名，SDK wire由统一注册表生成。"""

    LIST: Final = "database.receipts.list"
    GET: Final = "database.receipts.get"


class ListExecutionReceiptsInput(StrictModel):
    """run_id来自可信父run，模型只控制有界分页。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=ExecutionLimits.RECEIPT_DEFAULT_PAGE, ge=1,
                       le=ExecutionLimits.RECEIPT_MAX_PAGE)


DATABASE_RECEIPT_TOOL_SCHEMAS: dict[str, type[BaseModel]] = {
    DatabaseReceiptToolNames.LIST: ListExecutionReceiptsInput,
    DatabaseReceiptToolNames.GET: GetDatabaseExecutionReceiptQuery,
}
DATABASE_RECEIPT_TOOL_DESCRIPTIONS = {
    DatabaseReceiptToolNames.LIST: "分页查看当前运行自己的数据库执行回执；只读持久事实，不连接源端、不重发SQL",
    DatabaseReceiptToolNames.GET: "按execution_id核验当前运行回执；pending/unknown/accepted均不证明完成或回滚，禁止自动重发",
}


class DatabaseReceiptToolPermissions:
    """账号执行回执遵循原READ+EXECUTE，不新增DATA_READ或旧Doris白名单。"""

    @staticmethod
    def required(name: str) -> tuple[Permission, ...]:
        return Permission.READ, Permission.EXECUTE


class AgentDatabaseReceiptGateway:
    """复用私人Reader，在ORM分页/详情查询前收紧当前run和固定账号修订。"""

    def __init__(self, database: Database, settings: Settings, *, access: ToolExecutionAccess | None = None) -> None:
        self.database = database
        self.access = ManagedReadToolAccess(settings, DATABASE_RECEIPT_TOOL_SCHEMAS,
                                           DatabaseReceiptToolPermissions.required, access=access)

    async def run(self, name: str, arguments: JsonObject, tool_call_id: str,
                  claim: RunClaim, config: AgentConfig | ToolConfiguration) -> JsonObject:
        """每次调用（含回执命中）实时授权，读取不会触发源端SQL。"""
        call = self.access.prepare(name, arguments, tool_call_id, claim, config)
        scope = ExecutionReceiptReadScope(run_id=claim.run_id, connections=tuple(
            (binding.connection_id, binding.revision)
            for binding in call.config.tools.database_connections
            if binding.connection_id in call.config.permissions.connection_ids
        ))
        async with self.database.sessions.begin() as session:
            actor = await self.access.authorize(session, call, claim)
            cached = await self.access.receipt(session, call, claim)
            if cached is not None:
                if isinstance(call.arguments, ListExecutionReceiptsInput):
                    saved = DatabaseExecutionReceiptPage.model_validate(cached).items
                else:
                    saved = [DatabaseExecutionReceiptView.model_validate(cached)]
                if any(item.run_id != scope.run_id or
                       (item.connection_id, item.connection_revision) not in scope.connections
                       for item in saved):
                    raise ToolFeedbackError("DATABASE_EXECUTION_NOT_FOUND", "数据库执行回执不存在", 404,
                        correction="当前范围无法读取该回执；这不证明原命令未执行或已回滚，不要因此重发原 SQL。")
                return cached
            reader = DatabaseExecutionReceiptReader(session)
            if isinstance(call.arguments, ListExecutionReceiptsInput):
                result = (await reader.list_agent(ListDatabaseExecutionReceiptsQuery(
                    run_id=claim.run_id, offset=call.arguments.offset, limit=call.arguments.limit,
                ), actor, scope)).model_dump(mode="json")
            elif isinstance(call.arguments, GetDatabaseExecutionReceiptQuery):
                try:
                    result = (await reader.get_agent(call.arguments, actor, scope)).model_dump(mode="json")
                except DomainError as error:
                    if error.code != "DATABASE_EXECUTION_NOT_FOUND":
                        raise
                    raise ToolFeedbackError(error.code, error.message, error.status_code, correction=(
                        "本次仅查询数据库执行回执，未发送 SQL。读取失败不能证明原命令未执行或已回滚；"
                        "请核对当前运行的回执目录及 execution_id，不要因此重发原 SQL。"
                    )) from error
            else:
                raise DomainError("TOOL_NOT_ALLOWED", "数据库回执工具未实现", 403)
            await self.access.authorize(session, call, claim)
            await self.access.save(session, call, claim, result)
            return result
