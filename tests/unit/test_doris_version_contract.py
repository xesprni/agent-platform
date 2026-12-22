"""显式 Doris 主版本与历史快照、单一工具回执的兼容回归。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import asyncmy
import pytest
from asyncmy.constants import CLIENT
from pydantic import TypeAdapter, ValidationError

from agent_platform.adapters.connectors.base import ConnectorRegistry
from agent_platform.adapters.connectors.execution import (
    SqlAccountExecutor,
    SqlDriverResult,
    SqlExecutionFailure,
    SqlExecutionRequest,
)
from agent_platform.adapters.connectors.sql import DorisConnector
from agent_platform.adapters.pools.doris_version import (
    DorisVersionCodes,
    DorisVersionError,
    DorisVersionProtocol,
    validate_doris_version,
)
from agent_platform.adapters.pools.registry import Credential, DefaultPoolFactory, PoolRegistry
from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.schemas import DatabaseResourceItem
from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry
from agent_platform.modules.connections.doris_schemas import (
    DatabaseAccountAccess,
    DatabaseExecutionBinding,
    DatabaseToolContext,
)
from agent_platform.modules.connections.execution import SqlExecutionService
from agent_platform.modules.connections.execution_receipts import ExecutionReservation
from agent_platform.modules.connections.execution_schemas import (
    CompletionState,
    ExecutionResultKind,
    SqlExecutionCommand,
    SqlExecutionResult,
)
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.policies.schemas import (
    ConnectionConfig,
    ConnectionSnapshot,
    DorisMajorVersion,
    JsonObject,
)
from agent_platform.shared.contracts import ExecutionContext
from agent_platform.shared.json import digest


@pytest.fixture
def legacy_snapshot() -> JsonObject:
    """修改前权威schema导出的非秘密固定样本，不能用新模型动态构造预期。"""
    return TypeAdapter(JsonObject).validate_python(
        json.loads(
            (
                Path(__file__).parents[1] / "fixtures/legacy_doris_connection_snapshot.json"
            ).read_text()
        )
    )


def context() -> ExecutionContext:
    now = datetime.now(UTC)
    return ExecutionContext(
        tenant_id="tenant",
        actor_id="actor",
        run_id="run",
        attempt_token="token",
        as_of_time=now,
        deadline=now + timedelta(seconds=30),
    )


@pytest.mark.parametrize("version", [2, 4, None])
def test_declared_version_is_fixed_while_legacy_omits_new_field(
    legacy_snapshot: JsonObject, version: DorisMajorVersion | None
) -> None:
    snapshot = ConnectionSnapshot.model_validate(legacy_snapshot)
    if version is None:
        assert snapshot.model_dump(mode="json") == legacy_snapshot
        assert digest(snapshot.model_dump(mode="json")) == digest(legacy_snapshot)
        assert "doris_version" not in snapshot.config.model_dump()
        return
    changed = snapshot.model_copy(
        deep=True, update={"config": snapshot.config.model_copy(update={"doris_version": version})}
    )
    raw = changed.model_dump(mode="json")
    assert changed.config.doris_version == version
    assert isinstance(raw["config"], dict) and raw["config"]["doris_version"] == version
    assert digest(raw) != digest(legacy_snapshot)
    assert snapshot.model_dump(mode="json") == legacy_snapshot


def test_explicit_null_preserves_undeclared_doris_without_rewriting_wire_shape() -> None:
    config = ConnectionConfig(host="doris.invalid", doris_version=None)
    assert config.doris_version is None and "doris_version" not in config.model_dump(mode="json")


@pytest.mark.parametrize("invalid", [0, 1, 3, 5, "2", "4", True, []])
def test_doris_version_is_a_closed_numeric_protocol(invalid: object) -> None:
    with pytest.raises(ValidationError):
        ConnectionConfig.model_validate({"host": "doris.invalid", "doris_version": invalid})


@pytest.mark.parametrize("kind", ["sql", "http", "redis", "kafka"])
@pytest.mark.parametrize("version", [2, None])
def test_other_protocols_reject_even_explicit_null_version(kind: str, version: int | None) -> None:
    supplied = {"host": "source.invalid", "doris_version": version}
    with pytest.raises(ValidationError, match="仅适用于 Doris"):
        CreateConnectionCommand.model_validate({"name": "source", "kind": kind, "config": supplied})
    with pytest.raises(ValidationError, match="仅适用于 Doris"):
        ConnectionSnapshot.model_validate(
            {"id": "source", "revision": 1, "kind": kind, "config": supplied}
        )


@pytest.mark.parametrize("version", [2, 4, None])
def test_agent_resource_carries_version_without_filling_legacy(
    version: DorisMajorVersion | None,
) -> None:
    item = DatabaseResourceItem(
        connection_id="source",
        name="Doris",
        kind="doris",
        doris_version=version,
        revision=3,
        enabled=True,
        deleted=False,
        default_database=None,
        can_execute=True,
    )
    if version is None:
        assert "doris_version" not in item.model_dump()
    else:
        assert item.model_dump()["doris_version"] == version


@pytest.mark.parametrize("version", [2, 4])
def test_low_privilege_build_comment_validates_the_declared_major(
    version: DorisMajorVersion,
) -> None:
    validate_doris_version(f"Doris version doris-{version}.1.0-rc01-test", version)
    with pytest.raises(DorisVersionError) as mismatch:
        validate_doris_version(
            f"Doris version doris-{version}.1.0-rc01-test", 4 if version == 2 else 2
        )
    assert mismatch.value.code == DorisVersionCodes.MISMATCH


@pytest.mark.parametrize("comment", ["5.7.99", "8.4.6", None, "private-address secret"])
def test_unverified_build_is_safe_and_never_treated_as_mysql_compatibility_version(
    comment: object,
) -> None:
    with pytest.raises(DorisVersionError) as failure:
        validate_doris_version(comment, 2)
    assert failure.value.code == DorisVersionCodes.UNVERIFIED
    assert "private-address" not in str(failure.value)


@pytest.mark.parametrize("version", [2, 4, None])
async def test_new_physical_connection_checks_only_declared_doris_before_handoff(
    monkeypatch: pytest.MonkeyPatch,
    legacy_snapshot: JsonObject,
    version: DorisMajorVersion | None,
) -> None:
    source = ConnectionSnapshot.model_validate(legacy_snapshot)
    if version is not None:
        source.config.doris_version = version
    driver = MagicMock(spec=asyncmy.Connection)
    driver._client_flag = CLIENT.MULTI_STATEMENTS
    driver.connect = AsyncMock()
    cursor = driver.cursor.return_value.__aenter__.return_value
    cursor.execute = AsyncMock()
    cursor.fetchone = AsyncMock(return_value=(f"Doris version doris-{version}.1.0-test",))
    monkeypatch.setattr(
        "agent_platform.adapters.pools.registry.asyncmy.Connection", MagicMock(return_value=driver)
    )
    received = await DefaultPoolFactory._connect_single_statement(
        source, Credential(generation="1")
    )
    assert received is driver
    assert not driver._client_flag & CLIENT.MULTI_STATEMENTS
    if version is None:
        driver.cursor.assert_not_called()
    else:
        cursor.execute.assert_awaited_once_with(DorisVersionProtocol.QUERY)


async def test_version_mismatch_closes_the_new_physical_connection(
    monkeypatch: pytest.MonkeyPatch, legacy_snapshot: JsonObject
) -> None:
    source = ConnectionSnapshot.model_validate(legacy_snapshot)
    source.config.doris_version = 2
    driver = MagicMock(spec=asyncmy.Connection)
    driver._client_flag = CLIENT.MULTI_STATEMENTS
    driver.connect = AsyncMock()
    cursor = driver.cursor.return_value.__aenter__.return_value
    cursor.execute = AsyncMock()
    cursor.fetchone = AsyncMock(return_value=("Doris version doris-4.1.0-test",))
    monkeypatch.setattr(
        "agent_platform.adapters.pools.registry.asyncmy.Connection", MagicMock(return_value=driver)
    )
    with pytest.raises(DorisVersionError):
        await DefaultPoolFactory._connect_single_statement(source, Credential(generation="1"))
    driver.close.assert_called_once()


async def test_version_rejection_before_dispatch_is_a_known_execution_failure(
    legacy_snapshot: JsonObject,
) -> None:
    pools = MagicMock(spec=PoolRegistry)
    pools.lease.return_value.__aenter__.side_effect = DorisVersionError(DorisVersionCodes.MISMATCH)
    with pytest.raises(SqlExecutionFailure) as rejected:
        await SqlAccountExecutor(pools).execute(
            ConnectionSnapshot.model_validate(legacy_snapshot),
            SqlExecutionRequest(sql="CREATE TABLE new_table (id INT)"),
            context(),
        )
    assert rejected.value.code == DorisVersionCodes.MISMATCH and not rejected.value.unknown


async def test_legacy_saved_receipt_reuses_the_original_fingerprint_without_redelivery(
    legacy_snapshot: JsonObject,
) -> None:
    source = ConnectionSnapshot.model_validate(legacy_snapshot)
    binding = DatabaseExecutionBinding(
        binding_protocol_version=1,
        access_mode="database_account",
        connection_id=source.id,
        revision=1,
    )
    command = SqlExecutionCommand(connection_id=source.id, sql="SELECT 1 AS value")
    original = digest(
        {
            "tool": "database.execute",
            "command": command.model_dump(mode="json"),
            "connection": legacy_snapshot,
            "binding": binding.model_dump(mode="json"),
        }
    )
    connector = MagicMock(spec=DorisConnector)
    connector.execute = AsyncMock()
    authorizer = MagicMock(
        authorize=AsyncMock(return_value=DatabaseAccountAccess(connection=source, binding=binding))
    )
    service = SqlExecutionService(
        MagicMock(spec=Database), authorizer, ConnectorRegistry({"doris": connector})
    )
    result = SqlExecutionResult(
        execution_id="saved",
        result_kind=ExecutionResultKind.ROWS,
        completion_state=CompletionState.COMPLETED,
        connection_revision=1,
        captured_at=datetime.now(UTC),
        evidence_ref="saved-evidence",
    )
    service.receipts.reserve = AsyncMock(
        return_value=ExecutionReservation(execution_id="saved", send=False, result=result)
    )
    service.receipts.assert_active = AsyncMock()
    returned = await service.execute(
        command,
        DatabaseToolContext(execution=context(), tool_call_id="same-call", bindings=(binding,)),
    )
    assert service.receipts.reserve.call_args.args[0].fingerprint == original
    assert returned is result
    connector.execute.assert_not_called()


def test_database_execute_remains_one_tool_with_no_model_version_input() -> None:
    entry = BuiltinToolRegistry.require("database.execute")
    assert entry.wire_name == "database_execute"
    assert "Doris 2和4" in entry.description
    assert "doris_version" not in entry.schema.model_fields
    assert "doris_version" not in DatabaseExecutionBinding.model_fields


@pytest.mark.parametrize("version", [2, 4, None])
async def test_single_execute_passes_the_fixed_server_snapshot_to_the_shared_connector(
    legacy_snapshot: JsonObject, version: DorisMajorVersion | None
) -> None:
    source = ConnectionSnapshot.model_validate(legacy_snapshot)
    if version is not None:
        source.config.doris_version = version
    binding = DatabaseExecutionBinding(
        binding_protocol_version=1,
        access_mode="database_account",
        connection_id=source.id,
        revision=source.revision,
    )
    connector = MagicMock(spec=DorisConnector)
    connector.execute = AsyncMock(
        return_value=SqlDriverResult(result_kind=ExecutionResultKind.COMMAND)
    )
    authorizer = MagicMock(
        authorize=AsyncMock(return_value=DatabaseAccountAccess(connection=source, binding=binding))
    )
    service = SqlExecutionService(
        MagicMock(spec=Database), authorizer, ConnectorRegistry({"doris": connector})
    )
    service.receipts.reserve = AsyncMock(
        return_value=ExecutionReservation(execution_id="reserved", send=True)
    )
    service.receipts.observe = AsyncMock()
    service.receipts.assert_active = AsyncMock()
    await service.execute(
        SqlExecutionCommand(connection_id=source.id, sql="CREATE TABLE account_allowed (id INT)"),
        DatabaseToolContext(execution=context(), tool_call_id="one-entry", bindings=(binding,)),
    )
    passed = connector.execute.call_args.args[0]
    assert passed is source and passed.config.doris_version == version
    connector.execute.assert_awaited_once()
