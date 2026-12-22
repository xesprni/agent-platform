"""真实 Worker/Saver/HTTP 验证 v3 协议装配、迁移、预览和结构化接受。

仅模型服务为本机可控合成端点；不宣称供应商推理能力已验收。
"""
from copy import deepcopy

import pytest
from runtime_fixtures import extension_by_uid
from sqlalchemy import select
from test_agent_model_attempts import core as core
from test_agent_model_attempts import endpoint as endpoint
from test_agent_worker import environment as environment

from agent_platform.adapters.agent_runtime.factory import AgentFactory
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import (
    AgentAsset,
    AgentEvent,
    AgentMessage,
    AgentProfile,
    AgentProfileRevision,
    AgentRun,
    AgentThread,
)
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.prompt_preview import PromptPreviewService
from agent_platform.modules.agents.schemas import (
    AgentBasicOptions,
    AgentConfig,
    CreateAgentCommand,
    CreateThreadCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    ModelRetryOptions,
    PromptExample,
    PromptPreviewCommand,
    PromptPreviewInput,
    RequestModelSelection,
    SendMessageCommand,
    StructuredPromptOptions,
    ThreadListQuery,
    UpdateAgentCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def prepare(environment, endpoint, *, streaming=False, structured=False):
    database, settings, _, _, actor = environment
    state, url = endpoint
    async with database.sessions() as session:
        asset = await AgentAssetService(session, settings).create_model(ModelConnectionCommand(
            name="协议真实传输", base_url=url, model_ids=["fake"], credential=ModelCredential(api_key="synthetic"),
            capabilities=ModelCapabilities(streaming=True, structured_output=True, temperature=False, top_p=False)), actor)
        config = AgentConfig(basic=AgentBasicOptions(scenario="analysis"),
            model=RequestModelSelection(connection_id=asset["id"], model_id="fake", streaming=streaming,
                request_timeout_seconds=5, retry=ModelRetryOptions(max_retries=1, backoff_seconds=0)),
            prompt=StructuredPromptOptions(input_mode="json", input_schema={"type":"object", "properties":{"count":{"type":"integer"}}, "required":["count"], "additionalProperties":False},
                task_template="分析 {input} / {scenario}", allowed_variables=["input", "scenario"],
                output_mode="json_schema" if structured else "text",
                output_schema={"type":"object","properties":{"answer":{"type":"string"}},"required":["answer"],"additionalProperties":False} if structured else None,
                examples=[PromptExample(input={"count": 1}, output={"answer":"示例"} if structured else "示例")]))
        config.execution.max_tokens = 200000
        profile = await AgentProfileService(session, settings).create(CreateAgentCommand(name="协议执行", config=config), actor)
        await AgentProfileService(session, settings).publish(profile["id"], 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    assert thread["input_mode"] == "json" and thread["prompt_protocol_version"] == 2
    accepted = await conversations.send(thread["id"], SendMessageCommand(content="补充", structured_input={"count":2}, idempotency_key="first"), actor)
    state["run_id"] = accepted["id"]
    return conversations, profile, thread, accepted, asset, config


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("structured", [False, True])
async def test_worker_four_requests_use_examples_actual_payload_and_persistent_budget(environment, endpoint, streaming, structured, monkeypatch):
    database, settings, runtime, persistence, actor = environment
    state, _ = endpoint
    state["fail_first"] = True
    graphs = []
    create_graph = AgentFactory.create
    def capture_graph(factory, build):
        graph = create_graph(factory, build)
        graphs.append(graph)
        return graph
    monkeypatch.setattr(AgentFactory, "create", capture_graph)
    conversations, _, thread, accepted, _, _ = await prepare(environment, endpoint, streaming=streaming, structured=structured)
    await AgentWorker(database, settings, runtime, persistence).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    assert len(state["requests"]) == 2
    messages = state["requests"][1]["messages"]
    assert any('"count":2' in item.get("content", "") and "analysis" in item["content"] for item in messages)
    assert sum("示例" in item.get("content", "") for item in messages) >= 2
    assert any("补充" in item.get("content", "") for item in messages)
    assert bool(state["requests"][1].get("response_format")) == structured
    async with database.sessions() as session:
        row = await extension_by_uid(session, accepted["id"])
        assert row.model_calls == 2 and row.tokens_reserved > 8
        events = (await session.scalars(select(AgentEvent).where(AgentEvent.run_id == row.run_id))).all()
        starts = sorted((item for item in events if item.type == "model.attempt.started"), key=lambda item:item.sequence)
        assert len(starts) == 2
        assert row.tokens_reserved == starts[0].payload["reserved_tokens"] + 8
        assert sum(item.type == "model.retry" for item in events) == 1
        projection = (await session.scalars(select(AgentMessage).where(AgentMessage.thread_id == select(AgentThread.id).where(AgentThread.uid == thread["id"]).scalar_subquery()))).all()
        assert not any("示例" in item.content for item in projection)
        run = await session.get(Run, row.run_id)
        assert run.inputs["structured_input"] == {"count":2}
        checkpoint_id = row.checkpoint_id
    # SDK DeltaChannel 由真实运行图重建持久值；底层字典不保证内联 messages。
    # 这里只读状态，不执行模型，也不增加请求或 checkpoint。
    assert len(graphs) == 1
    restored = await graphs[0].aget_state({"configurable":{"thread_id":checkpoint_id}})
    restored_messages = restored.values["messages"]
    assert len(restored_messages) == 2 and restored_messages[0].id == accepted["id"]
    assert not any("示例" in str(item.content) for item in restored_messages)


async def test_retry_rechecks_live_asset_before_second_network_request(environment, endpoint):
    database, settings, runtime, persistence, actor = environment
    state, _ = endpoint
    conversations, _, _, accepted, asset, _ = await prepare(environment, endpoint)
    async def revoke(index):
        if index == 1:
            async with database.sessions.begin() as session:
                row = await session.scalar(select(AgentAsset).where(AgentAsset.uid == asset["id"]))
                row.enabled = False
    state["after_request"] = revoke
    state["fail_first"] = True
    await AgentWorker(database, settings, runtime, persistence).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "FAILED" and result["error"]["code"] == "ASSET_DISABLED", result
    assert len(state["requests"]) == 1


async def test_structured_send_preview_conflicts_and_fixed_mode(environment, endpoint):
    database, settings, _, _, actor = environment
    conversations, profile, thread, accepted, _, config = await prepare(environment, endpoint)
    duplicate = await conversations.send(thread["id"], SendMessageCommand(content="补充", structured_input={"count":2}, idempotency_key="first"), actor)
    assert duplicate["id"] == accepted["id"]
    with pytest.raises(DomainError) as conflict:
        await conversations.send(thread["id"], SendMessageCommand(content="补充", structured_input={"count":3}, idempotency_key="first"), actor)
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"
    await conversations.cancel(accepted["id"], actor)
    with pytest.raises(DomainError) as invalid:
        await conversations.send(thread["id"], SendMessageCommand(structured_input={"count":"bad"}, idempotency_key="invalid"), actor)
    assert invalid.value.code == "AGENT_INPUT_INVALID"
    async with database.sessions() as session:
        preview = await PromptPreviewService(session, settings, database).preview(profile["id"], PromptPreviewCommand(
            expected_revision=1, config=config, thread_id=thread["id"], sample=PromptPreviewInput(structured_input={"count":4})), actor)
        assert '"count":4' in preview["rendered_task"] and preview["context_is_preview"] is False
        config.prompt = StructuredPromptOptions(input_mode="text")
        await AgentProfileService(session, settings).update(profile["id"], UpdateAgentCommand(expected_revision=1, config=config), actor)
    rows = await conversations.list(ThreadListQuery(profile_id=profile["id"]), actor)
    assert rows["items"][0]["input_mode"] == "json"
    assert not endpoint[0]["requests"]


async def test_legacy_config_cannot_be_loaded_or_implicitly_converted(environment):
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        service = AgentProfileService(session, settings)
        profile = await service.create(CreateAgentCommand(name="最新修订原文"), actor)
        old = await session.scalar(select(AgentProfileRevision).where(AgentProfileRevision.profile_id == select(AgentProfile.id).where(AgentProfile.uid == profile["id"]).scalar_subquery(), AgentProfileRevision.revision == 1))
        raw, original_digest = deepcopy(old.config), old.digest
        unsupported = deepcopy(raw)
        unsupported["schema_version"] = 2
        with pytest.raises(DomainError) as rejected:
            AgentConfigLoader.load(unsupported)
        assert rejected.value.code == "AGENT_SCHEMA_UNSUPPORTED"
        await session.refresh(old)
        assert old.config == raw and old.digest == original_digest


async def test_json_schedule_keeps_user_input_separate_from_trusted_window(environment, endpoint):
    from agent_platform.modules.schedules.schemas import (
        CreateScheduleCommand,
        ManualTriggerCommand,
        ScheduleParameters,
    )
    from agent_platform.modules.schedules.service import ScheduleService
    database, settings, _, _, actor = environment
    conversations, profile, _, accepted, _, _ = await prepare(environment, endpoint)
    await conversations.cancel(accepted["id"], actor)
    schedules = ScheduleService(database, settings)
    spec = CreateScheduleCommand(name="JSON分析计划", target_kind="AGENT_ANALYSIS", schedule_type="interval", interval_seconds=3600,
        enabled=False, version_mode="fixed", parameters=ScheduleParameters(profile_id=profile["id"], profile_revision=1,
            content="只分析合成数据", payload={"count":3}))
    schedule = await schedules.create(spec, actor)
    triggered = await schedules.trigger(schedule["id"], ManualTriggerCommand(idempotency_key="json-window"), actor)
    assert triggered["run_id"], triggered
    async with database.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == triggered["run_id"]))
        assert run.inputs["structured_input"] == {"count":3}
        assert run.inputs["input"] == "只分析合成数据"
        assert run.inputs["schedule_context"]["schedule_id"] == schedule["id"]
        assert "window_end" not in run.inputs["structured_input"]
    invalid = spec.model_copy(deep=True)
    invalid.parameters.payload = {"count":"bad"}
    with pytest.raises(DomainError) as error:
        await schedules.create(invalid, actor)
    assert error.value.code == "AGENT_INPUT_INVALID"


async def test_catalog_fixed_capability_overrides_pagination_and_tenant(environment, endpoint):
    from agent_platform.bootstrap.database import new_id
    from agent_platform.modules.agents.schemas import (
        ModelCatalogQuery,
        UpdateModelConnectionCommand,
    )
    database, settings, _, _, actor = environment
    _, _, _, _, asset, _ = await prepare(environment, endpoint)
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        await assets.update_model(asset["id"], UpdateModelConnectionCommand(expected_revision=1,
            model_ids=["fake", "small"], model_capabilities={"small":ModelCapabilities(streaming=False, structured_output=False, temperature=False, top_p=False)}), actor)
        catalog = await assets.model_catalog(asset["id"], ModelCatalogQuery(offset=1,limit=1), actor)
        assert catalog["total"] == 2 and catalog["items"][0]["capability_source"] == "model"
        assert catalog["items"][0]["capabilities"]["streaming"] is False
        old = await assets.model_catalog(asset["id"], ModelCatalogQuery(revision=1), actor)
        assert old["total"] == 1 and old["revision"] == 1 and old["items"][0]["capability_source"] == "connection"
        assert "credential" not in old and "api_key" not in str(old)
        with pytest.raises(DomainError) as error:
            await assets.model_catalog(asset["id"], ModelCatalogQuery(), actor.model_copy(update={"tenant_id":new_id()}))
        assert error.value.status_code == 404


async def test_live_capability_reduction_and_deployment_limit_prevent_network(environment, endpoint):
    from agent_platform.modules.agents.schemas import UpdateModelConnectionCommand
    database, settings, runtime, persistence, actor = environment
    conversations, _, _, accepted, asset, _ = await prepare(environment, endpoint, streaming=True)
    async with database.sessions() as session:
        await AgentAssetService(session, settings).update_model(asset["id"], UpdateModelConnectionCommand(expected_revision=1,
            model_capabilities={"fake":ModelCapabilities(streaming=False, structured_output=False, temperature=False, top_p=False)}), actor)
    await AgentWorker(database, settings, runtime, persistence).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["error"]["code"] == "MODEL_CAPABILITY_UNSUPPORTED"
    assert not endpoint[0]["requests"]
    conversations, _, _, accepted, _, _ = await prepare(environment, endpoint)
    tighter = settings.model_copy(update={"agent_model_retry_max_retries":0})
    await AgentWorker(database, tighter, runtime, persistence).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["error"]["code"] == "AGENT_MODEL_LIMIT"
    assert not endpoint[0]["requests"]


@pytest.mark.parametrize("streaming", [False, True])
async def test_invalid_structured_output_is_not_retried_or_success(environment, endpoint, streaming):
    database, settings, runtime, persistence, actor = environment
    endpoint[0]["invalid_output"] = True
    conversations, _, _, accepted, _, _ = await prepare(environment, endpoint, streaming=streaming, structured=True)
    await AgentWorker(database, settings, runtime, persistence).execute(accepted["id"])
    run = await conversations.get_run(accepted["id"], actor)
    assert run["status"] == "FAILED" and run["error"]["code"] == "AGENT_OUTPUT_INVALID", run
    assert len(endpoint[0]["requests"]) == 1


async def test_oversized_message_projection_is_rejected_without_partial_run(environment, endpoint):
    """32k字符合法请求仍可能超过 TEXT 字节容量；受控拒绝且无新运行/消息。"""
    database, settings, _, _, actor = environment
    conversations, profile, thread, accepted, _, config = await prepare(environment, endpoint)
    await conversations.cancel(accepted["id"], actor)
    oversized = SendMessageCommand(content="中" * 22000, structured_input={"count": 2},
                                   idempotency_key="too-many-bytes")
    with pytest.raises(DomainError) as failure:
        await conversations.send(thread["id"], oversized, actor)
    assert failure.value.code == "PAYLOAD_TOO_LARGE" and failure.value.status_code == 413
    async with database.sessions() as session:
        extensions = (await session.scalars(select(AgentRun).where(AgentRun.thread_id == select(AgentThread.id).where(AgentThread.uid == thread["id"]).scalar_subquery()))).all()
        messages = (await session.scalars(select(AgentMessage).where(AgentMessage.thread_id == select(AgentThread.id).where(AgentThread.uid == thread["id"]).scalar_subquery()))).all()
        assert len(extensions) == 1 and extensions[0].run_id == await session.scalar(select(Run.id).where(Run.uid == accepted["id"]))
        assert len(messages) == 1
        with pytest.raises(DomainError) as preview_failure:
            await PromptPreviewService(session, settings, database).preview(profile["id"],
                PromptPreviewCommand(expected_revision=1, config=config,
                    sample=PromptPreviewInput(content=oversized.content, structured_input={"count": 2})), actor)
        assert preview_failure.value.code == "PAYLOAD_TOO_LARGE"
    assert not endpoint[0]["requests"]
