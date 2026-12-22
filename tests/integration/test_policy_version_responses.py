"""真实审核发布与ASGI响应验证，防止仅服务层测试漏掉非空版本列表的二次校验。"""

from datetime import datetime, timedelta

import httpx
import pytest
from test_schema_identity import identity_core as identity_core
from test_schema_identity import sample_bundle

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.changes.schemas import (
    CheckCommand,
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService

pytestmark = pytest.mark.integration


async def test_version_list_returns_published_records_through_real_http_response_validation(identity_core):
    database, settings, actor = identity_core
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(CreatePolicyCommand(name="版本响应回归", scenario=new_id()), actor)
        empty = await rules.create_policy(CreatePolicyCommand(name="尚未发布", scenario=new_id()), actor)
        policy_uid, empty_uid = policy.uid, empty.uid
        bundles = {}
        for version in [1, 2]:
            bundle = sample_bundle()
            bundle["graph"]["nodes"][0]["id"] = f"output_{version}"
            change = await rules.create(policy_uid, CreateChangeCommand(bundle=bundle, base_version=version - 1 if version > 1 else None), actor)
            await rules.check(change.uid, CheckCommand(expected_revision=1), actor)
            await rules.submit_review(change.uid, RevisionCommand(expected_revision=1), actor)
            await rules.approve(change.uid, RevisionCommand(expected_revision=1), actor)
            publication = await rules.publish(change.uid, PublishCommand(idempotency_key=new_id()), actor)
            assert publication.version == version
            bundles[version] = change.bundle
    app = create_app(settings)
    app.state.database = database
    app.dependency_overrides[get_actor] = lambda: actor
    url = f"/admin/riskcenter/policies/{policy_uid}/versions"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(url)
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["total"] == 2
        assert [item["version"] for item in page["items"]] == [2, 1]
        for item in page["items"]:
            assert item["id"] == f"{policy_uid}:{item['version']}"
            assert item["policy_id"] == policy_uid and item["bundle"] == bundles[item["version"]]
            assert datetime.fromisoformat(item["created_at"]).utcoffset() == timedelta(0)
        older = await client.get(url, params={"offset": 1, "limit": 1})
        assert older.status_code == 200 and older.json()["items"] == page["items"][1:]
        assert (await client.get(f"/admin/riskcenter/policies/{empty_uid}/versions")).json() == {"items": [], "total": 0}
        assert (await client.get(f"/admin/riskcenter/policies/{new_id()}/versions")).status_code == 404
        app.dependency_overrides[get_actor] = lambda: actor.model_copy(update={"tenant_id": "foreign-tenant"})
        assert (await client.get(url)).status_code == 404
        app.dependency_overrides[get_actor] = lambda: actor.model_copy(update={"permissions": frozenset()})
        assert (await client.get(url)).status_code == 403
