"""验证运行池显式选择标准库解码，不连接真实 MySQL。"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agent_platform.adapters.agent_runtime import persistence
from agent_platform.adapters.agent_runtime.store_json import deserialize_store_value


async def test_persistence_injects_stdlib_store_deserializer() -> None:
    pools = [MagicMock(wait_closed=AsyncMock()) for _ in range(2)]
    factory = persistence.AgentPersistenceFactory(
        persistence.PersistenceOptions(database_url="mysql+asyncmy://localhost/test")
    )
    with (
        patch.object(persistence.asyncmy, "create_pool", AsyncMock(side_effect=pools)),
        patch.object(persistence, "AsyncMyStore", wraps=persistence.AsyncMyStore) as store,
    ):
        async with factory:
            store.assert_called_once_with(pools[1], deserializer=deserialize_store_value)
            decode = store.call_args.kwargs["deserializer"]
            text = '{"内容":["示例",true,null]}'
            with patch.object(json, "loads", wraps=json.loads) as loads:
                for content in (text, text.encode("utf-8")):
                    assert decode(content) == {"内容": ["示例", True, None]}
                    loads.assert_called_with(content)


@pytest.mark.parametrize("invalid", [b"{", "null", "[]", 1])
def test_store_rejects_invalid_values(invalid: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        deserialize_store_value(invalid)
