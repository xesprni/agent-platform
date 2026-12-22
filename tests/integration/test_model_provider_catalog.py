"""在随机租户内核验厂商登记统计和模型凭据的端点变更约束，无外部模型调用。"""

import pytest
from test_agent_configuration import environment as environment
from test_model_capability_http import local_target_before_fixtures as local_target_before_fixtures
from test_model_capability_http import model_api as model_api

from agent_platform.modules.agents.model_providers import list_model_providers

pytestmark = pytest.mark.integration
BASE = "/admin/riskcenter/model-connections"
PROVIDERS = "/admin/riskcenter/model-providers"


async def test_model_provider_metadata_is_counted_once_per_live_asset(model_api):
    client, database, actor = model_api

    async def counts():
        reply = await client.get(PROVIDERS)
        assert reply.status_code == 200
        return {item["id"]: item["connection_count"] for item in reply.json()["items"]}

    assert sum((await counts()).values()) == 0
    base = {
        "name": "厂商目录测试",
        "model_ids": ["fixture-model"],
        "provider": "openai-compatible",
        "base_url": "https://api.openrouter.example.invalid/v1",
        "preset_id": "openrouter",
        "credential": {"api_key": "unit-test-only"},
    }
    create = await client.post(BASE, json=base)
    assert create.status_code == 201 and create.json()["preset_id"] == "openrouter"
    endpoint = BASE + "/" + create.json()["id"]
    changed = await client.patch(
        endpoint, json={"expected_revision": 1, "base_url": "https://different.invalid/v1"}
    )
    assert (
        changed.status_code == 422
        and changed.json()["error"]["code"] == "MODEL_CREDENTIAL_REQUIRED"
    )
    assert (await client.get(endpoint)).json()["revision"] == 1
    reused = await client.patch(
        endpoint,
        json={
            "expected_revision": 1,
            "base_url": "https://different.invalid/v1",
            "credential": base["credential"],
        },
    )
    assert (
        reused.status_code == 422 and reused.json()["error"]["code"] == "MODEL_CREDENTIAL_REQUIRED"
    )
    rotate = await client.patch(
        endpoint,
        json={
            "expected_revision": 1,
            "base_url": "https://different.invalid/v1",
            "credential": {"api_key": "replacement-only"},
            "enabled": False,
        },
    )
    assert rotate.status_code == 200 and rotate.json()["revision"] == 2
    current = await counts()
    assert current["openrouter"] == 1 and sum(current.values()) == 1
    async with database.sessions() as session:
        other = await list_model_providers(
            session, actor.model_copy(update={"tenant_id": actor.tenant_id + "-other"})
        )
        assert all(item.connection_count == 0 for item in other.items)
    relabel = await client.patch(endpoint, json={"expected_revision": 2, "preset_id": "custom"})
    assert relabel.status_code == 200
    assert (await counts())["custom"] == 1
    remove = await client.request(
        "DELETE", endpoint, json={"expected_revision": 3, "reason": "隔离租户测试清理"}
    )
    assert remove.status_code == 200 and sum((await counts()).values()) == 0
