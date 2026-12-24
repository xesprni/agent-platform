"""结果配置与映射的纯契约测试，不代替真实目标投递验证。"""

from collections.abc import AsyncGenerator

import pytest
from pydantic import ValidationError

from agent_platform.modules.deliveries.mapping import freeze_redis
from agent_platform.modules.policies.output_contracts import OutputValue, RedisOutput, ResultOutput
from agent_platform.shared.contracts import DomainError


def test_mapping_roundtrip_and_source_result_fields():
    config = RedisOutput(
        data_type="hash",
        key_template="workflow:{source.customer.id}",
        fields={
            "decision-{result.code}": OutputValue(path="result.score"),
            "constant": OutputValue(literal=None),
        },
    )
    restored = RedisOutput.model_validate(config.model_dump(mode="json"))
    assert restored == config
    assert freeze_redis(
        restored,
        {"source": {"customer": {"id": "c1"}}, "result": {"code": "ok", "score": 90}, "event": {}},
    ) == {
        "data_type": "hash",
        "key": "workflow:c1",
        "fields": {"decision-ok": "90", "constant": "null"},
    }


@pytest.mark.parametrize(
    "binding",
    [{}, {"path": "result.x", "literal": None}, {"path": "__class__"}, {"path": "source.x()"}],
)
def test_invalid_binding_rejected(binding):
    with pytest.raises(ValidationError):
        OutputValue.model_validate(binding)


@pytest.mark.parametrize("key", ["x:{result.x", "x:{source.x + 1}", "x:{{result.x}}"])
def test_invalid_template_rejected(key):
    with pytest.raises(ValidationError):
        RedisOutput(key_template=key)


@pytest.mark.parametrize("value", [None, {}, [], ""])
def test_key_placeholders_require_nonempty_scalar(value):
    with pytest.raises(DomainError, match="非空标量"):
        freeze_redis(RedisOutput(key_template="key:{result.id}"), {"result": {"id": value}})


def test_huge_integer_score_and_missing_field_are_safe_domain_errors():
    config = RedisOutput(
        data_type="zset", key_template="test", score=OutputValue(path="result.score")
    )
    with pytest.raises(DomainError) as huge:
        freeze_redis(config, {"result": {"score": 10**400}})
    assert huge.value.code == "OUTPUT_SCORE_TYPE"
    with pytest.raises(DomainError) as missing:
        freeze_redis(config, {"result": {}})
    assert missing.value.code == "OUTPUT_FIELD_MISSING"


def test_reserved_key_and_field_collisions_rejected():
    with pytest.raises(DomainError) as reserved:
        freeze_redis(RedisOutput(key_template="__ap_delivery:x"), {"result": {}})
    assert reserved.value.code == "OUTPUT_KEY_RESERVED"
    config = RedisOutput(
        data_type="hash",
        key_template="test",
        fields={"{result.a}": OutputValue(literal=1), "{result.b}": OutputValue(literal=2)},
    )
    with pytest.raises(DomainError) as duplicate:
        freeze_redis(config, {"result": {"a": "same", "b": "same"}})
    assert duplicate.value.code == "OUTPUT_FIELD_COLLISION"


def test_output_target_options_and_defaults():
    output = ResultOutput(id="cache", kind="redis", connection_ref="cache", redis=RedisOutput())
    assert output.redis.ttl_seconds == 604800
    assert ResultOutput.model_validate(output.model_dump(mode="json")) == output
    with pytest.raises(ValidationError):
        ResultOutput(id="mysql", kind="mysql", connection_ref="sql", topic="forbidden")


@pytest.mark.parametrize(
    "code,retryable,uncertain",
    [(1045, False, False), (1146, False, False), (1213, True, False), (2013, True, True)],
)
async def test_worker_mysql_failure_classification(code, retryable, uncertain):
    """纯错误分类验证，不将注入错误视为真实源端故障。"""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from sqlalchemy.exc import OperationalError

    from agent_platform.adapters.pools.registry import PoolResource
    from agent_platform.modules.deliveries.worker import DeliveryWorker

    @asynccontextmanager
    async def lease(connection, context) -> AsyncGenerator[PoolResource, None]:
        yield PoolResource()

    claim = SimpleNamespace(
        connection=None,
        context=None,
        request=SimpleNamespace(output=SimpleNamespace(timeout_seconds=1, kind="mysql")),
    )
    service = SimpleNamespace(claim=AsyncMock(return_value=claim), finish=AsyncMock())
    sink = SimpleNamespace(
        send=AsyncMock(side_effect=OperationalError(None, None, Exception(code, "injected")))
    )
    registry = SimpleNamespace(get=lambda kind: sink)
    worker = DeliveryWorker(service, SimpleNamespace(lease=lease), registry)
    assert await worker.once()
    outcome = service.finish.call_args.args[1]
    assert outcome.retryable is retryable and outcome.uncertain is uncertain


def test_mysql_output_is_local_and_external_outputs_require_connections():
    """同库输出无需连接；旧外部配置不能按新合同重新执行。"""
    local = ResultOutput(id="local", kind="mysql")
    assert local.connection_ref is None
    assert ResultOutput.model_validate(local.model_dump(mode="json")) == local
    with pytest.raises(ValidationError, match="不能指定外部连接"):
        ResultOutput(id="old", kind="mysql", connection_ref="old-external")
    for kind, options in (("redis", {"redis": RedisOutput()}), ("kafka", {"topic": "events"})):
        with pytest.raises(ValidationError, match="必须指定固定连接"):
            ResultOutput(id="external", kind=kind, **options)


async def test_mysql_worker_never_leases_external_connection():
    """应用库写入不经过外部连接池，也不需要用户连接凭据。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from agent_platform.modules.deliveries.worker import DeliveryWorker

    request = SimpleNamespace(output=ResultOutput(id="local", kind="mysql"))
    claim = SimpleNamespace(request=request, connection=None)
    service = SimpleNamespace(claim=AsyncMock(return_value=claim), finish=AsyncMock())
    sink = SimpleNamespace(send=AsyncMock(return_value={"result_id": "confirmed"}))
    pools = SimpleNamespace(lease=Mock(side_effect=AssertionError("不应借用外部连接")))
    worker = DeliveryWorker(service, pools, SimpleNamespace(get=lambda kind: sink))
    assert await worker.once()
    sink.send.assert_awaited_once_with(request)
    pools.lease.assert_not_called()
    assert service.finish.call_args.args[1].receipt == {"result_id": "confirmed"}


def test_legacy_mysql_target_detection_preserves_frozen_document():
    """历史目标只检测，不删除连接引用或重新计算固定摘要。"""
    from copy import deepcopy

    from agent_platform.modules.deliveries.models import ResultDelivery
    from agent_platform.modules.deliveries.service import DeliveryService

    target = {
        "output": {"id": "old", "kind": "mysql", "connection_ref": "external"},
        "connection": {"id": "fixed"},
    }
    original = deepcopy(target)
    row = ResultDelivery(kind="mysql", target=target)
    assert DeliveryService._legacy_mysql_target(row)
    assert target == original
    assert not DeliveryService._legacy_mysql_target(
        ResultDelivery(
            kind="mysql", target={"output": {"id": "local", "kind": "mysql"}, "connection": None}
        )
    )
