"""账号执行的显式绑定、旧配置兼容和 SDK 工具适配契约。"""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from agent_platform.bootstrap.database import utcnow
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.execution_policy import AgentExecutionPolicy
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import AgentConfig, DatabaseResourceQuery
from agent_platform.modules.agents.tools.builtin_dispatcher import BuiltinToolDispatcher
from agent_platform.modules.agents.tools.execution_access import AgentToolAccess, tool_configuration
from agent_platform.modules.agents.tools.factory import AgentToolFactory
from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry
from agent_platform.modules.applications.execution import ApplicationExecutionGuard
from agent_platform.modules.connections.doris_authorization import DatabaseAccountAuthorizer
from agent_platform.modules.connections.doris_schemas import (
    DatabaseExecutionBinding,
    DatabaseToolContext,
)
from agent_platform.modules.connections.execution import SqlExecutionService
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.contracts import DomainError, ExecutionContext, InputRejectedError


def binding(**overrides):
    return DatabaseExecutionBinding(
        **{
            "binding_protocol_version": 1,
            "access_mode": "database_account",
            "connection_id": "bound-connection",
            "revision": 2,
            **overrides,
        }
    )


def claim(config, mode="ONLINE"):
    now = utcnow()
    return RunClaim(
        internal_id=1,
        run_id="trusted-run",
        attempt=2,
        context=ExecutionContext(
            tenant_id="trusted-tenant",
            actor_id="trusted-actor",
            run_id="trusted-run",
            attempt_token="trusted-token",
            as_of_time=now,
            deadline=now + timedelta(minutes=1),
            permissions=frozenset({Permission.READ, Permission.EXECUTE}),
        ),
        bundle={"config": config.model_dump(mode="json")},
        bundle_digest="fixed-digest",
        inputs={},
        mode=mode,
    )


@pytest.mark.parametrize("missing", ["binding_protocol_version", "access_mode"])
def test_account_binding_requires_explicit_local_protocol(missing):
    value = binding().model_dump(mode="json")
    value.pop(missing)
    with pytest.raises(ValidationError):
        DatabaseExecutionBinding.model_validate(value)
    for unsupported in (
        {"binding_protocol_version": 2},
        {"access_mode": "legacy"},
        {"tables": ["new_table"]},
    ):
        with pytest.raises(ValidationError):
            DatabaseExecutionBinding.model_validate({**binding().model_dump(), **unsupported})


def test_latest_config_keeps_legacy_doris_tool_contract_without_account_upgrade():
    config = AgentConfig()
    raw = config.model_dump(mode="json")
    raw["tools"]["builtin"] = ["doris.query"]
    raw["tools"]["doris_connections"] = [
        {"connection_id": "old", "revision": 1, "database": "old_db", "tables": ["old_table"]}
    ]
    original = deepcopy(raw)
    loaded = AgentConfigLoader.load(raw)
    assert loaded.raw == original == raw
    assert loaded.config.tools.database_connections == []
    assert loaded.config.tools.doris_connections[0].tables == ["old_table"]
    changed = loaded.config.model_copy(deep=True)
    changed.tools.builtin.append("database.execute")
    changed.tools.database_connections = [binding()]
    saved = AgentConfigLoader.for_new_revision(changed)
    assert saved.schema_version == 4 and saved.tools.database_connections == [binding()]
    assert loaded.raw == original
    without_marker = deepcopy(raw)
    without_marker.pop("schema_version")
    with pytest.raises(DomainError):
        AgentConfigLoader.load(without_marker)


def test_catalog_side_effect_permissions_and_analysis_match_actual_policy():
    actor = Actor(
        internal_id=1,
        id="actor",
        tenant_id="tenant",
        username="operator",
        permissions=frozenset({Permission.READ, Permission.EXECUTE}),
    )
    entry = BuiltinToolRegistry.require("database.execute")
    assert entry.wire_name == "database_execute" and entry.family == "database"
    assert entry.side_effect and entry.analysis_allowed and not entry.forced_interrupt
    catalog = BuiltinToolRegistry.catalog(actor)
    item = next(item for item in catalog["items"] if item["name"] == entry.name)
    assert item["available"] and "data.read" not in item["required_permissions"]
    assert "未知" in entry.description and "禁止自动" in entry.description
    visible = set(item["input_schema"]["properties"])
    assert not visible.intersection(
        {"tenant_id", "tool_call_id", "attempt_token", "host", "password"}
    )
    analysis = claim(AgentConfig(), "ANALYSIS")
    for name in (entry.name, entry.wire_name):
        assert AgentExecutionPolicy.allows(analysis, name)
        AgentExecutionPolicy.require(analysis, name)
    for name in ("rules.publish", "rules_publish", "mcp_remote"):
        assert not AgentExecutionPolicy.allows(analysis, name)
    assert not BuiltinToolRegistry.require("doris.query").side_effect


def test_duplicate_account_binding_and_unscoped_history_are_rejected():
    config = AgentConfig()
    config.tools.database_connections = [binding(), binding(revision=3)]
    with pytest.raises(DomainError) as error:
        AgentProfileService._validate_tools(config)
    assert error.value.code == "AGENT_CONFIG_INVALID"
    with pytest.raises(ValidationError):
        DatabaseResourceQuery(revision=2)


@pytest.mark.parametrize("unknown", [False, True])
async def test_factory_passes_trusted_identity_and_never_retries_unknown(unknown):
    config = AgentConfig()
    config.tools.builtin = ["database.execute"]
    config.tools.database_connections = [binding()]
    factory = AgentToolFactory.__new__(AgentToolFactory)
    factory.config, factory.claim = config, claim(config, "ANALYSIS")
    factory.builtin = BuiltinToolDispatcher.__new__(BuiltinToolDispatcher)
    factory.builtin.config = tool_configuration(config)
    factory.builtin.claim = factory.claim
    factory.builtin.access = AgentToolAccess()
    factory.builtin.database_execution = SimpleNamespace(execute=AsyncMock())
    result = {
        "execution_id": "fixed-execution",
        "result_kind": "command",
        "completion_state": "accepted",
    }
    if unknown:
        failure = DomainError(
            "DATABASE_OUTCOME_UNKNOWN", "结果未知，先核验执行身份，禁止自动重复执行", 409
        )
        factory.builtin.database_execution.execute.side_effect = failure
    else:
        factory.builtin.database_execution.execute.return_value = MagicMock(
            model_dump=lambda **kwargs: result
        )
    descriptor = BuiltinToolRegistry.require("database.execute")
    tool = factory._tool(
        descriptor.wire_name, descriptor.name, descriptor.schema.model_json_schema()
    )
    arguments = {"connection_id": "bound-connection", "sql": "CREATE TABLE new_table (id INT)"}
    invoke = tool.coroutine(runtime=SimpleNamespace(tool_call_id="sdk-injected-id"), **arguments)
    if unknown:
        with pytest.raises(DomainError) as error:
            await invoke
        assert error.value is failure
    else:
        assert await invoke == result
    factory.builtin.database_execution.execute.assert_awaited_once()
    command, context = factory.builtin.database_execution.execute.call_args.args
    assert command.sql == arguments["sql"]
    assert context.tool_call_id == "sdk-injected-id" and context.bindings == (binding(),)
    assert context.execution == replace(factory.claim.context, workload="agent.analysis")
    assert "未知" in tool.description


@pytest.mark.parametrize("connection_ids", [["first"], ["first", "second"]])
async def test_model_discovers_only_fixed_run_database_bindings(connection_ids):
    config = AgentConfig()
    config.tools.builtin = ["database.execute"]
    config.tools.database_connections = [binding(connection_id=value) for value in connection_ids]
    config.permissions.connection_ids = [*connection_ids, "visible-but-unbound"]
    fixed_claim = claim(config)
    fixed_claim.bundle["connection_metadata"] = {"password": "never-in-model-schema"}
    factory = AgentToolFactory(MagicMock(), MagicMock(), MagicMock(), fixed_claim)
    factory._catalog = AsyncMock(return_value={})

    # 新草稿修改不改变已接受运行的可见连接，也不修改全局通用输入协议。
    config.tools.database_connections = [binding(connection_id="new-draft-connection")]
    [tool] = await factory.build()
    schema = tool.args_schema
    selection = schema["properties"]["connection_id"]
    assert selection["enum"] == connection_ids
    assert "connection_id" in schema["required"] and "default" not in selection
    assert "不能填写连接名称" in selection["description"]
    assert all(f"{value}（固定修订 r2）" in selection["description"] for value in connection_ids)
    assert not any(value in str(schema) for value in (
        "visible-but-unbound", "new-draft-connection", "never-in-model-schema"
    ))
    assert "enum" not in BuiltinToolRegistry.require("database.execute").schema.model_json_schema()["properties"]["connection_id"]


async def test_wrong_connection_id_is_not_replaced_or_sent_to_database():
    config = AgentConfig()
    config.tools.builtin = ["database.execute"]
    config.tools.database_connections = [binding()]
    database, connectors = MagicMock(), MagicMock()
    selected = claim(config)
    actor_id = "88160742-5a1e-4ef0-a442-8c58d95ec276"
    selected = replace(selected, context=replace(selected.context, actor_id=actor_id))
    session = AsyncMock()
    identity = SimpleNamespace(enabled=True, tenant_id=selected.context.tenant_id)
    session.scalar.return_value = identity
    database.sessions.return_value.__aenter__.return_value = session
    actor = Actor(id=actor_id, internal_id=1, username="contract-test", tenant_id=selected.context.tenant_id,
                  permissions=frozenset({Permission.READ, Permission.EXECUTE}), kind="human")
    factory = AgentToolFactory(database, MagicMock(), MagicMock(), selected)
    factory.builtin.database_execution = SqlExecutionService(
        database, DatabaseAccountAuthorizer(database, MagicMock()), connectors
    )
    descriptor = BuiltinToolRegistry.require("database.execute")
    tool = factory._tool(descriptor.wire_name, descriptor.name, descriptor.schema.model_json_schema())
    with patch.object(AuthorizationReader, "actor", AsyncMock(return_value=actor)) as live_actor:
        with pytest.raises(InputRejectedError) as error:
            await tool.coroutine(
                runtime=SimpleNamespace(tool_call_id="incorrect-id"),
                connection_id="model-guessed-database-name", sql="CREATE TABLE never_sent (id INT)",
            )
        live_actor.assert_awaited_once_with(identity)
    assert error.value.code == "DATABASE_ACCESS_DENIED"
    connectors.get.assert_not_called()
    # 允许且必须先复验可信身份；不能查询任何猜测连接或预留/发送SQL。
    database.sessions.assert_called_once()
    session.scalar.assert_awaited_once()
    session.execute.assert_not_awaited()
    assert "identity" in str(session.scalar.call_args.args[0])


async def test_application_identity_can_execute_bound_database_without_management_read():
    """外部应用沿固定 Workflow 绑定执行账号，不借用管理台 READ。"""
    config = AgentConfig()
    config.tools.builtin = ["database.execute"]
    config.tools.database_connections = [binding()]
    database = MagicMock()
    selected = claim(config)
    actor_id = "88160742-5a1e-4ef0-a442-8c58d95ec276"
    selected = replace(
        selected,
        context=replace(
            selected.context,
            actor_id=actor_id,
            permissions=frozenset({Permission.EXECUTE, Permission.DATA_READ}),
        ),
    )
    identity = SimpleNamespace(
        enabled=True,
        tenant_id=selected.context.tenant_id,
        service_purpose="application",
    )
    session = AsyncMock()
    session.scalar.return_value = identity
    database.sessions.return_value.__aenter__.return_value = session
    actor = Actor(
        id=actor_id,
        internal_id=1,
        username="application",
        tenant_id=selected.context.tenant_id,
        kind="service",
        permissions=frozenset({Permission.EXECUTE, Permission.DATA_READ}),
    )
    context = DatabaseToolContext(
        execution=selected.context,
        tool_call_id="app-call",
        bindings=tuple(config.tools.database_connections),
    )
    with (
        patch.object(AuthorizationReader, "actor", AsyncMock(return_value=actor)),
        patch.object(ApplicationExecutionGuard, "check", AsyncMock(return_value=True)) as guard,
    ):
        with pytest.raises(InputRejectedError) as error:
            await DatabaseAccountAuthorizer(database, MagicMock()).authorize(
                "unknown-connection", context
            )
    assert error.value.code == "DATABASE_ACCESS_DENIED"
    guard.assert_awaited_once_with(selected.context)


async def test_application_identity_reaches_bound_database_without_read_permission():
    """应用账号具备固定绑定时，缺少管理台 READ 仍可进入数据库连接快照。"""
    config = AgentConfig()
    config.tools.database_connections = [binding()]
    selected = claim(config)
    selected = replace(
        selected,
        context=replace(
            selected.context,
            actor_id="88160742-5a1e-4ef0-a442-8c58d95ec276",
            permissions=frozenset({Permission.EXECUTE, Permission.DATA_READ}),
        ),
    )
    identity = SimpleNamespace(
        enabled=True,
        tenant_id=selected.context.tenant_id,
        service_purpose="application",
    )
    grant = SimpleNamespace(tables={"events": ["id"]})
    connection = SimpleNamespace(kind="sql", config=SimpleNamespace())
    session = AsyncMock()
    session.scalar.side_effect = [identity, grant]
    database = MagicMock()
    database.sessions.return_value.__aenter__.return_value = session
    actor = Actor(
        id=selected.context.actor_id,
        internal_id=1,
        username="application",
        tenant_id=selected.context.tenant_id,
        kind="service",
        permissions=frozenset({Permission.EXECUTE, Permission.DATA_READ}),
    )
    context = DatabaseToolContext(
        execution=selected.context,
        tool_call_id="app-call",
        bindings=tuple(config.tools.database_connections),
    )
    with (
        patch.object(AuthorizationReader, "actor", AsyncMock(return_value=actor)),
        patch.object(ApplicationExecutionGuard, "check", AsyncMock(return_value=True)) as guard,
        patch(
            "agent_platform.modules.connections.doris_authorization.ConnectionService.snapshot",
            AsyncMock(return_value=connection),
        ) as snapshot,
    ):
        settings = SimpleNamespace(
            credential_key=SimpleNamespace(
                get_secret_value=lambda: Fernet.generate_key().decode()
            )
        )
        result = await DatabaseAccountAuthorizer(database, settings).authorize(
            "bound-connection", context
        )
    assert result.connection is connection
    snapshot.assert_awaited_once()
    guard.assert_awaited_once_with(selected.context)
