"""真实ASGI HTTP与MySQL验证显式配置缺标记不会被默认工厂隐式升级。"""
from copy import deepcopy

import httpx
import pytest
from sqlalchemy import func, select
from test_agent_configuration import environment as environment

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.modules.agents.models import AgentProfile, AgentProfileRevision
from agent_platform.modules.runs.models import Run

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("operation", ["create", "update", "prompt-preview", "runtime-preview"])
@pytest.mark.parametrize("missing", ["schema_version", "prompt_protocol"])
async def test_explicit_config_missing_protocol_is_rejected_before_write(environment, operation, missing):
    database, settings, actor = environment
    app = create_app(settings)

    async def current_actor():
        return actor

    app.dependency_overrides[get_actor] = current_actor
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # 省略整份config属于新建默认草稿，区别于提交缺标记的原始配置。
            created = await client.post("/admin/riskcenter/agents", json={"name": "明确默认工厂草稿"})
            assert created.status_code == 201, created.text
            body = created.json()
            assert body["config"]["schema_version"] == 4
            assert body["config"]["prompt"]["protocol_version"] == 2
            invalid = deepcopy(body["config"])
            if missing == "schema_version":
                invalid.pop("schema_version")
            else:
                invalid["prompt"].pop("protocol_version")
            path = f"/admin/riskcenter/agents/{body['id']}"
            request = {"expected_revision": 1, "config": invalid}
            if operation == "create":
                response = await client.post("/admin/riskcenter/agents", json={"name": "不得自动升级", "config": invalid})
            elif operation == "update":
                response = await client.patch(path, json=request)
            else:
                if operation == "prompt-preview":
                    request["sample"] = {"content": "合成样例"}
                response = await client.post(f"{path}/{operation}", json=request)
            assert response.status_code == 422, response.text
            assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AgentProfile).where(AgentProfile.tenant_id == actor.tenant_id)) == 1
        assert await session.scalar(select(func.count()).select_from(AgentProfileRevision).where(AgentProfileRevision.profile_id == select(AgentProfile.id).where(AgentProfile.uid == body["id"]).scalar_subquery())) == 1
        assert await session.scalar(select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)) == 0
