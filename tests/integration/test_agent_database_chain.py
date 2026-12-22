"""真实 Agent/Saver/ORM→账号执行→隔离 MySQL/Doris；仅模型传输为替身。"""

import json
from datetime import timedelta

import pytest
from database_execution_fixtures import account_source as account_source
from database_execution_fixtures import execution_database as execution_database
from identity_fixtures import ActorFixtureOptions, persisted_actor
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from sqlalchemy import select
from test_agent_worker import ScriptedModel

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.adapters.connectors.execution import (
    SqlDriverResult,
    SqlExecutionFailure,
    SqlExecutionRequest,
)
from agent_platform.bootstrap.database import aware, new_id, utcnow
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentRun
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    CreateThreadCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    ScheduledAgentInput,
    SendMessageCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.connections.doris_schemas import DatabaseExecutionBinding
from agent_platform.modules.connections.execution_models import (
    DatabaseExecutionReceipt,
    ExecutionReceiptStatus,
)
from agent_platform.modules.connections.schemas import CreateConnectionCommand, CredentialInput
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.schemas import HumanPermissions, Permission
from agent_platform.modules.policies.schemas import ConnectionSnapshot
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import ExecutionContext

pytestmark = pytest.mark.integration


class AccountChainModel(ScriptedModel):
    """后续步骤消费实际回执；新表不预登记，不使用旧 Doris Grant。"""

    connection_id: str = ""
    source_kind: str
    requests_seen: int = 0
    shown_connection_ids: list[str] = []

    def bind_tools(self, tools, **kwargs):
        """只从模型实际收到的目录选择连接，禁止替身预先知道配置ID。"""
        result = super().bind_tools(tools, **kwargs)
        descriptor = next(
            item["function"] for item in (convert_to_openai_tool(tool) for tool in tools)
            if item["function"]["name"] == "database_execute"
        )
        self.shown_connection_ids = descriptor["parameters"]["properties"]["connection_id"]["enum"]
        assert len(self.shown_connection_ids) == 1
        self.connection_id = self.shown_connection_ids[0]
        return result

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        self.requests_seen += 1
        received = [item for item in messages if isinstance(item, ToolMessage)]
        create = (
            "CREATE TABLE agent_created (id INT PRIMARY KEY, amount INT NOT NULL)"
            if self.source_kind == "sql"
            else 'CREATE TABLE agent_created (id INT, amount INT) DUPLICATE KEY(id) DISTRIBUTED BY HASH(id) BUCKETS 1 PROPERTIES ("replication_num"="1")'
        )
        if received:
            previous = json.loads(str(received[-1].content))
            if (
                received[-1].status == "error"
                or previous.get("error_code") == "DATABASE_OUTCOME_UNKNOWN"
            ):
                # 故意准备换 ID 的错误策略；未知必须中止图，使此分支根本没有执行机会。
                return ChatResult(
                    generations=[
                        ChatGeneration(
                            message=AIMessage(
                                content="",
                                tool_calls=[
                                    {
                                        "name": "database_execute",
                                        "id": "model-new-id-after-unknown",
                                        "args": {
                                            "connection_id": self.connection_id,
                                            "sql": create,
                                        },
                                    }
                                ],
                                usage_metadata={
                                    "input_tokens": 10,
                                    "output_tokens": 5,
                                    "total_tokens": 15,
                                },
                            )
                        )
                    ]
                )
            assert previous["execution_id"] and previous["evidence_ref"]
            assert previous["completion_state"] == "completed"
            if len(received) == 3:
                assert previous["result_kind"] == "rows"
                assert previous["rows"] == [{"id": 1, "amount": 27}]
            else:
                assert previous["result_kind"] == "command"
        if len(received) == 4:
            message = AIMessage(
                content="账号执行已完成：创建新表、写入、查询和清理均有持久回执。",
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            )
        else:
            sql = [
                create,
                "INSERT INTO agent_created (id,amount) VALUES (:id,:amount)",
                "SELECT id,amount FROM agent_created ORDER BY id",
                "DROP TABLE agent_created",
            ][len(received)]
            message = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "database_execute",
                        "id": f"account-chain-{len(received)}",
                        "args": {
                            "connection_id": self.connection_id,
                            "sql": sql,
                            "parameters": {"id": 1, "amount": 27} if len(received) == 1 else {},
                        },
                    }
                ],
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            )
        return ChatResult(generations=[ChatGeneration(message=message)])


@pytest.mark.parametrize("account_source", ["sql", "doris"], indirect=True)
@pytest.mark.parametrize("mode", ["CHAT", "ANALYSIS"])
@pytest.mark.parametrize("confirmation_lost", [False, True])
async def test_real_agent_account_execution_new_table_and_analysis_policy(
    execution_database, account_source, mode, confirmation_lost, monkeypatch
):
    database, settings = execution_database
    source, writer, _ = account_source
    runtime = Runtime(database, settings)
    persistence = AgentPersistenceFactory(PersistenceOptions(database_url=settings.database_url))
    actor = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=f"account-agent-{new_id()}",
            username="account-agent",
            kind="service",
            permissions=HumanPermissions.STANDARD - {Permission.REVIEW, Permission.DATA_READ},
        ),
    )
    assert actor.kind == "service" and Permission.DATA_READ not in actor.permissions
    try:
        # 独立平台 schema 内由第三方 SDK 的正式 setup 维护其表；不复制 SDK SQL。
        await persistence.setup()
        async with database.sessions() as session:
            connection = await ConnectionService(session, settings).create(
                CreateConnectionCommand(
                    name="Agent账号隔离源",
                    kind=source.kind,
                    config=source.config,
                    credential=CredentialInput(username=writer.username, password=writer.password),
                ),
                actor,
            )
            model = await AgentAssetService(session, settings).create_model(
                ModelConnectionCommand(
                    capabilities=ModelCapabilities(
                        streaming=True, structured_output=False, temperature=False, top_p=False
                    ),
                    name="账号链路模型替身",
                    base_url="https://model.invalid/v1",
                    model_ids=["fake"],
                    credential=ModelCredential(api_key="synthetic-never-send"),
                ),
                actor,
            )
            config = AgentConfig(
                model=RequestModelSelection(connection_id=model["id"], model_id="fake")
            )
            config.tools.builtin = ["database.execute"]
            config.tools.database_connections = [
                DatabaseExecutionBinding(
                    binding_protocol_version=1,
                    access_mode="database_account",
                    connection_id=connection["id"],
                    revision=1,
                )
            ]
            config.permissions.connection_ids = [connection["id"]]
            config.memory.enabled = False
            config.memory.context_token_budget = 128000
            config.execution.max_tokens = 200000
            profiles = AgentProfileService(session, settings)
            profile = await profiles.create(
                CreateAgentCommand(name="真实账号执行", config=config), actor
            )
            await profiles.publish(profile["id"], 1, actor)
            fixed = await ConnectionService(session, settings).snapshot(connection["id"], 1, actor)
            assert fixed.config.doris_version == source.config.doris_version
            published = await profiles.snapshot(await profiles.get(profile["id"], actor), 1, actor)
            assert published["config"]["tools"]["database_connections"][0]["revision"] == 1
        conversations = ConversationService(database, settings)
        if mode == "ANALYSIS":
            async with database.sessions.begin() as session:
                accepted = await conversations.accept_scheduled(
                    session,
                    ScheduledAgentInput(
                        profile_id=profile["id"],
                        profile_revision=1,
                        content="在隔离源创建新表并验证数据后清理。",
                        request_id="account-analysis",
                        max_attempts=1,
                    ),
                    actor,
                )
                run_id = accepted.uid
        else:
            thread = await conversations.create(
                CreateThreadCommand(profile_id=profile["id"]), actor
            )
            accepted = await conversations.send(
                thread["id"],
                SendMessageCommand(
                    content="在隔离源创建新表并验证数据后清理。",
                    idempotency_key="account-chain",
                ),
                actor,
            )
            run_id = accepted["id"]
        scripted = AccountChainModel(source_kind=source.kind)
        connector = runtime.connectors.get(source.kind)
        original_execute = connector.execute
        dispatches: list[str] = []

        async def execute_fixed_version(
            snapshot: ConnectionSnapshot, request: SqlExecutionRequest, context: ExecutionContext
        ) -> SqlDriverResult:
            # 真实SDK调用仍只经过一个工具；版本来自固定连接修订，不由模型补填。
            assert snapshot.id == connection["id"] and snapshot.revision == 1
            assert snapshot.config.doris_version == source.config.doris_version
            dispatches.append(request.sql)
            result = await original_execute(snapshot, request, context)
            if confirmation_lost:
                # 源端已实际执行，随后在适配器边界合成确认丢失；真实 TCP 丢包另由驱动故障测试覆盖。
                raise SqlExecutionFailure("DATABASE_OUTCOME_UNKNOWN", unknown=True)
            return result

        monkeypatch.setattr(connector, "execute", execute_fixed_version)
        await AgentWorker(
            database, settings, runtime, persistence, model_override=scripted
        ).execute(run_id)
        completed = await conversations.get_run(run_id, actor)
        assert scripted.shown_connection_ids == [connection["id"]]
        if confirmation_lost:
            assert completed["status"] == "FAILED" and completed["writer_stopped"]
            assert completed["error"]["code"] == "DATABASE_OUTCOME_UNKNOWN"
            assert "禁止自动" in completed["error"]["message"]
            assert scripted.requests_seen == 1 and len(dispatches) == 1
            async with database.sessions() as session:
                receipts = (
                    await session.scalars(
                        select(DatabaseExecutionReceipt).where(
                            DatabaseExecutionReceipt.run_id.in_(
                                select(Run.id).where(Run.uid == run_id)
                            )
                        )
                    )
                ).all()
                assert (
                    len(receipts) == 1
                    and receipts[0].status == ExecutionReceiptStatus.OUTCOME_UNKNOWN
                )
                fixed = await ConnectionService(session, settings).snapshot(
                    connection["id"], 1, actor
                )
            now = aware(utcnow())
            observed = await original_execute(
                fixed,
                SqlExecutionRequest(sql="SHOW TABLES LIKE 'agent_created'"),
                ExecutionContext(
                    tenant_id=actor.tenant_id,
                    actor_id=actor.id,
                    run_id=run_id,
                    attempt_token="source-verification",
                    as_of_time=now,
                    deadline=now + timedelta(seconds=10),
                ),
            )
            assert len(observed.rows) == 1  # 证明失败不表示源端回滚，也没有第二次 CREATE。
            return
        assert completed["status"] == "SUCCEEDED" and completed["writer_stopped"], completed[
            "error"
        ]
        assert "持久回执" in completed["result"]["content"]
        assert (
            "database_execute" in scripted.shown_tools and "doris_query" not in scripted.shown_tools
        )
        async with database.sessions() as session:
            extension = await session.scalar(
                select(AgentRun).join(Run, Run.id == AgentRun.run_id).where(Run.uid == run_id)
            )
            assert extension.model_calls == 5 and extension.tool_calls == 4
            receipts = (
                await session.scalars(
                    select(DatabaseExecutionReceipt).where(
                        DatabaseExecutionReceipt.run_id.in_(select(Run.id).where(Run.uid == run_id))
                    )
                )
            ).all()
            assert len(receipts) == 4 and all(
                row.status == ExecutionReceiptStatus.COMPLETED for row in receipts
            )
            assert {row.tool_call_id for row in receipts} == {
                f"account-chain-{index}" for index in range(4)
            }
            assert all(row.result["connection_revision"] == 1 for row in receipts)
            assert writer.password not in json.dumps([row.result for row in receipts])
            assert (await session.scalar(select(Run).where(Run.uid == run_id))).mode == mode
        assert runtime.pools.metrics()["leases"] == 0
    finally:
        await runtime.close()
        await persistence.close()
