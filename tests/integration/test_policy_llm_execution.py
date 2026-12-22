"""真实 MySQL 下验证普通策略节点、工具回执、Skill 文本与不可重发日志。"""

from dataclasses import dataclass, field

import pytest
from database_execution_fixtures import account_source as account_source
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import select, update

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.models import AgentAsset, AgentToolReceipt
from agent_platform.modules.agents.schemas import (
    CreateSkillCommand,
    ModelCapabilityDeclaration,
    ModelConnectionCommand,
    ModelCredential,
)
from agent_platform.modules.agents.skill_package import SkillTextFile
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.llm.execution import PolicyLlmExecution
from agent_platform.modules.policies.llm.runtime_contracts import ModelResponse, ModelToolCall
from agent_platform.modules.runs.models import Run, RunSnapshot
from agent_platform.modules.runs.schemas import GenericRunCommand, RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.orchestration.policy_runner import EvaluationError, PolicyRunner, RunnerOptions
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json
from agent_platform.shared.schemas import JsonObject

pytestmark = pytest.mark.integration


@dataclass
class ScriptedTransport:
    """替代一次物理模型请求；工具和持久化全部使用生产实现。"""

    responses: list[ModelResponse | DomainError]
    calls: list[JsonObject] = field(default_factory=list)

    async def complete(self, payload: JsonObject, *, base_url: str, api_key: str, request_seconds: float, provider: str = "openai-compatible") -> ModelResponse:
        self.calls.append(payload)
        result = self.responses[len(self.calls)-1]
        if isinstance(result, DomainError):
            raise result
        return result


@dataclass
class LlmCase:
    """每个测试隔离租户与受管模型修订；没有 Agent Profile 或会话。"""

    database: Database
    settings: Settings
    runtime: Runtime
    actor: Actor
    bundle: JsonObject
    model_id: str
    skill_id: str

    async def claim(
        self, *, policy_id: str | None = None, policy_uid: str | None = None
    ) -> RunClaim:
        """从正常接受入口固定策略归属，避免领取后批量修改受保护的引用。"""
        selected_policy_id = policy_id or policy_uid
        runs = RunService(self.database, self.settings)
        run = await runs.submit_generic(GenericRunCommand(kind="SIMULATION", request_id=new_id(),
            business_id="llm-test", scenario="llm-test", policy_id=selected_policy_id,
            snapshot=self.bundle, payload={"message": "合成输入"}), self.actor)
        claim = await runs.claim(run.uid, kind="SIMULATION")
        assert claim is not None
        return claim

    def runner(self, transport: ScriptedTransport) -> PolicyRunner:
        execution = PolicyLlmExecution(self.database, self.settings, self.runtime, transport)
        return PolicyRunner(llm_executor=execution)


@pytest.fixture
async def llm_case():
    settings = Settings()
    database = Database(settings)
    runtime = Runtime(database, settings)
    actor = await persisted_actor(database, ActorFixtureOptions(uid=new_id(), tenant_id=f"llm-{new_id()}", username="llm", permissions=frozenset(Permission)))
    try:
        async with database.sessions() as session:
            assets = AgentAssetService(session, settings)
            model = await assets.create_model(ModelConnectionCommand(name="合成模型", provider="openai-compatible",
                base_url="http://127.0.0.1:28142/v1", model_ids=["test-model"],
                capabilities=ModelCapabilityDeclaration(structured_output=True), credential=ModelCredential(api_key="synthetic")), actor)
            skill = await assets.create_skill(CreateSkillCommand(name="合成Skill", description="固定包",
                content="---\nname: fixture-skill\ndescription: 测试\n---\n读取 references/check.md。",
                files=[SkillTextFile(path="references/check.md", content="完整附件内容")]), actor)
            model_id, skill_id = str(model["id"]), str(skill["id"])
            model_version = await assets.version_detail(model_id, AssetKinds.MODEL, 1, actor)
            skill_version = await assets.version_detail(skill_id, AssetKinds.SKILL, 1, actor)
        fields = ("asset_id", "revision", "digest", "config")
        bundle: JsonObject = {"schema_version": 2,
            "input_schema": {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]},
            "model_bindings": {"model": {name: model_version[name] for name in fields}},
            "skill_bindings": {"skill": {name: skill_version[name] for name in fields}},
            "graph": {"nodes": [
                {"id": "analysis", "kind": "llm", "bindings": {"message": "request.message"}, "config": {"llm": {
                    "model_ref": "model", "model_id": "test-model", "skills": ["skill"], "max_tokens": 100000,
                    "tools": {"builtin": ["rules.list"]}, "permissions": {"policy_scope": "tenant"}}}},
                {"id": "result", "kind": "output", "bindings": {"text": "nodes.analysis.text"}}],
                "edges": [{"source": "analysis", "target": "result"}]}}
        yield LlmCase(database, settings, runtime, actor, bundle, model_id, skill_id)
    finally:
        async with database.sessions.begin() as session:
            await session.execute(update(Identity).where(Identity.tenant_id == actor.tenant_id).values(enabled=False))
        await runtime.close()
        await database.close()


async def test_tool_loop_is_fixed_and_replay_performs_zero_calls(llm_case: LlmCase) -> None:
    case = llm_case
    transport = ScriptedTransport([ModelResponse(tool_calls=[ModelToolCall(id="call-1", name="rules_list", arguments="{}")], total_tokens=12), ModelResponse(content="复核说明", total_tokens=10)])
    claim = await case.claim()
    plan = PolicyCompiler().compile_snapshot(claim.bundle)
    store = DbSnapshotStore(case.database, claim)
    runner = case.runner(transport)
    result = await runner.evaluate(plan, claim.inputs, claim.context, store)
    assert result.result == {"text": "复核说明"}
    assert result.trace[0]["llm_evidence"]["tool_calls"] == 1
    assert len(transport.calls) == 2
    repeated = await runner.evaluate(plan, claim.inputs, claim.context, store)
    replay = await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(plan, claim.inputs, claim.context, store)
    assert repeated.result == replay.result == result.result
    assert repeated.trace[0]["llm_evidence"]["reused"] is True
    assert len(transport.calls) == 2
    async with case.database.sessions() as session:
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == claim.internal_id))).all()
        assert len(receipts) == 1
        snapshots = (await session.scalars(select(RunSnapshot).where(RunSnapshot.run_id == claim.internal_id))).all()
        assert len(snapshots) == 8  # start + 三步各预留/完成 + final


async def test_unknown_model_request_never_resends(llm_case: LlmCase) -> None:
    case = llm_case
    transport = ScriptedTransport([DomainError("LLM_OUTCOME_UNKNOWN", "测试断线", 502)])
    claim = await case.claim()
    plan = PolicyCompiler().compile_snapshot(claim.bundle)
    for _ in range(2):
        with pytest.raises(EvaluationError) as failure:
            await case.runner(transport).evaluate(plan, claim.inputs, claim.context, DbSnapshotStore(case.database, claim))
        assert failure.value.code == "LLM_OUTCOME_UNKNOWN"
        assert failure.value.trace[0]["llm_evidence"]["model_calls"] == 1
        assert failure.value.trace[0]["llm_evidence"]["total_tokens"] is None
        assert failure.value.trace[0]["llm_evidence"]["steps"][0]["status"] == "unknown"
    assert len(transport.calls) == 1


async def test_fixed_skill_attachment_and_correctable_tool_error(llm_case: LlmCase) -> None:
    case = llm_case
    path = f"/skills/{case.skill_id}/fixture-skill/references/check.md"
    # 路径以真实投影目录为准，不使用宿主路径。
    from agent_platform.modules.agents.skill_plan import SkillPresentationPlan
    from agent_platform.modules.policies.llm.validation import skill_snapshots
    plan = PolicyCompiler().compile_snapshot(case.bundle)
    config = plan.bundle.graph.nodes[0].config.llm
    assert config is not None
    path = SkillPresentationPlan.create(skill_snapshots(config, plan.bundle)).skills[0].files[1].path
    transport = ScriptedTransport([
        ModelResponse(tool_calls=[ModelToolCall(id="bad", name="skill_read_file", arguments='{"path":"/etc/passwd"}')]),
        ModelResponse(tool_calls=[ModelToolCall(id="good", name="skill_read_file", arguments=canonical_json({"path": path}))]),
        ModelResponse(content="附件已读")])
    claim = await case.claim()
    result = await case.runner(transport).evaluate(plan, claim.inputs, claim.context, DbSnapshotStore(case.database, claim))
    steps = result.trace[0]["llm_evidence"]["steps"]
    assert steps[1]["status"] == "rejected"
    assert steps[3]["output"]["content"] == "完整附件内容"
    assert result.trace[0]["llm_evidence"]["total_tokens"] is None


async def test_current_model_revocation_prevents_even_cached_consumption(llm_case: LlmCase) -> None:
    case = llm_case
    transport = ScriptedTransport([ModelResponse(content="已完成")])
    claim = await case.claim()
    plan = PolicyCompiler().compile_snapshot(claim.bundle)
    store = DbSnapshotStore(case.database, claim)
    await case.runner(transport).evaluate(plan, claim.inputs, claim.context, store)
    async with case.database.sessions.begin() as session:
        await session.execute(update(AgentAsset).where(AgentAsset.uid == case.model_id).values(enabled=False))
    with pytest.raises(EvaluationError) as failure:
        await case.runner(transport).evaluate(plan, claim.inputs, claim.context, store)
    assert failure.value.code == "ASSET_DISABLED"
    # 受管回放仍只读取历史快照，不使用已撤销的当前模型连接。
    replay = await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(plan, claim.inputs, claim.context, store)
    assert replay.result == {"text": "已完成"}
    assert len(transport.calls) == 1


async def test_changed_model_input_has_no_replay_coverage(llm_case: LlmCase) -> None:
    case = llm_case
    claim = await case.claim()
    plan = PolicyCompiler().compile_snapshot(claim.bundle)
    store = DbSnapshotStore(case.database, claim)
    transport = ScriptedTransport([ModelResponse(content="原结果")])
    await case.runner(transport).evaluate(plan, claim.inputs, claim.context, store)
    with pytest.raises(EvaluationError) as failure:
        await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(plan, {"message": "变化"}, claim.context, store)
    assert failure.value.code == "SNAPSHOT_MISSING"
    assert len(transport.calls) == 1


@pytest.mark.parametrize("unexpected", [False, True])
async def test_completed_tool_with_missing_node_record_is_not_reexecuted(llm_case: LlmCase, monkeypatch, unexpected: bool) -> None:
    """平台工具已提交但节点完成记录丢失时，恢复不得制造第二次业务副作用。"""
    from agent_platform.modules.policies.models import Policy
    from agent_platform.modules.runs.llm_journal import DbLlmJournal

    case = llm_case
    case.bundle["graph"]["nodes"][0]["config"]["llm"]["tools"]["builtin"] = ["rules.create_policy"]
    transport = ScriptedTransport([ModelResponse(tool_calls=[ModelToolCall(id="create", name="rules_create_policy", arguments=canonical_json({"name": "只创建一次", "scenario": new_id()}))])])
    original = DbLlmJournal.complete

    async def fail_tool_record(self, reservation, result):
        if ":tool:" in reservation.key:
            if unexpected:
                raise OSError("synthetic persistence failure")
            raise DomainError("SNAPSHOT_WRITE_FAILED", "测试完成记录保存失败", 500)
        return await original(self, reservation, result)

    monkeypatch.setattr(DbLlmJournal, "complete", fail_tool_record)
    claim = await case.claim()
    plan = PolicyCompiler().compile_snapshot(claim.bundle)
    store = DbSnapshotStore(case.database, claim)
    with pytest.raises(EvaluationError) as first_failure:
        await case.runner(transport).evaluate(plan, claim.inputs, claim.context, store)
    from agent_platform.shared.execution_errors import FailureOrigin
    assert first_failure.value.origin == FailureOrigin.INTEGRITY
    monkeypatch.setattr(DbLlmJournal, "complete", original)
    with pytest.raises(EvaluationError) as failure:
        await case.runner(transport).evaluate(plan, claim.inputs, claim.context, store)
    assert failure.value.code == "LLM_OUTCOME_UNKNOWN"
    async with case.database.sessions() as session:
        policies = (await session.scalars(select(Policy).where(Policy.tenant_id == case.actor.tenant_id))).all()
        assert len(policies) == 1
    assert len(transport.calls) == 1


async def test_replay_requires_complete_support_records(llm_case: LlmCase) -> None:
    from sqlalchemy import delete

    case = llm_case
    claim = await case.claim()
    plan = PolicyCompiler().compile_snapshot(claim.bundle)
    store = DbSnapshotStore(case.database, claim)
    transport = ScriptedTransport([ModelResponse(content="完成")])
    await case.runner(transport).evaluate(plan, claim.inputs, claim.context, store)
    # 模拟证据损坏，只删除本测试租户运行中的一个支撑记录。
    async with case.database.sessions.begin() as session:
        await session.execute(delete(RunSnapshot).where(RunSnapshot.run_id == claim.internal_id, RunSnapshot.snapshot_key.endswith(":model:0:done")))
    with pytest.raises(EvaluationError) as failure:
        await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(plan, claim.inputs, claim.context, store)
    assert failure.value.code == "LLM_EVIDENCE_MISMATCH"
    assert len(transport.calls) == 1


@pytest.mark.parametrize("content,expected", [(' {"score": 7} ', True), ('```json\n{"score":7}\n```', False), ('{"score":"seven"}', False)])
async def test_structured_final_output_is_strict(llm_case: LlmCase, content: str, expected: bool) -> None:
    case = llm_case
    node = case.bundle["graph"]["nodes"][0]
    node["config"]["llm"]["output_mode"] = "json_schema"
    node["config"]["output_schema"] = {"type": "object", "properties": {"score": {"type": "integer"}}, "required": ["score"], "additionalProperties": False}
    case.bundle["graph"]["nodes"][1]["bindings"] = {"score": "nodes.analysis.score"}
    claim = await case.claim()
    plan = PolicyCompiler().compile_snapshot(claim.bundle)
    transport = ScriptedTransport([ModelResponse(content=content)])
    execute = case.runner(transport).evaluate(plan, claim.inputs, claim.context, DbSnapshotStore(case.database, claim))
    if expected:
        assert (await execute).result == {"score": 7}
    else:
        with pytest.raises(EvaluationError) as failure:
            await execute
        assert failure.value.code == "LLM_OUTPUT_INVALID"
    assert transport.calls[0]["response_format"]["type"] == "json_schema"


async def test_budget_rejects_before_first_physical_model_request(llm_case: LlmCase) -> None:
    case = llm_case
    case.bundle["graph"]["nodes"][0]["config"]["llm"].update({"max_output_tokens": 1, "max_tokens": 1})
    claim = await case.claim()
    transport = ScriptedTransport([])
    with pytest.raises(EvaluationError) as failure:
        await case.runner(transport).evaluate(PolicyCompiler().compile_snapshot(claim.bundle), claim.inputs, claim.context, DbSnapshotStore(case.database, claim))
    assert failure.value.code == "LLM_BUDGET_EXCEEDED"
    assert transport.calls == []


async def test_atomic_reservation_and_old_attempt_cannot_complete(llm_case: LlmCase) -> None:
    import asyncio
    from dataclasses import replace

    from agent_platform.modules.policies.llm.access import PolicyNodeAccess
    from agent_platform.modules.runs.llm_journal import DbLlmJournal, StepReservation
    from agent_platform.modules.runs.models import Run

    case = llm_case
    claim = await case.claim()
    journal = DbLlmJournal(case.database, claim, PolicyNodeAccess(case.database, case.settings, claim, "analysis"), "llm:concurrent:")
    await journal.start()
    outcomes = await asyncio.gather(journal.reserve("model", 0, {"request": "fixed"}), journal.reserve("model", 0, {"request": "fixed"}), return_exceptions=True)
    winners = [item for item in outcomes if isinstance(item, StepReservation)]
    assert len(winners) == 1 and sum(isinstance(item, DomainError) and item.code == "LLM_OUTCOME_UNKNOWN" for item in outcomes) == 1
    new_token = new_id()
    async with case.database.sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == claim.internal_id).values(attempt=claim.attempt+1, attempt_token=new_token))
    with pytest.raises(DomainError) as failure:
        await journal.complete(winners[0], {"response": "late"})
    assert failure.value.code == "STALE_ATTEMPT"
    newer = replace(claim, attempt=claim.attempt+1, context=replace(claim.context, attempt_token=new_token))
    recovery = DbLlmJournal(case.database, newer, PolicyNodeAccess(case.database, case.settings, newer, "analysis"), "llm:concurrent:")
    with pytest.raises(DomainError) as failure:
        await recovery.reserve("model", 0, {"request": "fixed"})
    assert failure.value.code == "LLM_OUTCOME_UNKNOWN"


async def test_final_projection_rebuild_does_not_repeat_completed_steps(llm_case: LlmCase) -> None:
    from sqlalchemy import delete

    case = llm_case
    claim = await case.claim()
    plan = PolicyCompiler().compile_snapshot(claim.bundle)
    transport = ScriptedTransport([ModelResponse(content="固定结果", total_tokens=None)])
    store = DbSnapshotStore(case.database, claim)
    result = await case.runner(transport).evaluate(plan, claim.inputs, claim.context, store)
    async with case.database.sessions.begin() as session:
        await session.execute(delete(RunSnapshot).where(RunSnapshot.run_id == claim.internal_id, RunSnapshot.snapshot_key == result.trace[0]["evidence_key"]))
    repeated = await case.runner(transport).evaluate(plan, claim.inputs, claim.context, store)
    assert repeated.result == result.result and len(transport.calls) == 1
    assert repeated.trace[0]["llm_evidence"]["total_tokens"] is None


async def test_cancelled_physical_request_leaves_non_resendable_pending(llm_case: LlmCase, monkeypatch) -> None:
    import asyncio

    case = llm_case
    claim = await case.claim()
    plan = PolicyCompiler().compile_snapshot(claim.bundle)
    transport = ScriptedTransport([])
    started = asyncio.Event()

    async def pending(payload, **kwargs):
        transport.calls.append(payload)
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(transport, "complete", pending)
    store = DbSnapshotStore(case.database, claim)
    task = asyncio.create_task(case.runner(transport).evaluate(plan, claim.inputs, claim.context, store))
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pytest.raises(EvaluationError) as failure:
        await case.runner(transport).evaluate(plan, claim.inputs, claim.context, store)
    assert failure.value.code == "LLM_OUTCOME_UNKNOWN" and len(transport.calls) == 1


@pytest.mark.parametrize("resource", ["model", "skill", "identity"])
async def test_live_resource_revocation_blocks_first_request(llm_case: LlmCase, resource: str) -> None:
    case = llm_case
    claim = await case.claim()
    async with case.database.sessions.begin() as session:
        if resource == "identity":
            await session.execute(update(Identity).where(Identity.uid == case.actor.id).values(enabled=False))
        else:
            await session.execute(update(AgentAsset).where(AgentAsset.uid == (case.model_id if resource == "model" else case.skill_id)).values(enabled=False))
    transport = ScriptedTransport([])
    with pytest.raises(EvaluationError) as failure:
        await case.runner(transport).evaluate(PolicyCompiler().compile_snapshot(claim.bundle), claim.inputs, claim.context, DbSnapshotStore(case.database, claim))
    assert failure.value.code in {"ASSET_DISABLED", "IDENTITY_REVOKED"}
    assert transport.calls == []


async def test_database_execute_uses_actual_account_for_new_table_dml_ddl(llm_case: LlmCase, account_source) -> None:
    """随机外部源的写账号执行新表DDL/DML；没有平台表列白名单或预登记。"""
    from agent_platform.modules.connections.execution_models import DatabaseExecutionReceipt
    from agent_platform.modules.connections.schemas import CreateConnectionCommand, CredentialInput
    from agent_platform.modules.connections.service import ConnectionService

    case = llm_case
    source, writer, _ = account_source
    async with case.database.sessions() as session:
        connection = await ConnectionService(session, case.settings).create(CreateConnectionCommand(name="LLM账号源", kind=source.kind, config=source.config,
            credential=CredentialInput(username=writer.username, password=writer.password)), case.actor)
    identifier = connection["id"]
    config = case.bundle["graph"]["nodes"][0]["config"]["llm"]
    config["tools"] = {"builtin": ["database.execute"], "database_connections": [{"binding_protocol_version": 1, "access_mode": "database_account", "connection_id": identifier, "revision": 1}]}
    statements = ["CREATE TABLE llm_created (id INT PRIMARY KEY, amount INT)", "INSERT INTO llm_created VALUES (1,27)", "SELECT * FROM llm_created", "DROP TABLE llm_created"]
    responses = [ModelResponse(tool_calls=[ModelToolCall(id=f"sql-{index}", name="database_execute", arguments=canonical_json({"connection_id": identifier, "sql": sql}))], total_tokens=10) for index, sql in enumerate(statements)]
    transport = ScriptedTransport([*responses, ModelResponse(content="SQL已确认", total_tokens=10)])
    claim = await case.claim()
    result = await case.runner(transport).evaluate(PolicyCompiler().compile_snapshot(claim.bundle), claim.inputs, claim.context, DbSnapshotStore(case.database, claim))
    steps = result.trace[0]["llm_evidence"]["steps"]
    assert steps[5]["output"]["rows"] == [{"id": 1, "amount": 27}]
    assert result.result == {"text": "SQL已确认"}
    directory = transport.calls[0]["tools"][0]["function"]["parameters"]
    assert directory["properties"]["connection_id"]["enum"] == [identifier]
    async with case.database.sessions() as session:
        receipts = (await session.scalars(select(DatabaseExecutionReceipt).where(DatabaseExecutionReceipt.run_id == claim.internal_id))).all()
        assert len(receipts) == 4
        assert all(receipt.status == "COMPLETED" for receipt in receipts)


async def test_unknown_usage_and_actual_over_budget_never_succeed_on_recovery(llm_case: LlmCase) -> None:
    from agent_platform.modules.policies.llm.access import PolicyNodeAccess
    from agent_platform.modules.runs.llm_journal import DbLlmJournal

    case = llm_case
    case.bundle["graph"]["nodes"][0]["config"]["llm"].update({"max_output_tokens": 1, "max_tokens": 5000})
    claim = await case.claim()
    journal = DbLlmJournal(case.database, claim, PolicyNodeAccess(case.database, case.settings, claim, "analysis"), "llm:usage:")
    await journal.start()
    first = await journal.reserve("model", 0, {"request": 0}, tokens=1000)
    await journal.complete(first, {"total_tokens": None})
    second = await journal.reserve("model", 1, {"request": 1}, tokens=1000)
    with pytest.raises(DomainError) as failure:
        await journal.complete(second, {"total_tokens": 4500})
    assert failure.value.code == "LLM_BUDGET_EXCEEDED"
    for operation in (journal.reserve("model", 1, {"request": 1}), journal.manifest()):
        with pytest.raises(DomainError) as failure:
            await operation
        assert failure.value.code == "LLM_BUDGET_EXCEEDED"


@pytest.mark.parametrize("skip_model", [False, True])
async def test_real_zen_branch_skips_llm_and_json_drives_next_expression(llm_case: LlmCase, skip_model: bool) -> None:
    case = llm_case
    llm = case.bundle["graph"]["nodes"][0]
    llm["config"]["llm"]["output_mode"] = "json_schema"
    llm["config"]["output_schema"] = {"type": "object", "properties": {"score": {"type": "integer"}}, "required": ["score"]}
    case.bundle["graph"] = {"control_flow_version": 1, "nodes": [
        {"id": "gate", "kind": "branch", "config": {"branch": {"cases": [{"id": "skip", "label": "跳过", "condition": "true" if skip_model else "false"}], "default_case": {"id": "call", "label": "调用"}}}},
        {"id": "skip", "kind": "aggregate", "config": {"expressions": {"decision": '"SKIPPED"'}}}, llm,
        {"id": "rule", "kind": "aggregate", "bindings": {"score": "nodes.analysis.score"}, "config": {"expressions": {"decision": 'score > 5 ? "REVIEW" : "PASS"'}}},
        {"id": "join", "kind": "merge", "config": {"merge": {"branch_ref": "gate", "cases": [{"case_id": "skip", "bindings": {"decision": "nodes.skip.decision"}}, {"case_id": "call", "bindings": {"decision": "nodes.rule.decision"}}]}}},
        {"id": "result", "kind": "output", "bindings": {"decision": "nodes.join.decision"}}],
        "edges": [{"source": "gate", "source_case": "skip", "target": "skip"}, {"source": "gate", "source_case": "call", "target": "analysis"}, {"source": "skip", "target": "join"}, {"source": "rule", "target": "join"}]}
    claim = await case.claim()
    transport = ScriptedTransport([] if skip_model else [ModelResponse(content='{"score":7}')])
    result = await case.runner(transport).evaluate(PolicyCompiler().compile_snapshot(claim.bundle), claim.inputs, claim.context, DbSnapshotStore(case.database, claim))
    assert result.result == {"decision": "SKIPPED" if skip_model else "REVIEW"}
    assert len(transport.calls) == (0 if skip_model else 1)
    if skip_model:
        async with case.database.sessions() as session:
            assert (await session.scalars(select(RunSnapshot).where(RunSnapshot.run_id == claim.internal_id))).all() == []


async def test_node_timeout_includes_waiting_and_never_resets(llm_case: LlmCase, monkeypatch) -> None:
    import asyncio

    case = llm_case
    case.bundle["graph"]["nodes"][0]["config"]["llm"]["timeout_seconds"] = 1
    claim = await case.claim()
    transport = ScriptedTransport([])

    async def delayed(payload, **kwargs):
        transport.calls.append(payload)
        await asyncio.sleep(5)

    monkeypatch.setattr(transport, "complete", delayed)
    plan = PolicyCompiler().compile_snapshot(claim.bundle)
    for _ in range(2):
        with pytest.raises(EvaluationError) as failure:
            await case.runner(transport).evaluate(plan, claim.inputs, claim.context, DbSnapshotStore(case.database, claim))
        assert failure.value.code == "DEADLINE_EXCEEDED"
    assert len(transport.calls) == 1


@pytest.mark.parametrize("case_kind", ["direct", "ancestor", "depth", "budget", "allowed"])
async def test_child_policy_cycle_budget_and_deadline_are_authoritative(llm_case: LlmCase, case_kind: str) -> None:
    from datetime import UTC, datetime, timedelta

    from agent_platform.modules.changes.schemas import CreatePolicyCommand
    from agent_platform.modules.changes.service import RuleService
    from agent_platform.modules.policies.llm.access import PolicyNodeAccess
    from agent_platform.modules.runs.llm_journal import DbLlmJournal
    case = llm_case
    async with case.database.sessions() as session:
        rules = RuleService(session, case.settings)
        policies = [await rules.create_policy(CreatePolicyCommand(name="子链策略", scenario=new_id()), case.actor) for _ in range(5)]
    claim = await case.claim(policy_uid=policies[1].uid)
    runs = RunService(case.database, case.settings)
    if case_kind == "ancestor":
        root = await runs.submit_generic(GenericRunCommand(kind="SIMULATION", request_id=new_id(), business_id="root", scenario="root", policy_id=policies[0].uid, snapshot=case.bundle, payload={"message": "root"}), case.actor)
        async with case.database.sessions.begin() as session:
            # Parentage is a normalized Run.source_run_id relation.  The old
            # receipt JSON link was intentionally removed because it required
            # an unindexed full-table scan and could be forged by tool output.
            await session.execute(
                update(Run).where(Run.uid == claim.run_id).values(source_run_id=root.id)
            )
    if case_kind == "depth":
        child = await runs.get(claim.run_id, case.actor)
        for policy in (policies[0], policies[2], policies[3]):
            ancestor = await runs.submit_generic(GenericRunCommand(kind="SIMULATION", request_id=new_id(), business_id="ancestor", scenario="ancestor", policy_id=policy.uid, snapshot=case.bundle, payload={"message": "ancestor"}), case.actor)
            async with case.database.sessions.begin() as session:
                await session.execute(
                    update(Run).where(Run.uid == child.uid).values(source_run_id=ancestor.id)
                )
            child = ancestor
    access = PolicyNodeAccess(case.database, case.settings, claim, "analysis")
    access.journal_prefix = "llm:child-test:"
    access.node_deadline = datetime.now(UTC) + timedelta(seconds=5)
    journal = DbLlmJournal(case.database, claim, access, access.journal_prefix)
    await journal.start()
    if case_kind == "budget":
        await journal.reserve("model", 0, {"request": 0}, tokens=1)
    target = policies[1] if case_kind == "direct" else policies[0] if case_kind == "ancestor" else policies[4] if case_kind == "depth" else policies[2]
    child_bundle = case.bundle if case_kind == "budget" else {"schema_version": 2, "graph": {"nodes": [{"id": "out", "kind": "output"}], "edges": []}}
    command = GenericRunCommand(kind="SIMULATION", request_id=new_id(), business_id="child", scenario="child", policy_id=target.uid, snapshot=child_bundle, payload={})
    if case_kind == "allowed":
        async with case.database.sessions.begin() as session:
            child = await runs.accept_generic(session, command, case.actor)
            await access.child_accepted(session, claim, child)
            assert child.deadline <= access.node_deadline
    else:
        with pytest.raises(DomainError) as failure:
            async with case.database.sessions.begin() as session:
                child = await runs.accept_generic(session, command, case.actor)
                await access.child_accepted(session, claim, child)
        assert failure.value.code == ("LLM_BUDGET_EXCEEDED" if case_kind == "budget" else "LLM_CHILD_DEPTH" if case_kind == "depth" else "LLM_CHILD_CYCLE")


async def test_only_downstream_jdm_change_replays_without_new_model_call(llm_case: LlmCase) -> None:
    from copy import deepcopy

    from agent_platform.modules.policies.jdm_contract import JdmContract

    case = llm_case
    llm = case.bundle["graph"]["nodes"][0]
    llm["config"]["llm"]["output_mode"] = "json_schema"
    llm["config"]["output_schema"] = {"type": "object", "properties": {"value": {"type": "integer"}}, "required": ["value"]}
    rule = __import__("json").loads(JdmContract.EXAMPLE_JSON)
    case.bundle["rules"] = {"check.json": rule}
    case.bundle["graph"]["nodes"] = [llm, {"id": "zen", "kind": "ruleset", "bindings": {"value": "nodes.analysis.value"}, "config": {"rule_ref": "check.json"}}, {"id": "result", "kind": "output", "bindings": {"copy": "nodes.zen.copy"}}]
    case.bundle["graph"]["edges"] = [{"source": "analysis", "target": "zen"}, {"source": "zen", "target": "result"}]
    claim = await case.claim()
    store = DbSnapshotStore(case.database, claim)
    transport = ScriptedTransport([ModelResponse(content='{"value":7}')])
    first = await case.runner(transport).evaluate(PolicyCompiler().compile_snapshot(claim.bundle), claim.inputs, claim.context, store)
    assert first.result == {"copy": 7}
    candidate = deepcopy(case.bundle)
    candidate["rules"]["check.json"]["nodes"][1]["content"]["expressions"][0]["value"] = "value * 2"
    replay = await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(PolicyCompiler().compile_snapshot(candidate), claim.inputs, claim.context, store)
    assert replay.result == {"copy": 14} and len(transport.calls) == 1


async def test_same_tenant_policy_outside_selected_scope_is_denied(llm_case: LlmCase) -> None:
    from agent_platform.modules.changes.schemas import CreatePolicyCommand
    from agent_platform.modules.changes.service import RuleService

    case = llm_case
    async with case.database.sessions() as session:
        policy = await RuleService(session, case.settings).create_policy(CreatePolicyCommand(name="范围外策略", scenario=new_id()), case.actor)
    config = case.bundle["graph"]["nodes"][0]["config"]["llm"]
    config["tools"] = {"builtin": ["rules.get"]}
    config["permissions"] = {"policy_scope": "selected", "policy_ids": []}
    transport = ScriptedTransport([ModelResponse(tool_calls=[ModelToolCall(id="denied", name="rules_get", arguments=canonical_json({"policy_id": policy.uid}))])])
    claim = await case.claim()
    with pytest.raises(EvaluationError) as failure:
        await case.runner(transport).evaluate(PolicyCompiler().compile_snapshot(claim.bundle), claim.inputs, claim.context, DbSnapshotStore(case.database, claim))
    assert failure.value.origin.value == "AUTHORIZATION"
    assert len(transport.calls) == 1


async def test_candidate_patch_llm_bindings_and_reference_removal_are_governed(llm_case: LlmCase) -> None:
    from agent_platform.modules.changes.component_schemas import PatchCandidateCommand
    from agent_platform.modules.changes.components import CandidateComponentService
    from agent_platform.modules.changes.schemas import CreateChangeCommand, CreatePolicyCommand
    from agent_platform.modules.changes.service import RuleService

    case = llm_case
    async with case.database.sessions() as session:
        rules = RuleService(session, case.settings)
        policy = await rules.create_policy(CreatePolicyCommand(name="局部LLM候选", scenario=new_id()), case.actor)
        change = await rules.create(policy.uid, CreateChangeCommand(bundle=case.bundle), case.actor)
        change_id = change.uid
        components = CandidateComponentService(session, case.settings)
        with pytest.raises(DomainError) as failure:
            await components.patch(PatchCandidateCommand(change_id=change.uid, expected_revision=change.revision, actions=[{"action": "remove_model_binding", "alias": "model"}]), case.actor)
        assert failure.value.code == "COMPONENT_STILL_REFERENCED" or "REFERENCE" in failure.value.code
        await session.rollback()
    async with case.database.sessions() as session:
        components = CandidateComponentService(session, case.settings)
        result = await components.patch(PatchCandidateCommand(change_id=change_id, expected_revision=1, actions=[{"action": "upsert_model_binding", "alias": "another", "binding": case.bundle["model_bindings"]["model"]}]), case.actor)
        assert result.revision == 2


@pytest.mark.parametrize("changed", ["skill", "scope", "model"])
async def test_changed_fixed_dependency_never_reuses_source_model_evidence(llm_case: LlmCase, changed: str) -> None:
    from copy import deepcopy

    from agent_platform.shared.json import digest

    case = llm_case
    claim = await case.claim()
    transport = ScriptedTransport([ModelResponse(content="原结果")])
    store = DbSnapshotStore(case.database, claim)
    await case.runner(transport).evaluate(PolicyCompiler().compile_snapshot(claim.bundle), claim.inputs, claim.context, store)
    candidate = deepcopy(case.bundle)
    if changed == "scope":
        candidate["graph"]["nodes"][0]["config"]["llm"]["permissions"] = {"policy_scope": "selected"}
    else:
        binding = candidate["skill_bindings"]["skill"] if changed == "skill" else candidate["model_bindings"]["model"]
        if changed == "skill":
            binding["config"]["content"] += "\n新的固定说明"
        else:
            binding["config"]["base_url"] = "https://new-model.invalid/v1"
        binding["digest"] = digest(binding["config"])
    with pytest.raises(EvaluationError) as failure:
        await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(PolicyCompiler().compile_snapshot(candidate), claim.inputs, claim.context, store)
    assert failure.value.code == "SNAPSHOT_MISSING" and len(transport.calls) == 1


@pytest.mark.parametrize("budget", ["model", "tool"])
async def test_model_and_tool_call_limits_stop_before_excess_execution(llm_case: LlmCase, budget: str) -> None:
    case = llm_case
    config = case.bundle["graph"]["nodes"][0]["config"]["llm"]
    config["max_model_calls" if budget == "model" else "max_tool_calls"] = 1
    calls = [ModelToolCall(id="first", name="rules_list", arguments="{}")]
    if budget == "tool":
        calls.append(ModelToolCall(id="second", name="rules_list", arguments="{}"))
    transport = ScriptedTransport([ModelResponse(tool_calls=calls)])
    claim = await case.claim()
    with pytest.raises(EvaluationError) as failure:
        await case.runner(transport).evaluate(PolicyCompiler().compile_snapshot(claim.bundle), claim.inputs, claim.context, DbSnapshotStore(case.database, claim))
    assert failure.value.code == "LLM_BUDGET_EXCEEDED" and len(transport.calls) == 1
    async with case.database.sessions() as session:
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == claim.internal_id))).all()
        assert len(receipts) == (1 if budget == "model" else 0)


async def test_unselected_tool_is_feedback_without_business_execution(llm_case: LlmCase) -> None:
    from agent_platform.modules.policies.models import Policy

    case = llm_case
    transport = ScriptedTransport([ModelResponse(tool_calls=[ModelToolCall(id="unselected", name="rules_create_policy", arguments=canonical_json({"name": "不应创建", "scenario": new_id()}))]), ModelResponse(content="工具未授权")])
    claim = await case.claim()
    result = await case.runner(transport).evaluate(PolicyCompiler().compile_snapshot(claim.bundle), claim.inputs, claim.context, DbSnapshotStore(case.database, claim))
    assert result.trace[0]["llm_evidence"]["steps"][1]["error_code"] == "LLM_TOOL_NOT_SELECTED"
    async with case.database.sessions() as session:
        assert (await session.scalars(select(Policy).where(Policy.tenant_id == case.actor.tenant_id))).all() == []


@pytest.mark.parametrize("error_code", ["LLM_PROVIDER_REJECTED", "LLM_RESPONSE_INVALID"])
async def test_confirmed_model_failure_reuses_failed_evidence_without_resending(
    llm_case: LlmCase, error_code: str,
) -> None:
    """明确失败与结果未知分开持久化，恢复保持原错误且不发送第二次请求。"""
    case = llm_case
    transport = ScriptedTransport([DomainError(error_code, "合成模型明确失败", 502)])
    claim = await case.claim()
    plan = PolicyCompiler().compile_snapshot(claim.bundle)
    store = DbSnapshotStore(case.database, claim)
    for _ in range(2):
        with pytest.raises(EvaluationError) as failure:
            await case.runner(transport).evaluate(plan, claim.inputs, claim.context, store)
        assert failure.value.code == error_code
        evidence = failure.value.trace[0]["llm_evidence"]
        assert evidence["model_calls"] == 1 and evidence["total_tokens"] is None
        assert evidence["steps"][0]["status"] == "failed"
    assert len(transport.calls) == 1
    async with case.database.sessions() as session:
        completed = (await session.scalars(select(RunSnapshot).where(
            RunSnapshot.run_id == claim.internal_id,
            RunSnapshot.snapshot_key.endswith(":model:0:done"),
        ))).all()
        assert len(completed) == 1
        assert completed[0].payload["status"] == "failed"
        assert completed[0].payload["error_code"] == error_code
        assert completed[0].payload["total_tokens"] is None
