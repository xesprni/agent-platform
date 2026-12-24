"""真实认证、角色复验和审计事务，仅替换外部发布源及执行器。"""

import base64
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import SecretStr
from sqlalchemy import select
from test_account_authorization import AccountsFixture, enroll_member, ready_member
from test_account_authorization import accounts_fixture as accounts_fixture

from agent_platform import __version__
from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.updates.contracts import Instruction, Phase, Progress, Release
from tools.release_manifest import sign

pytestmark = pytest.mark.integration


async def test_maintenance_access_and_authorization(
    accounts_fixture: AccountsFixture, tmp_path, monkeypatch
):
    """普通用户和匿名访问被拒绝，确认错误不派发，审计关联提交人与受理代号。"""
    fixture = accounts_fixture
    await ready_member(fixture, "ordinary")
    admin = (await enroll_member(fixture, "administrator")).response.access_token
    member = (await enroll_member(fixture, "ordinary")).response.access_token
    key = Ed25519PrivateKey.generate()
    release = Release(
        schema_version=1,
        expires_at="2099-01-01T00:00:00Z",
        version="1.0.2",
        minimum_version=__version__,
        published="2026-12-24",
        image="registry.test/a@sha256:" + "a" * 64,
        changelog="兼容测试",
        security_required=False,
        database_backward_compatible=True,
    )
    app = create_app(
        fixture.settings.model_copy(
            update={
                "log_dir": tmp_path,
                "bootstrap_tenant_id": fixture.tenant_id,
                "update_executor_socket": tmp_path / "ipc",
                "update_executor_token": SecretStr(uuid4().hex),
                "update_signing_public_key": base64.b64encode(
                    key.public_key().public_bytes_raw()
                ).decode(),
                "update_allowed_image_prefixes": ("registry.test/a",),
            }
        )
    )
    calls = []
    generation = str(uuid4())

    async def fetch() -> bytes:
        return sign(release, key).model_dump_json().encode()

    async def submit(command: Instruction) -> Progress:
        calls.append(command)
        return Progress(phase=Phase.CHECKING, generation=uuid4())

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test/admin/platform/"
        ) as client,
    ):
        monkeypatch.setattr(app.state.updates, "_fetch", fetch)
        monkeypatch.setattr(app.state.updates, "submit", submit)
        body = {
            "generation": generation,
            "version": release.version,
            "digest": release.image.split("@")[1],
        }
        for token, code in (("", 401), (member, 403)):
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            for path in (
                "diagnostics/logs",
                "diagnostics/logs/search?file=api.log",
                "diagnostics/logs/download?file=api.log",
                "system/updates/status",
            ):
                assert (await client.get(path, headers=headers)).status_code == code
            assert (await client.post("system/updates/check", headers=headers)).status_code == code
            assert (
                await client.post("system/updates/apply", headers=headers, json=body)
            ).status_code == code
        client.headers["Authorization"] = f"Bearer {admin}"
        assert (await client.get("system/updates/check")).status_code == 405
        with monkeypatch.context() as patch:
            patch.setattr(app.state.updates.settings, "bootstrap_tenant_id", "different")
            # 会话层先拒绝外部部署的真实令牌，再注入由隔离库读取的外租户管理员，
            # 单独覆盖维护接口自己的第二道归属校验。
            assert (await client.get("diagnostics/logs")).status_code == 401
            patch.setitem(app.dependency_overrides, get_actor, lambda: fixture.actor)
            for path in (
                "diagnostics/logs",
                "diagnostics/logs/download?file=api.log",
                "system/updates/status",
            ):
                assert (await client.get(path)).status_code == 403
            assert (await client.post("system/updates/check")).status_code == 403
            assert (await client.post("system/updates/apply", json=body)).status_code == 403
        assert "api.log" in (await client.get("diagnostics/logs")).json()
        page = await client.get("diagnostics/logs/search?file=api.log&limit=2")
        assert page.status_code == 200 and len(page.json()["lines"]) == 2
        download = await client.get("diagnostics/logs/download?file=api.log")
        assert download.headers["content-type"] == "application/x-ndjson"
        assert download.headers["x-content-type-options"] == "nosniff"
        assert download.headers["content-disposition"] == 'attachment; filename="api.log"'
        assert download.headers["cache-control"] == "no-store"
        assert (
            download.status_code == 200
            and admin not in download.text
            and member not in download.text
        )
        assert (await client.get("diagnostics/logs/download?file=../api.log")).status_code == 404
        status = await client.get("system/updates/status")
        assert (await client.get("system/updates/status")).status_code == 200
        assert status.json()["current"] == __version__
        assert (await client.post("system/updates/check")).json()["available"]
        assert (
            await client.post("system/updates/apply", json={**body, "digest": "sha256:" + "b" * 64})
        ).status_code == 409
        assert not calls
        assert (await client.post("system/updates/apply", json=body)).status_code == 202
        assert len(calls) == 1
        async with fixture.database.sessions() as session:
            rows = (
                await session.scalars(
                    select(AuditRecord).where(
                        AuditRecord.tenant_id == fixture.tenant_id,
                        AuditRecord.actor_id == fixture.actor.internal_id,
                        AuditRecord.category == "security",
                    )
                )
            ).all()
            assert sum(row.action == "security.updates.update_status" for row in rows) == 1
            actions = {row.action for row in rows if row.trace_id}
            assert {
                "security.updates.accepted",
                "security.updates.authorized",
                "security.logs.download_log",
                "security.logs.list_logs",
                "security.logs.search_logs",
            } <= actions
            assert any(row.resource_id == generation and row.payload == body for row in rows)
