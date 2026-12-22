"""真实 MySQL 验证账号模式连接目录、发布固定修订和实时身份；外部源不执行 SQL。"""

import json
import os
from dataclasses import replace
from datetime import timedelta

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import event, select
from sqlalchemy.engine import make_url
from test_agent_configuration import environment as environment

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import utcnow
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.models import AgentProfileRevision
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.resources import AgentResourceService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    DatabaseResourceQuery,
    DorisResourceQuery,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    UpdateAgentCommand,
)
from agent_platform.modules.connections.directory import (
    ConnectionDetailQuery,
    ConnectionDirectoryReader,
)
from agent_platform.modules.connections.doris_authorization import (
    DatabaseAccountAuthorizer,
    DorisAuthorizer,
)
from agent_platform.modules.connections.doris_models import DorisGrant
from agent_platform.modules.connections.doris_schemas import (
    DatabaseExecutionBinding,
    DatabaseToolContext,
    DorisGrantCommand,
)
from agent_platform.modules.connections.models import Connection, ConnectionRevision
from agent_platform.modules.connections.schemas import (
    CreateConnectionCommand,
    CredentialInput,
    ReviseConnectionCommand,
)
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.shared.contracts import DomainError, ExecutionContext
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def local_platform_before_fixtures():
    """所有 ORM 测试身份只写本机验收库，拒绝意外连接部署环境。"""
    url = make_url(Settings().database_url)
    assert (
        url.drivername == "mysql+asyncmy"
        and url.host == "127.0.0.1"
        and url.port == make_url(os.environ["AGENT_PLATFORM_TEST_DATABASE_URL"]).port
    )


async def registered(session, settings, actor, kind="sql"):
    return await ConnectionService(session, settings).create(
        CreateConnectionCommand(
            name=f"账号执行{kind}",
            kind=kind,
            config=ConnectionConfig(host="never-contact.invalid", port=3306, database="source_db"),
            credential=CredentialInput(username="ordinary-account", password="synthetic-private"),
        ),
        actor,
    )


def account_binding(connection_id, revision=1):
    return DatabaseExecutionBinding(
        binding_protocol_version=1,
        access_mode="database_account",
        connection_id=connection_id,
        revision=revision,
    )


async def test_database_projection_needs_no_grant_and_is_narrow_fixed_and_paginated(environment):
    database, settings, actor = environment
    async with database.sessions() as session:
        sql = await registered(session, settings, actor)
        doris = await registered(session, settings, actor, "doris")
        row = await session.scalar(select(Connection).where(Connection.uid == sql["id"]))
        row.active_revision = 2
        session.add(
            ConnectionRevision(
                tenant_id=actor.tenant_id,
                connection_id=row.id,
                revision=2,
                config={"host": "private-address", "database": None},
            )
        )
        await session.commit()
        assert (
            await session.scalar(
                select(DorisGrant.id).where(DorisGrant.tenant_id == actor.tenant_id)
            )
            is None
        )
        statements = []

        def observe(connection, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(database.engine.sync_engine, "before_cursor_execute", observe)
        try:
            page = await AgentResourceService(session).database(
                DatabaseResourceQuery(limit=1), actor
            )
        finally:
            event.remove(database.engine.sync_engine, "before_cursor_execute", observe)
        assert page.total == 2 and len(page.items) == 1
        assert len(statements) == 2
        assert all(
            "doris_grant" not in statement and "credential_ciphertext" not in statement
            for statement in statements
        )
        selected = await AgentResourceService(session).database(
            DatabaseResourceQuery(connection_id=sql["id"]), actor
        )
        assert selected.items[0].revision == 2 and selected.items[0].default_database is None
        old = await AgentResourceService(session).database(
            DatabaseResourceQuery(connection_id=sql["id"], revision=1), actor
        )
        assert old.items[0].default_database == "source_db" and old.items[0].can_execute
        assert "private" not in json.dumps(
            [page.model_dump(), selected.model_dump(), old.model_dump()]
        )
        editor = await persisted_actor(
            database,
            ActorFixtureOptions(
                tenant_id=actor.tenant_id,
                username="database-editor",
                kind="service",
                permissions=frozenset({Permission.READ, Permission.EDIT}),
            ),
        )
        denied = await AgentResourceService(session).database(
            DatabaseResourceQuery(connection_id=doris["id"]), editor
        )
        assert not denied.items[0].can_execute
        for query, who in [
            (DatabaseResourceQuery(connection_id=sql["id"], revision=999), actor),
            (
                DatabaseResourceQuery(connection_id=sql["id"]),
                actor.model_copy(update={"tenant_id": "foreign"}),
            ),
        ]:
            with pytest.raises(DomainError) as error:
                await AgentResourceService(session).database(query, who)
            assert error.value.code == "AGENT_RESOURCE_NOT_FOUND"


async def test_doris_major_version_stays_with_revision_and_single_tool_binding(environment):
    """新版本选择不改kind、旧修订或工具入口；目录只投影绑定的公开版本。"""
    database, settings, actor = environment
    async with database.sessions() as session:
        service = ConnectionService(session, settings)
        original = await service.create(
            CreateConnectionCommand(
                name="Doris主版本修订",
                kind="doris",
                config=ConnectionConfig(
                    host="never-contact.invalid", database="source_db", doris_version=2
                ),
            ),
            actor,
        )
        fixed = await service.snapshot(original["id"], 1, actor)
        original_digest = digest(fixed.model_dump(mode="json"))
        revised = await service.revise(
            original["id"],
            ReviseConnectionCommand(
                expected_revision=1,
                config=ConnectionConfig(
                    host="never-contact.invalid", database="source_db", doris_version=4
                ),
            ),
            actor,
        )
        assert revised["kind"] == "doris" and revised["config"]["doris_version"] == 4
        old = await service.snapshot(original["id"], 1, actor)
        assert (
            old.config.doris_version == 2 and digest(old.model_dump(mode="json")) == original_digest
        )
        entry = await ConnectionDirectoryReader(session).get(
            ConnectionDetailQuery(connection_id=original["id"], revision=1), actor
        )
        assert entry.config["doris_version"] == 2
        resources = AgentResourceService(session)
        previous = await resources.database(
            DatabaseResourceQuery(connection_id=original["id"], revision=1), actor
        )
        current = await resources.database(
            DatabaseResourceQuery(connection_id=original["id"]), actor
        )
        assert previous.items[0].doris_version == 2 and current.items[0].doris_version == 4
    authorizer = DorisAuthorizer(database, settings)
    await authorizer.grant(
        original["id"],
        DorisGrantCommand(
            database="source_db", tables={"orders": ["id"]}, source_isolation="tenant_database"
        ),
        actor,
    )
    async with database.sessions() as session:
        legacy_directory = await AgentResourceService(session).doris(
            DorisResourceQuery(connection_id=original["id"], revision=1), actor
        )
        assert legacy_directory["items"][0]["doris_version"] == 2
    now = utcnow()
    tool_context = DatabaseToolContext(
        execution=ExecutionContext(
            tenant_id=actor.tenant_id,
            actor_id=actor.id,
            run_id="not-dispatched",
            attempt_token="test",
            as_of_time=now,
            deadline=now + timedelta(seconds=30),
            permissions=actor.permissions,
        ),
        tool_call_id="one-database-entry",
        bindings=(account_binding(original["id"], revision=1),),
    )
    bound = await DatabaseAccountAuthorizer(database, settings).authorize(
        original["id"], tool_context
    )
    assert bound.connection.kind == "doris" and bound.connection.config.doris_version == 2
    assert bound.binding.revision == 1


@pytest.mark.parametrize("kind", ["sql", "doris"])
async def test_publish_account_binding_without_grant_and_preserve_old_revision(environment, kind):
    database, settings, actor = environment
    async with database.sessions() as session:
        connection = await registered(session, settings, actor, kind)
        model = await AgentAssetService(session, settings).create_model(
            ModelConnectionCommand(
                capabilities=ModelCapabilities(
                    streaming=True, structured_output=False, temperature=False, top_p=False
                ),
                name="合成固定模型",
                base_url="https://never-contact.invalid/v1",
                model_ids=["fake"],
                credential=ModelCredential(api_key="synthetic-model-secret"),
            ),
            actor,
        )
        config = AgentConfig(
            model=RequestModelSelection(connection_id=model["id"], model_id="fake")
        )
        profiles = AgentProfileService(session, settings)
        created = await profiles.create(
            CreateAgentCommand(name="账号绑定版本", config=config), actor
        )
        original = await profiles.revision(await profiles.get(created["id"], actor), 1)
        original_raw, original_digest = json.dumps(original.config, sort_keys=True), original.digest
        config.tools.builtin = ["database.execute"]
        config.tools.database_connections = [account_binding(connection["id"])]
        config.permissions.connection_ids = [connection["id"]]
        saved = await profiles.update(
            created["id"], UpdateAgentCommand(expected_revision=1, config=config), actor
        )
        assert saved["schema_version"] == 4 and saved["revision"] == 2
        published = await profiles.publish(created["id"], 2, actor)
        assert published["active_revision"] == 2
        frozen = await profiles.snapshot(await profiles.get(created["id"], actor), 2, actor)
        assert frozen["config"]["tools"]["database_connections"][0]["revision"] == 1
        historical = await session.scalar(
            select(AgentProfileRevision).where(
                AgentProfileRevision.profile_id == original.profile_id,
                AgentProfileRevision.revision == 1,
            )
        )
        assert json.dumps(historical.config, sort_keys=True) == original_raw
        assert historical.digest == original_digest == digest(historical.config)
        assert (
            await session.scalar(
                select(DorisGrant.id).where(DorisGrant.tenant_id == actor.tenant_id)
            )
            is None
        )


async def test_account_authorizer_uses_fixed_revision_live_execute_and_tenant_without_data_read(
    environment,
):
    database, settings, actor = environment
    async with database.sessions() as session:
        connection = await registered(session, settings, actor)
    actor = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id,
            username="database-executor",
            kind="service",
            permissions=frozenset({Permission.READ, Permission.EXECUTE}),
        ),
    )
    assert Permission.DATA_READ not in actor.permissions
    now = utcnow()
    context = DatabaseToolContext(
        execution=ExecutionContext(
            actor_id=actor.id,
            tenant_id=actor.tenant_id,
            run_id="trusted-run",
            attempt_token="trusted-token",
            as_of_time=now,
            deadline=now + timedelta(minutes=1),
            permissions=frozenset({Permission.READ, Permission.EXECUTE}),
        ),
        tool_call_id="trusted-call",
        bindings=(account_binding(connection["id"]),),
    )
    authorizer = DatabaseAccountAuthorizer(database, settings)
    allowed = await authorizer.authorize(connection["id"], context)
    assert allowed.connection.id == connection["id"] and allowed.connection.revision == 1
    for denied_context in (
        replace(context, bindings=()),
        replace(
            context,
            bindings=(account_binding(connection["id"]), account_binding(connection["id"], 2)),
        ),
        replace(context, execution=replace(context.execution, tenant_id="foreign")),
        replace(
            context, execution=replace(context.execution, permissions=frozenset({Permission.READ}))
        ),
    ):
        with pytest.raises(DomainError) as error:
            await authorizer.authorize(connection["id"], denied_context)
        assert error.value.code == "DATABASE_ACCESS_DENIED"
    async with database.sessions.begin() as session:
        identity = await session.get(Identity, actor.internal_id)
        identity.permissions = [Permission.READ]
    with pytest.raises(DomainError) as revoked:
        await authorizer.authorize(connection["id"], context)
    assert revoked.value.code == "DATABASE_ACCESS_DENIED"


async def test_publish_rejects_account_connection_outside_profile_permissions(environment):
    database, settings, actor = environment
    async with database.sessions() as session:
        connection = await registered(session, settings, actor)
        model = await AgentAssetService(session, settings).create_model(
            ModelConnectionCommand(
                capabilities=ModelCapabilities(
                    streaming=True, structured_output=False, temperature=False, top_p=False
                ),
                name="合成模型",
                base_url="https://never-contact.invalid/v1",
                model_ids=["fake"],
                credential=ModelCredential(api_key="synthetic-model-secret"),
            ),
            actor,
        )
        config = AgentConfig(
            model=RequestModelSelection(connection_id=model["id"], model_id="fake")
        )
        config.tools.builtin = ["database.execute"]
        config.tools.database_connections = [account_binding(connection["id"])]
        profiles = AgentProfileService(session, settings)
        created = await profiles.create(
            CreateAgentCommand(name="缺少连接权限", config=config), actor
        )
        with pytest.raises(DomainError) as error:
            await profiles.publish(created["id"], 1, actor)
        assert error.value.code == "AGENT_RESOURCE_DENIED"
