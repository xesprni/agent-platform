"""真实本机MySQL验证候选局部编辑、引用保护、CAS、原子回滚和目录范围。"""

import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import event, func, select
from sqlalchemy.engine import make_url

from agent_platform.adapters.connectors.http import HTTPConnector
from agent_platform.adapters.connectors.sql import SQLConnector
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.changes.component_schemas import (
    CandidateComponentPageQuery,
    DeleteOperationCommand,
    DeleteRuleSetCommand,
    OperationQuery,
    PatchCandidateCommand,
    RuleSetQuery,
    UpsertOperationCommand,
    UpsertRuleSetCommand,
)
from agent_platform.modules.changes.components import CandidateComponentService
from agent_platform.modules.changes.directory import (
    ChangeDirectoryQuery,
    PolicyDirectoryReader,
    PolicyVersionDirectoryQuery,
)
from agent_platform.modules.changes.models import Change, ChangeStatus
from agent_platform.modules.changes.schemas import (
    CheckCommand,
    CreateChangeCommand,
    CreatePolicyCommand,
    DeletePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.schemas import (
    CreateConnectionCommand,
    DeleteConnectionCommand,
)
from agent_platform.modules.connections.service import ConnectionService, ConnectionSnapshotKey
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.lists.contracts import (
    CreateListCommand,
    ListFieldDefinition,
    ListFieldType,
    ListKind,
    PolicyListBinding,
    UpdateListCommand,
)
from agent_platform.modules.lists.service import ListService
from agent_platform.modules.policies.schemas import ConnectionConfig, DataOperation, JsonObject
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class ComponentEnvironment:
    """每项测试独立随机租户，保留真实ORM事务。"""

    database: Database
    settings: Settings
    actor: Actor


@pytest.fixture
async def component_environment() -> AsyncIterator[ComponentEnvironment]:
    settings = Settings()
    url = make_url(settings.database_url)
    assert (
        url.drivername == "mysql+asyncmy"
        and url.host == "127.0.0.1"
        and url.port == make_url(os.environ["AGENT_PLATFORM_TEST_DATABASE_URL"]).port
    )
    database = Database(settings)
    actor = await persisted_actor(database, ActorFixtureOptions(tenant_id="components-" + new_id()))
    try:
        yield ComponentEnvironment(database=database, settings=settings, actor=actor)
    finally:
        await database.close()


async def create_candidate(
    environment: ComponentEnvironment, bundle: JsonObject
) -> tuple[str, str]:
    """经正式策略服务创建候选，不伪造发布或审核事实。"""
    async with environment.database.sessions() as session:
        rules = RuleService(session, environment.settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="组件验收", scenario=new_id()), environment.actor
        )
        change = await rules.create(
            policy.uid, CreateChangeCommand(bundle=bundle), environment.actor
        )
        return policy.uid, change.uid


def incomplete_bundle() -> JsonObject:
    return {
        "schema_version": 2,
        "graph": {"nodes": []},
        "input_schema": {"type": "object", "description": "保留输入声明"},
        "rules": {"keep": {"nodes": []}},
    }


async def test_fallback_patch_validates_output_and_preserves_cas(component_environment):
    """兜底经同一候选保存校验，错误、旧修订和撤权均不改变正文。"""
    env = component_environment
    raw = incomplete_bundle()
    raw["output_schema"] = {
        "type": "object",
        "properties": {"decision": {"type": "string"}},
        "required": ["decision"],
    }
    _, change_id = await create_candidate(env, raw)

    async def patch(revision, action, actor=None):
        async with env.database.sessions.begin() as session:
            return await CandidateComponentService(session, env.settings).patch(
                PatchCandidateCommand.model_validate(
                    {"change_id": change_id, "expected_revision": revision, "actions": [action]}
                ),
                actor or env.actor,
            )

    with pytest.raises(DomainError):
        await patch(1, {"action": "set_fallback", "value": {"result": {"decision": 1}}})
    saved = await patch(1, {"action": "set_fallback", "value": {"result": {"decision": "REVIEW"}}})
    assert saved.revision == 2
    with pytest.raises(DomainError) as stale:
        await patch(1, {"action": "clear_fallback"})
    assert stale.value.code == "REVISION_CONFLICT"
    with pytest.raises(DomainError):
        await patch(
            2,
            {"action": "clear_fallback"},
            env.actor.model_copy(update={"permissions": frozenset()}),
        )
    async with env.database.sessions() as session:
        unchanged = await RuleService(session, env.settings).get(change_id, env.actor)
        assert unchanged.revision == 2
        assert unchanged.bundle["fallback"] == {"result": {"decision": "REVIEW"}}
    cleared = await patch(2, {"action": "clear_fallback"})
    assert cleared.revision == 3
    async with env.database.sessions() as session:
        final = await RuleService(session, env.settings).get(change_id, env.actor)
        assert "fallback" not in final.bundle
        assert final.bundle["input_schema"] == raw["input_schema"]


async def test_local_edit_preserves_explicit_configuration_and_original_save_normalization(
    component_environment: ComponentEnvironment,
):
    env = component_environment
    original = incomplete_bundle()
    _, change_id = await create_candidate(env, original)
    async with env.database.sessions() as session:
        checked = await RuleService(session, env.settings).check(
            change_id, CheckCommand(expected_revision=1), env.actor
        )
        assert checked.check_report and checked.check_report["passed"] is False
    async with env.database.sessions.begin() as session:
        service = CandidateComponentService(session, env.settings)
        saved = await service.upsert_ruleset(
            UpsertRuleSetCommand(
                change_id=change_id, expected_revision=1, rule_ref="draft", content={"nodes": []}
            ),
            env.actor,
        )
        assert saved.id == change_id and saved.revision == 2
    async with env.database.sessions() as session:
        change = await RuleService(session, env.settings).get(change_id, env.actor)
        assert (
            change.bundle["graph"] == original["graph"]
            and change.bundle["input_schema"] == original["input_schema"]
        )
        assert change.bundle["rules"]["keep"] == {"nodes": []} and change.check_report is None
    async with env.database.sessions.begin() as session:
        result = await CandidateComponentService(session, env.settings).patch(
            PatchCandidateCommand.model_validate(
                {
                    "change_id": change_id,
                    "expected_revision": 2,
                    "actions": [{"action": "upsert_node", "node": {"id": "out", "kind": "output"}}],
                }
            ),
            env.actor,
        )
        assert result.revision == 3
    async with env.database.sessions() as session:
        change = await RuleService(session, env.settings).get(change_id, env.actor)
        assert change.bundle["input_schema"] == original["input_schema"]
        assert change.bundle["rules"]["keep"] == {"nodes": []}
        assert change.bundle["outputs"] == [] and change.bundle["graph"]["edges"] == []
        page = await CandidateComponentService(session, env.settings).list_rulesets(
            CandidateComponentPageQuery(change_id=change_id, limit=1), env.actor
        )
        assert page.total == 2 and len(page.items) == 1 and page.revision == 3


async def test_nested_rule_reference_deletion_and_graph_patch_are_explicit(
    component_environment: ComponentEnvironment,
):
    env = component_environment
    raw: JsonObject = {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {"id": "rule", "kind": "ruleset", "config": {"rule_ref": "parent"}},
                {"id": "out", "kind": "output", "bindings": {"result": "nodes.rule.result"}},
            ],
            "edges": [{"source": "rule", "target": "out"}],
        },
        "rules": {
            "parent": {
                "nodes": [{"id": "nested", "type": "decisionNode", "content": {"key": "child"}}]
            },
            "child": {"nodes": []},
        },
    }
    _, change_id = await create_candidate(env, raw)
    async with env.database.sessions.begin() as session:
        with pytest.raises(DomainError) as blocked:
            await CandidateComponentService(session, env.settings).delete_ruleset(
                DeleteRuleSetCommand(change_id=change_id, expected_revision=1, rule_ref="child"),
                env.actor,
            )
        assert (
            blocked.value.code == "CANDIDATE_COMPONENT_IN_USE" and "nested" in blocked.value.message
        )
    async with env.database.sessions.begin() as session:
        with pytest.raises(DomainError):
            await CandidateComponentService(session, env.settings).patch(
                PatchCandidateCommand.model_validate(
                    {
                        "change_id": change_id,
                        "expected_revision": 1,
                        "actions": [{"action": "remove_node", "node_id": "rule"}],
                    }
                ),
                env.actor,
            )
    async with env.database.sessions.begin() as session:
        service = CandidateComponentService(session, env.settings)
        result = await service.patch(
            PatchCandidateCommand.model_validate(
                {
                    "change_id": change_id,
                    "expected_revision": 1,
                    "actions": [
                        {"action": "remove_node", "node_id": "rule"},
                        {"action": "remove_edge", "edge": {"source": "rule", "target": "out"}},
                        {"action": "upsert_node", "node": {"id": "out", "kind": "output"}},
                    ],
                }
            ),
            env.actor,
        )
        assert result.revision == 2
        result = await service.delete_ruleset(
            DeleteRuleSetCommand(change_id=change_id, expected_revision=2, rule_ref="parent"),
            env.actor,
        )
        assert result.revision == 3
        result = await service.delete_ruleset(
            DeleteRuleSetCommand(change_id=change_id, expected_revision=3, rule_ref="child"),
            env.actor,
        )
        assert result.revision == 4


async def test_concurrent_revision_only_one_wins_and_outer_failure_rolls_back_audit(
    component_environment: ComponentEnvironment,
):
    env = component_environment
    _, change_id = await create_candidate(env, incomplete_bundle())

    async def save(name: str) -> int | str:
        try:
            async with env.database.sessions.begin() as session:
                return (
                    await CandidateComponentService(session, env.settings).upsert_ruleset(
                        UpsertRuleSetCommand(
                            change_id=change_id,
                            expected_revision=1,
                            rule_ref=name,
                            content={"nodes": []},
                        ),
                        env.actor,
                    )
                ).revision
        except DomainError as error:
            return error.code

    results = await asyncio.gather(save("first"), save("second"))
    assert sorted(str(item) for item in results) == ["2", "REVISION_CONFLICT"]
    async with env.database.sessions() as session:
        before = await session.scalar(
            select(func.count())
            .select_from(AuditRecord)
            .where(AuditRecord.tenant_id == env.actor.tenant_id)
        )
    with pytest.raises(RuntimeError, match="模拟外层回执失败"):
        async with env.database.sessions.begin() as session:
            await CandidateComponentService(session, env.settings).upsert_ruleset(
                UpsertRuleSetCommand(
                    change_id=change_id,
                    expected_revision=2,
                    rule_ref="rolled_back",
                    content={"nodes": []},
                ),
                env.actor,
            )
            raise RuntimeError("模拟外层回执失败")
    async with env.database.sessions() as session:
        change = await RuleService(session, env.settings).get(change_id, env.actor)
        assert change.revision == 2 and "rolled_back" not in change.bundle["rules"]
        assert before == await session.scalar(
            select(func.count())
            .select_from(AuditRecord)
            .where(AuditRecord.tenant_id == env.actor.tenant_id)
        )


def source_operation() -> DataOperation:
    """固定合成来源声明，仅用于静态定义验收，不声称真实源已返回这些字段。"""
    return DataOperation.model_validate(
        {
            "connection_ref": "source",
            "query": "SELECT 1 AS value",
            "outputs": {"value": "rows.0.value"},
            "features": {
                "value": {
                    "value_schema": {"type": "integer"},
                    "unit": "1",
                    "window": {"kind": "none"},
                    "missing": "fail",
                    "freshness": {"kind": "bounded", "max_age_seconds": 60},
                    "temporal": {
                        "kind": "source",
                        "event_time_path": "rows.0.event_time",
                        "available_at_path": "rows.0.available_at",
                        "watermark_path": "rows.0.watermark",
                    },
                }
            },
        }
    )


async def test_operation_static_validation_is_not_execution_and_reference_delete_is_guarded(
    component_environment: ComponentEnvironment, monkeypatch: pytest.MonkeyPatch
):
    env = component_environment
    _, change_id = await create_candidate(env, {"schema_version": 2, "graph": {"nodes": []}})
    async with env.database.sessions() as session:
        connection = await ConnectionService(session, env.settings).create(
            CreateConnectionCommand(
                name="仅注册静态来源",
                kind="sql",
                config=ConnectionConfig(host="never-contact.invalid", port=1),
            ),
            env.actor,
        )
        connection_id = str(connection["id"])

    async def forbidden_fetch(*args: object, **kwargs: object) -> None:
        raise AssertionError("静态校验不得访问外部来源")

    monkeypatch.setattr(SQLConnector, "fetch", forbidden_fetch)
    monkeypatch.setattr(HTTPConnector, "fetch", forbidden_fetch)
    async with env.database.sessions.begin() as session:
        service = CandidateComponentService(session, env.settings)
        await service.patch(
            PatchCandidateCommand.model_validate(
                {
                    "change_id": change_id,
                    "expected_revision": 1,
                    "actions": [
                        {
                            "action": "bind_connection",
                            "alias": "source",
                            "connection_id": connection_id,
                            "revision": 1,
                        }
                    ],
                }
            ),
            env.actor,
        )
        result = await service.upsert_operation(
            UpsertOperationCommand(
                change_id=change_id,
                expected_revision=2,
                operation_ref="lookup",
                operation=source_operation(),
            ),
            env.actor,
        )
        assert result.revision == 3
        report = await service.validate_operation(
            OperationQuery(change_id=change_id, operation_ref="lookup"), env.actor
        )
        assert (
            report.status == "VALID"
            and report.execution_status == "NOT_RUN"
            and report.issues == []
        )
        view = await service.get_operation(
            OperationQuery(change_id=change_id, operation_ref="lookup"), env.actor
        )
        assert view.connection == {"id": connection_id, "revision": 1, "kind": "sql"}
        await service.patch(
            PatchCandidateCommand.model_validate(
                {
                    "change_id": change_id,
                    "expected_revision": 3,
                    "actions": [
                        {
                            "action": "upsert_node",
                            "node": {
                                "id": "data",
                                "kind": "data",
                                "config": {"operation_ref": "lookup"},
                            },
                        }
                    ],
                }
            ),
            env.actor,
        )
        with pytest.raises(DomainError) as blocked:
            await service.delete_operation(
                DeleteOperationCommand(
                    change_id=change_id, expected_revision=4, operation_ref="lookup"
                ),
                env.actor,
            )
        assert blocked.value.code == "CANDIDATE_COMPONENT_IN_USE"
        invalid = source_operation().model_copy(update={"query": "DELETE FROM source_table"})
        await service.upsert_operation(
            UpsertOperationCommand(
                change_id=change_id, expected_revision=4, operation_ref="lookup", operation=invalid
            ),
            env.actor,
        )
        report = await service.validate_operation(
            OperationQuery(change_id=change_id, operation_ref="lookup"), env.actor
        )
        assert report.status == "INVALID" and report.execution_status == "NOT_RUN"
        assert any(issue.code == "SQL_NOT_READ_ONLY" for issue in report.issues)
    async with env.database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(Run).where(Run.tenant_id == env.actor.tenant_id)
            )
            == 0
        )
        assert (
            await RuleService(session, env.settings).get(change_id, env.actor)
        ).check_report is None


async def test_directory_is_scoped_before_pagination_and_http_records_keep_content(
    component_environment: ComponentEnvironment,
):
    env = component_environment
    first_policy, first_change = await create_candidate(
        env, {"schema_version": 2, "graph": {"nodes": [{"id": "out", "kind": "output"}]}}
    )
    _, other_change = await create_candidate(env, incomplete_bundle())
    async with env.database.sessions() as session:
        rules = RuleService(session, env.settings)
        await rules.check(first_change, RevisionCommand(expected_revision=1), env.actor)
        await rules.submit_review(first_change, RevisionCommand(expected_revision=1), env.actor)
        await rules.approve(first_change, RevisionCommand(expected_revision=1), env.actor)
        await rules.publish(first_change, PublishCommand(idempotency_key=new_id()), env.actor)
        reader = PolicyDirectoryReader(session)
        empty = await reader.drafts(
            ChangeDirectoryQuery(limit=1), env.actor, selected_policy_ids=frozenset()
        )
        assert empty.total == 0 and empty.items == []
        selected = await reader.drafts(
            ChangeDirectoryQuery(limit=1), env.actor, selected_policy_ids=frozenset({first_policy})
        )
        assert selected.total == 1 and selected.items[0].id == first_change
        assert "bundle" not in selected.items[0].model_dump()
        versions = await reader.versions(
            PolicyVersionDirectoryQuery(policy_id=first_policy), env.actor
        )
        assert (
            versions.total == 1
            and versions.items[0].version == 1
            and "bundle" not in versions.items[0].model_dump()
        )
        records = await reader.version_records(
            PolicyVersionDirectoryQuery(policy_id=first_policy), env.actor
        )
        assert records.items[0].bundle["schema_version"] == 2
        await rules.delete_policy(
            first_policy,
            DeletePolicyCommand(expected_active_version=1, reason="本机验收删除目录"),
            env.actor,
        )
        assert (await reader.drafts(ChangeDirectoryQuery(), env.actor)).total == 1
        assert (
            await reader.versions(PolicyVersionDirectoryQuery(policy_id=first_policy), env.actor)
        ).total == 1
        foreign = env.actor.model_copy(update={"tenant_id": "other-" + new_id()})
        with pytest.raises(DomainError):
            await reader.versions(PolicyVersionDirectoryQuery(policy_id=first_policy), foreign)
        with pytest.raises(DomainError):
            await CandidateComponentService(session, env.settings).get_ruleset(
                RuleSetQuery(change_id=other_change, rule_ref="keep"), foreign
            )


async def test_old_contract_and_archived_or_deleted_candidate_cannot_be_mutated(
    component_environment: ComponentEnvironment,
):
    env = component_environment
    policy_id, change_id = await create_candidate(env, incomplete_bundle())
    async with env.database.sessions.begin() as session:
        change = await session.scalar(select(Change).where(Change.uid == change_id))
        assert change is not None
        change.status = ChangeStatus.ARCHIVED
    async with env.database.sessions.begin() as session:
        with pytest.raises(DomainError) as blocked:
            await CandidateComponentService(session, env.settings).upsert_ruleset(
                UpsertRuleSetCommand(
                    change_id=change_id, expected_revision=1, rule_ref="new", content={}
                ),
                env.actor,
            )
        assert blocked.value.code == "CHANGE_ARCHIVED"
        change = await session.scalar(select(Change).where(Change.uid == change_id))
        assert change is not None
        change.status = ChangeStatus.DRAFT
        change.bundle = {"schema_version": 1, "graph": {"nodes": []}}
    async with env.database.sessions.begin() as session:
        with pytest.raises(DomainError) as old:
            await CandidateComponentService(session, env.settings).upsert_ruleset(
                UpsertRuleSetCommand(
                    change_id=change_id, expected_revision=1, rule_ref="new", content={}
                ),
                env.actor,
            )
        assert old.value.code == "POLICY_CONTRACT_UNSUPPORTED"
    async with env.database.sessions() as session:
        await RuleService(session, env.settings).delete_policy(
            policy_id,
            DeletePolicyCommand(expected_active_version=None, reason="本机验收删除入口"),
            env.actor,
        )
    async with env.database.sessions.begin() as session:
        with pytest.raises(DomainError) as deleted:
            await CandidateComponentService(session, env.settings).upsert_ruleset(
                UpsertRuleSetCommand(
                    change_id=change_id, expected_revision=1, rule_ref="new", content={}
                ),
                env.actor,
            )
        assert deleted.value.code == "POLICY_DELETED"


async def test_patch_fifty_dependencies_use_two_queries_and_bulk_methods_keep_original_guards(
    component_environment: ComponentEnvironment,
):
    """50动作只用连接/名单各一条查询，验证范围、固定修订及停用不被批量旁路。"""
    env = component_environment
    _, change_id = await create_candidate(env, {"schema_version": 2, "graph": {"nodes": []}})
    connection_ids: list[str] = []
    list_bindings: list[PolicyListBinding] = []
    async with env.database.sessions() as session:
        for index in range(5):
            connection = await ConnectionService(session, env.settings).create(
                CreateConnectionCommand(
                    name=f"批量连接{index}", kind="sql", config=ConnectionConfig(host="127.0.0.1")
                ),
                env.actor,
            )
            connection_ids.append(str(connection["id"]))
            row = await ListService(session).create(
                CreateListCommand(
                    code=f"batch_{index}",
                    name=f"批量名单{index}",
                    kind=ListKind.BLACK,
                    fields=[
                        ListFieldDefinition(
                            name="key", label="键", type=ListFieldType.STRING, required=True
                        )
                    ],
                    match_fields=["key"],
                ),
                env.actor,
            )
            list_bindings.append(row.binding)
    actions: list[JsonObject] = []
    for index in range(25):
        actions.append(
            {
                "action": "bind_connection",
                "alias": f"source_{index}",
                "connection_id": connection_ids[index % 5],
                "revision": 1,
            }
        )
        actions.append(
            {
                "action": "upsert_list_binding",
                "alias": f"list_{index}",
                "binding": list_bindings[index % 5].model_dump(mode="json"),
            }
        )
    statements: list[str] = []

    def observe(
        connection: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        lowered = statement.lower()
        if "from data_connection " in lowered or "from risk_list " in lowered:
            statements.append(lowered)

    event.listen(env.database.engine.sync_engine, "before_cursor_execute", observe)
    try:
        async with env.database.sessions.begin() as session:
            saved = await CandidateComponentService(session, env.settings).patch(
                PatchCandidateCommand.model_validate(
                    {"change_id": change_id, "expected_revision": 1, "actions": actions}
                ),
                env.actor,
            )
            assert saved.revision == 2
    finally:
        event.remove(env.database.engine.sync_engine, "before_cursor_execute", observe)
    assert len(statements) == 2
    assert sum("from data_connection " in statement for statement in statements) == 1
    assert sum("from risk_list " in statement for statement in statements) == 1
    assert all("credential_ciphertext" not in statement for statement in statements)
    foreign = env.actor.model_copy(update={"tenant_id": "other-" + new_id()})
    async with env.database.sessions() as session:
        connections = ConnectionService(session, env.settings)
        lists = ListService(session)
        assert await connections.snapshots((), env.actor) == ()
        assert await lists.validate_bindings((), env.actor) == ()
        with pytest.raises(DomainError) as cross_connection:
            await connections.snapshots(
                (ConnectionSnapshotKey(connection_id=connection_ids[0], revision=1),), foreign
            )
        assert cross_connection.value.code == "CONNECTION_NOT_FOUND"
        with pytest.raises(DomainError) as cross_list:
            await lists.validate_bindings((list_bindings[0],), foreign)
        assert cross_list.value.code == "LIST_NOT_FOUND"
        with pytest.raises(DomainError) as missing_connection_revision:
            await connections.snapshots(
                (ConnectionSnapshotKey(connection_id=connection_ids[0], revision=99),), env.actor
            )
        assert missing_connection_revision.value.code == "CONNECTION_REVISION_NOT_FOUND"
        with pytest.raises(DomainError) as missing_list_revision:
            await lists.validate_bindings(
                (list_bindings[0].model_copy(update={"revision": 99}),), env.actor
            )
        assert missing_list_revision.value.code == "LIST_REVISION_NOT_FOUND"
        with pytest.raises(DomainError) as forged_list:
            await lists.validate_bindings(
                (list_bindings[0].model_copy(update={"contract_digest": "0" * 64}),), env.actor
            )
        assert forged_list.value.code == "LIST_CONTRACT_MISMATCH"
        repeated = await lists.validate_bindings(
            (list_bindings[0], list_bindings[2], list_bindings[0]), env.actor
        )
        assert [item.id for item in repeated] == [
            list_bindings[0].list_id,
            list_bindings[2].list_id,
            list_bindings[0].list_id,
        ]
        await lists.update(
            list_bindings[0].list_id,
            UpdateListCommand(
                expected_revision=1,
                fields=[
                    *list_bindings[0].fields,
                    ListFieldDefinition(name="note", label="备注", type=ListFieldType.STRING),
                ],
            ),
            env.actor,
        )
        assert (await lists.validate_bindings((list_bindings[0],), env.actor))[0].revision == 2
        await lists.update(
            list_bindings[0].list_id,
            UpdateListCommand(expected_revision=2, enabled=False),
            env.actor,
        )
        with pytest.raises(DomainError) as disabled_list:
            await lists.validate_bindings((list_bindings[0],), env.actor)
        assert disabled_list.value.code == "LIST_DISABLED"
        await connections.set_enabled(connection_ids[0], False, env.actor)
        with pytest.raises(DomainError) as disabled_connection:
            await connections.snapshots(
                (ConnectionSnapshotKey(connection_id=connection_ids[0], revision=1),), env.actor
            )
        assert disabled_connection.value.code == "CONNECTION_DISABLED"
        await connections.delete(
            connection_ids[0],
            DeleteConnectionCommand(expected_revision=1, reason="批量读取删除验证"),
            env.actor,
        )
        with pytest.raises(DomainError) as deleted_connection:
            await connections.snapshots(
                (ConnectionSnapshotKey(connection_id=connection_ids[0], revision=1),), env.actor
            )
        assert deleted_connection.value.code == "CONNECTION_DELETED"
