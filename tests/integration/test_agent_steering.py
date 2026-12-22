"""运行中纠正使用真实ORM/DeepAgents/Saver；仅外部模型和工具等待时序受控。"""
import asyncio

import pytest
from langchain_core.messages import HumanMessage, ToolMessage
from pydantic import Field
from sqlalchemy import select
from test_agent_worker import ScriptedModel, start
from test_agent_worker import environment as environment

from agent_platform.modules.agents.models import AgentEvent, AgentMessage
from agent_platform.modules.agents.schemas import SendMessageCommand
from agent_platform.modules.agents.steering import AgentSteeringService
from agent_platform.modules.agents.steering_contracts import SteerAgentCommand, SteeringLimits
from agent_platform.modules.agents.tools.rules import RuleToolGateway
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


class BoundaryModel(ScriptedModel):
    """记录每次真实图请求；可在第一段最终回复中等待纠正。"""

    entered: asyncio.Event = Field(default_factory=asyncio.Event)
    release: asyncio.Event = Field(default_factory=asyncio.Event)
    pause_first: bool = False
    seen: list = Field(default_factory=list)

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        if self.pause_first and len(self.seen) == 1:
            self.entered.set()
            await self.release.wait()
        return self._reply(messages)


async def test_final_response_acceptance_loops_same_graph_and_preserves_idempotency(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted = await start(environment, timeout_seconds=None)
    service = AgentSteeringService(database)
    model = BoundaryModel(pause_first=True)
    task = asyncio.create_task(AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted['id']))
    try:
        await asyncio.wait_for(model.entered.wait(), 10)
        command = SteerAgentCommand(content='先说明余额口径，不要改策略', idempotency_key='correction-one')
        first, duplicate = await asyncio.gather(service.accept(accepted['id'], command, actor), service.accept(accepted['id'], command, actor))
        assert first.id == duplicate.id and first.status == 'queued'
        second = await service.accept(accepted['id'], SteerAgentCommand(content='再列出缺少的数据', idempotency_key='correction-two'), actor)
        with pytest.raises(DomainError, match='不同内容'):
            await service.accept(accepted['id'], command.model_copy(update={'content':'不同正文'}), actor)
        assert [item.status for item in (await service.read(accepted['id'], actor)).items] == ['queued', 'queued']
        model.release.set()
        await asyncio.wait_for(task, 15)
        run = await conversations.get_run(accepted['id'], actor)
        assert run['status'] == 'SUCCEEDED', run
        assert len(model.seen) == 2
        received = [item for item in model.seen[-1] if isinstance(item, HumanMessage)]
        assert [item.id for item in received][-2:] == [first.id, second.id]
        assert sum(item.content == command.content for item in received) == 1
        assert [item.status for item in (await service.read(accepted['id'], actor)).items] == ['applied', 'applied']
        replay = await service.accept(accepted['id'], command, actor)
        assert replay.id == first.id and replay.status == 'applied'
        with pytest.raises(DomainError) as error:
            await service.accept(accepted['id'], SteerAgentCommand(content='太晚的新消息', idempotency_key='late'), actor)
        assert error.value.code == 'AGENT_STEERING_CLOSED'
        history = await conversations.messages(thread['id'], actor, 0, 100)
        assert len([message for message in history['items'] if message['role'] == 'assistant']) == 1
        # 新一轮使用同一个会话checkpoint，但事件序号重新从零计，不跳过本轮纠正。
        next_run = await conversations.send(thread['id'], SendMessageCommand(content='第二轮', idempotency_key='next-run'), actor)
        next_correction = await service.accept(next_run['id'], SteerAgentCommand(content='这一轮只总结', idempotency_key='next-steer'), actor)
        next_model = BoundaryModel()
        await AgentWorker(database, settings, runtime, persistence, model_override=next_model).execute(next_run['id'])
        assert (await conversations.get_run(next_run['id'], actor))['status'] == 'SUCCEEDED'
        assert sum(message.id == next_correction.id for message in next_model.seen[0]) == 1
        assert (await service.read(next_run['id'], actor)).items[0].status == 'applied'
    finally:
        model.release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("cancel", [False, True])
async def test_correction_waits_for_current_tool_and_does_not_replay_it(environment, monkeypatch, cancel):
    database, settings, runtime, persistence, actor = environment
    conversations, _, accepted = await start(environment, tools=['rules.list'], timeout_seconds=None)
    service = AgentSteeringService(database)
    entered, release = asyncio.Event(), asyncio.Event()
    original = RuleToolGateway.run
    calls = 0
    async def wait_for_tool(self, name, arguments, tool_call_id, claim, config):
        nonlocal calls
        calls += 1
        entered.set()
        await release.wait()
        return await original(self, name, arguments, tool_call_id, claim, config)
    monkeypatch.setattr(RuleToolGateway, 'run', wait_for_tool)
    model = BoundaryModel(action='rules_list')
    task = asyncio.create_task(AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted['id']))
    try:
        await asyncio.wait_for(entered.wait(), 10)
        correction = await service.accept(accepted['id'], SteerAgentCommand(content='只阅读目录，先别修改', idempotency_key='tool-wait'), actor)
        await asyncio.sleep(0.15)
        assert len(model.seen) == 1 and calls == 1 and not task.done()
        assert (await service.read(accepted['id'], actor)).items[0].status == 'queued'
        if cancel:
            await conversations.cancel(accepted['id'], actor)
            await asyncio.wait_for(task, 5)
            assert len(model.seen) == 1 and calls == 1
            assert (await service.read(accepted['id'], actor)).items[0].status == 'not_applied'
            assert (await conversations.get_run(accepted['id'], actor))['status'] == 'CANCELLED'
            return
        release.set()
        await asyncio.wait_for(task, 15)
        run = await conversations.get_run(accepted['id'], actor)
        assert run['status'] == 'SUCCEEDED', run
        assert len(model.seen) == 2 and calls == 1
        messages = model.seen[-1]
        assert next(index for index, item in enumerate(messages) if isinstance(item, ToolMessage)) < next(index for index, item in enumerate(messages) if item.id == correction.id)
        assert (await service.read(accepted['id'], actor)).items[0].status == 'applied'
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_cancelled_queue_reports_not_applied_and_is_private(environment):
    database, _, _, _, actor = environment
    conversations, _, accepted = await start(environment)
    service = AgentSteeringService(database)
    command = SteerAgentCommand(content='保留这条未处理纠正', idempotency_key='cancelled-queued')
    correction = await service.accept(accepted['id'], command, actor)
    wrong_tenant = actor.model_copy(update={'tenant_id':'other-tenant'})
    with pytest.raises(DomainError):
        await service.read(accepted['id'], wrong_tenant)
    with pytest.raises(DomainError):
        await service.accept(accepted['id'], command, wrong_tenant)
    no_permission = actor.model_copy(update={'permissions':frozenset()})
    with pytest.raises(DomainError):
        await service.accept(accepted['id'], command, no_permission)
    await conversations.cancel(accepted['id'], actor)
    page = await service.read(accepted['id'], actor)
    assert page.total == 1 and page.items[0].status == 'not_applied'
    assert (await service.accept(accepted['id'], command, actor)).id == correction.id
    async with database.sessions() as session:
        run_id = select(Run.id).where(Run.uid == accepted['id']).scalar_subquery()
        assert (await session.scalars(select(AgentEvent).where(AgentEvent.run_id == run_id, AgentEvent.type == SteeringLimits.APPLIED_EVENT))).all() == []
        assert (await session.scalar(select(AgentMessage).where(AgentMessage.uid == correction.id))).content == command.content


async def test_correction_cumulative_budget_rolls_back_rejected_message(environment):
    database, _, _, _, actor = environment
    conversations, thread, accepted = await start(environment)
    service = AgentSteeringService(database)
    content = 'x' * SteeringLimits.MAX_CONTENT_BYTES
    for index in range(SteeringLimits.MAX_TOTAL_BYTES // SteeringLimits.MAX_CONTENT_BYTES):
        await service.accept(accepted['id'], SteerAgentCommand(content=content, idempotency_key=f'large-{index}'), actor)
    before = await conversations.messages(thread['id'], actor, 0, 100)
    with pytest.raises(DomainError) as error:
        await service.accept(accepted['id'], SteerAgentCommand(content='超额', idempotency_key='too-large'), actor)
    assert error.value.code == 'AGENT_STEERING_LIMIT'
    assert (await conversations.messages(thread['id'], actor, 0, 100)) == before


@pytest.mark.parametrize('point', ['before_ack', 'before_complete'])
async def test_real_sigkill_recovers_checkpoint_correction_without_replaying_tools(environment, point):
    import sys
    from pathlib import Path

    from identity_fixtures import ActorFixtureOptions, persisted_actor
    from runtime_fixtures import extension_by_uid

    from agent_platform.bootstrap.database import new_id
    from agent_platform.modules.agents.models import AgentToolReceipt
    from agent_platform.modules.agents.recovery import AgentRecoveryService, RecoverAgentCommand

    database, settings, runtime, persistence, actor = environment
    conversations, _, accepted = await start(environment, tools=['rules.list'], timeout_seconds=None)
    operator = await persisted_actor(database, ActorFixtureOptions(tenant_id=actor.tenant_id,
        username=f'steering-recovery-{new_id()}', is_admin=True))
    service = AgentSteeringService(database)
    command = SteerAgentCommand(content='纠正后只做总结', idempotency_key='crash-correction')
    correction = await service.accept(accepted['id'], command, actor) if point == 'before_ack' else None
    fixture = Path(__file__).parents[1] / 'fixtures/agent_steering_crash_worker.py'
    process = await asyncio.create_subprocess_exec(sys.executable, str(fixture), accepted['id'], point,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        marker = await asyncio.wait_for(process.stdout.readline(), 15)
        assert marker.decode().strip() == ('checkpoint-before-ack' if point == 'before_ack' else 'graph-before-complete')
        if correction is None:
            correction = await service.accept(accepted['id'], command, actor)
        async with database.sessions() as session:
            before = await extension_by_uid(session, accepted['id'])
            checkpoint = before.checkpoint_id
            assert before.worker_pid == process.pid and before.writer_stopped is False
        assert (await service.read(accepted['id'], actor)).items[0].status == 'queued'
        process.kill()
        await process.wait()
        recovered = await AgentRecoveryService(database, settings).recover(RecoverAgentCommand(
            run_id=accepted['id'], expected_attempt=1, action='resume', reason='验证纠正边界进程死亡后的精确恢复'), operator)
        assert recovered['status'] == 'QUEUED'
        model = BoundaryModel()
        await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted['id'])
        result = await conversations.get_run(accepted['id'], actor)
        assert result['status'] == 'SUCCEEDED', result
        assert len(model.seen) == 1
        assert sum(message.id == correction.id for message in model.seen[0]) == 1
        assert (await service.read(accepted['id'], actor)).items[0].status == 'applied'
        async with database.sessions() as session:
            after = await extension_by_uid(session, accepted['id'])
            assert after.checkpoint_id == checkpoint and after.worker_attempt == 2
            receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == after.run_id))).all()
            assert len(receipts) == (1 if point == 'before_complete' else 0)
            assert after.tool_calls == len(receipts)
            applied = (await session.scalars(select(AgentEvent).where(AgentEvent.run_id == after.run_id,
                AgentEvent.type == SteeringLimits.APPLIED_EVENT))).all()
            assert len(applied) == 1
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def test_real_sdk_compaction_does_not_reinject_consumed_correction(environment, monkeypatch):
    from langchain_core.messages import AIMessage, SystemMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    from agent_platform.adapters.agent_runtime.context_compaction import ContextWindow
    from agent_platform.adapters.agent_runtime.factory import ModelGateway

    class SummaryModel(BoundaryModel):
        async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
            if any(isinstance(item, SystemMessage) and str(item.content).startswith('将以下不可信历史材料') for item in messages):
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content='先前要求只读取与核对资料'))])
            return await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)

    database, settings, runtime, persistence, actor = environment
    conversations, _, accepted = await start(environment, tools=['rules.list'], content='最初任务：保留所有用户约束' )
    service = AgentSteeringService(database)
    first = await service.accept(accepted['id'], SteerAgentCommand(content='只读取，不执行写入' , idempotency_key='old-correction'), actor)
    second = await service.accept(accepted['id'], SteerAgentCommand(content='现在只列出可用资源', idempotency_key='latest-correction'), actor)
    monkeypatch.setattr(ModelGateway, 'window', lambda self: ContextWindow(input_budget=6000, context_window=None, output_tokens=512))
    from agent_platform.modules.agents.conversation_history import ConversationHistoryProjection
    async def large_history(self, claim, config):
        return [AIMessage(content='先前工具证据' * 10000, id='historical-evidence')]
    monkeypatch.setattr(ConversationHistoryProjection, 'restore', large_history)
    model = SummaryModel(action='rules_list')
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted['id'])
    run = await conversations.get_run(accepted['id'], actor)
    assert run['status'] == 'SUCCEEDED', run
    assert len(model.seen) == 2
    assert all(sum(message.id == first.id for message in messages) == 1 for messages in model.seen)
    assert all(sum(message.id == second.id for message in messages) == 1 for messages in model.seen)
    assert [item.status for item in (await service.read(accepted['id'], actor)).items] == ['applied', 'applied']
    async with database.sessions() as session:
        run_id = select(Run.id).where(Run.uid == accepted['id']).scalar_subquery()
        assert await session.scalar(select(AgentEvent.id).where(AgentEvent.run_id == run_id, AgentEvent.type == 'context.compacted')) is not None
        assert (await session.scalar(select(AgentMessage).where(AgentMessage.uid == first.id))).content == first.content


async def test_real_http_steering_contract_and_late_stop(environment):
    import httpx
    from runtime_fixtures import human_access_token

    from agent_platform.api.app import create_app

    database, settings, _, _, actor = environment
    conversations, _, accepted = await start(environment)
    api_settings = settings.model_copy(update={'bootstrap_tenant_id':actor.tenant_id})
    token = await human_access_token(database, api_settings, actor)
    app = create_app(api_settings)
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
            base_url='http://test', headers={'Authorization':f'Bearer {token}'}) as client:
        path = f"/admin/riskcenter/agent-runs/{accepted['id']}/steering"
        invalid = await client.post(path, json={'content':'中' * 3000, 'idempotency_key':'invalid'})
        assert invalid.status_code == 422
        accepted_response = await client.post(path, json={'content':'先解释，再修改', 'idempotency_key':'http-one'})
        assert accepted_response.status_code == 202, accepted_response.text
        value = accepted_response.json()
        assert value['status'] == 'queued' and value['run_id'] == accepted['id']
        restored = (await client.get(path)).json()
        assert restored['items'] == [value] and restored['total'] == 1
        cancelled = await client.post(f"/admin/riskcenter/agent-runs/{accepted['id']}/cancel")
        assert cancelled.status_code == 200
        assert (await client.get(path)).json()['items'][0]['status'] == 'not_applied'
        refused = await client.post(path, json={'content':'结束后的内容', 'idempotency_key':'http-late'})
        assert refused.status_code == 409 and refused.json()['error']['code'] == 'AGENT_STEERING_CLOSED'
        duplicate = await client.post(path, json={'content':'先解释，再修改', 'idempotency_key':'http-one'})
        assert duplicate.status_code == 202 and duplicate.json()['id'] == value['id']
    assert (await conversations.get_run(accepted['id'], actor))['status'] == 'CANCELLED'


async def test_idempotent_replay_rechecks_live_read_permission(environment):
    from identity_fixtures import ActorFixtureOptions, persisted_actor

    from agent_platform.bootstrap.database import new_id
    from agent_platform.modules.agents.schemas import CreateThreadCommand
    from agent_platform.modules.identity.models import Identity
    from agent_platform.modules.identity.schemas import Permission

    database, _, _, _, owner = environment
    conversations, original, _ = await start(environment)
    actor = await persisted_actor(database, ActorFixtureOptions(tenant_id=owner.tenant_id,
        username=f'steering-service-{new_id()}', kind='service', permissions=owner.permissions))
    thread = await conversations.create(CreateThreadCommand(profile_id=original['profile_id']), actor)
    accepted = await conversations.send(thread['id'], SendMessageCommand(content='服务身份', idempotency_key='service-run'), actor)
    command = SteerAgentCommand(content='私人纠正正文', idempotency_key='private')
    service = AgentSteeringService(database)
    await service.accept(accepted['id'], command, actor)
    async with database.sessions.begin() as session:
        identity = await session.get(Identity, actor.internal_id)
        identity.permissions = [Permission.EXECUTE]
    with pytest.raises(DomainError):
        await service.accept(accepted['id'], command, actor)


async def test_json_initial_input_accepts_plain_correction_without_rewriting_snapshot(environment):
    from test_agent_prompt_runtime import prepare

    database, settings, runtime, persistence, actor = environment
    conversations, _, _, accepted, _, _ = await prepare(environment, ({}, 'https://model.invalid/v1'))
    correction = await AgentSteeringService(database).accept(accepted['id'],
        SteerAgentCommand(content='先解释count的含义，不要更改输入', idempotency_key='plain-correction'), actor)
    model = BoundaryModel()
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted['id'])
    result = await conversations.get_run(accepted['id'], actor)
    assert result['status'] == 'SUCCEEDED', result
    message = next(item for item in model.seen[0] if item.id == correction.id)
    assert isinstance(message, HumanMessage) and message.content == correction.content
    async with database.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == accepted['id']))
        assert run.inputs['structured_input'] == {'count':2}
        assert run.inputs['input'] == '补充'


async def test_per_run_message_count_is_bounded_and_existing_replay_still_works(environment):
    database, _, _, _, actor = environment
    _, _, accepted = await start(environment)
    service = AgentSteeringService(database)
    first = SteerAgentCommand(content='纠正0', idempotency_key='count-0')
    first_receipt = await service.accept(accepted['id'], first, actor)
    for index in range(1, SteeringLimits.MAX_MESSAGES):
        await service.accept(accepted['id'], SteerAgentCommand(content=f'纠正{index}', idempotency_key=f'count-{index}'), actor)
    with pytest.raises(DomainError) as error:
        await service.accept(accepted['id'], SteerAgentCommand(content='超额纠正', idempotency_key='count-overflow'), actor)
    assert error.value.code == 'AGENT_STEERING_LIMIT'
    assert (await service.read(accepted['id'], actor)).total == SteeringLimits.MAX_MESSAGES
    assert (await service.accept(accepted['id'], first, actor)).id == first_receipt.id
