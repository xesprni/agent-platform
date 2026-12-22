"""SDK 结构状态的纯判断与安全错误摘要。"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from asyncmy.errors import OperationalError
from langgraph.checkpoint.mysql.asyncmy import AsyncMySaver
from langgraph.store.mysql.asyncmy import AsyncMyStore

from agent_platform.bootstrap.schema import SchemaDefaults
from agent_platform.bootstrap.sdk_schema import SdkSchemaService, SdkSchemaState


def test_ledger_missing_future_and_gaps_require_inspection() -> None:
    checkpoint, _ = SdkSchemaService._COMPONENTS
    assert checkpoint.conflict(set(), ()) is None
    assert checkpoint.conflict({checkpoint.ledger}, ()) is None
    assert checkpoint.conflict(set(checkpoint.tables), ()) is not None
    assert checkpoint.conflict({checkpoint.ledger}, (0,)) is not None
    full = tuple(range(checkpoint.steps))
    present = {checkpoint.ledger, *checkpoint.tables}
    assert checkpoint.conflict(present, full) is None
    assert checkpoint.conflict(present - {"checkpoints"}, full) is not None
    assert checkpoint.conflict(present, (*full, checkpoint.steps)) is not None
    assert checkpoint.conflict(present, full[1:]) is not None


def test_database_diagnostics_expose_only_the_numeric_code() -> None:
    for errno, state in ((1054, SdkSchemaState.INCONSISTENT), (1142, SdkSchemaState.UNAVAILABLE)):
        report = SdkSchemaService._error_report(OperationalError(errno, "secret-db-host"))
        assert report.state is state
        assert str(errno) in report.detail
        assert "secret" not in report.detail


@pytest.mark.parametrize(
    ("failure", "readable"), [(OperationalError(1142, "denied"), False), (TimeoutError(), None)]
)
async def test_partial_sdk_read_preserves_observations(monkeypatch, failure, readable) -> None:
    engine = MagicMock()
    engine.url.database = "sdk_metrics"
    connection = engine.connect.return_value.__aenter__.return_value
    rows = MagicMock()
    rows.tuples.return_value.all.return_value = [
        (name, "BASE TABLE") for name in SchemaDefaults.SDK_TABLES
    ]
    connection.execute.return_value = rows
    connection.scalars.side_effect = [
        range(len(AsyncMySaver.MIGRATIONS)),
        range(len(AsyncMyStore.MIGRATIONS)),
    ]
    service = SdkSchemaService(engine)
    monkeypatch.setattr(service, "_driver", AsyncMock())
    checkpoint = AsyncMock()
    monkeypatch.setattr(AsyncMySaver, "aget_tuple", checkpoint)
    monkeypatch.setattr(AsyncMyStore, "abatch", AsyncMock(side_effect=failure))
    report = await service.inspect()
    assert report.state == SdkSchemaState.UNAVAILABLE
    assert (
        report.metrics.present_tables
        == report.metrics.required_tables
        == len(SchemaDefaults.SDK_TABLES)
    )
    assert report.metrics.checkpoint_readable is True
    assert report.metrics.store_readable is readable
    checkpoint.assert_awaited_once()
