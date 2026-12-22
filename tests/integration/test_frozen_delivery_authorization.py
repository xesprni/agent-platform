"""以隔离 MySQL 租户验证投递领取令牌与在线应用执行授权的独立边界。"""

from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_application_open_api import (
    app_enabled,
    bearer,
    business,
    registered,
)
from test_application_open_api import (
    application_qa as application_qa,
)
from test_result_delivery import delivery_context as delivery_context
from test_result_delivery import publish_run

from agent_platform.bootstrap.database import aware, new_id, utcnow
from agent_platform.bootstrap.runtime import PoolLeaseGuard
from agent_platform.modules.applications.execution import ApplicationExecutionGuard
from agent_platform.modules.applications.models import RunAccessContext
from agent_platform.modules.deliveries.service import DeliveryOutcome, DeliveryService
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def test_frozen_claim_bound_to_target_and_token(delivery_context):
    database, _, _, _ = delivery_context
    await publish_run(delivery_context)
    service = DeliveryService(database)
    guard = PoolLeaseGuard(database)
    claim = await service.claim()
    if claim.request.output.kind == "mysql":
        await service.finish(claim, DeliveryOutcome(receipt={"test": True}))
        claim = await service.claim()
    context, connection = claim.context, claim.connection
    await guard.check(context, connection)
    bad = (
        (replace(context, tenant_id="other-" + new_id()), connection),
        (replace(context, actor_id=new_id()), connection),
        (replace(context, run_id=new_id()), connection),
        (replace(context, attempt_token="stale"), connection),
        (replace(context, workload="rule.online"), connection),
        (context, connection.model_copy(update={"id": new_id()})),
    )
    for untrusted_context, target in bad:
        with pytest.raises(DomainError) as denied:
            await guard.check(untrusted_context, target)
        assert denied.value.code == "DELIVERY_LEASE_INVALID"
    await service.finish(claim, DeliveryOutcome(receipt={"test": True}))
    with pytest.raises(DomainError, match="投递租约已失效"):
        await guard.check(context, connection)


async def test_frozen_authority_respects_revocation_not_calculation_deadline(application_qa):
    qa = application_qa
    db, settings, client, _, policy = qa
    app, credential = await registered(qa)
    response = await client.post(
        f"/rpc-api/riskcenter/policies/{policy}/evaluations",
        headers=await bearer(qa, credential),
        json=business(),
    )
    claim = await RunService(db, settings).claim(response.json()["run_id"])
    guard = ApplicationExecutionGuard(db)
    # 模拟需要业务取数的已接受运行，仅在本测试租户的快照植入这个分支条件。
    async with db.sessions.begin() as session:
        row = await session.scalar(select(Run).where(Run.uid == claim.context.run_id))
        row.bundle = {**row.bundle, "operations": {"test": {}}}
    with pytest.raises(DomainError) as no_read:
        await guard.check(replace(claim.context, permissions=frozenset({Permission.EXECUTE})))
    assert no_read.value.code == "APPLICATION_ACCESS_REVOKED"

    past = utcnow() - timedelta(minutes=1)
    async with db.sessions.begin() as session:
        row = await session.scalar(select(Run).where(Run.uid == claim.context.run_id))
        fixed = await session.get(RunAccessContext, row.id)
        fixed.deadline = row.deadline = past
    with pytest.raises(DomainError) as expired:
        await guard.check(replace(claim.context, deadline=aware(past)))
    assert expired.value.code == "DEADLINE_EXCEEDED"
    outbox = replace(
        claim.context, permissions=frozenset(), deadline=aware(utcnow() + timedelta(minutes=1))
    )
    await guard.check_delivery(outbox)
    await app_enabled(qa, app, False)
    with pytest.raises(DomainError) as stopped:
        await guard.check_delivery(outbox)
    assert stopped.value.code == "APPLICATION_ACCESS_REVOKED"
