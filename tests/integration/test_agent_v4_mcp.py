"""v4 真实本机 MCP SSE/HTTP 与 MySQL 回执：固定交集、总期限和未知副作用不重发。"""

import asyncio
import os
import socket
from time import monotonic

import pytest
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.types import ListToolsRequest, ListToolsResult, Tool
from sqlalchemy import select
from sqlalchemy.engine import make_url

from agent_platform.adapters.agent_runtime.budget import AgentBudget
from agent_platform.adapters.agent_runtime.mcp import MCPRemoteClient
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    CreateAgentCommand,
    CreateThreadCommand,
    MCPBinding,
    MCPConnectionCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    SendMessageCommand,
    UpdateMCPConnectionCommand,
)
from agent_platform.modules.agents.tools.factory import AgentToolFactory
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)


@pytest.fixture(autouse=True)
def local_target_before_fixtures():
    url = make_url(Settings().database_url)
    assert url.drivername == "mysql+asyncmy" and url.host == "127.0.0.1" and url.port == int(os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT", "13306"))


@pytest.fixture(params=["streamable_http", "sse"])
async def remote(request):
    """仅监听随机回环端口；模型服务从不调用。"""
    state = {"calls": 0, "delay": 0.0, "lists": 0, "directory": "normal"}
    mcp = FastMCP("v4协议验收", stateless_http=True, json_response=True)

    @mcp.tool()
    async def echo() -> str:
        state["calls"] += 1
        await asyncio.sleep(state["delay"])
        return "可追溯的合成结果"

    @mcp.tool()
    async def excluded() -> str:
        raise AssertionError("未选择工具不可调用")

    @mcp._mcp_server.list_tools()
    async def directory(request: ListToolsRequest) -> ListToolsResult:
        """真正经两种 MCP 传输发送分页，工具本体仍由 FastMCP 执行。"""
        state["lists"] += 1
        tools = await mcp.list_tools()
        mode = state["directory"]
        if mode == "paged":
            cursor = request.params.cursor if request.params else None
            selected = "echo" if cursor else "excluded"
            return ListToolsResult(
                tools=[item for item in tools if item.name == selected],
                nextCursor=None if cursor else "second",
            )
        if mode == "loop":
            return ListToolsResult(tools=[], nextCursor="loop")
        if mode == "duplicate":
            return ListToolsResult(tools=[tools[0], tools[0]])
        if mode == "overflow":
            return ListToolsResult(
                tools=[Tool(name=f"entry-{index}", inputSchema={}) for index in range(101)]
            )
        return ListToolsResult(tools=tools)

    transport = request.param
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    app = mcp.sse_app() if transport == "sse" else mcp.streamable_http_app()
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="on", access_log=False))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        for _ in range(200):
            if server.started:
                break
            if task.done():
                await task
            await asyncio.sleep(0.01)
        assert server.started
        yield (
            state,
            f"http://127.0.0.1:{listener.getsockname()[1]}/{'sse' if transport == 'sse' else 'mcp'}",
            transport,
        )
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 5)
        listener.close()


async def factory_for(environment, remote, timeout_seconds=30, *, discover=True):
    database, settings, runtime, _, actor = environment
    _, url, transport = remote
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        model = await assets.create_model(
            ModelConnectionCommand(
                capabilities=ModelCapabilities(
                    streaming=True, structured_output=False, temperature=False, top_p=False
                ),
                name="本地替身",
                base_url="https://model.invalid/v1",
                model_ids=["fake"],
                credential=ModelCredential(api_key="unused"),
            ),
            actor,
        )
        mcp = await assets.create_mcp(
            MCPConnectionCommand(
                name="本机MCP", url=url, transport=transport, allowed_tools=["echo", "excluded"]
            ),
            actor,
        )
        config = CreateAgentCommand(name="v4").config
        config.model.connection_id = model["id"]
        config.model.model_id = "fake"
        config.tools.mcp_connections = [
            MCPBinding(
                connection_id=mcp["id"], allowed_tools=["echo"], timeout_seconds=timeout_seconds
            )
        ]
        profiles = AgentProfileService(session, settings)
        profile = await profiles.create(
            CreateAgentCommand(name="MCP精确授权", config=config), actor
        )
        await profiles.publish(profile["id"], 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    accepted = await conversations.send(
        thread["id"], SendMessageCommand(content="合成协议验证", idempotency_key="first"), actor
    )
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    assert claim
    await AgentBudget(database, claim, config).start()
    factory = AgentToolFactory(database, settings, runtime, claim)
    if not discover:
        return factory, None, mcp
    catalog = await factory._catalog()
    assert len(catalog) == 1
    descriptor = next(iter(catalog.values()))
    assert descriptor["name"] == "echo"
    return factory, descriptor, mcp


async def test_revoked_selection_blocks_initial_discovery_without_network(environment, remote):
    database, settings, _, _, actor = environment
    state, _, _ = remote
    factory, _, mcp = await factory_for(environment, remote, discover=False)
    async with database.sessions() as session:
        await AgentAssetService(session, settings).update_mcp(
            mcp["id"], UpdateMCPConnectionCommand(expected_revision=1, allowed_tools=[]), actor
        )
    with pytest.raises(DomainError) as error:
        await factory._catalog()
    assert error.value.code == "ASSET_CAPABILITY_REVOKED"
    assert state["lists"] == state["calls"] == 0


@pytest.mark.parametrize("mode", ["paged", "loop", "duplicate", "overflow"])
async def test_real_transport_bounded_directory(environment, remote, mode):
    state, _, _ = remote
    state["directory"] = mode
    if mode == "paged":
        factory, descriptor, _ = await factory_for(environment, remote)
        assert state["lists"] == 2 and descriptor["name"] == "echo"
        assert "合成结果" in str(await factory._mcp(descriptor, {}, "paged-call"))
        assert state["calls"] == 1
    else:
        with pytest.raises(DomainError) as error:
            await factory_for(environment, remote)
        assert error.value.code == "MCP_CATALOG_LIMIT", repr(error.value.__cause__)
        assert state["calls"] == 0


async def test_profile_subset_live_expansion_cache_and_revocation(environment, remote):
    database, settings, _, _, actor = environment
    state, _, _ = remote
    factory, descriptor, mcp = await factory_for(environment, remote)
    async with database.sessions() as session:
        await AgentAssetService(session, settings).update_mcp(
            mcp["id"],
            UpdateMCPConnectionCommand(
                expected_revision=1, allowed_tools=["echo", "excluded", "new-live"]
            ),
            actor,
        )
    assert len(await factory._catalog()) == 1
    with pytest.raises(DomainError) as error:
        await factory.access.credential(mcp["id"], "mcp", capability="excluded")
    assert error.value.code == "MCP_TOOL_DENIED"
    first = await factory._mcp(descriptor, {}, "call")
    assert "合成结果" in str(first) and state["calls"] == 1
    assert await factory._mcp(descriptor, {}, "call") == first and state["calls"] == 1
    with pytest.raises(DomainError) as error:
        await factory._mcp(descriptor, {"different": 1}, "call")
    assert error.value.code == "TOOL_CALL_CONFLICT"
    async with database.sessions() as session:
        await AgentAssetService(session, settings).update_mcp(
            mcp["id"], UpdateMCPConnectionCommand(expected_revision=2, allowed_tools=[]), actor
        )
    with pytest.raises(DomainError) as error:
        await factory._mcp(descriptor, {}, "call")
    assert error.value.code == "ASSET_CAPABILITY_REVOKED" and state["calls"] == 1


async def test_discovery_and_call_share_deadline_pending_never_repeats(
    environment, remote, monkeypatch
):
    database, _, _, _, _ = environment
    state, _, _ = remote
    factory, descriptor, _ = await factory_for(environment, remote, timeout_seconds=1)
    state["delay"] = 1
    original = MCPRemoteClient.list_tools

    async def delayed_directory(client):
        # 模拟发现耗时；其后仍调用真实协议发现与工具，断言总期限不会重置。
        await asyncio.sleep(0.6)
        return await original(client)

    monkeypatch.setattr(MCPRemoteClient, "list_tools", delayed_directory)
    started = monotonic()
    with pytest.raises(DomainError):
        await factory._mcp(descriptor, {}, "slow")
    assert monotonic() - started < 1.7 and state["calls"] == 1
    async with database.sessions() as session:
        receipt = await session.scalar(
            select(AgentToolReceipt).where(
                AgentToolReceipt.run_id == factory.claim.internal_id,
                AgentToolReceipt.tool_call_id == "slow",
            )
        )
        assert receipt.result == {"receipt_status": "PENDING"}
    with pytest.raises(DomainError) as error:
        await factory._mcp(descriptor, {}, "slow")
    assert error.value.code == "MCP_OUTCOME_UNKNOWN" and state["calls"] == 1
