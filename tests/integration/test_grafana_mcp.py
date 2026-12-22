"""以本地 FastMCP 与隔离 MySQL 验证默认查询、确认恢复及策略纯回放。"""

import pytest
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatResult
from mcp.server.fastmcp import Context
from runtime_fixtures import extension_by_uid
from sqlalchemy import select
from test_agent_mcp_worker import mcp_server as mcp_server
from test_agent_worker import ScriptedModel, start
from test_policy_llm_execution import LlmCase, ScriptedTransport
from test_policy_llm_execution import llm_case as llm_case

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.grafana_mcp import GrafanaMCP
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.schemas import ResumeAgentCommand, ScheduledAgentInput
from agent_platform.modules.agents.tools.factory import AgentToolFactory
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.llm.runtime_contracts import ModelResponse, ModelToolCall
from agent_platform.modules.policies.schemas import PolicyBundle
from agent_platform.modules.runs.models import Run, RunSnapshot
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.orchestration.policy_runner import PolicyRunner, RunnerOptions
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.json import canonical_json
from agent_platform.shared.schemas import JsonObject

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)


@pytest.fixture(autouse=True)
def configure_grafana(monkeypatch: pytest.MonkeyPatch) -> None:
    """覆盖配置早于 Runtime 创建，测试不得读取真实令牌。"""
    monkeypatch.setenv("AGENT_PLATFORM_GRAFANA_MCP_TOKEN", "synthetic-grafana-secret")


@pytest.fixture
def grafana_calls(monkeypatch: pytest.MonkeyPatch, mcp_server) -> list[str]:
    """替身只监听回环地址，目录包含未授权工具，用真实 SDK 读取请求头并调用。"""
    server, url = mcp_server
    monkeypatch.setenv("AGENT_PLATFORM_GRAFANA_MCP_URL", url)
    calls: list[str] = []

    @server.tool()
    def list_datasources(ctx: Context) -> str:
        """模拟只读查询。"""
        request = ctx.request_context.request
        assert (
            request is not None
            and request.headers["authorization"] == "Bearer synthetic-grafana-secret"
        )
        calls.append("list_datasources")
        return "synthetic-loki"

    return calls


class GrafanaQueryModel(ScriptedModel):
    """首轮只发一次默认 MCP 查询，后续沿用测试模型的结束响应。"""

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        response = super()._reply(messages)
        message = response.generations[0].message
        if isinstance(message, AIMessage) and message.tool_calls:
            message.tool_calls[0]["args"] = {"tool_name": "list_datasources", "arguments": {}}
        return response


@pytest.mark.parametrize("scheduled", [False, True])
async def test_agent_without_bindings_requires_approval_and_records_query(
    environment, grafana_calls: list[str], scheduled: bool
) -> None:
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted = await start(environment)
    run_id = accepted["id"]
    if scheduled:
        async with database.sessions.begin() as session:
            scheduled_run = await conversations.accept_scheduled(
                session,
                ScheduledAgentInput(
                    profile_id=thread["profile_id"],
                    profile_revision=1,
                    content="查询日志源",
                    request_id=new_id(),
                ),
                actor,
            )
            run_id = scheduled_run.uid
    model = GrafanaQueryModel(action=GrafanaMCP.CALL)
    worker = AgentWorker(database, settings, runtime, persistence, model_override=model)
    await worker.execute(run_id)
    waiting = await conversations.get_run(run_id, actor)
    assert waiting["status"] == "WAITING_APPROVAL", waiting
    assert set(GrafanaMCP.DESCRIPTIONS).issubset(model.shown_tools)
    assert "Grafana MCP" in waiting["pending_approval"]["actions"][0]["description"]
    assert not grafana_calls
    async with database.sessions() as session:
        waiting_run = await extension_by_uid(session, run_id)
        assert waiting_run.tool_calls == 0
    await conversations.resume(run_id, ResumeAgentCommand(decision="approve"), actor)
    await worker.execute(run_id)
    result = await conversations.get_run(run_id, actor)
    assert result["status"] == "SUCCEEDED", result
    assert grafana_calls == ["list_datasources"]
    async with database.sessions() as session:
        extension = await extension_by_uid(session, run_id)
        assert extension.tool_calls == 1 and not extension.tool_catalog
        run = await session.scalar(select(Run).where(Run.uid == run_id))
        assert (
            run and not run.bundle["mcps"] and not run.bundle["config"]["tools"]["mcp_connections"]
        )
        receipt = await session.scalar(
            select(AgentToolReceipt).where(AgentToolReceipt.run_id == run.id)
        )
        assert receipt and receipt.result["receipt_status"] == "COMPLETED"
        assert "synthetic-loki" in str(receipt.result)


def _remove_explicit_tools(case: LlmCase, *, max_tool_calls: int | None = None) -> None:
    """只保留模型和部署级工具，检验没有手动绑定的已存策略配置。"""
    bundle = PolicyBundle.model_validate(case.bundle)
    config = bundle.graph.nodes[0].config.llm
    assert config is not None
    config.tools.builtin.clear()
    config.skills.clear()
    bundle.skill_bindings.clear()
    if max_tool_calls is not None:
        config.max_tool_calls = max_tool_calls
    case.bundle = bundle.model_dump(mode="json", exclude_unset=True)


async def test_policy_default_grafana_is_discovered_on_demand_and_replayed_offline(
    llm_case: LlmCase, grafana_calls: list[str]
) -> None:
    case = llm_case
    _remove_explicit_tools(case)
    claim = await case.claim()
    plan = PolicyCompiler().compile_snapshot(claim.bundle)
    snapshots = DbSnapshotStore(case.database, claim)
    transport = ScriptedTransport(
        [
            ModelResponse(
                tool_calls=[ModelToolCall(id="discover", name=GrafanaMCP.LIST, arguments="{}")]
            ),
            ModelResponse(
                tool_calls=[
                    ModelToolCall(
                        id="query",
                        name=GrafanaMCP.CALL,
                        arguments=canonical_json(
                            {"tool_name": "list_datasources", "arguments": {}}
                        ),
                    )
                ]
            ),
            ModelResponse(content="日志源已核验"),
        ]
    )
    result = await case.runner(transport).evaluate(plan, claim.inputs, claim.context, snapshots)
    tools = transport.calls[0]["tools"]
    assert isinstance(tools, list)
    names: list[str] = []
    for item in tools:
        assert isinstance(item, dict)
        function = item["function"]
        assert isinstance(function, dict) and isinstance(function["name"], str)
        names.append(function["name"])
    assert sorted(names) == sorted(GrafanaMCP.DESCRIPTIONS)
    evidence = result.trace[0]["llm_evidence"]
    assert isinstance(evidence, dict) and evidence["tool_calls"] == 2
    steps = evidence["steps"]
    assert isinstance(steps, list) and isinstance(steps[1], dict)
    assert steps[1]["output"] == {"tools": ["list_datasources"]}
    messages = transport.calls[2]["messages"]
    assert isinstance(messages, list) and "synthetic-loki" in str(messages[-1])
    async with case.database.sessions() as session:
        records = (
            await session.scalars(
                select(RunSnapshot.payload).where(RunSnapshot.run_id == claim.internal_id)
            )
        ).all()
    assert "synthetic-grafana-secret" not in str((records, transport.calls, claim.bundle))
    replay = await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(
        plan, claim.inputs, claim.context, snapshots
    )
    assert replay.result == result.result and grafana_calls == ["list_datasources"]


async def test_zero_tool_budget_does_not_advertise_grafana(llm_case: LlmCase) -> None:
    """关闭节点工具时不应因部署默认值消耗额度或请求远端。"""
    case = llm_case
    _remove_explicit_tools(case, max_tool_calls=0)
    claim = await case.claim()
    transport = ScriptedTransport([ModelResponse(content="无需工具")])
    await case.runner(transport).evaluate(
        PolicyCompiler().compile_snapshot(claim.bundle),
        claim.inputs,
        claim.context,
        DbSnapshotStore(case.database, claim),
    )
    assert "tools" not in transport.calls[0]


async def test_fixed_grafana_schema_rejects_changed_parameters_before_dispatch(
    environment, grafana_calls: list[str], mcp_server
) -> None:
    """真实目录变化及本地参数拒绝都不能产生业务调用或虚假 PENDING。"""
    database, settings, runtime, _, _ = environment
    _, _, accepted = await start(environment)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    assert claim
    factory = AgentToolFactory(database, settings, runtime, claim)
    server, _ = mcp_server
    calls: list[str] = []

    @server.tool()
    def query_prometheus(expr: str) -> str:
        """合成工具要求必填查询表达式。"""
        calls.append(expr)
        return "ok"

    query: JsonObject = {"tool_name": "query_prometheus"}
    definition = await factory._grafana(GrafanaMCP.LIST, query, "directory")
    schema = definition["inputSchema"]
    assert isinstance(schema, dict) and schema["required"] == ["expr"]
    with pytest.raises(InputRejectedError) as invalid:
        await factory._grafana(GrafanaMCP.CALL, {**query, "arguments": {}}, "bad")
    assert invalid.value.code == "INVALID_TOOL_ARGUMENTS"
    server.remove_tool("query_prometheus")
    server.add_tool(lambda: "changed", name="query_prometheus")
    with pytest.raises(DomainError) as changed:
        await factory._grafana(GrafanaMCP.CALL, {**query, "arguments": {}}, "changed")
    assert changed.value.code == "MCP_CATALOG_CHANGED"
    assert not calls and not grafana_calls
    async with database.sessions() as session:
        ids = await session.scalars(
            select(AgentToolReceipt.tool_call_id).where(
                AgentToolReceipt.run_id == claim.internal_id
            )
        )
        assert list(ids) == ["directory"]


async def test_grafana_failure_is_not_automatically_resent(
    environment, grafana_calls: list[str], mcp_server
) -> None:
    """业务请求发送后收到远端错误，重复调用只能读取待核验回执。"""
    database, settings, runtime, _, _ = environment
    _, _, accepted = await start(environment)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    assert claim
    factory = AgentToolFactory(database, settings, runtime, claim)
    server, _ = mcp_server

    @server.tool()
    def search_dashboards() -> str:
        """记录一次已发送的请求。"""
        grafana_calls.append("search_dashboards")
        raise ValueError("synthetic remote failure")

    query: JsonObject = {"tool_name": "search_dashboards", "arguments": {}}
    for code in ("MCP_TOOL_FAILED", "MCP_OUTCOME_UNKNOWN"):
        with pytest.raises(DomainError) as error:
            await factory._grafana(GrafanaMCP.CALL, query, "once")
        assert error.value.code == code
    assert grafana_calls == ["search_dashboards"]
