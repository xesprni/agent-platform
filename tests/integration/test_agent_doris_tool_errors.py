"""真实授权/ORM/SDK验证旧Doris缺绑定可解释，撤权仍停止；不调用外部源。"""

import json
import os
from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import select
from sqlalchemy.engine import make_url
from test_agent_worker import ScriptedModel, start
from test_agent_worker import environment as environment

from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.adapters.connectors.sql import DorisConnector
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.modules.agents.models import AgentEvent, AgentRun
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.connections.doris_authorization import DorisAuthorizer
from agent_platform.modules.connections.doris_schemas import (
    DorisBinding,
    DorisBindingMismatch,
    DorisToolContext,
)
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.models import Run, RunSnapshot
from agent_platform.shared.contracts import DomainError, ExecutionContext

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def local_target_only():
    """只允许显式指定的本机隔离MySQL，避免将写身份fixture用于业务库。"""
    target = make_url(Settings().database_url)
    expected = make_url(os.environ["AGENT_PLATFORM_TEST_DATABASE_URL"])
    assert target.host == "127.0.0.1" and target.port == expected.port and not target.query


class ExplainMissingDorisBindingModel(ScriptedModel):
    """模型收到真实授权器拒绝后解释限制，不重试未授权旧工具。"""

    connection_id: str
    requests_seen: int = 0
    observed_error: dict = {}

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        self.requests_seen += 1
        replies = [message for message in messages if isinstance(message, ToolMessage)]
        if not replies:
            message = AIMessage(content="", tool_calls=[{
                "name": "doris_list_tables", "id": "legacy-directory",
                "args": {"connection_id": self.connection_id, "database": "dev_db"},
            }])
        else:
            assert len(replies) == 1 and replies[0].status == "error"
            self.observed_error = json.loads(str(replies[0].content))["error"]
            assert self.observed_error["code"] == "DORIS_ACCESS_DENIED"
            assert self.observed_error["recoverable"] is True
            assert "本次未执行查询" in self.observed_error["message"]
            message = AIMessage(content="当前连接没有旧Doris绑定，未执行查询；可检查本轮已授权的账号工具。")
        return ChatResult(generations=[ChatGeneration(message=message)])


async def test_missing_legacy_binding_is_feedback_and_run_can_answer(environment, monkeypatch):
    database, settings, runtime, persistence, actor = environment
    source_query = AsyncMock(side_effect=AssertionError("缺绑定不能调用源端"))
    monkeypatch.setattr(DorisConnector, "query", source_query)
    conversations, _, accepted = await start(environment, tools=["doris.list_tables"])
    model = ExplainMissingDorisBindingModel(connection_id=new_id())
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    assert model.requests_seen == 2 and "未执行查询" in result["result"]["content"]
    source_query.assert_not_awaited()
    async with database.sessions() as session:
        run_id = select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery()
        extension = await session.scalar(select(AgentRun).where(AgentRun.run_id == run_id))
        assert extension.model_calls == 2 and extension.tool_calls == 1
        assert not (await session.scalars(select(RunSnapshot).where(RunSnapshot.run_id == run_id))).all()
        completed = (await session.scalars(select(AgentEvent.payload).where(
            AgentEvent.run_id == run_id, AgentEvent.type == "tool.completed"))).all()
        assert len(completed) == 1 and completed[0]["status"] == "error"
        assert completed[0]["tool_call_id"] == "legacy-directory"


def execution_for(actor: Actor) -> ExecutionContext:
    """构造仅用于授权器的可信身份；不创建或执行外部查询。"""
    now = utcnow()
    return ExecutionContext(tenant_id=actor.tenant_id, actor_id=actor.id, run_id=new_id(),
                            deadline=now + timedelta(seconds=30), as_of_time=now,
                            attempt_token="authorization-test", permissions=actor.permissions)


@pytest.mark.parametrize("rejection", ["missing_identity", "disabled", "captured_permission", "live_permission"])
async def test_missing_binding_cannot_hide_identity_or_permission_revocation(environment, rejection):
    database, settings, _, _, owner = environment
    actor = await persisted_actor(database, ActorFixtureOptions(
        tenant_id=owner.tenant_id, username=new_id(), kind="service",
        permissions=frozenset({Permission.READ, Permission.EXECUTE, Permission.DATA_READ})))
    execution = execution_for(actor)
    if rejection == "missing_identity":
        execution = replace(execution, actor_id=new_id())
    elif rejection == "captured_permission":
        execution = replace(execution, permissions=frozenset({Permission.READ, Permission.EXECUTE}))
    else:
        async with database.sessions.begin() as session:
            identity = await session.get(Identity, actor.internal_id)
            if rejection == "disabled":
                identity.enabled = False
            else:
                identity.permissions = [Permission.READ, Permission.EXECUTE]
    context = DorisToolContext(execution=execution, tool_call_id="denied", bindings=())
    with pytest.raises(DomainError) as caught:
        await DorisAuthorizer(database, settings).authorize(new_id(), "dev_db", context)
    assert caught.value.code == "DORIS_ACCESS_DENIED"
    assert not isinstance(caught.value, DorisBindingMismatch)
    assert RecoverableToolErrors.message(caught.value, name="doris_list_tables", tool_call_id="denied") is None


async def test_missing_live_grant_is_not_recoverable_binding_mismatch(environment):
    database, settings, _, _, actor = environment
    connection_id = new_id()
    context = DorisToolContext(execution=execution_for(actor), tool_call_id="grant-revoked", bindings=(
        DorisBinding(connection_id=connection_id, revision=1, database="dev_db", tables=["orders"]),))
    with pytest.raises(DomainError) as caught:
        await DorisAuthorizer(database, settings).authorize(connection_id, "dev_db", context)
    assert caught.value.code == "DORIS_ACCESS_DENIED" and not isinstance(caught.value, DorisBindingMismatch)
    assert RecoverableToolErrors.message(caught.value, name="doris_list_tables", tool_call_id="grant-revoked") is None
