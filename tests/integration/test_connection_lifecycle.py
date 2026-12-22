"""真实 ORM 与本机 HTTP 探测验证轮换兼容性、软删除和历史保留。"""

from __future__ import annotations

import asyncio

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import func, select

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.connections.models import ConnectionRevision
from agent_platform.modules.connections.schemas import (
    CreateConnectionCommand,
    CredentialInput,
    DeleteConnectionCommand,
    ReviseConnectionCommand,
    RotateCredentialCommand,
)
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.fixture
async def lifecycle():
    settings = Settings()
    database = Database(settings)
    actor = await persisted_actor(
        database, ActorFixtureOptions(tenant_id=f"connection-lifecycle-{new_id()}")
    )
    accepted = {"token": "first"}
    seen = []

    async def respond(reader, writer):
        try:
            content = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
            seen.append(content.split(b"\r\n", 1)[0])
            status = (
                b"200 OK"
                if f"Bearer {accepted['token']}".encode() in content
                else b"401 Unauthorized"
            )
            writer.write(
                b"HTTP/1.1 "
                + status
                + b"\r\nContent-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}"
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(respond, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield database, settings, actor, f"http://127.0.0.1:{port}", accepted, seen
    finally:
        server.close()
        await server.wait_closed()
        await database.close()


def secret(token):
    return CredentialInput(headers={"Authorization": f"Bearer {token}"})


async def test_rotation_explicit_compatibility_uses_real_http_and_preserves_history(lifecycle):
    database, settings, actor, endpoint, accepted, seen = lifecycle
    async with database.sessions() as session:
        service = ConnectionService(session, settings)
        row = await service.create(
            CreateConnectionCommand(
                name="synthetic-http",
                kind="http",
                config=ConnectionConfig(base_url=endpoint),
                credential=secret("first"),
            ),
            actor,
        )
        identifier = row["id"]
        original = await service.snapshot(identifier, 1, actor)
        accepted["token"] = "second"
        revised = await service.revise(
            identifier,
            ReviseConnectionCommand(
                expected_revision=1,
                config=ConnectionConfig(base_url=endpoint, write_timeout_seconds=3),
                credential=secret("second"),
            ),
            actor,
        )
        assert revised["credential_revisions"] == [2]
        assert len(seen) == 1
        with pytest.raises(DomainError) as denied:
            await service.resolve_credentials(original, actor.tenant_id)
        assert denied.value.code == "CREDENTIAL_REVISION_UNVERIFIED"
        accepted["token"] = "third"
        rotated = await service.rotate(
            identifier,
            RotateCredentialCommand(
                expected_generation=2, compatible_revisions=[1, 2], credential=secret("third")
            ),
            actor,
        )
        assert rotated["credential_revisions"] == [1, 2]
        assert len(seen) == 3
        credential, generation = await service.resolve_credentials(original, actor.tenant_id)
        assert credential.headers["Authorization"] == "Bearer third" and generation == 3
        with pytest.raises(DomainError) as failed:
            await service.rotate(
                identifier,
                RotateCredentialCommand(expected_generation=3, credential=secret("wrong")),
                actor,
            )
        assert failed.value.code == "CONNECTION_TEST_FAILED"
        assert (await service.describe(identifier, actor))["credential_generation"] == 3
        history = await service.history(identifier, actor, limit=1)
        assert history["total"] == 2 and len(history["items"]) == 1
        assert history["items"][0]["credential_verified"] is True
        assert "headers" not in str(history)


async def test_soft_delete_denies_new_use_and_mutation_but_keeps_tenant_history(lifecycle):
    database, settings, actor, endpoint, _, _ = lifecycle
    async with database.sessions() as session:
        service = ConnectionService(session, settings)
        public = await service.create(
            CreateConnectionCommand(
                name="soft-delete", kind="http", config=ConnectionConfig(base_url=endpoint)
            ),
            actor,
        )
        identifier = public["id"]
        original = await service.snapshot(identifier, 1, actor)
        await service.set_enabled(identifier, False, actor)
        with pytest.raises(DomainError) as disabled:
            await service.resolve_credentials(original, actor.tenant_id)
        assert disabled.value.code == "CONNECTION_DISABLED"
        await service.set_enabled(identifier, True, actor)
        with pytest.raises(DomainError) as conflict:
            await service.delete(
                identifier,
                DeleteConnectionCommand(expected_revision=2, reason="隔离测试清理原因"),
                actor,
            )
        assert conflict.value.code == "REVISION_CONFLICT"
        await session.rollback()
        deleted = await service.delete(
            identifier,
            DeleteConnectionCommand(expected_revision=1, reason="隔离测试清理原因"),
            actor,
        )
        assert deleted["deleted_at"] is not None and not deleted["enabled"]
        assert (await service.list(actor))["total"] == 0
        assert (await service.list(actor, include_deleted=True))["total"] == 1
        assert (await service.history(identifier, actor))["total"] == 1
        assert (
            await session.scalar(
                select(func.count())
                .select_from(ConnectionRevision)
                .where(
                    ConnectionRevision.connection_id == (await service.get(identifier, actor)).id
                )
            )
            == 1
        )
        for action in [
            service.set_enabled(identifier, True, actor),
            service.resolve_credentials(original, actor.tenant_id),
        ]:
            with pytest.raises(DomainError) as denied:
                await action
            assert denied.value.code == "CONNECTION_DELETED"
        with pytest.raises(DomainError) as foreign:
            await service.history(
                identifier, actor.model_copy(update={"tenant_id": "different-tenant"})
            )
        assert foreign.value.code == "CONNECTION_NOT_FOUND"
