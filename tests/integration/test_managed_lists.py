"""真实 MySQL 名单契约：联合匹配、事务、CAS、唯一性与租户边界。"""

import asyncio
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.lists.contracts import (
    CreateListCommand,
    CreateListEntryCommand,
    DeleteListCommand,
    DeleteListEntryCommand,
    ListEntryQuery,
    ListFieldDefinition,
    ListFieldType,
    ListKind,
    ListQuery,
    MatchListQuery,
    UpdateListCommand,
    UpdateListEntryCommand,
)
from agent_platform.modules.lists.models import ManagedListEntry
from agent_platform.modules.lists.service import ListService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.fixture
async def list_environment() -> AsyncIterator[tuple[Database, Actor]]:
    """仅使用显式隔离 MySQL 与随机租户，不清理其他验收数据。"""
    env_file = os.environ.get("AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE")
    expected_port = os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT")
    if not env_file or not expected_port:
        pytest.skip("需要显式隔离QA配置和MySQL端口")
    settings = Settings(_env_file=env_file)
    url = make_url(settings.database_url)
    assert url.drivername == "mysql+asyncmy" and url.host == "127.0.0.1"
    assert url.port == int(expected_port) and not url.query
    database = Database(settings)
    identity = Identity(
        uid=new_id(),
        tenant_id=f"review-lists-{new_id()}",
        username="名单验收",
        permissions=sorted(permission.value for permission in Permission),
        kind="human",
        enabled=True,
    )
    async with database.sessions.begin() as session:
        session.add(identity)
        await session.flush()
    actor = Actor(
        id=identity.uid,
        internal_id=identity.id,
        tenant_id=identity.tenant_id,
        username=identity.username,
        permissions=frozenset(identity.permissions),
    )
    try:
        yield database, actor
    finally:
        await database.close()


def list_command() -> CreateListCommand:
    """每个测试使用自己的业务标识，字段展示名可中文。"""
    return CreateListCommand(
        code="merchant_devices",
        name="商户设备黑名单",
        kind=ListKind.BLACK,
        fields=[
            ListFieldDefinition(
                name="merchant_id", label="商户编号", type=ListFieldType.STRING, required=True
            ),
            ListFieldDefinition(
                name="device_id", label="设备编号", type=ListFieldType.STRING, required=True
            ),
            ListFieldDefinition(
                name="priority_level", label="风险级别", type=ListFieldType.INTEGER, required=False
            ),
        ],
        match_fields=["merchant_id", "device_id"],
    )


async def test_crud_joint_keys_conflicts_history_and_scope(list_environment):
    database, actor = list_environment
    async with database.sessions() as session:
        service = ListService(session)
        row = await service.create(list_command(), actor)
        first = await service.create_entry(
            row.id,
            CreateListEntryCommand(
                values={"merchant_id": "m1", "device_id": "d1", "priority_level": 3},
                reason="人工复核",
                source="验收",
            ),
            actor,
        )
        hit = await service.match(
            row.id, MatchListQuery(values={"merchant_id": "m1", "device_id": "d1"}), actor
        )
        assert hit.matched and hit.entry_id == first.id and hit.values["priority_level"] == 3
        miss = await service.match(
            row.id, MatchListQuery(values={"merchant_id": "m2", "device_id": "d1"}), actor
        )
        assert not miss.matched and miss.entry_id is None and set(miss.values.values()) == {None}
        with pytest.raises(DomainError) as missing:
            await service.match(row.id, MatchListQuery(values={"merchant_id": "m1"}), actor)
        assert missing.value.code == "LIST_KEY_INCOMPLETE"
        with pytest.raises(DomainError) as conflict:
            await service.update_entry(
                row.id,
                first.id,
                UpdateListEntryCommand(expected_revision=2, reason="不应覆盖"),
                actor,
            )
        assert conflict.value.code == "REVISION_CONFLICT"
        changed = await service.update_entry(
            row.id, first.id, UpdateListEntryCommand(expected_revision=1, enabled=False), actor
        )
        assert changed.revision == 2
        assert not (
            await service.match(
                row.id, MatchListQuery(values={"merchant_id": "m1", "device_id": "d1"}), actor
            )
        ).matched
        removed = await service.delete_entry(
            row.id, first.id, DeleteListEntryCommand(expected_revision=2), actor
        )
        assert removed.deleted_at is not None
        replacement = await service.create_entry(
            row.id, CreateListEntryCommand(values=first.values), actor
        )
        assert replacement.id != first.id
        page = await service.entries(row.id, ListEntryQuery(limit=1), actor)
        assert page.total == 1 and len(page.items) == 1
        assert (await service.list(ListQuery(), actor, selected_ids=())).total == 0
        older = await service.get(row.id, actor, revision=1)
        assert older.revision == 1 and older.name == "商户设备黑名单"
        changed_list = await service.update(
            row.id, UpdateListCommand(expected_revision=1, name="新名称"), actor
        )
        assert changed_list.revision == 2
        assert (await service.get(row.id, actor, revision=1)).name == row.name
        denied = actor.model_copy(update={"tenant_id": "other-tenant"})
        with pytest.raises(DomainError) as absent:
            await service.get(row.id, denied)
        assert absent.value.code == "LIST_NOT_FOUND"
        no_data = actor.model_copy(update={"permissions": frozenset({Permission.READ})})
        with pytest.raises(DomainError) as forbidden:
            await service.entries(row.id, ListEntryQuery(), no_data)
        assert forbidden.value.code == "FORBIDDEN"
        await service.delete(row.id, DeleteListCommand(expected_revision=2), actor)
        assert (await service.get(row.id, actor, revision=1)).id == row.id
        with pytest.raises(DomainError):
            await service.get(row.id, actor)


async def test_compatible_schema_preserves_fixed_binding_and_member_key(list_environment):
    database, actor = list_environment
    async with database.sessions() as session:
        service = ListService(session)
        row = await service.create(list_command(), actor)
        await service.create_entry(
            row.id, CreateListEntryCommand(values={"merchant_id": "m", "device_id": "d"}), actor
        )
        expanded = [
            *row.fields,
            ListFieldDefinition(name="note", label="补充说明", type=ListFieldType.STRING),
        ]
        current = await service.update(
            row.id, UpdateListCommand(expected_revision=1, fields=expanded), actor
        )
        assert current.revision == 2
        await service.validate_binding(row.binding, actor)
        old_match = await service.match(
            row.id,
            MatchListQuery(values={"merchant_id": "m", "device_id": "d"}, binding=row.binding),
            actor,
        )
        assert old_match.matched and "note" not in old_match.values
        with pytest.raises(DomainError) as protected:
            await service.update(
                row.id,
                UpdateListCommand(
                    expected_revision=2, fields=[row.fields[0]], match_fields=["merchant_id"]
                ),
                actor,
            )
        assert protected.value.code == "LIST_SCHEMA_IN_USE"
        assert (await service.get(row.id, actor)).revision == 2


async def test_same_key_concurrency_and_caller_rollback_are_atomic(list_environment):
    database, actor = list_environment
    async with database.sessions() as session:
        row = await ListService(session).create(list_command(), actor)
    command = CreateListEntryCommand(values={"merchant_id": "m", "device_id": "d"})

    async def add():
        async with database.sessions() as session:
            try:
                return await ListService(session).create_entry(row.id, command, actor)
            except DomainError as error:
                return error

    results = await asyncio.gather(add(), add())
    assert sum(isinstance(result, DomainError) for result in results) == 1
    assert (
        next(result for result in results if isinstance(result, DomainError)).code
        == "LIST_ENTRY_DUPLICATE"
    )
    async with database.sessions() as session:
        before = await session.scalar(
            select(func.count())
            .select_from(AuditRecord)
            .where(AuditRecord.tenant_id == actor.tenant_id)
        )
    with pytest.raises(RuntimeError, match="rollback"):
        async with database.sessions.begin() as session:
            await ListService(session, autocommit=False).create_entry(
                row.id,
                CreateListEntryCommand(values={"merchant_id": "rollback", "device_id": "d"}),
                actor,
            )
            raise RuntimeError("rollback")
    async with database.sessions() as session:
        after = await session.scalar(
            select(func.count())
            .select_from(AuditRecord)
            .where(AuditRecord.tenant_id == actor.tenant_id)
        )
        assert before == after
        assert (await ListService(session).entries(row.id, ListEntryQuery(), actor)).total == 1
        assert (
            await session.scalar(
                select(func.count())
                .select_from(ManagedListEntry)
                .where(ManagedListEntry.tenant_id == actor.tenant_id)
            )
            == 1
        )


async def test_expired_and_disabled_are_different_from_valid_miss(list_environment):
    database, actor = list_environment
    async with database.sessions() as session:
        service = ListService(session)
        row = await service.create(list_command(), actor)
        entry = await service.create_entry(
            row.id,
            CreateListEntryCommand(
                values={"merchant_id": "m", "device_id": "d"},
                expires_at=datetime.now(UTC) - timedelta(seconds=1),
            ),
            actor,
        )
        assert not (
            await service.match(
                row.id, MatchListQuery(values={"merchant_id": "m", "device_id": "d"}), actor
            )
        ).matched
        assert (await service.entries(row.id, ListEntryQuery(expired=True), actor)).total == 1
        await service.update_entry(
            row.id, entry.id, UpdateListEntryCommand(expected_revision=1, expires_at=None), actor
        )
        assert (
            await service.match(
                row.id, MatchListQuery(values={"merchant_id": "m", "device_id": "d"}), actor
            )
        ).matched
        await service.update(row.id, UpdateListCommand(expected_revision=1, enabled=False), actor)
        with pytest.raises(DomainError) as disabled:
            await service.match(
                row.id, MatchListQuery(values={"merchant_id": "m", "device_id": "d"}), actor
            )
        assert disabled.value.code == "LIST_DISABLED"
