"""本机MySQL报告链：确定性正文、真实授权/触发、列级预算与不可变幂等。"""

import asyncio
import copy
from dataclasses import replace

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import event, func, inspect, select, update
from test_agent_history_tools import HistoryGatewayCase, replay_arguments, service_history_case
from test_agent_history_tools import history_gateway_case as history_gateway_case

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.models import AgentProfile, AgentToolReceipt
from agent_platform.modules.history.models import HistoryAnalysisReport
from agent_platform.modules.history.report_contracts import ReportLimits, ReportQuery
from agent_platform.modules.history.reports import HistoryReportService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.runs.models import Run, RunSnapshot
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.schedules.schemas import (
    CreateScheduleCommand,
    ManualTriggerCommand,
    ScheduleReportQuery,
)
from agent_platform.modules.schedules.service import ScheduleService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def replay(case: HistoryGatewayCase, call_id: str = "replay") -> str:
    result = await case.gateway().run(
        "history.replay", replay_arguments(case), call_id, case.claim, case.config
    )
    return str(result["run_id"])


def report_arguments(case: HistoryGatewayCase, ids: list[str]) -> dict:
    return {**case.arguments, "replay_run_ids": ids, "decision_path": ["score"]}


async def test_report_persists_immutable_statistics_and_same_call_identity(history_gateway_case):
    case = history_gateway_case
    replay_id = await replay(case)
    arguments = report_arguments(case, [replay_id])
    gateway = case.gateway()
    report = await gateway.run("history.report", arguments, "report", case.claim, case.config)
    assert report["statistics"]["sample_count"] == 1
    assert report["statistics"]["result_change"] == {"numerator": 1, "denominator": 1, "ratio": 1.0}
    assert report["statistics"]["decision_change"]["numerator"] == 1
    assert report["statistics"]["candidate"]["bundle_digest"] == case.candidate_digest
    assert report["statistics"]["labels"] == {
        "status": "NOT_AVAILABLE",
        "accuracy": None,
        "benefit": None,
    }
    assert "score" not in str(report["statistics"]["evidence"])
    assert (
        await gateway.run("history.report", arguments, "report", case.claim, case.config) == report
    )
    page = await HistoryReportService(case.database).list_for_run(case.claim.run_id, case.actor)
    assert page.limit == 10 and not page.truncated
    assert [item.id for item in page.items] == [report["id"]]
    stored = await HistoryReportService(case.database).read(str(report["id"]), case.actor)
    assert stored.model_dump(mode="json") == report
    async with case.database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(HistoryAnalysisReport)
                .where(HistoryAnalysisReport.parent_run_id == case.claim.internal_id)
            )
            == 1
        )
        receipt = await session.scalar(
            select(AgentToolReceipt).where(
                AgentToolReceipt.run_id == case.claim.internal_id,
                AgentToolReceipt.tool_call_id == "report",
            )
        )
        assert receipt.result == report
    with pytest.raises(DomainError) as conflict:
        await gateway.run(
            "history.report",
            {**arguments, "decision_path": ["different"]},
            "report",
            case.claim,
            case.config,
        )
    assert conflict.value.code == "TOOL_IDEMPOTENCY_CONFLICT"
    async with case.database.engine.connect() as connection:
        indexes = await connection.run_sync(
            lambda sync: inspect(sync).get_indexes("history_analysis_report")
        )
        columns = await connection.run_sync(
            lambda sync: inspect(sync).get_columns("history_analysis_report")
        )
        assert {column["name"] for column in columns} == set(
            HistoryAnalysisReport.__table__.columns.keys()
        )
        assert {"ix_history_report_parent", "uq_history_analysis_report_tenant_id"} <= {
            index["name"] for index in indexes
        }


@pytest.mark.parametrize("revocation", ["identity", "permission", "private", "disabled", "fence"])
async def test_report_cached_receipts_recheck_live_access(history_gateway_case, revocation):
    case = history_gateway_case
    if revocation == "permission":
        case = await service_history_case(case)
    arguments = report_arguments(case, [await replay(case)])
    result = await case.gateway().run(
        "history.report", arguments, "cached", case.claim, case.config
    )
    async with case.database.sessions.begin() as session:
        if revocation in {"identity", "permission"}:
            identity = await session.get(Identity, case.actor.internal_id)
            if revocation == "identity":
                identity.enabled = False
            else:
                identity.permissions = [
                    value for value in identity.permissions if value != Permission.DATA_READ
                ]
        elif revocation in {"private", "disabled"}:
            profile = await session.scalar(select(AgentProfile).where(AgentProfile.uid == case.claim.bundle["profile_id"]))
            if revocation == "private":
                profile.visibility, profile.owner_id = "private", (await persisted_actor(case.database, ActorFixtureOptions(tenant_id=case.actor.tenant_id, username=new_id()))).internal_id
            else:
                profile.enabled = False
        else:
            run = await session.get(Run, case.claim.internal_id)
            run.attempt_token = new_id()
    with pytest.raises(DomainError):
        await case.gateway().run("history.report", arguments, "cached", case.claim, case.config)
    if revocation != "fence":
        with pytest.raises(DomainError):
            await HistoryReportService(case.database).read(str(result["id"]), case.actor)


@pytest.mark.parametrize("revoke", [False, True])
async def test_report_late_calculation_never_commits_after_fence_or_permission_change(
    history_gateway_case, monkeypatch, revoke
):
    case = history_gateway_case
    arguments = report_arguments(case, [await replay(case)])
    calculate = HistoryReportService.calculate

    async def late(service, query, actor, scope):
        result = await calculate(service, query, actor, scope)
        if revoke:
            async with case.database.sessions.begin() as session:
                await session.execute(
                    update(Identity).where(Identity.id == case.actor.internal_id).values(enabled=False)
                )
        else:
            await RunService(case.database, case.settings).cancel(case.claim.run_id, case.actor)
        return result

    monkeypatch.setattr(HistoryReportService, "calculate", late)
    with pytest.raises(DomainError):
        await case.gateway().run(
            "history.report", arguments, "late-report", case.claim, case.config
        )
    async with case.database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(HistoryAnalysisReport)
                .where(HistoryAnalysisReport.parent_run_id == case.claim.internal_id)
            )
            == 0
        )
        assert (
            await session.scalar(
                select(AgentToolReceipt.id).where(
                    AgentToolReceipt.run_id == case.claim.internal_id,
                    AgentToolReceipt.tool_call_id == "late-report",
                )
            )
            is None
        )


async def test_report_rejects_cross_scope_duplicate_sources_and_candidate_changes(
    history_gateway_case,
):
    case = history_gateway_case
    first, duplicate = await replay(case), await replay(case, "duplicate")
    gateway = case.gateway()
    with pytest.raises(DomainError) as duplicated:
        await gateway.run(
            "history.report",
            report_arguments(case, [first, duplicate]),
            "duplicated",
            case.claim,
            case.config,
        )
    assert duplicated.value.code == "HISTORY_REPORT_DUPLICATE_SOURCE"
    for override in (
        {"policy_id": new_id()},
        {"window": {"start": "2020-01-01T00:00:00Z", "end": "2020-01-02T00:00:00Z"}},
    ):
        with pytest.raises(DomainError):
            await gateway.run(
                "history.report",
                {**report_arguments(case, [first]), **override},
                new_id(),
                case.claim,
                case.config,
            )
    wrong_context = replace(
        case.claim,
        inputs={
            **case.claim.inputs,
            "policy_context": {
                "policy_id": case.policy_id,
                "change_id": new_id(),
                "expected_revision": 1,
            },
        },
    )
    with pytest.raises(DomainError) as candidate:
        await gateway.run(
            "history.report", report_arguments(case, [first]), "context", wrong_context, case.config
        )
    assert candidate.value.code == "POLICY_CONTEXT_MISMATCH"
    async with case.database.sessions.begin() as session:
        run = await session.scalar(select(Run).where(Run.uid == first))
        run.tenant_id = "foreign-tenant"
    with pytest.raises(DomainError) as foreign:
        await gateway.run(
            "history.report", report_arguments(case, [first]), "foreign", case.claim, case.config
        )
    assert foreign.value.code == "HISTORY_REPORT_NOT_FOUND"


async def test_report_owner_and_private_agent_source_are_not_tenant_shared(history_gateway_case):
    case = history_gateway_case
    replay_id = await replay(case)
    result = await case.gateway().run(
        "history.report", report_arguments(case, [replay_id]), "owner", case.claim, case.config
    )
    other = await persisted_actor(case.database, ActorFixtureOptions(tenant_id=case.actor.tenant_id, username="other", permissions=case.actor.permissions))
    with pytest.raises(DomainError) as hidden:
        await HistoryReportService(case.database).read(str(result["id"]), other)
    assert hidden.value.code == "HISTORY_REPORT_NOT_FOUND"
    with pytest.raises(DomainError):
        await HistoryReportService(case.database).list_for_run(case.claim.run_id, other)
    async with case.database.sessions.begin() as session:
        source = await session.scalar(select(Run).where(Run.uid == case.source_id))
        source.mode, source.actor_id = "AGENT_SIMULATION", other.internal_id
    with pytest.raises(DomainError) as source_hidden:
        await case.gateway().run(
            "history.report", report_arguments(case, [replay_id]), "owner", case.claim, case.config
        )
    assert source_hidden.value.code == "HISTORY_SAMPLE_NOT_FOUND"


async def test_report_projections_have_bounded_json_no_full_bundle_inputs_or_snapshot_payload(
    history_gateway_case,
):
    case = history_gateway_case
    replay_id = await replay(case)
    async with case.database.sessions.begin() as session:
        source = await session.scalar(select(Run).where(Run.uid == case.source_id))
        fixed = copy.deepcopy(source.bundle)
        fixed["graph"]["nodes"] = [
            {"id": "data", "kind": "data", "config": {"operation_ref": "fetch"}},
            {"id": "derived", "kind": "feature", "config": {"features": {"count": {}}}},
        ]
        fixed["schema_version"] = 2
        fixed["operations"] = {
            "fetch": {"features": {"amount": {}}, "query": "must-not-load-operation-body"}
        }
        fixed["irrelevant"] = "large-unselected-bundle" * 10000
        source.bundle = fixed
        source.trace = [{"node_id": "data", "status": "OK"}, {"node_id": "data", "status": "OK"}]
        source.error = {"trace_truncated": True}
        source.result = {"large": "x" * (ReportLimits.MAX_RESULT_BYTES + 1)}
        session.add(
            RunSnapshot(
                run_id=source.id,
                snapshot_key="fixed-reference",
                payload={"private_raw": "do-not-copy"},
                attempt=1,
            )
        )
    captured: list[tuple[str, object]] = []

    def capture(connection, cursor, statement, parameters, context, many):
        captured.append((statement, parameters))

    event.listen(case.database.engine.sync_engine, "before_cursor_execute", capture)
    try:
        report = await case.gateway().run(
            "history.report",
            report_arguments(case, [replay_id]),
            "projection",
            case.claim,
            case.config,
        )
    finally:
        event.remove(case.database.engine.sync_engine, "before_cursor_execute", capture)
    baseline = report["statistics"]["baseline"]["quality"]
    assert baseline["nodes"]["UNKNOWN"] == {"numerator": 2, "denominator": 2, "ratio": 1.0}
    assert baseline["fields"]["UNKNOWN"]["numerator"] == 2
    assert baseline["truncated_trace_runs"] == 1
    assert report["statistics"]["result_unknown"] == 1
    assert report["statistics"]["evidence"][0]["source_snapshot_keys"] == ["fixed-reference"]
    assert "do-not-copy" not in str(report) and "must-not-load" not in str(report)
    selects = [
        (statement, parameters)
        for statement, parameters in captured
        if statement.lstrip().startswith("SELECT")
    ]
    if case.database.engine.dialect.name == "mssql":
        assert any("DATALENGTH" in statement and "CASE" in statement for statement, _ in selects)
        assert any("OPENJSON" in statement and "STRING_AGG" in statement for statement, _ in selects)
    else:
        assert any("octet_length" in statement and "CASE" in statement for statement, _ in selects)
        assert any("JSON_KEYS" in statement.upper() for statement, _ in selects)
    assert not any("run_snapshot.payload" in statement for statement, _ in selects)
    # SELECT列表不能读取原bundle/inputs；WHERE中的父Profile路径不算返回完整列。
    for statement, parameters in selects:
        projection = statement.split("\nFROM")[0]
        if ", run.bundle," in projection or ", run.inputs," in projection:
            # 父fence仍复用RunService；只允许单个父Run，源/回放绝不能全列读取。
            assert str(case.claim.internal_id) in str(parameters)
            assert case.source_id not in str(parameters) and replay_id not in str(parameters)


async def test_report_attaches_only_to_real_schedule_trigger(history_gateway_case):
    case = history_gateway_case
    schedules = ScheduleService(case.database, case.settings)
    created = await schedules.create(
        CreateScheduleCommand(
            name="报告合成计划",
            target_kind="AGENT_ANALYSIS",
            schedule_type="interval",
            interval_seconds=3600,
            parameters={
                "profile_id": case.claim.bundle["profile_id"],
                "profile_revision": 1,
                "window_seconds": 3600,
            },
            version_mode="fixed",
        ),
        case.actor,
    )
    trigger = await schedules.trigger(
        str(created["id"]),
        ManualTriggerCommand(
            idempotency_key=new_id(),
            window_start=ReportQuery.model_validate(
                report_arguments(case, ["temporary"])
            ).window.start,
            window_end=ReportQuery.model_validate(report_arguments(case, ["temporary"])).window.end,
        ),
        case.actor,
    )
    claim = await RunService(case.database, case.settings).claim(
        str(trigger["run_id"]), kind="AGENT"
    )
    assert claim
    child = await case.gateway().run(
        "history.replay", replay_arguments(case), "scheduled-replay", claim, case.config
    )
    report = await case.gateway().run(
        "history.report",
        report_arguments(case, [str(child["run_id"])]),
        "scheduled-report",
        claim,
        case.config,
    )
    result = await schedules.report(
        ScheduleReportQuery(schedule_id=str(created["id"]), trigger_id=str(trigger["id"])),
        case.actor,
    )
    assert [artifact.id for artifact in result.artifacts] == [report["id"]]
    assert not result.artifacts_truncated
    document = await HistoryReportService(case.database).read_schedule(
        str(created["id"]), str(trigger["id"]), str(report["id"]), case.actor
    )
    assert document.statistics.sample_count == 1
    with pytest.raises(DomainError):
        await HistoryReportService(case.database).read(str(report["id"]), case.actor)
    with pytest.raises(DomainError):
        await HistoryReportService(case.database).read_schedule(
            str(created["id"]), new_id(), str(report["id"]), case.actor
        )


async def test_report_concurrent_same_call_is_one_immutable_artifact(history_gateway_case):
    case = history_gateway_case
    arguments = report_arguments(case, [await replay(case)])
    results = await asyncio.gather(
        *[
            case.gateway().run("history.report", arguments, "concurrent", case.claim, case.config)
            for _ in range(2)
        ]
    )
    assert results[0] == results[1]
    async with case.database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(HistoryAnalysisReport)
                .where(HistoryAnalysisReport.parent_run_id == case.claim.internal_id)
            )
            == 1
        )


async def test_report_mixed_candidates_with_distinct_sources_are_rejected(history_gateway_case):
    from test_core import bundle

    from agent_platform.modules.changes.schemas import CreateChangeCommand
    from agent_platform.modules.changes.service import RuleService
    from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget
    from agent_platform.orchestration.policy_runner import PolicyRunner

    case = history_gateway_case
    first = await replay(case)
    async with case.database.sessions() as session:
        candidate = await RuleService(session, case.settings).create(
            case.policy_id, CreateChangeCommand(bundle=bundle(3)), case.actor
        )
    async with case.database.sessions() as session:
        source_candidate = await RuleService(session, case.settings).create(case.policy_id, CreateChangeCommand(bundle=bundle(1)), case.actor)
    source = await SimulationService(case.database, case.settings, PolicyRunner()).evaluate(
        SimulationTarget(id=source_candidate.uid, policy_id=case.policy_id, bundle=bundle(1)), {}, case.actor, business_id="validation-business"
    )
    second_case = replace(
        case,
        source_id=str(source["run_id"]),
        candidate_id=candidate.uid,
        candidate_digest=candidate.content_digest,
    )
    second = await replay(second_case, "different-candidate")
    with pytest.raises(DomainError) as mismatch:
        await case.gateway().run(
            "history.report",
            report_arguments(case, [first, second]),
            "mixed",
            case.claim,
            case.config,
        )
    assert mismatch.value.code == "HISTORY_REPORT_CANDIDATE_MISMATCH"


async def test_report_real_sql_batches_and_snapshot_keys_remain_bounded(history_gateway_case):
    case = history_gateway_case
    replay_id = await replay(case)
    ids = [replay_id]
    async with case.database.sessions.begin() as session:
        source = await session.scalar(select(Run).where(Run.uid == case.source_id))
        target = await session.scalar(select(Run).where(Run.uid == replay_id))
        for _ in range(ReportLimits.BATCH_SIZE + 1):
            source_id, target_id = new_id(), new_id()
            source_values = {
                column.name: copy.deepcopy(getattr(source, column.name))
                for column in Run.__table__.columns
            }
            target_values = {
                column.name: copy.deepcopy(getattr(target, column.name))
                for column in Run.__table__.columns
            }
            source_values.pop("id")
            target_values.pop("id")
            source_values.update(uid=source_id, request_id=new_id())
            target_values.update(
                uid=target_id,
                request_id=new_id(),
                inputs={**target_values["inputs"], "source_run_id": source_id},
            )
            session.add_all([Run(**source_values), Run(**target_values)])
            ids.append(target_id)
        session.add_all(
            [
                RunSnapshot(
                    run_id=source.id,
                    snapshot_key=f"key-{index:04}",
                    payload={"raw": "private"},
                    attempt=1,
                )
                for index in range(ReportLimits.MAX_SNAPSHOT_KEYS + 1)
            ]
        )
    statements: list[tuple[str, object]] = []

    def capture(connection, cursor, statement, parameters, context, many):
        statements.append((statement, parameters))

    event.listen(case.database.engine.sync_engine, "before_cursor_execute", capture)
    try:
        result = await case.gateway().run(
            "history.report", report_arguments(case, ids), "batch", case.claim, case.config
        )
    finally:
        event.remove(case.database.engine.sync_engine, "before_cursor_execute", capture)
    assert result["statistics"]["sample_count"] == ReportLimits.BATCH_SIZE + 2
    evidence = result["statistics"]["evidence"][0]
    assert evidence["snapshot_keys_truncated"]
    assert len(evidence["source_snapshot_keys"]) == ReportLimits.MAX_SNAPSHOT_KEYS
    bulk_queries = [statement for statement, _ in statements if "run.id IN (" in statement]
    parameter = "?" if case.database.engine.dialect.name == "mssql" else "%s"
    assert bulk_queries and all(
        statement.split("run.id IN (")[1].split(")")[0].count(parameter) <= ReportLimits.BATCH_SIZE
        for statement in bulk_queries
    )
    assert all("run_snapshot.payload" not in statement for statement, _ in statements)


async def test_report_summary_limit_and_http_read_contract(history_gateway_case):
    import httpx

    from agent_platform.api.app import create_app
    from agent_platform.api.dependencies import get_actor, get_database

    case = history_gateway_case
    arguments = report_arguments(case, [await replay(case)])
    reports = [
        await case.gateway().run(
            "history.report", arguments, f"artifact-{index}", case.claim, case.config
        )
        for index in range(ReportLimits.MAX_ARTIFACTS + 1)
    ]
    page = await HistoryReportService(case.database).list_for_run(case.claim.run_id, case.actor)
    assert len(page.items) == 10 and page.truncated
    app = create_app(case.settings)
    app.dependency_overrides[get_actor] = lambda: case.actor
    app.dependency_overrides[get_database] = lambda: case.database
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(f"/admin/riskcenter/history/reports/{reports[-1]['id']}")
        assert response.status_code == 200 and response.json()["statistics"]["sample_count"] == 1
        listed = await client.get(f"/admin/riskcenter/history/agent-runs/{case.claim.run_id}/reports")
        assert listed.status_code == 200 and listed.json()["truncated"]
        assert all("statistics" not in item for item in listed.json()["items"])
        refused = await client.post(
            f"/admin/riskcenter/history/reports/{reports[-1]['id']}", json={"accuracy": 1, "benefit": 100}
        )
        assert refused.status_code == 405


async def test_report_microsecond_precision_survives_mysql_first_cache_and_read(
    history_gateway_case,
):
    from datetime import timedelta

    case = history_gateway_case
    replay_id = await replay(case)
    async with case.database.sessions.begin() as session:
        source = await session.scalar(select(Run).where(Run.uid == case.source_id))
        target = await session.scalar(select(Run).where(Run.uid == replay_id))
        source.completed_at = source.created_at + timedelta(microseconds=13135)
        target.completed_at = target.created_at + timedelta(microseconds=20445)
    arguments = report_arguments(case, [replay_id])
    gateway = case.gateway()
    first = await gateway.run("history.report", arguments, "precision", case.claim, case.config)
    cached = await gateway.run("history.report", arguments, "precision", case.claim, case.config)
    read = await HistoryReportService(case.database).read(str(first["id"]), case.actor)
    assert first == cached == read.model_dump(mode="json")
    assert read.statistics.evidence[0].source_elapsed_ms == 13.135
    assert read.statistics.evidence[0].replay_elapsed_ms == 20.445


@pytest.mark.parametrize("node_count", [4, 5, 30])
async def test_report_operation_budget(history_gateway_case, node_count):
    """五对运行同时读取固定字段，记录真实驱动位置参数，不能只数去重后的绑定字典。"""
    case = history_gateway_case
    replay_id = await replay(case)
    ids = []
    refs = [f"op{i}" for i in range(node_count)]
    bundle = {
        "schema_version": 2,
        "graph": {
            "nodes": [{"id": ref, "kind": "data", "config": {"operation_ref": ref}} for ref in refs]
        },
        "operations": {ref: {"features": {"score": {}}} for ref in refs},
    }

    def clone(row):
        values = {
            column.name: copy.deepcopy(getattr(row, column.name))
            for column in Run.__table__.columns
            if column.name != "id"
        }
        values.update(uid=new_id(), request_id=new_id(), bundle=bundle)
        return Run(**values)

    async with case.database.sessions.begin() as session:
        source = await session.scalar(select(Run).where(Run.uid == case.source_id))
        replayed = await session.scalar(select(Run).where(Run.uid == replay_id))
        for _ in range(5):
            original, target = clone(source), clone(replayed)
            target.inputs = {**target.inputs, "source_run_id": original.uid}
            session.add_all([original, target])
            ids.append(target.uid)
    engine = case.database.engine.sync_engine
    counts = []

    def capture(connection, cursor, statement, parameters, context, many):
        if " AS fields" in statement and "json_object(" in statement.lower():
            placeholder = "?" if engine.dialect.name == "mssql" else "%s"
            counts.append((statement.count(placeholder), len(parameters)))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        result = await case.gateway().run(
            "history.report", report_arguments(case, ids), "nodes", case.claim, case.config
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert result["statistics"]["sample_count"] == 5
    assert (
        result["statistics"]["baseline"]["quality"]["fields"]["UNKNOWN"]["denominator"]
        == 5 * node_count
    )
    split = engine.name == "mssql" and node_count == 30
    assert len(counts) == (5 if split else 1)
    print(f"REPORT-{engine.name} runs=10 nodes={node_count} pairs=5 placeholders/bound={counts}")
    assert sum(count for count, _ in counts) > 10 * node_count
    assert all(count == bound for count, bound in counts)
    if engine.name == "mssql" or node_count <= 5:
        assert all(count < 700 for count, _ in counts)


async def test_maximum_width_operation_projection(history_gateway_case):
    """一条满宽运行仍须读齐所有声明，SQL Server 的单句参数与优化规模均有上界。"""
    from agent_platform.modules.history.report_projection import ReportFactProjection

    case = history_gateway_case
    refs = [f"op{i}" for i in range(ReportLimits.MAX_NODES)]
    async with case.database.sessions.begin() as session:
        source = await session.scalar(select(Run).where(Run.uid == case.source_id))
        source.bundle = {"operations": {ref: {"features": {f"字段{ref}": {}}} for ref in refs}}
        await session.flush()
        fields = await ReportFactProjection(session)._operation_fields(
            {source.id: refs}, case.actor
        )
        assert fields[source.id] == {ref: [f"字段{ref}"] for ref in refs}
