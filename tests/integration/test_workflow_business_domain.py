"""真实 MySQL 验证目录业务域与既有执行场景的隔离和并发保护。"""

import asyncio

import httpx
import pytest
from sqlalchemy import select
from test_core import core as core

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.business_domain import WorkflowBusinessDomain

pytestmark = pytest.mark.integration
BASE = "/admin/riskcenter/policies"


async def test_shared_domain_and_legacy_scenario_routing(core):
    db, settings, actor = core
    app = create_app(settings)
    app.state.database = db
    app.dependency_overrides[get_actor] = lambda: actor
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1"
    ) as client:
        first, second = await asyncio.gather(
            *(
                client.post(BASE, json={"name": name, "business_domain": "wallet"})
                for name in ("提现超时", "提现风控")
            )
        )
        assert first.status_code == second.status_code == 201
        one, two = first.json(), second.json()
        assert one["scenario"] == "workflow-" + one["id"]
        assert one["scenario"] != two["scenario"]
        legacy = await client.post(
            BASE, json={"name": "历史", "scenario": "legacy-wallet-domain-test"}
        )
        assert legacy.status_code == 201 and legacy.json()["business_domain"] is None
        assert (
            await client.post(
                BASE, json={"name": "重复场景", "scenario": "legacy-wallet-domain-test"}
            )
        ).status_code == 409
        assert (await client.post(BASE, json={"name": "缺少归属和场景"})).status_code == 422
        assert (
            await client.post(BASE, json={"name": "未知域", "business_domain": "unknown-domain"})
        ).status_code == 422
        filtered = (
            await client.get(BASE, params={"business_domain": "wallet", "limit": 1})
        ).json()
        assert filtered["total"] == 2 and len(filtered["items"]) == 1
        assert (await client.get(BASE, params={"business_domain": "invalid"})).status_code == 422
        assert (await client.get(BASE, params={"business": "wallet"})).json()["items"][0][
            "id"
        ] == legacy.json()["id"]
        assert (
            await client.get(
                BASE, params={"business_domain": "wallet", "business": "legacy"}
            )
        ).json()["total"] == 0
        assert [item.value for item in WorkflowBusinessDomain] == app.openapi()["components"][
            "schemas"
        ]["WorkflowBusinessDomain"]["enum"]


async def test_domain_cas_audit_and_permission(core):
    db, settings, owner = core
    app = create_app(settings)
    app.state.database = db
    current = owner
    app.dependency_overrides[get_actor] = lambda: current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1"
    ) as client:
        policy = (
            await client.post(BASE, json={"name": "客户咨询", "scenario": "case-intake"})
        ).json()
        path = f"{BASE}/{policy['id']}/business-domain"
        body = {"expected_business_domain": None, "business_domain": "support"}
        current = owner.model_copy(
            update={"permissions": frozenset({Permission.READ}), "is_admin": False}
        )
        assert (await client.patch(path, json=body)).status_code == 403
        current = owner.model_copy(update={"tenant_id": new_id()})
        assert (await client.patch(path, json=body)).status_code == 404
        current = owner
        changed = await client.patch(path, json=body)
        assert changed.status_code == 200 and changed.json()["scenario"] == "case-intake"
        assert changed.json()["business_domain"] == "support"
        assert (
            await client.patch(path, json={**body, "business_domain": "crm"})
        ).status_code == 409
        assert (await client.patch(path, json={"business_domain": "support"})).status_code == 422
        assert (await client.get(f"{BASE}/{policy['id']}")).json()["business_domain"] == "support"
        async with db.sessions() as session:
            entries = (
                await session.scalars(
                    select(AuditRecord).where(
                        AuditRecord.tenant_id == owner.tenant_id,
                        AuditRecord.resource_id == policy["id"],
                        AuditRecord.action == "policy.business_domain.update",
                    )
                )
            ).all()
            assert len(entries) == 1 and entries[0].payload["previous_domain"] is None
        await client.request(
            "DELETE",
            f"{BASE}/{policy['id']}",
            json={"expected_active_version": None, "reason": "隔离租户流程已归档"},
        )
        assert (
            await client.patch(
                path,
                json={"expected_business_domain": "support", "business_domain": "crm"},
            )
        ).status_code == 409
