"""旧定时快照也必须受固定运行模式限制，不能发布或注册/执行外部 MCP。"""
import pytest
from runtime_fixtures import extension_by_uid
from sqlalchemy import select
from test_agent_worker import ScriptedModel, start

from agent_platform.modules.agents.tools.factory import AgentToolFactory
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)


async def test_legacy_analysis_snapshot_cannot_publish_or_expose_mcp(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, _, accepted = await start(environment, tools=["rules.publish"])
    async with database.sessions.begin() as session:
        run = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        run.mode = "ANALYSIS"
        # 模拟升级前已固定的远端配置；运行不得尝试握手这个地址。
        run.bundle = {**run.bundle, "mcps": [{"id": "old-remote", "url": "http://127.0.0.1:1"}]}
        extension = await extension_by_uid(session, accepted["id"])
        extension.tool_catalog = {"mcp_old": {"connection": {}, "name": "write", "schema": {}}}
    model = ScriptedModel(action="rules_publish")
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    output = await conversations.get_run(accepted["id"], actor)
    assert output["status"] == "FAILED" and output["error"]["code"] == "AGENT_ANALYSIS_TOOL_DENIED", output
    assert "rules_publish" not in model.shown_tools and not any(name.startswith("mcp_") for name in model.shown_tools)


async def test_analysis_external_execution_gate_precedes_credentials_or_network(environment):
    database, settings, runtime, _, _ = environment
    _, _, accepted = await start(environment)
    async with database.sessions.begin() as session:
        run = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        run.mode = "ANALYSIS"
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    factory = AgentToolFactory(database, settings, runtime, claim)
    assert await factory._catalog() == {}
    with pytest.raises(DomainError) as denied:
        await factory._mcp({}, {}, "old-pending-id")
    assert denied.value.code == "AGENT_ANALYSIS_TOOL_DENIED"
