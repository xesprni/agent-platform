"""真实 MySQL、HTTP 来源、ZEN 与投递验证首次命中分支，测试仅使用随机租户。

HTTP 是本机真实 TCP 服务，记录请求数证明未选路径没有 I/O。WorkerExecutor
直接调用真实用例，不把本测试描述为 Celery prefork 进程验收。
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from runtime_fixtures import human_access_token
from sqlalchemy import event, func, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria
from test_agent_policy_component_tools import PolicyToolCase
from test_agent_policy_component_tools import policy_tool_case as policy_tool_case
from test_core import core as core

from agent_platform.adapters.delivery.target_model import PolicyResult
from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.deliveries.models import ResultDelivery
from agent_platform.modules.deliveries.schemas import DeliveryQuery
from agent_platform.modules.deliveries.service import DeliveryService
from agent_platform.modules.deliveries.worker import DeliveryWorker
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.lists.contracts import CreateListCommand, CreateListEntryCommand
from agent_platform.modules.lists.service import ListService
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.output_contracts import ResultOutput
from agent_platform.modules.policies.schemas import ConnectionConfig, JsonObject, PolicyBundle
from agent_platform.modules.runs.models import RunSnapshot, RunStatus
from agent_platform.modules.runs.read_models import public_run_result
from agent_platform.modules.runs.replay import ReplayCommand, ReplayService
from agent_platform.modules.runs.schemas import EvaluationCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
Core = tuple[Database, Settings, Actor]


@pytest.fixture(autouse=True, scope="module")
def explicit_branch_qa_database() -> None:
    """只允许显式隔离环境，不读取默认应用库或清空共享 QA 数据。"""
    if os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT") is None:
        pytest.skip("需要显式隔离 QA AGENT_PLATFORM_TEST_MYSQL_PORT")
    assert os.environ.get("AGENT_PLATFORM_DATABASE_URL"), "禁止回退使用部署 .env"
    url = make_url(Settings(_env_file=None).database_url)
    assert url.host == "127.0.0.1"
    assert url.port == int(os.environ["AGENT_PLATFORM_TEST_MYSQL_PORT"])
    assert url.port not in {3306, 24316}


def empty_path_bundle() -> JsonObject:
    """两个出口同端点，验证 source_case 身份及选中映射的精确持久化。"""
    return {
        "schema_version": 2,
        "input_schema": {
            "type": "object",
            "properties": {"blocked": {"type": "boolean"}},
            "required": ["blocked"],
        },
        "graph": {
            "control_flow_version": 1,
            "nodes": [
                {
                    "id": "choose",
                    "kind": "branch",
                    "bindings": {"blocked": "request.blocked"},
                    "config": {
                        "branch": {
                            "cases": [{"id": "blocked", "label": "命中", "condition": "blocked"}],
                            "default_case": {"id": "continue", "label": "默认"},
                        }
                    },
                },
                {
                    "id": "merge",
                    "kind": "merge",
                    "config": {
                        "merge": {
                            "branch_ref": "choose",
                            "cases": [
                                {"case_id": "blocked", "bindings": {"decision": "request.reject"}},
                                {"case_id": "continue", "bindings": {"decision": "request.pass"}},
                            ],
                        }
                    },
                },
                {"id": "out", "kind": "output", "bindings": {"decision": "nodes.merge.decision"}},
            ],
            "edges": [
                {"source": "choose", "target": "merge", "source_case": "blocked"},
                {"source": "choose", "target": "merge", "source_case": "continue"},
            ],
        },
    }


async def test_branch_canvas_http_roundtrip_and_stale_revision(core: Core) -> None:
    """经真实认证 API 保存、重读两个同端点出口和汇合映射；旧修订不能覆盖。"""
    database, settings, actor = core
    token = await human_access_token(database, settings, actor)
    app = create_app(settings)
    app.state.database = database
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://testserver",
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        policy = await client.post(
            "/admin/riskcenter/policies", json={"name": "分支持久化", "scenario": new_id()}
        )
        assert policy.status_code == 201
        created = await client.post(
            f"/admin/riskcenter/policies/{policy.json()['id']}/changes", json={"bundle": empty_path_bundle()}
        )
        assert created.status_code == 201
        original = created.json()
        bundle = PolicyBundle.model_validate(original["bundle"])
        branch = bundle.graph.nodes[0].config.branch
        assert branch is not None
        branch.cases[0].label = "黑名单命中后返回"
        saved = await client.patch(
            f"/admin/riskcenter/changes/{original['id']}",
            json={
                "expected_revision": original["revision"],
                "bundle": bundle.model_dump(mode="json"),
            },
        )
        assert saved.status_code == 200
        reread = await client.get(f"/admin/riskcenter/changes/{original['id']}")
        assert reread.status_code == 200
        assert saved.json()["bundle"] == reread.json()["bundle"]
        assert reread.json()["revision"] == original["revision"] + 1
        persisted = PolicyBundle.model_validate(reread.json()["bundle"])
        assert persisted.graph.control_flow_version == 1
        assert [edge.source_case for edge in persisted.graph.edges] == ["blocked", "continue"]
        assert persisted.graph.nodes[1].config.merge == bundle.graph.nodes[1].config.merge
        PolicyCompiler().compile(persisted)
        stale = await client.patch(
            f"/admin/riskcenter/changes/{original['id']}",
            json={"expected_revision": original["revision"], "bundle": empty_path_bundle()},
        )
        assert stale.status_code == 409
        assert (await client.get(f"/admin/riskcenter/changes/{original['id']}")).json()[
            "content_digest"
        ] == saved.json()["content_digest"]


async def test_agent_graph_actions_preserve_case_identity_and_references(
    policy_tool_case: PolicyToolCase,
) -> None:
    """真实工具网关/回执/CAS路径维护完整分支，精准删边且拒绝悬挂汇合引用。"""
    case = policy_tool_case
    policy_id, change_id = await case.draft(bundle={"schema_version": 2})
    seed = PolicyBundle.model_validate(empty_path_bundle())
    actions: list[JsonObject] = [{"action": "set_control_flow_version", "value": 1}]
    actions += [
        {"action": "upsert_node", "node": node.model_dump(mode="json")} for node in seed.graph.nodes
    ]
    actions += [
        {"action": "add_edge", "edge": edge.model_dump(mode="json")} for edge in seed.graph.edges
    ]
    command = {"change_id": change_id, "expected_revision": 1, "actions": actions}
    first = await case.call("rules.patch_draft", command, "branch-create")
    assert first == await case.call("rules.patch_draft", command, "branch-create")
    assert first["revision"] == 2
    removed = await case.call(
        "rules.patch_draft",
        {
            "change_id": change_id,
            "expected_revision": 2,
            "actions": [
                {"action": "remove_edge", "edge": seed.graph.edges[0].model_dump(mode="json")}
            ],
        },
        "remove-one-case",
    )
    assert removed["revision"] == 3
    read = await case.call(
        "rules.get", {"policy_id": policy_id, "change_id": change_id}, "read-remaining"
    )
    assert read["change"]["bundle"]["graph"]["edges"] == [
        seed.graph.edges[1].model_dump(mode="json")
    ]
    await case.call(
        "rules.patch_draft",
        {
            "change_id": change_id,
            "expected_revision": 3,
            "actions": [
                {"action": "add_edge", "edge": seed.graph.edges[0].model_dump(mode="json")}
            ],
        },
        "restore-case",
    )
    with pytest.raises(DomainError) as dangling:
        await case.call(
            "rules.patch_draft",
            {
                "change_id": change_id,
                "expected_revision": 4,
                "actions": [{"action": "remove_node", "node_id": "choose"}],
            },
            "reject-dangling",
        )
    assert dangling.value.code == "CANDIDATE_REFERENCE_INVALID"
    read = await case.call(
        "rules.get", {"policy_id": policy_id, "change_id": change_id}, "read-after-rejection"
    )
    assert read["change"]["revision"] == 4
    PolicyCompiler().compile(PolicyBundle.model_validate(read["change"]["bundle"]))


@dataclass
class SignalSource:
    """受控 HTTP 来源的真实网络请求记录，不伪造连接器结果。"""

    base_url: str
    requests: list[str]


@pytest.fixture
async def signal_source() -> AsyncIterator[SignalSource]:
    requests: list[str] = []
    source_time = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()

    async def respond(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(3):
                header = await reader.readuntil(b"\r\n\r\n")
                requests.append(header.split(b"\r\n", 1)[0].decode("ascii"))
                payload = json.dumps(
                    {
                        "recommendation": "PASS",
                        "event_time": source_time,
                        "available_at": source_time,
                        "watermark": source_time,
                    }
                ).encode()
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
                    + str(len(payload)).encode()
                    + b"\r\n\r\n"
                    + payload
                )
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(respond, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield SignalSource(base_url=f"http://127.0.0.1:{port}", requests=requests)
    finally:
        server.close()
        await server.wait_closed()


@dataclass(frozen=True)
class BranchPolicy:
    """通过真实业务服务登记并发布的隔离策略与精确候选。"""

    policy_id: str
    change_id: str
    scenario: str
    bundle: PolicyBundle


async def publish_branch_policy(core: Core, source: SignalSource) -> BranchPolicy:
    database, settings, actor = core
    bundle = PolicyBundle.model_validate_json(
        await asyncio.to_thread(
            Path(
                "src/agent_platform/modules/agents/builtin/zen-jdm/examples/branching-policy.json"
            ).read_text
        )
    )
    definition = bundle.list_bindings["blocked_devices"]
    async with database.sessions() as session:
        listing = await ListService(session).create(
            CreateListCommand(
                code="branch-devices",
                name="分支验收名单",
                kind="black",
                fields=definition.fields,
                match_fields=definition.match_fields,
            ),
            actor,
        )
        await ListService(session).create_entry(
            listing.id,
            CreateListEntryCommand(
                values={"merchant_id": "m1", "device_id": "blocked", "risk_level": 8}
            ),
            actor,
        )
        bundle.list_bindings["blocked_devices"] = listing.binding
        connections = ConnectionService(session, settings)
        connection = await connections.create(
            CreateConnectionCommand(
                name="分支真实HTTP来源",
                kind="http",
                config=ConnectionConfig(base_url=source.base_url, tls=False),
            ),
            actor,
        )
        bundle.connections["signal_service"] = await connections.snapshot(
            connection["id"], 1, actor
        )
        bundle.outputs = [ResultOutput(id="mysql", kind="mysql", statuses=["SUCCEEDED"])]
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="首次命中真实闭环", scenario=new_id()), actor
        )
        change = await rules.create(
            policy.uid, CreateChangeCommand(bundle=bundle.model_dump(mode="json")), actor
        )
        revision = RevisionCommand(expected_revision=1)
        checked = await rules.check(change.uid, revision, actor)
        assert checked.check_report["passed"], checked.check_report
        await rules.submit_review(change.uid, revision, actor)
        await rules.approve(change.uid, revision, actor)
        await rules.publish(change.uid, PublishCommand(idempotency_key=new_id()), actor)
        return BranchPolicy(
            policy_id=policy.uid,
            change_id=change.uid,
            scenario=policy.scenario,
            bundle=PolicyBundle.model_validate(change.bundle),
        )


@contextmanager
def delivery_scope(database: Database, actor: Actor) -> Iterator[None]:
    """只限制测试扫描自己的随机租户，真实 SQL 锁/事务/预算逻辑不替换。"""

    class BranchDeliverySession(Session):
        pass

    def restrict(state: ORMExecuteState) -> None:
        if state.is_select:
            state.statement = state.statement.options(
                with_loader_criteria(
                    ResultDelivery,
                    ResultDelivery.tenant_id == actor.tenant_id,
                    include_aliases=True,
                )
            )

    original = database.sessions
    event.listen(BranchDeliverySession, "do_orm_execute", restrict)
    database.sessions = async_sessionmaker(
        database.engine, expire_on_commit=False, sync_session_class=BranchDeliverySession
    )
    try:
        yield
    finally:
        database.sessions = original
        event.remove(BranchDeliverySession, "do_orm_execute", restrict)


async def test_real_worker_first_hit_skips_http_and_delivers_normal_result_once(
    core: Core,
    signal_source: SignalSource,
) -> None:
    """真实名单→分支→HTTP/汇合→Worker终态→MySQL投递；重复执行不重复取数或投递。"""
    database, settings, actor = core
    policy = await publish_branch_policy(core, signal_source)
    runs = RunService(database, settings)
    runtime = Runtime(database, settings)
    try:
        worker = WorkerExecutor(database, settings, runtime)
        for device, decision, calls in [("blocked", "REJECT", 0), ("allowed", "PASS", 1)]:
            command = EvaluationCommand(
                business_id="branch-validation",
                request_id=new_id(),
                scenario=policy.scenario,
                subject_id=device,
                event_time=datetime.now(UTC),
                data={"merchant_id": "m1", "device_id": device},
            )
            run = await runs.submit(command, actor)
            await worker.execute(run.uid)
            await worker.execute(run.uid)
            completed = await runs.get(run.uid, actor)
            assert completed.status == RunStatus.SUCCEEDED, completed.error
            assert completed.result["decision"] == decision
            assert public_run_result(completed, None).result_source == "EXECUTION"
            assert completed.fallback_result is None
            assert len(signal_source.requests) == calls
            evidence = {node["node_id"]: node for node in completed.trace}
            assert evidence["blacklist_branch"]["control_flow"]["selected_case"] == (
                "blocked" if device == "blocked" else "continue"
            )
            assert evidence["signals"]["status"] == ("SKIPPED" if device == "blocked" else "OK")
            async with database.sessions() as session:
                snapshots = list(
                    await session.scalars(
                        select(RunSnapshot.snapshot_key).where(RunSnapshot.run_id == run.id)
                    )
                )
                assert sum(key.startswith("data:") for key in snapshots) == calls
            with delivery_scope(database, actor):
                delivery = DeliveryService(database)
                delivery_worker = DeliveryWorker(delivery, runtime.pools)
                assert await delivery_worker.once()
                assert not await delivery_worker.once()
                page = await delivery.list(DeliveryQuery(run_id=run.uid), actor)
                assert page["total"] == 1 and page["items"][0]["status"] == "SENT"
                detail = await delivery.get(page["items"][0]["id"], actor)
                assert detail.payload["result"]["decision"] == decision
                assert (await delivery.attempts(detail.id, actor))["total"] == 1
            async with database.sessions() as session:
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(PolicyResult)
                        .where(
                            PolicyResult.tenant_id == actor.tenant_id,
                            PolicyResult.event_id == f"risk-result:{run.uid}",
                        )
                    )
                    == 1
                )
    finally:
        await runtime.close()


async def test_simulation_replay_preserve_branch_and_never_fetch_missing_path(
    core: Core,
    signal_source: SignalSource,
) -> None:
    """回放命中只复制名单证据；候选改走未采集路径必须失败且不回源、不外发。"""
    database, settings, actor = core
    policy = await publish_branch_policy(core, signal_source)
    runtime = Runtime(database, settings)
    try:
        simulation = SimulationService(database, settings, runtime.policy_runner)
        target = SimulationTarget(
            id=policy.change_id,
            policy_id=policy.policy_id,
            bundle=policy.bundle.model_dump(mode="json"),
        )
        original = await simulation.evaluate(
            target,
            {"merchant_id": "m1", "device_id": "blocked"},
            actor,
            business_id="branch-validation",
        )
        assert original["result"]["decision"] == "REJECT"
        assert (
            await RunService(database, settings).get(original["run_id"], actor)
        ).status == RunStatus.SUCCEEDED
        assert not signal_source.requests
        replay = await ReplayService(database, settings).evaluate(
            ReplayCommand(source_run_id=original["run_id"], idempotency_key=new_id()), actor
        )
        assert replay["status"] == "SUCCEEDED" and replay["result"] == original["result"]
        assert replay["coverage"]["status"] == "COMPLETE"
        assert (
            replay["coverage"]["required_data_nodes"]
            == replay["coverage"]["covered_data_nodes"]
            == 1
        )
        assert not signal_source.requests
        allowed = await simulation.evaluate(
            target,
            {"merchant_id": "m1", "device_id": "allowed"},
            actor,
            business_id="branch-validation",
        )
        assert allowed["result"]["decision"] == "PASS"
        assert len(signal_source.requests) == 1
        assert allowed == await simulation.execute(allowed["run_id"], actor)
        allowed_replay = await ReplayService(database, settings).evaluate(
            ReplayCommand(source_run_id=allowed["run_id"], idempotency_key=new_id()), actor
        )
        assert allowed_replay["status"] == "SUCCEEDED"
        assert (
            allowed_replay["coverage"]["required_data_nodes"]
            == allowed_replay["coverage"]["covered_data_nodes"]
            == 2
        )
        assert len(signal_source.requests) == 1
        candidate = policy.bundle.model_copy(deep=True)
        branch = next(
            node for node in candidate.graph.nodes if node.id == "blacklist_branch"
        ).config.branch
        assert branch is not None
        branch.cases[0].condition = "false"
        async with database.sessions() as session:
            change = await RuleService(session, settings).create(
                policy.policy_id,
                CreateChangeCommand(bundle=candidate.model_dump(mode="json"), base_version=1),
                actor,
            )
        missing = await ReplayService(database, settings).evaluate(
            ReplayCommand(
                source_run_id=original["run_id"],
                candidate_change_id=change.uid,
                idempotency_key=new_id(),
            ),
            actor,
        )
        assert missing["status"] == "FAILED" and missing["error"]["code"] == "SNAPSHOT_MISSING"
        assert missing["coverage"]["status"] == "INCOMPLETE"
        assert len(signal_source.requests) == 1
        async with database.sessions() as session:
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(ResultDelivery)
                    .where(ResultDelivery.tenant_id == actor.tenant_id)
                )
                == 0
            )
    finally:
        await runtime.close()


async def test_queued_run_keeps_old_branch_after_new_policy_publication(
    core: Core,
    signal_source: SignalSource,
) -> None:
    """先接受的运行固定首次命中配置；发布新分支不能把排队运行改走查询路径。"""
    database, settings, actor = core
    policy = await publish_branch_policy(core, signal_source)
    runs = RunService(database, settings)

    def request() -> EvaluationCommand:
        return EvaluationCommand(
            business_id="branch-fixed-version",
            request_id=new_id(),
            scenario=policy.scenario,
            subject_id="blocked",
            event_time=datetime.now(UTC),
            data={"merchant_id": "m1", "device_id": "blocked"},
        )

    old = await runs.submit(request(), actor)
    candidate = policy.bundle.model_copy(deep=True)
    branch = next(
        node for node in candidate.graph.nodes if node.id == "blacklist_branch"
    ).config.branch
    assert branch is not None
    branch.cases[0].condition = "false"
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        change = await rules.create(
            policy.policy_id,
            CreateChangeCommand(bundle=candidate.model_dump(mode="json"), base_version=1),
            actor,
        )
        revision = RevisionCommand(expected_revision=1)
        assert (await rules.check(change.uid, revision, actor)).check_report["passed"]
        await rules.submit_review(change.uid, revision, actor)
        await rules.approve(change.uid, revision, actor)
        assert (
            await rules.publish(change.uid, PublishCommand(idempotency_key=new_id()), actor)
        ).version == 2
    runtime = Runtime(database, settings)
    try:
        worker = WorkerExecutor(database, settings, runtime)
        await worker.execute(old.uid)
        fixed = await runs.get(old.uid, actor)
        assert fixed.policy_version == 1 and fixed.status == RunStatus.SUCCEEDED
        assert fixed.result["decision"] == "REJECT" and not signal_source.requests
        new = await runs.submit(request(), actor)
        await worker.execute(new.uid)
        current = await runs.get(new.uid, actor)
        assert current.policy_version == 2 and current.status == RunStatus.SUCCEEDED
        assert current.result["decision"] == "PASS" and len(signal_source.requests) == 1
    finally:
        await runtime.close()


async def test_revoked_identity_cannot_enter_branch_or_fetch_source(
    core: Core,
    signal_source: SignalSource,
) -> None:
    """接受后撤权仍在 Worker 边界拒绝，不能借默认分支继续查询或生成正常结果。"""
    database, settings, actor = core
    policy = await publish_branch_policy(core, signal_source)
    runs = RunService(database, settings)
    run = await runs.submit(
        EvaluationCommand(
            business_id="branch-revocation",
            request_id=new_id(),
            scenario=policy.scenario,
            subject_id="allowed",
            event_time=datetime.now(UTC),
            data={"merchant_id": "m1", "device_id": "allowed"},
        ),
        actor,
    )
    async with database.sessions.begin() as session:
        await session.execute(
            update(Identity)
            .where(Identity.id == actor.internal_id, Identity.tenant_id == actor.tenant_id)
            .values(enabled=False)
        )
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(run.uid)
        failed = await runs.get(run.uid, actor)
        assert failed.status == RunStatus.FAILED
        assert failed.error["code"] == "IDENTITY_DISABLED"
        assert failed.result is None and failed.fallback_result is None
        assert not signal_source.requests
        async with database.sessions() as session:
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(RunSnapshot)
                    .where(RunSnapshot.run_id == run.id)
                )
                == 0
            )
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(ResultDelivery)
                    .where(ResultDelivery.run_id == run.id)
                )
                == 0
            )
    finally:
        await runtime.close()
