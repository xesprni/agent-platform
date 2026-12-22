"""隔离真实MySQL验证公开身份、数字关联、发布与事务完整性。"""

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import delete, inspect, select
from sqlalchemy.exc import IntegrityError, OperationalError

from agent_platform.api.auth.router import revoke_key
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Base, Database, new_id
from agent_platform.bootstrap.schema import SchemaError, create_schema
from agent_platform.modules.audit.reader import AuditQuery, AuditReader
from agent_platform.modules.changes.directory import (
    PolicyDirectoryReader,
    PolicyVersionDirectoryQuery,
)
from agent_platform.modules.changes.history import ReviewHistoryQuery, ReviewHistoryService
from agent_platform.modules.changes.models import Change
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.models import ConnectionRevision
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService, ConnectionSnapshotKey
from agent_platform.modules.identity.access_models import Role, RolePermission
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import CreateIdentityCommand, Permission
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.read_models import PolicyResponse
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.fixture
async def identity_core():
    settings = Settings().model_copy(update={"bootstrap_tenant_id": f"schema-{new_id()}"})
    database = Database(settings)
    actor = await persisted_actor(
        database, ActorFixtureOptions(tenant_id=settings.bootstrap_tenant_id)
    )
    try:
        yield database, settings, actor
    finally:
        await database.close()


def sample_bundle():
    return {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {"id": "out", "kind": "output", "bindings": {"decision": "request.decision"}}
            ],
            "edges": [],
        },
    }


async def test_authentication_and_public_identity_excludes_internal_key(identity_core):
    database, settings, ordinary = identity_core
    actor = await persisted_actor(
        database,
        ActorFixtureOptions(tenant_id=ordinary.tenant_id, username="manager", is_admin=True),
    )
    assert isinstance(actor.internal_id, int) and isinstance(actor.id, str)
    assert "internal_id" not in actor.model_dump()
    async with database.sessions() as session:
        identity = IdentityService(session, settings)
        service = await identity.create(
            CreateIdentityCommand(
                username="service", kind="service", permissions={Permission.READ}
            ),
            actor,
        )
        issued = await identity.issue_key(service.id, actor)
        authenticated = await identity.authenticate(issued["api_key"])
        assert authenticated.id == service.id and authenticated.internal_id == service.internal_id
        with pytest.raises(DomainError) as error:
            await identity.issue_key("malicious-invalid", actor)
        assert error.value.status_code == 404
        await revoke_key(issued["id"], actor, session)
        with pytest.raises(DomainError) as revoked:
            await identity.authenticate(issued["api_key"])
        assert revoked.value.status_code == 401


async def test_core_publication_uses_numeric_parents_and_public_projections(identity_core):
    database, settings, actor = identity_core
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="标识验证", scenario=new_id()), actor
        )
        change = await rules.create(policy.uid, CreateChangeCommand(bundle=sample_bundle()), actor)
        assert (
            isinstance(policy.id, int)
            and change.policy_id == policy.id
            and change.created_by == actor.internal_id
        )
        assert PolicyResponse.from_policy(policy).id == policy.uid
        assert (await rules.project_change(change)).policy_id == policy.uid
        for operation in [rules.check, rules.submit_review, rules.approve]:
            await operation(change.uid, RevisionCommand(expected_revision=1), actor)
        receipt = await rules.publish(change.uid, PublishCommand(idempotency_key="stable"), actor)
        public = await rules.project_publication(receipt)
        assert (
            public.id == receipt.uid
            and public.change_id == change.uid
            and public.policy_id == policy.uid
        )
        assert (
            await rules.publish(change.uid, PublishCommand(idempotency_key="stable"), actor)
        ).id == receipt.id
        history = await ReviewHistoryService(session).list(
            ReviewHistoryQuery(change_id=change.uid), actor
        )
        assert history.items[0].reviewer_id == actor.id
        versions = await PolicyDirectoryReader(session).version_records(
            PolicyVersionDirectoryQuery(policy_id=policy.uid), actor
        )
        summaries = await PolicyDirectoryReader(session).versions(
            PolicyVersionDirectoryQuery(policy_id=policy.uid), actor
        )
        assert summaries.items[0].id == f"{policy.uid}:1"
        assert (
            versions.items[0].policy_id == policy.uid and versions.items[0].id == f"{policy.uid}:1"
        )
        audit = await AuditReader(session).page(AuditQuery(resource_id=policy.uid), actor)
        audit_items = audit["items"]
        assert isinstance(audit_items, list)
        assert all(isinstance(item, dict) and item["actor_id"] == actor.id for item in audit_items)
        for invalid in ["not-a-uuid", "123", new_id()]:
            with pytest.raises(DomainError) as missing:
                await rules.get_policy(invalid, actor)
            assert missing.value.status_code == 404
        other = await persisted_actor(database, ActorFixtureOptions(tenant_id=f"schema-{new_id()}"))
        with pytest.raises(DomainError) as hidden:
            await rules.create(policy.uid, CreateChangeCommand(bundle=sample_bundle()), other)
        assert hidden.value.status_code == 404


async def test_connection_batch_snapshots_keep_public_secret_ref(identity_core):
    database, settings, actor = identity_core
    async with database.sessions() as session:
        service = ConnectionService(session, settings)
        connection = await service.create(
            CreateConnectionCommand(
                name="标识连接",
                kind="sql",
                config=ConnectionConfig(host="127.0.0.1", database="external"),
            ),
            actor,
        )
        row = await service.get(connection["id"], actor)
        revision = await session.scalar(
            select(ConnectionRevision).where(ConnectionRevision.connection_id == row.id)
        )
        assert revision is not None and revision.connection_id == row.id
        (snapshot,) = await service.snapshots(
            (ConnectionSnapshotKey(connection_id=row.uid, revision=1),), actor
        )
        assert snapshot.id == snapshot.secret_ref == row.uid
        history_items = (await service.history(row.uid, actor))["items"]
        assert isinstance(history_items, list) and history_items
        assert isinstance(history_items[0], dict) and history_items[0]["id"] == row.uid


async def test_foreign_key_restrict_and_flush_rollback_preserve_facts(identity_core):
    database, settings, actor = identity_core
    async with database.sessions() as session:
        rules = RuleService(session, settings, autocommit=False)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="整笔回滚", scenario=new_id()), actor
        )
        identifier = policy.uid
        await rules.create(identifier, CreateChangeCommand(bundle=sample_bundle()), actor)
        await session.rollback()
    async with database.sessions() as session:
        assert await session.scalar(select(Policy).where(Policy.uid == identifier)) is None
        bad = Change(
            tenant_id=actor.tenant_id,
            policy_id=2**63,
            created_by=actor.internal_id,
            bundle=sample_bundle(),
            content_digest="fixed",
        )
        session.add(bad)
        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()
        identity = await session.get(Identity, actor.internal_id)
        assert identity is not None


async def test_database_comments_and_preflight_refuses_nonempty_legacy(identity_core):
    database, _, _ = identity_core
    async with database.engine.connect() as connection:

        def inspect_schema(sync):
            schema = inspect(sync)
            for name in Base.metadata.tables:
                assert schema.get_table_comment(name)["text"]
                assert all(column["comment"] for column in schema.get_columns(name))
            before = schema.get_table_names()
            with pytest.raises(SchemaError, match="空库"):
                create_schema(sync)
            assert inspect(sync).get_table_names() == before

        await connection.run_sync(inspect_schema)


async def test_reference_holds_parent_lock_and_restricts_bulk_delete(identity_core):
    """两条独立 MySQL 连接验证子行持锁直到提交，随后父表硬删仍须先清除引用。"""
    database, _, actor = identity_core
    async with database.sessions.begin() as session:
        role = Role(tenant_id=actor.tenant_id, code="lock-probe", name="引用锁验证")
        session.add(role)
        await session.flush()
        parent_id = role.id
    async with database.sessions.begin() as writer:
        writer.add(RolePermission(role_id=parent_id, permission_code="read"))
        await writer.flush()
        async with database.sessions() as competing:
            with pytest.raises(OperationalError) as failure:
                await competing.scalar(
                    select(Role.id).where(Role.id == parent_id).with_for_update(nowait=True)
                )
            assert failure.value.orig.args[0] == 3572  # MySQL ER_LOCK_NOWAIT
    async with database.sessions() as deleting:
        with pytest.raises(IntegrityError):
            await deleting.execute(delete(Role).where(Role.id == parent_id))
        await deleting.rollback()
        await deleting.execute(delete(RolePermission).where(RolePermission.role_id == parent_id))
        await deleting.execute(delete(Role).where(Role.id == parent_id))
        await deleting.commit()
        assert await deleting.get(Role, parent_id) is None
