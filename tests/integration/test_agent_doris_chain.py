"""实际 DeepAgents→授权目录/结构/查询→Doris FE/BE→MySQL 证据闭环。

复用隔离 Doris 库及只读账号 fixture；只替换模型推理，不能将本测试称为模型质量验收。
"""

import json
import os

import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import select
from sqlalchemy.engine import make_url
from test_agent_worker import ScriptedModel

from agent_platform.bootstrap.config import Settings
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
    SendMessageCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.connections.doris_authorization import DorisAuthorizer
from agent_platform.modules.connections.doris_schemas import DorisBinding, DorisGrantCommand
from agent_platform.modules.connections.schemas import CreateConnectionCommand, CredentialInput
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.runs.models import Run, RunSnapshot

pytestmark = [pytest.mark.integration, pytest.mark.doris]
pytest_plugins = ("test_agent_worker", "test_doris_connector")


@pytest.fixture(autouse=True)
def local_targets_before_resource_fixtures() -> None:
    """在复用 fixture 创建连接/账号前先拒绝任何非本机隔离地址。"""
    platform = make_url(Settings().database_url)
    assert platform.drivername == "mysql+asyncmy"
    assert (
        platform.host == "127.0.0.1"
        and platform.port == make_url(os.environ["AGENT_PLATFORM_TEST_DATABASE_URL"]).port
        and not platform.query
    )
    address = os.environ.get("AGENT_PLATFORM_TEST_DORIS_URL")
    if not address:
        pytest.skip("需要显式指定隔离 Doris 19030")
    source = make_url(address)
    # URL 仅提供连接参数；复用 fixture 始终使用 asyncmy 连接真实 Doris。
    assert source.drivername in {"mysql", "mysql+asyncmy"}
    assert source.host == "127.0.0.1" and source.port == 19030 and not source.query


class DorisChainModel(ScriptedModel):
    """从实际工具回执发现表名和列，下一步依赖回执，避免直接服务调用冒充 Agent 链路。"""

    connection_id: str
    database_name: str

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        received = [item for item in messages if isinstance(item, ToolMessage)]
        arguments: dict[str, object] = {
            "connection_id": self.connection_id,
            "database": self.database_name,
        }
        if not received:
            tool = "doris_list_tables"
        elif len(received) == 1:
            listing = json.loads(str(received[-1].content))
            assert [item["table_name"] for item in listing["items"]] == ["orders"]
            tool = "doris_describe_table"
            arguments["table"] = listing["items"][0]["table_name"]
        elif len(received) == 2:
            columns = json.loads(str(received[-1].content))["columns"]
            assert {item["column_name"] for item in columns} == {"event_id", "amount"}
            tool = "doris_query"
            arguments.update(
                sql="SELECT event_id,amount FROM orders WHERE event_id=:id", parameters={"id": 1}
            )
        else:
            result = json.loads(str(received[-1].content))
            assert result["rows"] == [{"event_id": 1, "amount": "123.45"}]
            assert result["returned_rows"] == 1 and result["truncated"] is False
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="已依据实际授权数据读取 event_id=1，amount=123.45。",
                            usage_metadata={
                                "input_tokens": 10,
                                "output_tokens": 5,
                                "total_tokens": 15,
                            },
                        )
                    )
                ]
            )
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="",
                        tool_calls=[
                            {"name": tool, "args": arguments, "id": f"doris-chain-{len(received)}"}
                        ],
                        usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                    )
                )
            ]
        )


async def test_real_agent_discovers_and_queries_authorized_doris(environment, doris) -> None:
    database, settings, runtime, persistence, actor = environment
    source, credentials = doris
    assert source.config.host == "127.0.0.1" and source.config.port == 19030
    connection_id = None
    try:
        async with database.sessions() as session:
            connection = await ConnectionService(session, settings).create(
                CreateConnectionCommand(
                    name="Agent链路隔离Doris",
                    kind="doris",
                    config=source.config,
                    credential=CredentialInput(
                        username=credentials.username, password=credentials.password
                    ),
                ),
                actor,
            )
            connection_id = str(connection["id"])
        await DorisAuthorizer(database, settings).grant(
            connection_id,
            DorisGrantCommand(
                database=source.config.database,
                tables={"orders": ["event_id", "amount"]},
                source_isolation="tenant_database",
            ),
            actor,
        )
        async with database.sessions() as session:
            model = await AgentAssetService(session, settings).create_model(
                ModelConnectionCommand(
                    capabilities=ModelCapabilities(
                        streaming=True, structured_output=False, temperature=False, top_p=False
                    ),
                    name="Doris链路脚本模型",
                    base_url="https://model.invalid/v1",
                    model_ids=["fake"],
                    credential=ModelCredential(api_key="isolated-unused-key"),
                ),
                actor,
            )
            config = AgentConfig(
                model=RequestModelSelection(connection_id=str(model["id"]), model_id="fake")
            )
            config.tools.builtin = ["doris.list_tables", "doris.describe_table", "doris.query"]
            config.tools.doris_connections = [
                DorisBinding(
                    connection_id=connection_id,
                    revision=1,
                    database=source.config.database,
                    tables=["orders"],
                    max_rows=2,
                )
            ]
            config.permissions.connection_ids = [connection_id]
            config.memory.enabled = False
            config.execution.max_tokens = 200000
            profiles = AgentProfileService(session, settings)
            profile = await profiles.create(
                CreateAgentCommand(name="真实Doris Agent链路", config=config), actor
            )
            await profiles.publish(str(profile["id"]), 1, actor)
        conversations = ConversationService(database, settings)
        thread = await conversations.create(
            CreateThreadCommand(profile_id=str(profile["id"])), actor
        )
        accepted = await conversations.send(
            str(thread["id"]),
            SendMessageCommand(
                content="查看授权表结构后，查询编号1的金额，保持只读。",
                idempotency_key="doris-chain",
            ),
            actor,
        )
        model = DorisChainModel(connection_id=connection_id, database_name=source.config.database)
        await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(
            str(accepted["id"])
        )
        result = await conversations.get_run(str(accepted["id"]), actor)
        assert result["status"] == "SUCCEEDED" and result["writer_stopped"] is True, result
        assert "123.45" in result["result"]["content"]
        assert set(config.tools.builtin).issubset(
            {name.replace("_", ".", 1) for name in model.shown_tools}
        )
        async with database.sessions() as session:
            extension = await session.scalar(
                select(AgentRun)
                .join(Run, Run.id == AgentRun.run_id)
                .where(Run.uid == accepted["id"])
            )
            assert (
                extension is not None and extension.model_calls == 4 and extension.tool_calls == 3
            )
            evidence = (
                await session.scalars(
                    select(RunSnapshot).where(
                        RunSnapshot.run_id.in_(select(Run.id).where(Run.uid == accepted["id"]))
                    )
                )
            ).all()
            assert len(evidence) == 3 and len({item.snapshot_key for item in evidence}) == 3
            persisted = [item.payload["result"] for item in evidence]
            assert sum(item.get("returned_rows") == 1 for item in persisted) == 1
            assert all(item.attempt == 1 for item in evidence)
        assert runtime.pools.metrics()["leases"] == 0
    finally:
        if connection_id is not None:
            async with database.sessions() as session:
                await ConnectionService(session, settings).set_enabled(connection_id, False, actor)
