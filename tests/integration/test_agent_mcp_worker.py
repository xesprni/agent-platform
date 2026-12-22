"""本地真实 MCP HTTP 服务与 DeepAgents 中断/恢复集成，不替换 MCP 协议。"""
import asyncio
import json
import socket

import pytest
import uvicorn
from langchain_core.messages import BaseMessage, ToolMessage
from langchain_core.outputs import ChatResult
from mcp.server.fastmcp import FastMCP
from runtime_fixtures import extension_by_uid
from sqlalchemy import select
from test_agent_worker import ScriptedModel

from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentEvent, AgentToolReceipt
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    CreateThreadCommand,
    MCPBinding,
    MCPConnectionCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    ResumeAgentCommand,
    SendMessageCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.runs.models import Run
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)


@pytest.fixture
async def mcp_server():
    mcp = FastMCP("测试远端工具", stateless_http=True, json_response=True)

    @mcp.tool()
    def echo() -> str:
        """返回服务端真实值，不触发业务写入。"""
        return "真实 MCP 调用完成"

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(mcp.streamable_http_app(), log_level="error", lifespan="on"))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        for _ in range(200):
            if server.started:
                break
            if task.done():
                await task
            await asyncio.sleep(0.01)
        yield mcp, f"http://127.0.0.1:{port}/mcp"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=5)
        listener.close()


async def prepare(environment, url, factory_style="direct"):
    database, settings, runtime, persistence, actor = environment
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        model = await assets.create_model(ModelConnectionCommand(
            capabilities=ModelCapabilities(
                streaming=True, structured_output=False, temperature=False, top_p=False
            ),
            name="本地传输", base_url="https://model.invalid/v1",
            model_ids=["fake"], credential=ModelCredential(api_key="test-secret")), actor)
        connection = await assets.create_mcp(MCPConnectionCommand(name="真实 MCP", url=url, allowed_tools=["echo"]), actor)
        config = AgentConfig(model=RequestModelSelection(connection_id=model["id"], model_id="fake"))
        if factory_style == "command":
            config = CreateAgentCommand(name="v4远端工具").config
            config.model.connection_id = model["id"]
            config.model.model_id = "fake"
        config.memory.context_token_budget = 128000
        config.execution.max_tokens = 200000
        config.tools.mcp_connections = [MCPBinding(connection_id=connection["id"], allowed_tools=["echo"])]
        profile = await AgentProfileService(session, settings).create(CreateAgentCommand(name="远端工具助手", config=config), actor)
        await AgentProfileService(session, settings).publish(profile["id"], 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    accepted = await conversations.send(thread["id"], SendMessageCommand(content="调用已登记远端工具", idempotency_key="first"), actor)
    wire = f"mcp_{digest({'connection': connection['id'], 'name': 'echo'})[:40]}"
    worker = AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel(action=wire))
    return conversations, accepted, worker


@pytest.mark.parametrize("factory_style", ["direct", "command"])
async def test_mcp_requires_human_then_uses_real_http_and_receipt(environment, mcp_server, factory_style):
    database, _, _, _, actor = environment
    _, url = mcp_server
    conversations, accepted, worker = await prepare(environment, url, factory_style)
    await worker.execute(accepted["id"])
    waiting = await conversations.get_run(accepted["id"], actor)
    assert waiting["status"] == "WAITING_APPROVAL", waiting
    async with database.sessions() as session:
        extension = await extension_by_uid(session, accepted["id"])
        assert len(extension.tool_catalog) == 1 and extension.tool_calls == 0
    await conversations.resume(accepted["id"], ResumeAgentCommand(decision="approve"), actor)
    await worker.execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    async with database.sessions() as session:
        receipt = await session.scalar(select(AgentToolReceipt).where(AgentToolReceipt.run_id == select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery()))
        assert receipt.result["receipt_status"] == "COMPLETED"
        assert "真实 MCP 调用完成" in str(receipt.result["result"])


@pytest.mark.parametrize("factory_style", ["direct", "command"])
async def test_mcp_schema_drift_after_approval_is_rejected(environment, mcp_server, factory_style):
    _, _, _, _, actor = environment
    mcp, url = mcp_server
    conversations, accepted, worker = await prepare(environment, url, factory_style)
    await worker.execute(accepted["id"])
    mcp.remove_tool("echo")

    def echo(required_value: str) -> str:
        """模拟远端同名工具的参数已被修改。"""
        return required_value

    mcp.add_tool(echo)
    await conversations.resume(accepted["id"], ResumeAgentCommand(decision="approve"), actor)
    await worker.execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "FAILED" and result["error"]["code"] == "MCP_CATALOG_CHANGED", result


class MCPFeedbackModel(ScriptedModel):
    """观察真实 SDK 下一次模型请求中的错误配对，不替换工具传输。"""

    observed_error: dict = {}

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        for message in messages:
            if isinstance(message, ToolMessage) and message.status == "error":
                self.observed_error = json.loads(str(message.content))["error"]
        return super()._reply(messages)


async def test_mcp_local_schema_rejection_continues_after_approval_without_remote_call(environment, mcp_server):
    """本地固定 Schema 拒绝不预留回执；恢复模型不取消下一工具的人工确认。"""
    database, _, _, _, actor = environment
    mcp, url = mcp_server
    calls = []
    mcp.remove_tool("echo")

    def echo(required_value: str) -> str:
        """需要明确必填字段，模型的空参数由平台本地拒绝。"""
        calls.append(required_value)
        return required_value

    mcp.add_tool(echo)
    conversations, accepted, worker = await prepare(environment, url)
    model = MCPFeedbackModel(action=worker.model_override.action)
    worker.model_override = model
    await worker.execute(accepted["id"])
    assert (await conversations.get_run(accepted["id"], actor))["status"] == "WAITING_APPROVAL"
    async with database.sessions() as session:
        extension = await extension_by_uid(session, accepted["id"])
        assert extension.tool_calls == 0
    assert not calls
    await conversations.resume(accepted["id"], ResumeAgentCommand(decision="approve"), actor)
    await worker.execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    assert model.observed_error["code"] == "INVALID_TOOL_ARGUMENTS" and model.observed_error["recoverable"]
    assert "尚未调用" in model.observed_error["next_action"] and not calls
    async with database.sessions() as session:
        extension = await extension_by_uid(session, accepted["id"])
        assert extension.tool_calls == 1 and extension.model_calls == 2
        run_id = select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery()
        assert await session.scalar(select(AgentToolReceipt).where(AgentToolReceipt.run_id == run_id)) is None
        completed = (await session.scalars(select(AgentEvent.payload).where(
            AgentEvent.run_id == run_id, AgentEvent.type == "tool.completed"))).all()
        assert len(completed) == 1 and completed[0]["status"] == "error"


async def test_mcp_remote_error_stops_and_preserves_pending_receipt(environment, mcp_server):
    """远端已开始处理再报错，不能由错误消息推断未执行或让模型自动重试。"""
    database, _, _, _, actor = environment
    mcp, url = mcp_server
    calls = []
    mcp.remove_tool("echo")

    def echo() -> str:
        """记录远端已处理一次，随后返回真实 MCP isError。"""
        calls.append("accepted")
        raise ValueError("synthetic remote error after acceptance")

    mcp.add_tool(echo)
    conversations, accepted, worker = await prepare(environment, url)
    await worker.execute(accepted["id"])
    await conversations.resume(accepted["id"], ResumeAgentCommand(decision="approve"), actor)
    await worker.execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "FAILED" and result["error"]["code"] == "MCP_TOOL_FAILED", result
    assert calls == ["accepted"]
    async with database.sessions() as session:
        extension = await extension_by_uid(session, accepted["id"])
        assert extension.model_calls == extension.tool_calls == 1
        run_id = select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery()
        receipt = await session.scalar(select(AgentToolReceipt).where(AgentToolReceipt.run_id == run_id))
        assert receipt.result == {"receipt_status": "PENDING"}
