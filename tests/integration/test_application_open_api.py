"""隔离MySQL与真实ASGI验证外部身份、幂等、字段收窄、预算及Worker撤权。"""

import asyncio
import hashlib
import os
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient, BasicAuth, Request, Response
from identity_fixtures import enroll_test_account
from sqlalchemy import delete, func, select
from sqlalchemy.engine import make_url

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id, utcnow
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.applications.execution import ApplicationExecutionGuard
from agent_platform.modules.applications.models import (
    Application,
    RunAccessContext,
)
from agent_platform.modules.applications.schemas import ApplicationBudgets
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.access_bootstrap import AccessBootstrapService
from agent_platform.modules.identity.models import ApiKey, Identity
from agent_platform.modules.identity.passwords import PasswordAuthenticator
from agent_platform.modules.identity.schemas import LoginCommand, Permission
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
PASSWORD = "application-isolated-qa-password-42"


@pytest.fixture
async def application_qa():
    """仅在显式选择的本机隔离库创建随机租户，兼容历史 25416 验收配置。"""
    target = os.environ.get("AGENT_PLATFORM_APPLICATION_QA_DATABASE_URL")
    if not target:
        if os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT") != "25416":
            pytest.skip("需要本机隔离库 AGENT_PLATFORM_APPLICATION_QA_DATABASE_URL 或专用 25416 配置")
        target = os.environ.get("AGENT_PLATFORM_DATABASE_URL")
        if not target or make_url(target).port != 25416:
            pytest.skip("实际连接并非隔离 QA 平台 25416")
    if make_url(target).host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.skip("应用接口验收仅支持本机隔离数据库")
    settings = Settings(
        _env_file=None,
        database_url=target,
        bootstrap_tenant_id=f"application-{new_id()}",
        legacy_api_keys_enabled=True,
    )
    database = Database(settings)
    hashed = await PasswordAuthenticator(settings).hash(PASSWORD)
    async with database.sessions.begin() as session:
        identity = Identity(
            tenant_id=settings.bootstrap_tenant_id,
            username="app-admin",
            kind="human",
            is_admin=True,
            authz_mode="simple",
            permissions=[str(value) for value in Permission],
            password_hash=hashed,
        )
        session.add(identity)
        await session.flush()
        await AccessBootstrapService(session).ensure_admin(identity)
    login = await enroll_test_account(
        database,
        settings,
        LoginCommand(
            username="app-admin", password=PASSWORD, tenant_id=settings.bootstrap_tenant_id
        ),
    )
    actor = login.response.user
    admin = {"Authorization": f"Bearer {login.response.access_token}"}
    raw = {
        "schema_version": 2,
        "output_schema": {
            "type": "object",
            "required": ["score", "private"],
            "properties": {"score": {"type": "integer"}, "private": {"type": "integer"}},
        },
        "graph": {
            "nodes": [
                {
                    "id": "calculate",
                    "kind": "aggregate",
                    "config": {"expressions": {"score": "7", "private": "999"}},
                },
                {
                    "id": "result",
                    "kind": "output",
                    "bindings": {
                        "score": "nodes.calculate.score",
                        "private": "nodes.calculate.private",
                    },
                },
            ],
            "edges": [],
        },
    }
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="开放测试策略", scenario=new_id()), actor
        )
        change = await rules.create(policy.uid, CreateChangeCommand(bundle=raw), actor)
        await rules.check(change.uid, RevisionCommand(expected_revision=1), actor)
        await rules.submit_review(change.uid, RevisionCommand(expected_revision=1), actor)
        await rules.approve(change.uid, RevisionCommand(expected_revision=1), actor)
        await rules.publish(change.uid, PublishCommand(idempotency_key=new_id()), actor)
    app = create_app(settings)
    app.state.database = database
    async with AsyncClient(transport=ASGITransport(app), base_url="http://testserver") as client:
        yield database, settings, client, admin, policy.uid
    await database.close()


async def registered(qa):
    """经真实管理员Bearer创建简化应用，一次签发可直接使用的长期凭据。"""
    _, _, client, admin, _ = qa
    created = await client.post(
        "/admin/riskcenter/applications", headers=admin, json={"name": "合成调用方", "operation_id": new_id()}
    )
    assert created.status_code == 201, created.text
    application = created.json()
    issued = await client.post(
        f"/admin/riskcenter/applications/{application['id']}/credentials",
        headers=admin,
        json={"name": "第一把", "operation_id": new_id()},
    )
    assert issued.status_code == 201, issued.text
    credential = issued.json()
    assert credential["expires_at"] is None and credential["credential"]["expires_at"] is None
    assert issued.headers["Cache-Control"] == "no-store"
    return application, credential


async def bearer(qa, credential):
    """凭据直接作Bearer，不再获取短期票据。"""
    return {"Authorization": f"Bearer {credential['client_secret']}"}


async def app_enabled(qa, application, enabled):
    """管理员用当前CAS启停，测试执行中撤权，不改服务身份或数据表权限。"""
    client, admin = qa[2:4]
    current = (await client.get(f"/admin/riskcenter/applications/{application['id']}", headers=admin)).json()
    updated = await client.patch(
        f"/admin/riskcenter/applications/{application['id']}",
        headers=admin,
        json={
            "expected_revision": current["revision"],
            "enabled": enabled,
            "reason": "隔离撤权验证",
        },
    )
    assert updated.status_code == 200, updated.text


async def execution_access(qa, application, kind, enabled):
    """仅改本随机夹具的当前执行状态，保持真实池等待和发送复验。"""
    if kind == "application":
        await app_enabled(qa, application, enabled)
        return
    from agent_platform.modules.policies.models import Policy

    database, _, _, _, policy_uid = qa
    async with database.sessions.begin() as session:
        app = await session.scalar(select(Application).where(Application.uid == application["id"]))
        if kind == "policy":
            policy = await session.scalar(
                select(Policy).where(Policy.uid == policy_uid, Policy.tenant_id == app.tenant_id)
            )
            policy.deleted_at = None if enabled else utcnow()
        else:
            identity = await session.get(Identity, app.service_identity_id)
            identity.enabled = enabled


def business(request_id=None):
    """不同测试采用随机幂等键，保留独立业务编号。"""
    return {
        "request_id": request_id or new_id(),
        "business_id": "00001234",
        "subject_id": "synthetic",
        "event_time": datetime.now(UTC).isoformat(),
        "data": {"amount": 10},
    }


async def legacy_grant_paths(qa, application, paths, *, execute=True, read=True):
    """仅在随机QA应用构造历史授权事实；新公开协议不提供此写入入口。"""
    from agent_platform.modules.applications.models import ApplicationPolicyGrant
    from agent_platform.modules.policies.models import Policy

    database, _, _, _, policy_uid = qa
    async with database.sessions.begin() as session:
        app = await session.scalar(select(Application).where(Application.uid == application["id"]))
        policy = await session.scalar(
            select(Policy).where(Policy.uid == policy_uid, Policy.tenant_id == app.tenant_id)
        )
        app.scopes = ["policy:execute", "run:read"]
        await session.execute(
            delete(ApplicationPolicyGrant).where(ApplicationPolicyGrant.application_id == app.id)
        )
        session.add(
            ApplicationPolicyGrant(
                application_id=app.id,
                policy_id=policy.id,
                can_execute=execute,
                can_read=read,
                allowed_output_paths=paths,
            )
        )


async def legacy_snapshot(qa, uid, paths):
    """只给合成运行构造迁移前固定字段上限，证明新鉴权不扩大历史结果。"""
    from agent_platform.modules.applications.projection import ResultProjector

    async with qa[0].sessions.begin() as session:
        run = await session.scalar(select(Run).where(Run.uid == uid))
        fixed = await session.get(RunAccessContext, run.id)
        fixed.fixed_projection = (
            ResultProjector().freeze(run.bundle.get("output_schema"), paths).model_dump(mode="json")
        )
        fixed.allowed_output_paths = paths
        fixed.scopes = ["policy:execute", "run:read"]


async def test_opaque_credentials_and_closed_legacy_endpoints(application_qa):
    """长期凭据直接认证；人工/旧JWT/内部key不能串用，旧OAuth与管理配置入口关闭。"""
    database, settings, client, admin, policy = application_qa
    application, credential = await registered(application_qa)
    proof = await bearer(application_qa, credential)
    assert (await client.get("/rpc-api/riskcenter/evaluations", headers=proof)).status_code == 200
    for path in ("/admin/riskcenter/auth/me", "/admin/riskcenter/applications", "/admin/riskcenter/agent-threads"):
        assert (await client.get(path, headers=proof)).status_code == 401
    assert (await client.get("/rpc-api/riskcenter/evaluations", headers=admin)).status_code == 401
    assert (await client.get("/open/v1/evaluations", headers=proof)).status_code == 404
    assert (
        await client.post(
            "/oauth/token",
            auth=BasicAuth(credential["client_id"], credential["client_secret"]),
            data={"grant_type": "client_credentials"},
        )
    ).status_code == 404
    for suffix in ("grants", "budgets"):
        assert (
            await client.put(
                f"/admin/riskcenter/applications/{application['id']}/{suffix}", headers=admin, json={}
            )
        ).status_code in {404, 405}
    for extra in ({"expires_in_seconds": 3600}, {"rotation_grace_seconds": 300}):
        rejected = await client.post(
            f"/admin/riskcenter/applications/{application['id']}/credentials",
            headers=admin,
            json={"name": "不可配置期限", "operation_id": new_id(), **extra},
        )
        assert rejected.status_code == 422
    from agent_platform.entrypoints.mcp.auth import PlatformTokenVerifier

    assert (
        await PlatformTokenVerifier(database, settings).verify_token(credential["client_secret"])
        is None
    )
    async with database.sessions() as session:
        app = await session.scalar(select(Application).where(Application.uid == application["id"]))
        identity = await session.get(Identity, app.service_identity_id)
        assert (
            identity.authz_mode == "legacy" and identity.kind == "service" and not identity.is_admin
        )
        key = await session.scalar(select(ApiKey).where(ApiKey.identity_id == identity.id))
        assert key.token_hash != credential["client_secret"]


async def test_concurrent_idempotency_projection_and_cross_application(application_qa):
    """并发同键唯一；POST始终摘要；跨应用404与计数一致；扩大不扩大旧结果。"""
    qa = application_qa
    database, settings, client, _, policy = qa
    app, credential = await registered(qa)
    other_app, other_credential = await registered(qa)
    headers = await bearer(qa, credential)
    other_headers = await bearer(qa, other_credential)
    body = business()
    responses = await asyncio.gather(
        *(
            client.post(f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=headers, json=body)
            for _ in range(5)
        )
    )
    assert all(response.status_code == 202 for response in responses), [
        response.text for response in responses
    ]
    ids = {response.json()["run_id"] for response in responses}
    assert len(ids) == 1
    uid = ids.pop()
    conflict = await client.post(
        f"/rpc-api/riskcenter/policies/{policy}/evaluations",
        headers=headers,
        json={**body, "data": {"amount": 11}},
    )
    assert conflict.status_code == 409
    async with database.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == uid))
        fixed = await session.get(RunAccessContext, run.id)
        assert fixed is not None and fixed.deadline == run.deadline
        original_deadline, original_version = run.deadline, run.policy_version
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(uid)
    finally:
        await runtime.close()
    detail = await client.get(f"/rpc-api/riskcenter/evaluations/{uid}", headers=headers)
    assert detail.json()["status"] == "SUCCEEDED", detail.text
    assert detail.json()["result"] == {"score": 7, "private": 999}
    again = await client.post(f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=headers, json=body)
    assert again.status_code == 202 and "result" not in again.json()
    assert again.json()["deadline"] == responses[0].json()["deadline"]
    assert (
        await client.get(f"/rpc-api/riskcenter/evaluations/{uid}", headers=other_headers)
    ).status_code == 404
    assert (await client.get("/rpc-api/riskcenter/evaluations", headers=other_headers)).json() == {
        "items": [],
        "total": 0,
    }
    page = (await client.get("/rpc-api/riskcenter/evaluations", headers=headers)).json()
    assert page["total"] == 1 and "result" not in page["items"][0]
    # 新模式不受历史Grant/Scope限制，但只能取业务result，不能读取输入或证据。
    await legacy_grant_paths(qa, app, [], execute=False, read=False)
    assert (await client.get(f"/rpc-api/riskcenter/evaluations/{uid}", headers=headers)).json()["result"] == {
        "score": 7,
        "private": 999,
    }
    assert not {"inputs", "trace", "bundle", "evidence"}.intersection(detail.json())
    async with database.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == uid))
        assert (run.deadline, run.policy_version) == (original_deadline, original_version)


async def test_independent_issue_and_disable_preserve_accepted_run(application_qa):
    """签发第二把不禁用第一把；显式禁用立即拒绝新请求但不取消已接受运行。"""
    database, settings, client, admin, policy = application_qa
    app, credential = await registered(application_qa)
    proof = await bearer(application_qa, credential)
    response = await client.post(
        f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=proof, json=business()
    )
    uid = response.json()["run_id"]
    issued = await client.post(
        f"/admin/riskcenter/applications/{app['id']}/credentials",
        headers=admin,
        json={"name": "独立第二把", "operation_id": new_id()},
    )
    assert issued.status_code == 201
    assert (await client.get("/rpc-api/riskcenter/evaluations", headers=proof)).status_code == 200
    disabled = await client.delete(
        f"/admin/riskcenter/applications/{app['id']}/credentials/{credential['credential']['id']}", headers=admin
    )
    assert disabled.status_code == 204
    assert (await client.get("/rpc-api/riskcenter/evaluations", headers=proof)).status_code == 401
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(uid)
    finally:
        await runtime.close()
    fresh = await bearer(application_qa, issued.json())
    assert (await client.get(f"/rpc-api/riskcenter/evaluations/{uid}", headers=fresh)).json()[
        "status"
    ] == "SUCCEEDED"


async def test_execution_revocation_at_queue_and_next_external_boundary(application_qa):
    """排队后撤执行授权以既有FAILED终态结束；正在执行下一发送检查拒绝。"""
    qa = application_qa
    database, settings, client, _, policy = qa
    app, credential = await registered(qa)
    headers = await bearer(qa, credential)
    first = (
        await client.post(
            f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=headers, json=business()
        )
    ).json()["run_id"]
    second = (
        await client.post(
            f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=headers, json=business()
        )
    ).json()["run_id"]
    claim = await RunService(database, settings).claim(second)
    assert claim is not None
    await app_enabled(qa, app, False)
    with pytest.raises(DomainError) as revoked:
        await ApplicationExecutionGuard(database).check(claim.context)
    assert revoked.value.code == "APPLICATION_ACCESS_REVOKED"
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(first)
    finally:
        await runtime.close()
    await app_enabled(qa, app, True)
    fresh = await bearer(qa, credential)
    result = await client.get(f"/rpc-api/riskcenter/evaluations/{first}", headers=fresh)
    assert result.json()["status"] == "FAILED" and result.json()["result"] is None
    async with database.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == first))
        assert run.error["code"] == "APPLICATION_ACCESS_REVOKED"


async def test_budgets_concurrent_body_limit_and_secret_operation_receipt(
    application_qa, monkeypatch
):
    """两个独立API实例合计最多受理一项，超体积无Run，签发重复不再给秘密。"""
    qa = application_qa
    database, settings, client, admin, policy = qa
    app, credential = await registered(qa)
    from agent_platform.modules.applications import access as access_module

    monkeypatch.setattr(
        access_module,
        "ApplicationBudgets",
        lambda: ApplicationBudgets(max_concurrent=1, max_body_bytes=1024),
    )
    headers = await bearer(qa, credential)
    too_large = await client.post(
        f"/rpc-api/riskcenter/policies/{policy}/evaluations",
        headers=headers,
        json={**business(), "data": {"padding": "x" * 2000}},
    )
    assert too_large.status_code == 413
    second_app = create_app(settings)
    second_app.state.database = Database(settings)
    try:
        async with AsyncClient(
            transport=ASGITransport(second_app), base_url="http://testserver"
        ) as other:
            responses = await asyncio.gather(
                client.post(
                    f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=headers, json=business()
                ),
                other.post(
                    f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=headers, json=business()
                ),
            )
    finally:
        await second_app.state.database.close()
    assert sorted(response.status_code for response in responses) == [202, 429]
    rejected = next(response for response in responses if response.status_code == 429)
    assert rejected.headers["Retry-After"] == "3"
    operation = {"name": "唯一轮换", "operation_id": new_id()}
    first = await client.post(
        f"/admin/riskcenter/applications/{app['id']}/credentials", headers=admin, json=operation
    )
    repeated = await client.post(
        f"/admin/riskcenter/applications/{app['id']}/credentials", headers=admin, json=operation
    )
    assert first.status_code == 201 and repeated.status_code == 409
    assert "client_secret" not in repeated.text
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(RunAccessContext)
                .where(
                    RunAccessContext.application_id
                    == select(Application.id).where(Application.uid == app["id"]).scalar_subquery()
                )
            )
        ) == 1


async def test_policy_directory_grant_validation_and_application_key_denial(application_qa):
    """目录只给已发布叶子；拒父对象字段、伪造名称和应用主体旧bzk路径。"""
    qa = application_qa
    database, _, client, admin, policy = qa
    app, credential = await registered(qa)
    paths = create_app(qa[1]).openapi()["paths"]
    assert "/admin/riskcenter/applications/policy-options" not in paths
    assert "/admin/riskcenter/applications/{application_id}/grants" not in paths
    assert "/oauth/token" not in paths
    legacy = "agp_" + new_id()
    async with database.sessions.begin() as session:
        application = await session.scalar(select(Application).where(Application.uid == app["id"]))
        session.add(
            ApiKey(
                identity_id=application.service_identity_id,
                token_hash=hashlib.sha256(legacy.encode()).hexdigest(),
            )
        )
    assert (
        await client.get("/admin/riskcenter/auth/me", headers={"Authorization": f"Bearer {legacy}"})
    ).status_code == 401
    assert (
        await client.get("/rpc-api/riskcenter/evaluations", headers={"Authorization": f"Bearer {legacy}"})
    ).status_code == 401


async def test_shared_persistent_rate_budget_and_atomic_acceptance_rollback(application_qa):
    """独立Engine共享一个应用桶；接受故障不留下Run/授权/审计半份事实。"""
    from sqlalchemy import event
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm import Session

    from agent_platform.modules.applications.access import ApplicationAccessService
    from agent_platform.modules.applications.budgets import ApplicationBudgetService
    from agent_platform.modules.applications.models import ApplicationRateBucket
    from agent_platform.modules.audit.models import AuditRecord

    qa = application_qa
    database, settings, client, admin, policy = qa
    app, credential = await registered(qa)
    headers = await bearer(qa, credential)
    async with database.sessions() as session:
        access = await ApplicationAccessService(session, settings).authenticate(
            headers["Authorization"][7:]
        )
    # 只更改本随机应用的受控配置及计数，不重置共享入口或其他租户预算。
    async with database.sessions.begin() as session:
        row = await session.get(Application, access.application_id)
        row.budgets = {**row.budgets, "requests_per_minute": 1, "burst": 1}
        bucket = await session.get(
            ApplicationRateBucket, f"application:{access.application_id}:api"
        )
        bucket.tokens, bucket.updated_at = 1, utcnow()
    limited = access.__class__(
        proof=access.proof,
        actor=access.actor,
        application_id=access.application_id,
        credential_id=access.credential_id,
        budgets=ApplicationBudgets(requests_per_minute=1, burst=1),
    )
    other_database = Database(settings)
    try:
        results = await asyncio.gather(
            ApplicationBudgetService(database).charge(
                token=False, access=limited, include_global=False
            ),
            ApplicationBudgetService(other_database).charge(
                token=False, access=limited, include_global=False
            ),
            return_exceptions=True,
        )
    finally:
        await other_database.close()
    assert sum(result is None for result in results) == 1
    assert (
        sum(isinstance(result, DomainError) and result.status_code == 429 for result in results)
        == 1
    )
    async with database.sessions.begin() as session:
        row = await session.get(Application, access.application_id)
        row.budgets = ApplicationBudgets().model_dump()
        bucket = await session.get(
            ApplicationRateBucket, f"application:{access.application_id}:api"
        )
        bucket.tokens = 20
    body = business()
    async with database.sessions() as session:
        audit_before = await session.scalar(
            select(func.count())
            .select_from(AuditRecord)
            .where(AuditRecord.tenant_id == access.actor.tenant_id)
        )

    def fail_association(session, flush_context, instances):
        if any(
            isinstance(row, RunAccessContext) and row.tenant_id == access.actor.tenant_id
            for row in session.new
        ):
            raise SQLAlchemyError("synthetic-receipt-failure")

    event.listen(Session, "before_flush", fail_association)
    try:
        failed = await client.post(
            f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=headers, json=body
        )
        assert failed.status_code == 503
        assert "synthetic-receipt-failure" not in failed.text
    finally:
        event.remove(Session, "before_flush", fail_association)
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(Run)
                .where(
                    Run.tenant_id == access.actor.tenant_id, Run.request_id == body["request_id"]
                )
            )
            == 0
        )
        # 受理失败必须回滚全部业务审计。独立拒绝事务只允许新增本次 503 的安全记录。
        rejected = (
            await session.scalars(
                select(AuditRecord).where(
                    AuditRecord.tenant_id == access.actor.tenant_id,
                    AuditRecord.trace_id == failed.headers["x-trace-id"],
                )
            )
        ).one()
        assert rejected.trace_id == failed.json()["trace_id"]
        assert rejected.action == "http.request.rejected"
        assert rejected.category == "security" and rejected.outcome == "failure"
        assert rejected.resource_id == "/rpc-api/riskcenter/policies/{policy_id}/evaluations"
        assert rejected.payload == {"method": "POST", "status": 503, "error_code": "HTTP_503"}
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuditRecord)
                .where(
                    AuditRecord.tenant_id == access.actor.tenant_id,
                    AuditRecord.id != rejected.id,
                )
            )
            == audit_before
        )
    assert (
        await client.post(f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=headers, json=body)
    ).status_code == 202


@pytest.mark.parametrize("revocation", ["application", "policy", "service"])
async def test_pool_wait_revocation_sends_zero_http_requests_and_releases_gates(
    application_qa, monkeypatch, revocation, offline_endpoint_ip: str
):
    """真实HTTP池等待期间撤权，等待后复验拒绝交付资源，恢复后同池可再次使用。"""
    from agent_platform.adapters.connectors.base import FetchRequest
    from agent_platform.adapters.connectors.http import HTTPConnector
    from agent_platform.modules.connections.schemas import CreateConnectionCommand
    from agent_platform.modules.connections.service import ConnectionService
    from agent_platform.modules.policies.schemas import ConnectionConfig, DataOperation

    qa = application_qa
    database, settings, client, admin, policy = qa
    app, credential = await registered(qa)
    headers = await bearer(qa, credential)
    uid = (
        await client.post(
            f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=headers, json=business()
        )
    ).json()["run_id"]
    claim = await RunService(database, settings).claim(uid)
    assert claim is not None
    seen = []

    async def respond(reader, writer):
        try:
            line = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
            seen.append(line.split(b"\r\n", 1)[0])
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}"
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(respond, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    runtime = Runtime(database, settings)
    held, release, gate_waiting = asyncio.Event(), asyncio.Event(), asyncio.Event()
    from agent_platform.adapters.pools.source_gate import SourceGate

    original_acquire = SourceGate.acquire

    async def observed_acquire(gate):
        if gate.active >= gate.limit:
            gate_waiting.set()
        await original_acquire(gate)

    monkeypatch.setattr(SourceGate, "acquire", observed_acquire)
    first = None
    waiting = None
    try:
        async with database.sessions() as session:
            actor = await IdentityService(session, settings).authenticate(
                admin["Authorization"][7:]
            )
            service = ConnectionService(session, settings)
            connection = await service.create(
                CreateConnectionCommand(
                    name="隔离HTTP",
                    kind="http",
                    config=ConnectionConfig(
                        base_url=f"http://source.test:{port}",
                        http_max_connections=1,
                        source_max_connections=1,
                        source_max_concurrency=1,
                    ),
                ),
                actor,
            )
            snapshot = await service.snapshot(connection["id"], 1, actor)
        baseline = len(seen)

        async def hold() -> None:
            async with runtime.pools.lease(snapshot, claim.context) as resource:
                # 只转送该租约已校验并固定的合成地址，保留真实 HTTP、池等待及发送前撤权检查。
                assert resource.http_transport is not None
                transport = resource.http_transport.transport
                send = transport.handle_async_request

                async def forward(request: Request) -> Response:
                    assert request.url.host == offline_endpoint_ip and request.url.port == port
                    assert request.headers["host"] == f"source.test:{port}"
                    assert request.extensions["sni_hostname"] == "source.test"
                    request.url = request.url.copy_with(host="127.0.0.1")
                    return await send(request)

                monkeypatch.setattr(transport, "handle_async_request", forward)
                held.set()
                await release.wait()

        first = asyncio.create_task(hold())
        await asyncio.wait_for(held.wait(), 3)
        fetch = FetchRequest(
            connection=snapshot,
            operation=DataOperation(connection_ref="source", path="/send"),
            parameters={},
        )
        waiting = asyncio.create_task(HTTPConnector(runtime.pools).fetch(fetch, claim.context))
        await asyncio.wait_for(gate_waiting.wait(), 3)
        await execution_access(qa, app, revocation, False)
        release.set()
        await first
        with pytest.raises(DomainError) as rejected:
            await waiting
        assert rejected.value.code == "APPLICATION_ACCESS_REVOKED"
        assert len(seen) == baseline
        metrics = runtime.pools.snapshots(claim.context.tenant_id, snapshot.id)[0]
        assert metrics.leases == metrics.waiting == metrics.source_active == 0
        await execution_access(qa, app, revocation, True)
        assert (await HTTPConnector(runtime.pools).fetch(fetch, claim.context)).value == {}
        assert len(seen) == baseline + 1
    finally:
        release.set()
        for task in (first, waiting):
            if task is not None:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        await runtime.close()
        server.close()
        await server.wait_closed()


async def test_credential_summary_bound_history_pagination_and_read_revocation(application_qa):
    """详情保留所有有效凭据及有界历史，目录只计数，撤读取后列表详情一致收窄。"""
    from datetime import timedelta

    from agent_platform.modules.applications.models import ApplicationCredential

    qa = application_qa
    database, _, client, admin, policy = qa
    app, credential = await registered(qa)
    headers = await bearer(qa, credential)
    uid = (
        await client.post(
            f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=headers, json=business()
        )
    ).json()["run_id"]
    async with database.sessions.begin() as session:
        application = await session.scalar(select(Application).where(Application.uid == app["id"]))
        # 构造30条已撤销历史，验证最早仍有效凭据不会被最新历史挤出摘要。
        for index in range(30):
            key = ApiKey(
                identity_id=application.service_identity_id,
                token_hash=hashlib.sha256(new_id().encode()).hexdigest(),
                enabled=False,
            )
            session.add(key)
            await session.flush()
            session.add(
                ApplicationCredential(
                    application_id=application.id,
                    api_key_id=key.id,
                    name=f"历史{index}",
                    fingerprint=f"history-{index}",
                    enabled=False,
                    revoked_at=utcnow(),
                    expires_at=utcnow() - timedelta(seconds=1),
                )
            )
    detail = (await client.get(f"/admin/riskcenter/applications/{app['id']}", headers=admin)).json()
    assert detail["credential_total"] == 31 and len(detail["credentials"]) == 25
    assert detail["credentials"][0]["id"] == credential["credential"]["id"]
    directory = (await client.get("/admin/riskcenter/applications", headers=admin)).json()["items"][0]
    assert directory["credentials"] == [] and directory["credential_total"] == 31
    first = (
        await client.get(f"/admin/riskcenter/applications/{app['id']}/credentials?limit=20", headers=admin)
    ).json()
    second = (
        await client.get(
            f"/admin/riskcenter/applications/{app['id']}/credentials?limit=20&offset=20", headers=admin
        )
    ).json()
    assert first["total"] == second["total"] == 31
    assert len(first["items"]) == 20 and len(second["items"]) == 11
    assert len({item["id"] for item in first["items"] + second["items"]}) == 31
    assert "client_secret" not in str(first)
    await legacy_grant_paths(qa, app, ["/score"], read=False)
    await legacy_snapshot(qa, uid, ["/score"])
    fresh = await bearer(qa, credential)
    assert (await client.get(f"/rpc-api/riskcenter/evaluations/{uid}", headers=fresh)).status_code == 404
    assert (await client.get("/rpc-api/riskcenter/evaluations", headers=fresh)).json() == {
        "items": [],
        "total": 0,
    }


async def test_global_budget_first_request_concurrent_initialization(application_qa, monkeypatch):
    """首次四请求并发懒建同一入口桶，只能扣除一个令牌，不能重复初始化额度。"""
    from agent_platform.modules.applications.budgets import ApplicationBudgetService
    from agent_platform.modules.applications.constants import ApplicationLimits
    from agent_platform.modules.applications.models import ApplicationRateBucket

    database, settings, *_ = application_qa
    # 固定键命名空间隔离本场景，生产默认仍只有api/token两个全局有限桶。
    namespace = f"global-fixture-{new_id()}"
    monkeypatch.setattr(ApplicationLimits, "GLOBAL_BUCKET_PREFIX", namespace)
    monkeypatch.setattr(ApplicationLimits, "GLOBAL_REQUESTS", 1)
    monkeypatch.setattr(ApplicationLimits, "GLOBAL_BURST", 1)
    other = Database(settings)
    try:
        results = await asyncio.gather(
            *(
                ApplicationBudgetService(database if index % 2 else other).charge(token=False)
                for index in range(4)
            ),
            return_exceptions=True,
        )
    finally:
        await other.close()
    assert sum(value is None for value in results) == 1
    assert (
        sum(isinstance(value, DomainError) and value.status_code == 429 for value in results) == 3
    )
    async with database.sessions() as session:
        rows = list(
            await session.scalars(
                select(ApplicationRateBucket).where(ApplicationRateBucket.key == f"{namespace}:api")
            )
        )
        assert len(rows) == 1 and 0 <= rows[0].tokens < 1


@pytest.mark.parametrize("paths", [[], ["/score"]])
async def test_legacy_accepted_projection_never_expands_after_simplification(application_qa, paths):
    """构造旧运行字段上限，长期新鉴权仍取固定/当前交集，新增不能扩，取消不能透传。"""
    database, settings, client, _, policy = application_qa
    app, credential = await registered(application_qa)
    proof = await bearer(application_qa, credential)
    uid = (
        await client.post(f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=proof, json=business())
    ).json()["run_id"]
    await legacy_grant_paths(application_qa, app, ["/score", "/private"])
    await legacy_snapshot(application_qa, uid, paths)
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(uid)
    finally:
        await runtime.close()
    detail = await client.get(f"/rpc-api/riskcenter/evaluations/{uid}", headers=proof)
    assert detail.status_code == 200 and detail.json()["status"] == "SUCCEEDED"
    assert detail.json()["result"] == ({"score": 7} if paths else {})
    await legacy_grant_paths(application_qa, app, [], read=False)
    assert (await client.get(f"/rpc-api/riskcenter/evaluations/{uid}", headers=proof)).status_code == 404
    assert (await client.get("/rpc-api/riskcenter/evaluations", headers=proof)).json() == {
        "items": [],
        "total": 0,
    }


async def test_historical_disabled_expiry_is_not_revived(application_qa):
    """迁移后的历史截止只作记录，原过期/禁用凭据不会因应用重新启用而恢复。"""
    from datetime import timedelta

    from agent_platform.modules.applications.models import ApplicationCredential

    database, _, client, admin, _ = application_qa
    app, _ = await registered(application_qa)
    secret = "bza_" + new_id() + new_id()
    past = utcnow() - timedelta(days=1)
    async with database.sessions.begin() as session:
        application = await session.scalar(select(Application).where(Application.uid == app["id"]))
        key = ApiKey(
            identity_id=application.service_identity_id,
            token_hash=hashlib.sha256(secret.encode()).hexdigest(),
            enabled=False,
        )
        session.add(key)
        await session.flush()
        credential = ApplicationCredential(
            application_id=application.id,
            api_key_id=key.id,
            name="历史已到期",
            fingerprint="expired-case",
            enabled=False,
            expires_at=None,
            legacy_expires_at=past,
        )
        session.add(credential)
        await session.flush()
        credential_uid = credential.uid
    proof = {"Authorization": f"Bearer {secret}"}
    assert (await client.get("/rpc-api/riskcenter/evaluations", headers=proof)).status_code == 401
    await app_enabled(application_qa, app, False)
    await app_enabled(application_qa, app, True)
    assert (await client.get("/rpc-api/riskcenter/evaluations", headers=proof)).status_code == 401
    page = (await client.get(f"/admin/riskcenter/applications/{app['id']}/credentials", headers=admin)).json()
    historical = next(item for item in page["items"] if item["id"] == credential_uid)
    assert historical["expires_at"] is None and historical["enabled"] is False
    async with database.sessions() as session:
        stored = await session.scalar(
            select(ApplicationCredential).where(ApplicationCredential.uid == credential_uid)
        )
        assert stored.legacy_expires_at == past and stored.expires_at is None


async def test_only_admins_manage_apps_and_credentials(application_qa):
    """普通账号即使拥有完整业务编辑审核执行能力，仍不能管理应用或凭据。"""
    database, settings, client, _, _ = application_qa
    app, credential = await registered(application_qa)
    digest = await PasswordAuthenticator(settings).hash(PASSWORD)
    async with database.sessions.begin() as session:
        identity = Identity(
            tenant_id=settings.bootstrap_tenant_id,
            username="ordinary-app-user",
            kind="human",
            authz_mode="simple",
            is_admin=False,
            permissions=[],
            password_hash=digest,
        )
        session.add(identity)
    ordinary = await enroll_test_account(
        database,
        settings,
        LoginCommand(
            username="ordinary-app-user", password=PASSWORD, tenant_id=settings.bootstrap_tenant_id
        ),
    )
    proof = {"Authorization": f"Bearer {ordinary.response.access_token}"}
    assert (await client.get("/admin/riskcenter/applications", headers=proof)).status_code == 403
    assert (
        await client.post(
            "/admin/riskcenter/applications", headers=proof, json={"name": "越权", "operation_id": new_id()}
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/admin/riskcenter/applications/{app['id']}/credentials",
            headers=proof,
            json={"name": "越权", "operation_id": new_id()},
        )
    ).status_code == 403
    assert (
        await client.delete(
            f"/admin/riskcenter/applications/{app['id']}/credentials/{credential['credential']['id']}",
            headers=proof,
        )
    ).status_code == 403


async def test_cross_tenant_policy_and_result_boundaries(application_qa):
    """两个真实发布租户的长期凭据只能执行本租户策略并读取本应用运行。"""
    from agent_platform.modules.policies.models import Policy, PolicyVersion

    database, settings, client, _, policy_uid = application_qa
    app, credential = await registered(application_qa)
    proof = await bearer(application_qa, credential)
    original = await client.post(
        f"/rpc-api/riskcenter/policies/{policy_uid}/evaluations", headers=proof, json=business()
    )
    assert original.status_code == 202
    original_uid = original.json()["run_id"]
    other_settings = settings.model_copy(update={"bootstrap_tenant_id": f"other-{new_id()}"})
    digest = await PasswordAuthenticator(settings).hash(PASSWORD)
    async with database.sessions.begin() as session:
        identity = Identity(
            tenant_id=other_settings.bootstrap_tenant_id,
            username="other-app-admin",
            kind="human",
            authz_mode="simple",
            is_admin=True,
            permissions=[],
            password_hash=digest,
        )
        session.add(identity)
        await session.flush()
        await AccessBootstrapService(session).ensure_admin(identity)
        bundle = await session.scalar(
            select(PolicyVersion.bundle)
            .join(Policy, Policy.id == PolicyVersion.policy_id)
            .where(
                Policy.uid == policy_uid,
                Policy.tenant_id == settings.bootstrap_tenant_id,
                PolicyVersion.version == 1,
            )
        )
    foreign_admin = await enroll_test_account(
        database,
        other_settings,
        LoginCommand(
            username="other-app-admin", password=PASSWORD, tenant_id=other_settings.bootstrap_tenant_id
        ),
    )
    actor = foreign_admin.response.user
    async with database.sessions() as session:
        rules = RuleService(session, other_settings)
        foreign = await rules.create_policy(
            CreatePolicyCommand(name="另一租户真实发布", scenario=new_id()), actor
        )
        change = await rules.create(foreign.uid, CreateChangeCommand(bundle=bundle), actor)
        await rules.check(change.uid, RevisionCommand(expected_revision=1), actor)
        await rules.submit_review(change.uid, RevisionCommand(expected_revision=1), actor)
        await rules.approve(change.uid, RevisionCommand(expected_revision=1), actor)
        await rules.publish(change.uid, PublishCommand(idempotency_key=new_id()), actor)
    assert (
        await client.post(
            f"/rpc-api/riskcenter/policies/{foreign.uid}/evaluations", headers=proof, json=business()
        )
    ).status_code == 404
    foreign_app = create_app(other_settings)
    foreign_app.state.database = database
    async with AsyncClient(
        transport=ASGITransport(foreign_app), base_url="http://other.test"
    ) as other:
        other_admin = {"Authorization": f"Bearer {foreign_admin.response.access_token}"}
        other_qa = database, other_settings, other, other_admin, foreign.uid
        foreign_application, foreign_credential = await registered(other_qa)
        foreign_proof = await bearer(other_qa, foreign_credential)
        # 同库另一部署的真实凭据只能在其部署使用，不能由本API接受或扣业务额度。
        from agent_platform.modules.applications.access import ApplicationAccessService
        from agent_platform.modules.applications.models import ApplicationRateBucket

        async with database.sessions() as session:
            other_access = await ApplicationAccessService(session, other_settings).authenticate(
                foreign_credential["client_secret"]
            )
            with pytest.raises(DomainError) as wrong_deployment:
                await ApplicationAccessService(session, settings).current(
                    other_access.proof, lock=True
                )
            assert wrong_deployment.value.status_code == 401
        async with database.sessions() as session:
            own_application = await session.scalar(
                select(Application).where(Application.uid == app["id"])
            )
            quotas = [
                f"tenant:{settings.bootstrap_tenant_id}:api",
                f"tenant:{other_settings.bootstrap_tenant_id}:api",
                f"application:{own_application.id}:api",
                f"application:{other_access.application_id}:api",
            ]
            before_quotas = {
                row.key: (row.tokens, row.updated_at)
                for row in await session.scalars(
                    select(ApplicationRateBucket).where(ApplicationRateBucket.key.in_(quotas))
                )
            }
            before_runs = await session.scalar(
                select(func.count())
                .select_from(Run)
                .where(
                    Run.tenant_id.in_(
                        [settings.bootstrap_tenant_id, other_settings.bootstrap_tenant_id]
                    )
                )
            )
        assert (await client.get("/rpc-api/riskcenter/evaluations", headers=foreign_proof)).status_code == 401
        assert (
            await client.get(f"/rpc-api/riskcenter/evaluations/{original_uid}", headers=foreign_proof)
        ).status_code == 401
        denied = await client.post(
            f"/rpc-api/riskcenter/policies/{foreign.uid}/evaluations", headers=foreign_proof, json=business()
        )
        assert denied.status_code == 401
        async with database.sessions() as session:
            after_quotas = {
                row.key: (row.tokens, row.updated_at)
                for row in await session.scalars(
                    select(ApplicationRateBucket).where(ApplicationRateBucket.key.in_(quotas))
                )
            }
            after_runs = await session.scalar(
                select(func.count())
                .select_from(Run)
                .where(
                    Run.tenant_id.in_(
                        [settings.bootstrap_tenant_id, other_settings.bootstrap_tenant_id]
                    )
                )
            )
            assert after_runs == before_runs
            assert after_quotas == before_quotas
            foreign_row = await session.scalar(
                select(Application).where(Application.uid == foreign_application["id"])
            )
            assert foreign_row.tenant_id == other_settings.bootstrap_tenant_id
        assert (
            await other.get(f"/rpc-api/riskcenter/evaluations/{original_uid}", headers=foreign_proof)
        ).status_code == 404
        assert (await other.get("/rpc-api/riskcenter/evaluations", headers=foreign_proof)).json() == {
            "items": [],
            "total": 0,
        }
        accepted = await other.post(
            f"/rpc-api/riskcenter/policies/{foreign.uid}/evaluations", headers=foreign_proof, json=business()
        )
        assert accepted.status_code == 202
        assert (
            await client.get(f"/rpc-api/riskcenter/evaluations/{accepted.json()['run_id']}", headers=proof)
        ).status_code == 404


async def test_business_body_cannot_choose_mode_and_unpublished_policy_rejected(application_qa):
    """业务data无法指定固定结果模式；未发布策略不能用长期凭据执行。"""
    database, settings, client, admin, policy = application_qa
    _, credential = await registered(application_qa)
    proof = await bearer(application_qa, credential)
    body = business()
    body["data"] = {"fixed_projection": {"mode": "legacy", "version": 1}, "scope": "all"}
    response = await client.post(
        f"/rpc-api/riskcenter/policies/{policy}/evaluations", headers=proof, json=body
    )
    assert response.status_code == 202
    async with database.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == response.json()["run_id"]))
        fixed = await session.get(RunAccessContext, run.id)
        assert fixed.fixed_projection == {"version": 2, "mode": "business_result"}
        actor = await IdentityService(session, settings).authenticate(admin["Authorization"][7:])
        unpublished = await RuleService(session, settings).create_policy(
            CreatePolicyCommand(name="未发布", scenario=new_id()), actor
        )
    rejected = await client.post(
        f"/rpc-api/riskcenter/policies/{unpublished.uid}/evaluations", headers=proof, json=business()
    )
    assert rejected.status_code == 409
