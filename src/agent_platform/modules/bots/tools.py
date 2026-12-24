"""受信 Worker 装配工具，模型输入不包含来源、租户、调用链、凭据或批准身份。"""

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import interrupt

from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JsonObject

from .collaboration import Collaboration, Delivery
from .remote import RemoteGateway, RemoteSend
from .repository import lock_claim
from .runtime import Fixed
from .schemas import Delegate, Limits, Question


def build_tools(db: Database, claim: RunClaim, fixed: Fixed) -> list[BaseTool]:
    """SDK 注入 ToolRuntime。前置授权和预算沿用 Agent 中间件。"""

    def key(runtime: ToolRuntime) -> str:
        if not runtime.tool_call_id:
            raise DomainError("BOT_CALL_ID", "缺少调用编号", 409)
        return claim.run_id + ":" + runtime.tool_call_id

    async def delegate(runtime: ToolRuntime, **arguments: object) -> JsonObject:
        async with db.sessions() as session:
            await lock_claim(session, claim)
            actor = await AgentProfileAccess.require_run(session, claim, database=db)
        command = Delivery(
            bot=fixed.bot,
            chat=fixed.chat,
            key=key(runtime),
            message=Delegate.model_validate(arguments),
            claim=claim,
        )
        receipt = await Collaboration(db).dispatch(command, actor)
        return {"accepted": receipt.uid, "state": "等待自动回报"}

    async def decide(**arguments: object) -> str:
        question = Question.model_validate(arguments)
        answer = interrupt({"bot_question": question.model_dump(mode="json")})
        if not isinstance(answer, str):
            raise DomainError("BOT_ANSWER", "未收到有效回答", 409)
        return answer

    async def remote(runtime: ToolRuntime, **arguments: object) -> JsonObject:
        return await RemoteGateway(db).invoke(
            claim, RemoteSend.model_validate(arguments), key(runtime)
        )

    if fixed.external:
        return []
    tools: list[BaseTool] = [
        StructuredTool(
            name=Limits.TOOL,
            description="关键决定前单独提问并等待用户回复。",
            args_schema=Question.model_json_schema(),
            coroutine=decide,
        )
    ]
    if fixed.partners:
        tools.append(
            StructuredTool(
                name=Limits.DELEGATE,
                description="向授权伙伴交接任务或提问，结束本轮后自动收到回报。",
                args_schema=Delegate.model_json_schema(),
                coroutine=delegate,
            )
        )
    if fixed.remotes:
        tools.append(
            StructuredTool(
                name=Limits.REMOTE,
                description="仅向已登记远端发送获准公开的任务文本，受理不代表完成。",
                args_schema=RemoteSend.model_json_schema(),
                coroutine=remote,
            )
        )
    return tools
