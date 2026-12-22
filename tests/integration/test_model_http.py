"""生产 ModelGateway/ChatOpenAI 与真实本地 HTTP 服务集成，未注入模型替身。"""
import asyncio
import importlib.util
import socket
from pathlib import Path

import pytest
import uvicorn
from pydantic import TypeAdapter
from sqlalchemy import select
from test_policy_llm_execution import llm_case as llm_case

from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentEvent, AgentRun, AgentToolReceipt
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    CreateThreadCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    SendMessageCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)

# fixture 是独立可执行脚本，不加入生产 Python 包的导入路径。
spec = importlib.util.spec_from_file_location("model_protocol_fixture", Path(__file__).parents[1] / "fixtures/model_http_server.py")
assert spec is not None and spec.loader is not None
fixture_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture_module)


@pytest.fixture
async def model_server():
    protocol = fixture_module.ProtocolServer()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(protocol.app, log_level="error", access_log=False))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        for _ in range(200):
            if server.started:
                break
            if task.done():
                await task
            await asyncio.sleep(0.01)
        yield protocol, f"http://127.0.0.1:{port}/v1"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=5)
        listener.close()


async def accepted(environment, base_url, *, streaming=True, model_id="protocol-tools", timeout_seconds=30, provider="openai-compatible"):
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        model = await assets.create_model(ModelConnectionCommand(name="固定回复 HTTP 协议服务（仅测试）",
            provider=provider, base_url=base_url, model_ids=list(fixture_module.MODEL_IDS),
            credential=ModelCredential(api_key=fixture_module.API_KEY),
            capabilities=ModelCapabilities(streaming=True, structured_output=True, temperature=False, top_p=False)), actor)
        probe = await assets.test_model(TypeAdapter(str).validate_python(model["id"]), actor)
        assert probe["status"] == "SUCCEEDED" and model_id in TypeAdapter(list[str]).validate_python(probe["model_ids"])
        config = AgentConfig(model=RequestModelSelection(connection_id=model["id"], model_id=model_id, streaming=streaming))
        config.execution.timeout_seconds = timeout_seconds
        if model_id == "protocol-tools":
            config.tools.builtin = ["rules.list"]
        if model_id == "protocol-structured":
            config.prompt.output_mode = "json_schema"
            config.prompt.output_schema = {"type": "object", "properties": {"decision": {"type": "string", "enum": ["review"]}},
                                           "required": ["decision"], "additionalProperties": False}
        profiles = AgentProfileService(session, settings)
        profile = await profiles.create(CreateAgentCommand(name="HTTP 协议集成", config=config), actor)
        await profiles.publish(TypeAdapter(str).validate_python(profile["id"]), 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    run = await conversations.send(TypeAdapter(str).validate_python(thread["id"]), SendMessageCommand(content="验证固定协议回复", idempotency_key="http-case"), actor)
    return conversations, run


@pytest.mark.parametrize("streaming", [False, True])
async def test_production_http_model_tools_streaming_and_usage(environment, model_server, streaming):
    database, settings, runtime, persistence, actor = environment
    protocol, base_url = model_server
    conversations, run = await accepted(environment, base_url, streaming=streaming)
    await AgentWorker(database, settings, runtime, persistence).execute(run["id"])
    result = await conversations.get_run(run["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    assert result["result"]["content"] == fixture_module.FIXED_REPLY
    assert len(protocol.requests) == 2
    for request in protocol.requests:
        assert request["stream"] is streaming
        if streaming:
            assert request["stream_options"]["include_usage"] is True
        tools = {item["function"]["name"]: item["function"] for item in request["tools"]}
        assert "rules_list" in tools and "task" not in tools and "execute" not in tools
        assert "runtime" not in tools["rules_list"]["parameters"]["properties"]
        assert request.get("max_completion_tokens", request.get("max_tokens")) == 4096
    assert any(message.get("tool_call_id") == "call_protocol_rules_list" for message in protocol.requests[1]["messages"])
    async with database.sessions() as session:
        extension = await session.scalar(select(AgentRun).join(Run, Run.id == AgentRun.run_id)
            .where(Run.uid == run["id"]))
        assert extension is not None
        assert extension.model_calls == 2 and extension.tool_calls == 1
        assert extension.tokens_reserved == 30
        receipt = await session.scalar(select(AgentToolReceipt).where(AgentToolReceipt.run_id == extension.run_id))
        assert receipt.result == {"items": [], "total": 0}
        events = (await session.scalars(select(AgentEvent).where(AgentEvent.run_id == extension.run_id).order_by(AgentEvent.sequence))).all()
        deltas = [event.payload["content"] for event in events if event.type == "message.delta"]
        if streaming:
            assert "".join(deltas) == fixture_module.FIXED_REPLY
        assert any(event.type == "message.completed" for event in events)


async def test_stream_without_usage_keeps_conservative_reservation(environment, model_server):
    database, settings, runtime, persistence, actor = environment
    _, base_url = model_server
    conversations, run = await accepted(environment, base_url, model_id="protocol-no-usage")
    await AgentWorker(database, settings, runtime, persistence).execute(run["id"])
    result = await conversations.get_run(run["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    async with database.sessions() as session:
        extension = await session.scalar(select(AgentRun).join(Run, Run.id == AgentRun.run_id)
            .where(Run.uid == run["id"]))
        assert extension is not None
        assert extension.tokens_reserved >= 4096


async def test_production_http_structured_output(environment, model_server):
    database, settings, runtime, persistence, actor = environment
    protocol, base_url = model_server
    conversations, run = await accepted(environment, base_url, model_id="protocol-structured", streaming=False)
    await AgentWorker(database, settings, runtime, persistence).execute(run["id"])
    result = await conversations.get_run(run["id"], actor)
    assert result["status"] == "SUCCEEDED" and result["result"] == {"output": {"decision": "review"}}, result
    assert protocol.requests[0]["response_format"]["type"] == "json_schema"


async def test_http_error_is_sanitized_and_not_retried(environment, model_server):
    database, settings, runtime, persistence, actor = environment
    protocol, base_url = model_server
    conversations, run = await accepted(environment, base_url, model_id="protocol-error")
    await AgentWorker(database, settings, runtime, persistence).execute(run["id"])
    result = await conversations.get_run(run["id"], actor)
    assert result["status"] == "FAILED" and result["error"]["code"] == "AGENT_MODEL_UNAVAILABLE", result
    assert len(protocol.requests) == 1
    assert "SENSITIVE" not in str(result) and fixture_module.API_KEY not in str(result)
    async with database.sessions() as session:
        events = (await session.scalars(select(AgentEvent).join(Run, Run.id == AgentEvent.run_id)
            .where(Run.uid == run["id"]))).all()
        assert "SENSITIVE" not in str([event.payload for event in events])


async def test_http_timeout_closes_writer_and_stops_retries(environment, model_server):
    database, settings, runtime, persistence, actor = environment
    protocol, base_url = model_server
    conversations, run = await accepted(environment, base_url, model_id="protocol-slow", timeout_seconds=2)
    await AgentWorker(database, settings, runtime, persistence).execute(run["id"])
    result = await conversations.get_run(run["id"], actor)
    assert result["status"] == "TIMED_OUT" and result["writer_stopped"], result
    assert len(protocol.requests) == 1

@pytest.mark.parametrize(("model", "stream"), [("protocol-tools", True), ("protocol-tools", False), ("protocol-structured", False)])
async def test_native_messages_preserve_tools_json_and_budget(environment, model_server, model, stream):
    database, settings, runtime, persistence, actor = environment
    protocol, url = model_server
    conversations, run = await accepted(environment, url, model_id=model, streaming=stream, provider="anthropic")
    await AgentWorker(database, settings, runtime, persistence).execute(run["id"])
    completed = await conversations.get_run(run["id"], actor)
    assert completed["status"] == "SUCCEEDED", completed
    if model == "protocol-tools":
        assert completed["result"]["content"] == fixture_module.FIXED_REPLY
        assert len(protocol.requests) == 2
        assert any(isinstance(m["content"], list) and any(b["type"] == "tool_result" for b in m["content"])
                   for m in protocol.requests[1]["messages"])
    else:
        assert completed["result"] == {"output": {"decision": "review"}}
        assert protocol.requests[0]["output_config"]["format"]["type"] == "json_schema"
    async with database.sessions() as session:
        extension = await session.scalar(select(AgentRun).join(Run, Run.id == AgentRun.run_id).where(Run.uid == run["id"]))
        assert extension.model_calls == len(protocol.requests)
        assert extension.tokens_reserved == 15 * len(protocol.requests)


@pytest.mark.parametrize("provider", ["anthropic", "openai", "openai-compatible"])
async def test_native_workflow_http_calls_and_probe_guards(llm_case, model_server, provider):
    case = llm_case
    protocol, url = model_server
    model_id = "protocol-tools"
    async with case.database.sessions() as session:
        assets = AgentAssetService(session, case.settings)
        model = await assets.create_model(ModelConnectionCommand(name="测试协议", provider=provider,
            base_url=url, model_ids=[model_id], credential=ModelCredential(api_key=fixture_module.API_KEY)), case.actor)
        asset_id = str(model["id"])
        for denied in [case.actor.model_copy(update={"permissions": frozenset({Permission.READ})}),
                       case.actor.model_copy(update={"tenant_id": "other-probe-tenant"})]:
            with pytest.raises(DomainError):
                await assets.test_model(asset_id, denied, model_id=model_id)
        with pytest.raises(DomainError):
            await assets.test_model(asset_id, case.actor, model_id="not-allowed")
        assert not protocol.requests
        probe = await assets.test_model(asset_id, case.actor, model_id=model_id)
        assert probe["status"] == "SUCCEEDED" and probe["model_ids"] == [model_id]
        assert len(protocol.requests) == 1
        assert fixture_module.FIXED_REPLY not in str(probe) and fixture_module.API_KEY not in str(probe)
        rev = await assets.version_detail(asset_id, "model", 1, case.actor)
        case.bundle["model_bindings"]["model"] = {k: rev[k] for k in ("asset_id", "revision", "digest", "config")}
        case.bundle["graph"]["nodes"][0]["config"]["llm"]["model_id"] = model_id
    claim = await case.claim()
    runner = PolicyRunner(llm_executor=case.runtime.policy_llm)
    result = await runner.evaluate(PolicyCompiler().compile_snapshot(claim.bundle), claim.inputs,
                                   claim.context, DbSnapshotStore(case.database, claim))
    assert result.result == {"text": fixture_module.FIXED_REPLY}
    assert result.trace[0]["llm_evidence"]["tool_calls"] == 1
    assert len(protocol.requests) == 3
    wire = protocol.requests[1]
    if provider == "anthropic":
        assert "system" in wire and "tools" in wire and "input_schema" in wire["tools"][0]
    elif provider == "openai":
        assert "max_completion_tokens" in wire
    else:
        assert "max_tokens" in wire
