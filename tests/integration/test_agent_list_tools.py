"""真实本机 MySQL 的名单工具：固定范围、原子写入、幂等和实时撤权。"""

import asyncio
import os
from dataclasses import dataclass, replace

import pytest
from agent_run_fixtures import accepted_agent_run
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import func, select, update
from sqlalchemy.engine import make_url

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    ListResourceScope,
    ResourcePermissions,
    ScopedToolOptions,
)
from agent_platform.modules.agents.tools.lists import LIST_TOOL_SCHEMAS, AgentListGateway
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.lists.contracts import CreateListCommand, ListQuery
from agent_platform.modules.lists.models import ManagedListEntry
from agent_platform.modules.lists.service import ListService
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


def definition(code: str) -> JsonObject:
    return {
        "code": code,
        "name": "联合字段合成黑名单",
        "kind": "black",
        "fields": [
            {"name": "merchant_id", "label": "商户编号", "type": "string", "required": True},
            {"name": "device_id", "label": "设备编号", "type": "string", "required": True},
        ],
        "match_fields": ["merchant_id", "device_id"],
    }


@dataclass(frozen=True, kw_only=True)
class ListGatewayCase:
    """只操作本例随机租户与真实 Profile/线程/父运行。"""

    database: Database
    settings: Settings
    actor: Actor
    config: AgentConfig
    claim: RunClaim

    def gateway(self) -> AgentListGateway:
        return AgentListGateway(self.database, self.settings)

    async def call(self, name: str, arguments: JsonObject, call_id: str) -> JsonObject:
        return await self.gateway().run(name, arguments, call_id, self.claim, self.config)


@pytest.fixture
async def list_gateway_case():
    env_file = os.environ.get("AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE")
    expected_port = os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT")
    if not env_file or not expected_port:
        pytest.skip("需要显式隔离QA配置和MySQL端口")
    settings = Settings(_env_file=env_file)
    url = make_url(settings.database_url)
    assert url.drivername == "mysql+asyncmy" and url.host in {"127.0.0.1", "::1"}
    assert url.port == int(expected_port) and not url.query
    database = Database(settings)
    actor = await persisted_actor(
        database, ActorFixtureOptions(tenant_id=f"list-tool-{new_id()}", username="list-tool")
    )
    config = AgentConfig(
        tools=ScopedToolOptions(builtin=list(LIST_TOOL_SCHEMAS)),
        permissions=ResourcePermissions(list_scope=ListResourceScope(mode="tenant")),
    )
    config.memory.context_token_budget = 128000
    config.execution.max_tokens = 200000
    try:
        parent = await accepted_agent_run(
            (database, settings, actor), config, scenario="list-tools"
        )
        claim = await RunService(database, settings).claim(parent.uid, kind="AGENT")
        assert claim is not None
        yield ListGatewayCase(
            database=database, settings=settings, actor=actor, config=config, claim=claim
        )
    finally:
        async with database.sessions.begin() as session:
            await session.execute(
                update(Identity).where(Identity.tenant_id == actor.tenant_id).values(enabled=False)
            )
        await database.close()


async def test_concurrent_same_call_creates_once_and_member_receipts_are_fixed(list_gateway_case):
    case = list_gateway_case
    command = definition("synthetic")
    first, repeated = await asyncio.gather(
        case.call("lists.create", command, "create"), case.call("lists.create", command, "create")
    )
    assert first == repeated
    list_id = str(first["id"])
    async with case.database.sessions() as session:
        assert (await ListService(session).list(ListQuery(), case.actor)).total == 1
    with pytest.raises(DomainError) as conflict:
        await case.call("lists.create", definition("different"), "create")
    assert conflict.value.code == "TOOL_IDEMPOTENCY_CONFLICT"
    entry = await case.call(
        "lists.entries.create",
        {
            "list_id": list_id,
            "values": {"merchant_id": "m1", "device_id": "d1"},
        },
        "entry",
    )
    query = {"list_id": list_id, "values": {"merchant_id": "m1", "device_id": "d1"}}
    matched = await case.call("lists.match", query, "match")
    assert matched["matched"] is True
    await case.call(
        "lists.entries.delete",
        {
            "list_id": list_id,
            "entry_id": str(entry["id"]),
            "expected_revision": 1,
        },
        "delete",
    )
    assert await case.call("lists.match", query, "match") == matched
    assert (await case.call("lists.match", query, "fresh-match"))["matched"] is False


async def test_selected_scope_filters_before_pagination_and_cannot_be_broadened(list_gateway_case):
    case = list_gateway_case
    allowed = await case.call("lists.create", definition("allowed"), "allowed")
    other = await case.call("lists.create", definition("other"), "other")
    config = AgentConfig(
        tools=ScopedToolOptions(builtin=["lists.list", "lists.get", "lists.match"]),
        permissions=ResourcePermissions(
            list_scope=ListResourceScope(list_ids=[str(allowed["id"])])
        ),
    )
    parent = await accepted_agent_run(
        (case.database, case.settings, case.actor), config, scenario="selected-list-tools"
    )
    claim = await RunService(case.database, case.settings).claim(parent.uid, kind="AGENT")
    assert claim is not None
    gateway = case.gateway()
    page = await gateway.run("lists.list", {"limit": 1}, "page", claim, config)
    assert page["total"] == 1
    assert page["items"][0]["id"] == allowed["id"]
    # 调用方传入放宽后的配置也不能替代父运行的固定授权正文。
    widened = config.model_copy(deep=True)
    widened.permissions.list_scope = ListResourceScope(mode="tenant")
    with pytest.raises(DomainError) as denied:
        await gateway.run("lists.get", {"list_id": str(other["id"])}, "outside", claim, widened)
    assert denied.value.code == "LIST_SCOPE_FORBIDDEN"


async def test_revoke_and_old_attempt_cannot_read_saved_receipt(list_gateway_case):
    case = list_gateway_case
    created = await case.call("lists.create", definition("revoke"), "create")
    arguments = {"list_id": str(created["id"]), "values": {"merchant_id": "m", "device_id": "d"}}
    await case.call("lists.match", arguments, "saved")
    stale = replace(case.claim, context=replace(case.claim.context, attempt_token="old-token"))
    with pytest.raises(DomainError) as stale_error:
        await case.gateway().run("lists.match", arguments, "saved", stale, case.config)
    assert stale_error.value.code == "STALE_ATTEMPT"
    async with case.database.sessions.begin() as session:
        await session.execute(
            update(Identity)
            .where(Identity.id == case.actor.internal_id)
            .values(enabled=False)
        )
    with pytest.raises(DomainError) as revoked:
        await case.call("lists.match", arguments, "saved")
    assert revoked.value.status_code == 403
    assert revoked.value.code == "IDENTITY_REVOKED"


async def test_receipt_failure_rolls_back_member_and_audit(list_gateway_case, monkeypatch):
    case = list_gateway_case
    created = await case.call("lists.create", definition("atomic"), "create")
    original = ListService.create_entry

    async def abort_after_change(self, list_id, command, actor):
        await original(self, list_id, command, actor)
        raise DomainError("SYNTHETIC_RECEIPT_FAILURE", "合成回执失败")

    monkeypatch.setattr(ListService, "create_entry", abort_after_change)
    with pytest.raises(DomainError) as failure:
        await case.call(
            "lists.entries.create",
            {
                "list_id": str(created["id"]),
                "values": {"merchant_id": "m", "device_id": "d"},
            },
            "failed-entry",
        )
    assert failure.value.code == "SYNTHETIC_RECEIPT_FAILURE"
    async with case.database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(ManagedListEntry)
                .where(ManagedListEntry.tenant_id == case.actor.tenant_id)
            )
            == 0
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AgentToolReceipt)
                .where(
                    AgentToolReceipt.run_id == case.claim.internal_id,
                    AgentToolReceipt.tool_call_id == "failed-entry",
                )
            )
            == 0
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuditRecord)
                .where(
                    AuditRecord.tenant_id == case.actor.tenant_id,
                    AuditRecord.action == "list.entry.create",
                )
            )
            == 0
        )
        assert (
            await ListService(session).get(str(created["id"]), case.actor)
        ).data_revision == created["data_revision"]


async def test_tenant_scope_never_crosses_trusted_tenant(list_gateway_case):
    case = list_gateway_case
    foreign_actor = await persisted_actor(
        case.database,
        ActorFixtureOptions(
            tenant_id=f"foreign-list-{new_id()}",
            username="foreign-list",
            permissions=case.actor.permissions,
        ),
    )
    async with case.database.sessions() as session:
        foreign = await ListService(session).create(
            CreateListCommand.model_validate(definition("foreign")), foreign_actor
        )
    with pytest.raises(DomainError) as denied:
        await case.call("lists.get", {"list_id": foreign.id}, "foreign")
    assert denied.value.code == "LIST_NOT_FOUND"


async def test_create_tool_requires_explicit_tenant_scope_at_profile_publish(list_gateway_case):
    case = list_gateway_case
    selected = AgentConfig(
        tools=ScopedToolOptions(builtin=["lists.create"]),
        permissions=ResourcePermissions(list_scope=ListResourceScope()),
    )
    with pytest.raises(DomainError) as denied:
        await accepted_agent_run(
            (case.database, case.settings, case.actor), selected, scenario="deny-create-selected"
        )
    assert denied.value.code == "AGENT_RESOURCE_DENIED"
