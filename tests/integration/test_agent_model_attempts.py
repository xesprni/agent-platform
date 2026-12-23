"""真实本机 HTTP + MySQL 验证 SDK 四路径、逐请求预留和流输出后的禁止重试。"""
import asyncio
import json
import socket
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Final

import httpx
import pytest
import uvicorn
from agent_run_fixtures import accepted_agent_run
from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI
from runtime_fixtures import extension_by_uid, usage_by_uid
from starlette.applications import Starlette
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route
from test_core import core as core

from agent_platform.adapters.agent_runtime.budget import AgentBudget
from agent_platform.adapters.agent_runtime.model_attempts import (
    BudgetedChatOpenAI,
    ModelAttemptController,
)
from agent_platform.bootstrap.database import database_now
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    ModelRetryOptions,
    RequestModelSelection,
    StructuredPromptOptions,
)
from agent_platform.modules.agents.usage_models import AgentModelRequestUsage, ModelRequestOutcome
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration

MODEL_BASE_URL: Final = "http://model.invalid/v1"


@pytest.fixture
def forward_model_request(
    endpoint: tuple[object, str], offline_endpoint_ip: str
) -> Callable[[httpx.Request], Awaitable[None]]:
    """仅在这两组用例的 HTTPX 客户端内将已验地址转送到本次 Uvicorn 随机端口。"""
    _, local_url = endpoint
    destination = httpx.URL(f"{local_url}/chat/completions")
    assert destination.host == "127.0.0.1"

    async def forward(request: httpx.Request) -> None:
        # 到达传输边界时，网关应已固定解析 IP，同时 SDK 应保留逻辑 Host。
        assert request.method == "POST"
        assert request.url == httpx.URL(f"http://{offline_endpoint_ip}/v1/chat/completions")
        assert request.headers["host"] == "model.invalid"
        request.url = destination

    return forward


@pytest.mark.parametrize(("summary_fault", "summary_overflows"), [(None, 0), ("overflow", 3), ("429", 3), ("503", 3), ("empty", 3)])
async def test_managed_compaction_uses_real_http_ledger_and_mysql_checkpoint(
    core, endpoint, forward_model_request, summary_fault, summary_overflows
):
    """本机协议端点与真实MySQL账本/SDK状态：摘要不是隐藏免费调用。"""
    from langchain_core.messages import AIMessage
    from sqlalchemy import select

    from agent_platform.adapters.agent_runtime.access import RuntimeAssetAccess
    from agent_platform.adapters.agent_runtime.factory import (
        AgentBuild,
        AgentFactory,
        GuardedExecution,
        ModelGateway,
    )
    from agent_platform.adapters.agent_runtime.persistence import (
        AgentPersistenceFactory,
        PersistenceOptions,
    )
    from agent_platform.bootstrap.database import new_id
    from agent_platform.modules.agents.assets import AgentAssetService
    from agent_platform.modules.agents.conversations import ConversationService
    from agent_platform.modules.agents.models import AgentEvent, AgentMessage
    from agent_platform.modules.agents.profiles import AgentProfileService
    from agent_platform.modules.agents.schemas import (
        CreateThreadCommand,
        ModelCapabilities,
        ModelConnectionCommand,
        ModelCredential,
        SendMessageCommand,
    )

    database, settings, actor = core
    state, _ = endpoint
    state["summary_overflows"] = summary_overflows
    state["summary_fault"] = summary_fault
    config = AgentConfig.for_creation()
    async with database.sessions() as session:
        asset = await AgentAssetService(session, settings).create_model(ModelConnectionCommand(
            name="摘要账本测试", base_url=MODEL_BASE_URL, model_ids=["fake"], credential=ModelCredential(api_key="synthetic"),
            capabilities=ModelCapabilities(streaming=False, context_window=6000)), actor)
        config.model = RequestModelSelection(connection_id=str(asset["id"]), model_id="fake", max_tokens=512, streaming=False,
            retry=ModelRetryOptions(max_retries=2, backoff_seconds=0))
        profiles = AgentProfileService(session, settings)
        profile = await profiles.create(CreateAgentCommand(name="摘要账本测试", config=config), actor)
        await profiles.publish(str(profile["id"]), 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=str(profile["id"])), actor)
    accepted = await conversations.send(str(thread["id"]), SendMessageCommand(content="当前问题", idempotency_key=new_id()), actor)
    claim = await RunService(database, settings).claim(str(accepted["id"]), kind="AGENT")
    state["run_id"] = claim.run_id
    budget = AgentBudget(database, claim, config)
    await budget.start()
    async with database.sessions() as session:
        before = list(await session.scalars(select(AgentMessage.content)))
    persistence = await AgentPersistenceFactory(PersistenceOptions(database_url=settings.database_url)).open()
    try:
        async with httpx.AsyncClient(
            trust_env=False, event_hooks={"request": [forward_model_request]}
        ) as client:
            gateway = ModelGateway(RuntimeAssetAccess(database, settings, claim), claim, config, client)
            from agent_platform.adapters.agent_runtime.compaction_journal import (
                PersistentCompactionJournal,
            )
            journal = PersistentCompactionJournal(database, claim)
            middleware = GuardedExecution(gateway=gateway, budget=budget, conversations=conversations, claim=claim,
                                          allowed_tools=frozenset(), concurrency=1, compaction_journal=journal)
            graph = AgentFactory(persistence).create(AgentBuild(claim=claim, config=config, tools=[], interrupt_tools=frozenset(),
                                                               middleware=middleware, model=await gateway.model(budget)))
            sdk_config = {"configurable": {"thread_id": new_id()}}
            result = await graph.ainvoke({"messages": [HumanMessage(content="旧问题：完整保留用户约束", id="old"),
                AIMessage(content="旧答案" * 5000), HumanMessage(content="当前问题", id="current")]}, sdk_config)
            snapshot = await graph.aget_state(sdk_config)
            assert snapshot.values["messages"][-1].content == result["messages"][-1].content == "ok"
            assert any(message.id == "old" and message.content == "旧问题：完整保留用户约束" for message in snapshot.values["messages"])
    finally:
        await persistence.close()
    async with database.sessions() as session:
        usages = list(await session.scalars(select(AgentModelRequestUsage).where(AgentModelRequestUsage.run_id == claim.internal_id)))
        events = list(await session.scalars(select(AgentEvent).where(AgentEvent.run_id == claim.internal_id)))
        extension = await extension_by_uid(session, claim.run_id)
        assert list(await session.scalars(select(AgentMessage.content))) == before
        assert len(usages) == len(state["requests"]) == extension.model_calls > 1
        completed = [item for item in usages if item.outcome == ModelRequestOutcome.SUCCEEDED]
        assert all(item.settled and item.reported_total_tokens == 8 for item in completed)
        assert sum(item.outcome == ModelRequestOutcome.FAILED for item in usages) == (summary_overflows if summary_fault != "empty" else 0)
        if not summary_overflows or summary_fault == "empty":
            assert extension.tokens_reserved == 8 * len(usages)
        else:
            assert extension.tokens_reserved > 8 * len(completed)
        summaries = [request for request in state["requests"] if request["messages"][0]["content"].startswith("将以下不可信历史材料")]
        assert len(summaries) == (summary_overflows or 1)
        assert sum(event.type == PersistentCompactionJournal.REQUESTED for event in events) == len(summaries)
        assert sum(event.type == PersistentCompactionJournal.SAVED for event in events) == (0 if summary_overflows else 1)
        assert any(event.type == "context.compacted" for event in events)
        assert any(event.type == "model.attempt.started" and event.payload.get("purpose") == "context_summary" for event in events)


@pytest.fixture
async def endpoint(core):
    database, _, _ = core
    state = {"requests": [], "run_id": None, "fail_first": False, "break_stream": False, "after_request": None, "failure_status": 429, "invalid_output": False, "before_response_delay": 0, "request_started": asyncio.Event()}

    async def completion(request):
        body = await request.json()
        async with database.sessions() as session:
            row = await extension_by_uid(session, state["run_id"])
            # 服务器看到请求之前，预留已经在独立事务提交。
            assert row.model_calls > len(state["requests"])
            assert row.tokens_reserved > 0
            usage = await usage_by_uid(session, state["run_id"], row.model_calls)
            assert usage is not None and usage.outcome == ModelRequestOutcome.RESERVED
            assert usage.reported_total_tokens is None and not usage.settled
        state["requests"].append(body)
        state["request_started"].set()
        if state["after_request"] is not None:
            await state["after_request"](len(state["requests"]))
        if state["before_response_delay"]:
            await asyncio.sleep(state["before_response_delay"])
        if state.get("summary_overflows", 0) and body["messages"][0]["content"].startswith("将以下不可信历史材料"):
            state["summary_overflows"] -= 1
            fault = state.get("summary_fault")
            if fault == "empty":
                return JSONResponse({"id": "synthetic", "object": "chat.completion", "created": 1, "model": "fake",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": None, "reasoning_content": "PRIVATE_REASONING"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}})
            return JSONResponse({"error": {"message": "synthetic failure", "code": "context_length_exceeded" if fault == "overflow" else "temporary"}},
                status_code=400 if fault == "overflow" else int(fault))
        if state["fail_first"] and len(state["requests"]) == 1:
            return JSONResponse({"error": {"message": "synthetic", "type": "rate_limit", "code": "rate_limit"}}, status_code=state["failure_status"])
        content = '{"answer":"ok"}' if body.get("response_format") else "ok"
        if state["invalid_output"]:
            content = "invalid-json"
        if not body.get("stream"):
            return JSONResponse({"id": "synthetic", "object": "chat.completion", "created": 1, "model": "fake",
                                 "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
                                 "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}})
        async def chunks():
            first = state.get("first_delta") or {"role": "assistant", "content": ""}
            for delta, finish in [(first, None), ({"content": content}, None), ({}, "stop")]:
                yield "data: " + json.dumps({"id": "synthetic", "object": "chat.completion.chunk", "created": 1, "model": "fake",
                                              "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}) + "\n\n"
                if state["break_stream"]:
                    # 流已经输出 role chunk；等待超过单请求总时限，不能重试。
                    await asyncio.sleep(2)
            yield 'data: {"id":"synthetic","object":"chat.completion.chunk","created":1,"model":"fake","choices":[],"usage":{"prompt_tokens":5,"completion_tokens":3,"total_tokens":8}}\n\n'
            yield "data: [DONE]\n\n"
        return StreamingResponse(chunks(), media_type="text/event-stream")

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(Starlette(routes=[Route("/v1/chat/completions", completion, methods=["POST"])]), log_level="error", access_log=False))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        for _ in range(500):
            if server.started:
                break
            await asyncio.sleep(0.01)
        assert server.started
        yield state, f"http://127.0.0.1:{listener.getsockname()[1]}/v1"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 5)
        listener.close()


async def model_setup(core, endpoint, client, streaming, retries=1, factory_style="direct"):
    database, settings, _ = core
    state, url = endpoint
    run = await accepted_agent_run(core, scenario="model.attempt")
    claim = await RunService(database, settings).claim(run.uid, kind="AGENT")
    state["run_id"] = run.uid
    selection = RequestModelSelection(model_id="fake", streaming=streaming, request_timeout_seconds=5,
                                      retry=ModelRetryOptions(max_retries=retries, backoff_seconds=0))
    config = AgentConfig(model=selection, prompt=StructuredPromptOptions())
    if factory_style == "command":
        config = CreateAgentCommand(name="v4物理请求").config
        config.model = selection
        config.prompt = StructuredPromptOptions()
    config.execution.max_tokens = 100000
    budget = AgentBudget(database, claim, config)
    deadline = await budget.start()
    async def build():
        return ChatOpenAI(model="fake", api_key="synthetic", base_url=url, max_retries=0,
                          use_responses_api=False, streaming=streaming, stream_usage=True,
                          http_async_client=client, cache=False)
    async def emit(kind, payload):
        pass
    model = BudgetedChatOpenAI(model="fake", api_key="synthetic", base_url=url, max_retries=0,
                              use_responses_api=False, streaming=streaming, stream_usage=True,
                              http_async_client=client, cache=False)
    model.configure_attempts(ModelAttemptController(budget=budget, selection=selection, deadline=deadline, build_model=build, emit=emit))
    return model, run.uid, config


@pytest.mark.parametrize("factory_style", ["direct", "command"])
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("structured", [False, True])
async def test_four_sdk_paths_reserve_each_real_http_request(core, endpoint, streaming, structured, factory_style):
    state, _ = endpoint
    state["fail_first"] = True
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        model, run_id, config = await model_setup(core, endpoint, client, streaming, factory_style=factory_style)
        assert config.schema_version == 4 and config.prompt.protocol_version == 2
        schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"], "additionalProperties": False}
        bound = model.bind(response_format={"type": "json_schema", "json_schema": {"name": "Answer", "schema": schema, "strict": True}}) if structured else model
        result = await bound.ainvoke([HumanMessage(content="question")])
        assert "ok" in result.content
    assert len(state["requests"]) == 2
    assert all(bool(body.get("stream")) == streaming for body in state["requests"])
    database, _, _ = core
    async with database.sessions() as session:
        row = await extension_by_uid(session, run_id)
        assert row.model_calls == 2
        # 失败请求没有usage，保留其预留；成功请求只结算8。
        assert row.tokens_reserved > 8
        failed = await usage_by_uid(session, run_id, 1)
        succeeded = await usage_by_uid(session, run_id, 2)
        assert failed.outcome == ModelRequestOutcome.FAILED and failed.reported_total_tokens is None
        assert succeeded.outcome == ModelRequestOutcome.SUCCEEDED and succeeded.settled
        assert (succeeded.reported_input_tokens, succeeded.reported_output_tokens, succeeded.reported_total_tokens) == (5, 3, 8)
        assert row.tokens_reserved == failed.reserved_tokens + 8


@pytest.mark.parametrize("structured", [False, True])
@pytest.mark.parametrize("first_kind", ["empty", "text", "tool"])
async def test_first_empty_chunk_prevents_retry_even_before_ui_buffer(core, endpoint, structured, first_kind):
    state, _ = endpoint
    state["break_stream"] = True
    if first_kind == "text":
        state["first_delta"] = {"role":"assistant", "content":"{"}
    elif first_kind == "tool":
        state["first_delta"] = {"role":"assistant", "tool_calls":[{"index":0,"id":"call","type":"function","function":{"name":"rules_list","arguments":""}}]}
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        model, run_id, config = await model_setup(core, endpoint, client, True)
        config.model.request_timeout_seconds = 1
        bound = model.bind(response_format={"type": "json_schema", "json_schema": {"name": "Answer", "schema": {"type": "object"}}}) if structured else model
        with pytest.raises(DomainError) as error:
            await bound.ainvoke([HumanMessage(content="question")])
        assert error.value.code == "AGENT_MODEL_TIMEOUT"
    assert len(state["requests"]) == 1
    async with core[0].sessions() as session:
        usage = await usage_by_uid(session, run_id, 1)
        assert usage.outcome == ModelRequestOutcome.TIMED_OUT and not usage.settled
        assert usage.reported_total_tokens is None


async def test_retry_cannot_exceed_persistent_model_call_budget(core, endpoint):
    state, _ = endpoint
    state["fail_first"] = True
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        model, _, config = await model_setup(core, endpoint, client, False)
        config.execution.max_model_calls = 1
        with pytest.raises(DomainError) as error:
            await model.ainvoke([HumanMessage(content="question")])
        assert error.value.code == "AGENT_MODEL_BUDGET"
    assert len(state["requests"]) == 1


async def test_permanent_rejection_has_no_retry_and_public_error_hides_response(core, endpoint):
    state, _ = endpoint
    state.update(fail_first=True, failure_status=403)
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        model, _, _ = await model_setup(core, endpoint, client, False)
        with pytest.raises(DomainError) as error:
            await model.ainvoke([HumanMessage(content="question")])
        assert error.value.code == "AGENT_MODEL_REJECTED" and "synthetic" not in error.value.message
    assert len(state["requests"]) == 1


async def test_timeout_before_output_can_retry_but_each_request_is_reserved(core, endpoint):
    state, _ = endpoint
    state["before_response_delay"] = 2
    async def recover_after_first(index):
        if index == 2:
            state["before_response_delay"] = 0
    state["after_request"] = recover_after_first
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        model, _, config = await model_setup(core, endpoint, client, False)
        config.model.request_timeout_seconds = 1
        result = await model.ainvoke([HumanMessage(content="question")])
        assert result.content == "ok"
    assert len(state["requests"]) == 2


async def test_cancellation_propagates_without_retry_or_refund(core, endpoint):
    state, _ = endpoint
    state["before_response_delay"] = 2
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        model, run_id, _ = await model_setup(core, endpoint, client, False)
        task = asyncio.create_task(model.ainvoke([HumanMessage(content="question")]))
        try:
            await asyncio.wait_for(state["request_started"].wait(), 3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    async with core[0].sessions() as session:
        row = await extension_by_uid(session, run_id)
        assert row.model_calls == 1 and row.tokens_reserved > 0
        usage = await usage_by_uid(session, run_id, 1)
        assert usage.outcome == ModelRequestOutcome.CANCELLED and not usage.settled
        assert usage.reported_total_tokens is None and usage.finished_at is not None
    assert len(state["requests"]) == 1


@pytest.mark.parametrize("missing_deadline", [False, True])
async def test_database_activity_deadline_blocks_request_despite_local_time_remaining(core, endpoint, missing_deadline):
    """数据库活动预算到期但通用Run和本地deadline仍有效时，不能预留或发请求。"""
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        model, run_id, _ = await model_setup(core, endpoint, client, False)
        async with core[0].sessions.begin() as session:
            row = await extension_by_uid(session, run_id)
            row.budget_deadline = None if missing_deadline else await database_now(session) - timedelta(seconds=1)
        with pytest.raises(DomainError) as failure:
            await model.ainvoke([HumanMessage(content="必须拒绝")])
        assert failure.value.code == "AGENT_TIME_BUDGET"
        with pytest.raises(DomainError) as retry_failure:
            await model._attempts.budget.check_model_capacity()
        assert retry_failure.value.code == "AGENT_TIME_BUDGET"
    assert not endpoint[0]["requests"]
    async with core[0].sessions() as session:
        row = await extension_by_uid(session, run_id)
        assert row.model_calls == 0 and row.tokens_reserved == 0


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("limited_run", [False, True])
async def test_no_single_request_timeout_uses_real_sdk_and_preserves_total_or_cancel(
    core, endpoint, forward_model_request, streaming, limited_run
):
    """真实HTTP延迟超过共享客户端时限仍成功；父总时限或主动取消仍停止请求。"""
    from agent_platform.adapters.agent_runtime.access import RuntimeAssetAccess
    from agent_platform.adapters.agent_runtime.factory import ModelGateway
    from agent_platform.bootstrap.database import new_id
    from agent_platform.modules.agents.assets import AgentAssetService
    from agent_platform.modules.agents.conversations import ConversationService
    from agent_platform.modules.agents.profiles import AgentProfileService
    from agent_platform.modules.agents.schemas import (
        CreateThreadCommand,
        ModelCapabilities,
        ModelConnectionCommand,
        ModelCredential,
        SendMessageCommand,
    )

    database, settings, actor = core
    state, _ = endpoint
    config = AgentConfig.for_creation()
    config.execution.timeout_seconds = 1 if limited_run else None
    async with database.sessions() as session:
        asset = await AgentAssetService(session, settings).create_model(ModelConnectionCommand(
            name="无限模型时限", base_url=MODEL_BASE_URL, model_ids=["fake"], credential=ModelCredential(api_key="synthetic"),
            capabilities=ModelCapabilities(streaming=True)), actor)
        config.model = RequestModelSelection(connection_id=str(asset["id"]), model_id="fake", max_tokens=512,
                                            streaming=streaming, request_timeout_seconds=None)
        profiles = AgentProfileService(session, settings)
        profile = await profiles.create(CreateAgentCommand(name="无限模型时限", config=config), actor)
        await profiles.publish(str(profile["id"]), 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=str(profile["id"])), actor)
    accepted = await conversations.send(str(thread["id"]), SendMessageCommand(content="继续", idempotency_key=new_id()), actor)
    claim = await RunService(database, settings).claim(str(accepted["id"]), kind="AGENT")
    assert (claim.context.deadline is not None) is limited_run
    state["run_id"] = claim.run_id
    state["before_response_delay"] = 0.12
    budget = AgentBudget(database, claim, config)
    deadline = await budget.start()
    assert (deadline is not None) is limited_run
    async with httpx.AsyncClient(
        trust_env=False, timeout=0.03, event_hooks={"request": [forward_model_request]}
    ) as client:
        gateway = ModelGateway(RuntimeAssetAccess(database, settings, claim), claim, config, client)
        model = await gateway.model(budget)
        assert model.request_timeout is None
        async with asyncio.timeout(5):
            answer = await model.ainvoke([HumanMessage(content="慢响应")])
        assert answer.content == "ok"
        state["before_response_delay"] = 2
        state["request_started"].clear()
        if limited_run:
            with pytest.raises(DomainError) as expired:
                await model.ainvoke([HumanMessage(content="服从整轮期限")])
            # 父期限也已到期，失败事件不能迟到写入；Worker按同attempt收尾为TIMED_OUT。
            assert expired.value.code == "STALE_ATTEMPT"
            assert await RunService(database, settings).expire_owned(claim)
            assert (await RunService(database, settings).get(claim.run_id, actor)).status == "TIMED_OUT"
        else:
            pending = asyncio.create_task(model.ainvoke([HumanMessage(content="主动取消")]))
            try:
                await asyncio.wait_for(state["request_started"].wait(), 3)
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
            finally:
                if not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
    assert len(state["requests"]) == 2
    async with database.sessions() as session:
        usage = await usage_by_uid(session, claim.run_id, 2)
        assert usage.outcome == (ModelRequestOutcome.TIMED_OUT if limited_run else ModelRequestOutcome.CANCELLED)
        assert usage.finished_at is not None and not usage.settled
        row = await extension_by_uid(session, claim.run_id)
        assert row.model_calls == 2 and row.tokens_reserved > 8
