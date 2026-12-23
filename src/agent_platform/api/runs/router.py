"""评估与运行查询入口，结果与取数证据使用不同权限。"""

from typing import Annotated, Final

from fastapi import APIRouter, Query
from sqlalchemy import and_, func, select
from sqlalchemy.orm import load_only

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.common.schemas import PageResponse
from agent_platform.api.dependencies import (
    ActorDep,
    DatabaseDep,
    MetricsDep,
    SessionDep,
    SettingsDep,
)
from agent_platform.api.runs.schemas import (
    RunAttemptResponse,
    RunGraphResponse,
    RunListItemResponse,
    RunResponse,
)
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.changes.models import Change
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.business_identity import BusinessId
from agent_platform.modules.runs.models import Run, RunAttempt, RunSnapshot
from agent_platform.modules.runs.query import (
    BusinessEvaluationQuery,
    BusinessEvaluationReader,
    BusinessEvaluationSelection,
)
from agent_platform.modules.runs.read_models import PublicRunResult, public_run_result
from agent_platform.modules.runs.schemas import EvaluationCommand, RunOrigin, RunSourceKind
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import RunKind

router = APIRouter(prefix="/admin/riskcenter", tags=["运行"])


class RunViewKinds:
    """仅策略执行类运行可公开固定图；Agent 快照不是业务 DAG。"""

    POLICY_GRAPH: Final[frozenset[str]] = frozenset({"RULE", "SIMULATION", "REPLAY"})


@router.post("/risk/evaluations", response_model=RunResponse, status_code=202)
async def evaluate(
    command: EvaluationCommand, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> PublicRunResult:
    """事务接受并固定版本，由 control 派发；不等待外部数据或模型。"""
    row = await RunService(database, settings).submit(
        command, actor, origin=RunOrigin(kind=RunSourceKind.HTTP)
    )
    return await _public_result(database, row)


@router.get("/risk/evaluations", response_model=PageResponse[RunResponse])
async def evaluations(
    query: Annotated[BusinessEvaluationQuery, Query()], actor: ActorDep, session: SessionDep
) -> dict[str, object]:
    """按业务场景和编号查询正式评估历史；仅返回公开结果，不读取敏感证据。"""
    page = await BusinessEvaluationReader(session).list(query, actor)
    return {"items": page.items, "total": page.total}


@router.get("/risk/evaluations/latest", response_model=RunResponse)
async def latest_evaluation(
    query: Annotated[BusinessEvaluationSelection, Query()], actor: ActorDep, session: SessionDep
) -> PublicRunResult:
    """返回最新提交的真实状态；静态路由必须先于按运行 ID 的动态路由。"""
    return await BusinessEvaluationReader(session).latest(query, actor)


@router.get("/runs", response_model=PageResponse[RunListItemResponse])
async def runs(
    actor: ActorDep,
    session: SessionDep,
    status: str | None = None,
    kind: RunKind | None = None,
    policy_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
    business_id: BusinessId | None = None,
    limit: Limit = 30,
    offset: Offset = 0,
) -> dict[str, object]:
    """可见运行按类型、状态与策略交集分页；列表和总数使用同一身份及筛选条件。"""
    actor.require(Permission.READ)
    conditions = [RunService.visible_condition(actor)]
    if status:
        conditions.append(Run.status == status)
    if kind is not None:
        conditions.append(Run.kind == kind.value)
    if policy_id is not None:
        conditions.append(Run.policy_id == select(Policy.id).where(Policy.uid == parse_public_uid(policy_id), Policy.tenant_id == actor.tenant_id).scalar_subquery())
    if business_id is not None:
        conditions.append(Run.business_id == business_id)
    rows = (
        await session.execute(
            select(Run, Policy.name, Policy.uid)
            .options(load_only(
                Run.uid, Run.request_id, Run.business_id, Run.request_trace_id, Run.scenario,
                Run.kind, Run.mode, Run.policy_version, Run.rollout_decision, Run.bundle_digest,
                Run.status, Run.attempt, Run.result, Run.fallback_result, Run.error,
                Run.created_at, Run.completed_at, Run.deadline,
            ))
            .outerjoin(Policy, and_(Policy.id == Run.policy_id, Policy.tenant_id == Run.tenant_id))
            .where(*conditions)
            .order_by(Run.created_at.desc(), Run.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    total = await session.scalar(select(func.count()).select_from(Run).where(*conditions))
    return {
        "items": [
            RunListItemResponse(**public_run_result(run, policy_uid).model_dump(), policy_name=name)
            for run, name, policy_uid in rows
        ],
        "total": total,
    }


@router.get("/runs/{run_id}", response_model=RunResponse)
@router.get("/risk/evaluations/{run_id}", response_model=RunResponse)
async def run(run_id: str, actor: ActorDep, database: DatabaseDep, settings: SettingsDep) -> PublicRunResult:
    """只返回公开运行结果。"""
    row = await RunService(database, settings).get(run_id, actor)
    return await _public_result(database, row)


@router.get("/runs/{run_id}/trace")
@router.get("/risk/evaluations/{run_id}/trace")
async def trace(
    run_id: str, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> dict[str, object]:
    """trace 可能包含特征值，要求独立数据读取能力。"""
    actor.require(Permission.DATA_READ)
    row = await RunService(database, settings).get(run_id, actor)
    response: dict[str, object] = {
        "run_id": row.uid, "trace": row.trace or [], "status": row.status
    }
    if row.kind == RunKind.RULE:
        recorded = {
            node["node_id"]
            for node in row.trace or []
            if isinstance(node, dict) and isinstance(node.get("node_id"), str)
        }
        fixed_graph = row.bundle.get("graph")
        nodes = fixed_graph.get("nodes") if isinstance(fixed_graph, dict) else None
        response["workflow"] = {
            "input": row.inputs,
            "source_kind": row.source_kind,
            "attempt": row.attempt,
            "unrecorded_nodes": [
                node["id"]
                for node in (nodes if isinstance(nodes, list) else [])
                if isinstance(node, dict)
                and isinstance(node.get("id"), str)
                and node["id"] not in recorded
            ],
            "trace_truncated": (row.error or {}).get("trace_truncated") is True,
        }
    return response


@router.get("/runs/{run_id}/graph", response_model=RunGraphResponse)
async def graph(
    run_id: str,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> dict[str, object]:
    """只读取已接受运行的固定 graph，不追随当前策略或草稿，不返回整个 bundle。"""
    actor.require(Permission.DATA_READ)
    row = await RunService(database, settings).get(run_id, actor)
    fixed_graph = row.bundle.get("graph") if row.kind in RunViewKinds.POLICY_GRAPH else None
    async with database.sessions() as session:
        policy_uid = await session.scalar(select(Policy.uid).where(Policy.id == row.policy_id)) if row.policy_id is not None else None
        candidate_uid = await session.scalar(select(Change.uid).where(Change.id == row.candidate_change_id)) if row.candidate_change_id is not None else None
    return {
        "run_id": row.uid,
        "graph": fixed_graph if isinstance(fixed_graph, dict) else None,
        "bundle_digest": row.bundle_digest,
        "policy_id": policy_uid,
        "policy_version": row.policy_version,
        "candidate_change_id": candidate_uid,
        "candidate_revision": row.candidate_revision,
    }


@router.get("/runs/{run_id}/attempts", response_model=PageResponse[RunAttemptResponse])
async def attempts(
    run_id: str,
    actor: ActorDep,
    session: SessionDep,
    limit: Limit = 30,
    offset: Offset = 0,
) -> dict[str, object]:
    """有界读取实际领取环境与失败证据，复用 trace 的数据权限和私有运行约束。"""
    actor.require(Permission.DATA_READ)
    actor.require(Permission.READ)
    row = await session.scalar(
        select(Run).options(load_only(Run.id)).where(
            Run.uid == parse_public_uid(run_id), RunService.visible_condition(actor)
        )
    )
    if row is None:
        raise DomainError("NOT_FOUND", "运行不存在", 404)
    rows = (
        await session.scalars(
            select(RunAttempt).options(load_only(
                RunAttempt.attempt, RunAttempt.status, RunAttempt.started_at,
                RunAttempt.ended_at, RunAttempt.environment, RunAttempt.failure_evidence,
            ))
            .where(RunAttempt.run_id == row.id)
            .order_by(RunAttempt.attempt.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    total = await session.scalar(
        select(func.count()).select_from(RunAttempt).where(RunAttempt.run_id == row.id)
    )
    return {"items": rows, "total": total}


@router.get("/runs/{run_id}/snapshots")
async def snapshots(
    run_id: str,
    actor: ActorDep,
    session: SessionDep,
    limit: Limit = 30,
    offset: Offset = 0,
) -> dict[str, object]:
    """消费快照与输入仅授权人员可见；分页不跨租户。"""
    actor.require(Permission.DATA_READ)
    actor.require(Permission.READ)
    row = await session.scalar(
        select(Run).options(load_only(Run.id, Run.inputs)).where(
            Run.uid == parse_public_uid(run_id), RunService.visible_condition(actor)
        )
    )
    if row is None:
        raise DomainError("NOT_FOUND", "运行不存在", 404)
    values = (
        await session.scalars(
            select(RunSnapshot).options(load_only(RunSnapshot.snapshot_key, RunSnapshot.payload))
            .where(RunSnapshot.run_id == row.id)
            .order_by(RunSnapshot.created_at, RunSnapshot.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    total = await session.scalar(
        select(func.count()).select_from(RunSnapshot).where(RunSnapshot.run_id == row.id)
    )
    return {
        "inputs": row.inputs,
        "items": [{"key": item.snapshot_key, "payload": item.payload} for item in values],
        "total": total,
    }


@router.post("/runs/{run_id}/cancel", response_model=RunResponse)
async def cancel(
    run_id: str, actor: ActorDep, database: DatabaseDep, settings: SettingsDep, metrics: MetricsDep
) -> PublicRunResult:
    """取消立即使旧执行令牌失效。"""
    service = RunService(database, settings, metrics=metrics)
    row = await service.get(run_id, actor)
    if row.kind == "AGENT":
        raise DomainError(
            "AGENT_CANCEL_REQUIRED", "请使用 Agent 专用取消接口以同步会话写入者状态", 409
        )
    return await _public_result(database, await service.cancel(run_id, actor))


async def _public_result(database: DatabaseDep, row: Run) -> PublicRunResult:
    """公开父资源通过单次点查投影，入口不再直接序列化 ORM 内部键。"""
    async with database.sessions() as session:
        policy_uid = await session.scalar(select(Policy.uid).where(Policy.id == row.policy_id)) if row.policy_id is not None else None
    return public_run_result(row, policy_uid)
