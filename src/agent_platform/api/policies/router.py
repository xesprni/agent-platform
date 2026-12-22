"""策略、候选和发布的薄 HTTP 适配层。"""

from typing import Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.common.schemas import PageResponse
from agent_platform.api.dependencies import (
    ActorDep,
    DatabaseDep,
    MetricsDep,
    SessionDep,
    SettingsDep,
)
from agent_platform.api.policies.kafka_inputs import router as kafka_input_router
from agent_platform.api.policies.schemas import (
    ChangeResponse,
    PolicyResponse,
    PublicationResponse,
    VersionResponse,
)
from agent_platform.modules.changes.directory import (
    ChangeDirectoryQuery,
    PolicyDirectoryReader,
    PolicyVersionDirectoryQuery,
)
from agent_platform.modules.changes.history import (
    ReviewHistoryQuery,
    ReviewHistoryResponse,
    ReviewHistoryService,
)
from agent_platform.modules.changes.models import ChangeStatus
from agent_platform.modules.changes.rollout import PolicyTrafficService
from agent_platform.modules.changes.schemas import (
    CheckCommand,
    CreateChangeCommand,
    CreatePolicyCommand,
    DeletePolicyCommand,
    PublishCommand,
    RejectCommand,
    RestorePolicyCommand,
    RevisionCommand,
    RollbackCommand,
    SaveChangeCommand,
    SimulationCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.business_domain import (
    SetWorkflowDomainCommand,
    WorkflowBusinessDomain,
)
from agent_platform.modules.policies.management import (
    WorkflowManagement,
    WorkflowOperation,
    WorkflowStateCommand,
)
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.ruleset_preview import (
    RuleSetPreviewCommand,
    RuleSetPreviewResponse,
    preview_context,
    preview_ruleset,
)
from agent_platform.modules.policies.traffic import (
    RolloutOverview,
    StartRolloutCommand,
    UpdateRolloutCommand,
)
from agent_platform.modules.workflows.composition import WorkflowCompositionReader, WorkflowEntries

router = APIRouter(prefix="/admin/riskcenter", tags=["策略与审核"])


@router.get("/policies/{policy_id}/entrypoints", response_model=WorkflowEntries)
async def workflow_entrypoints(
    policy_id: str, actor: ActorDep, session: SessionDep
) -> WorkflowEntries:
    """流程画布读取当前绑定入口，管理操作仍走原触发器接口。"""
    return await WorkflowCompositionReader(session).entries(policy_id, actor)


@router.get("/changes/{change_id}/history", response_model=ReviewHistoryResponse)
async def review_history(
    change_id: str,
    actor: ActorDep,
    session: SessionDep,
    limit: Limit = 30,
    offset: Offset = 0,
) -> ReviewHistoryResponse:
    """查询人工审核记录及精确内容绑定，不根据当前状态伪造历史批准。"""
    return await ReviewHistoryService(session).list(
        ReviewHistoryQuery(change_id=change_id, offset=offset, limit=limit), actor
    )


@router.get("/policies", response_model=PageResponse[PolicyResponse])
async def policies(
    actor: ActorDep,
    session: SessionDep,
    limit: Limit = 30,
    offset: Offset = 0,
    include_deleted: bool = False,
    name: Annotated[str | None, Query(max_length=160)] = None,
    business: Annotated[str | None, Query(max_length=120)] = None,
    business_domain: WorkflowBusinessDomain | None = None,
) -> dict[str, object]:
    """分页只扫描本租户策略。"""
    actor.require(Permission.READ)
    conditions = [Policy.tenant_id == actor.tenant_id]
    if not include_deleted:
        conditions.append(Policy.deleted_at.is_(None))
    if name and name.strip():
        conditions.append(Policy.name.contains(name.strip(), autoescape=True))
    if business_domain is not None:
        conditions.append(Policy.business_domain == business_domain.value)
    if business and business.strip():
        conditions.append(Policy.scenario.contains(business.strip(), autoescape=True))
    rows = (
        await session.scalars(
            select(Policy)
            .where(*conditions)
            .order_by(Policy.created_at.desc(), Policy.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    total = await session.scalar(select(func.count()).select_from(Policy).where(*conditions))
    return {"items": [PolicyResponse.from_policy(row) for row in rows], "total": total}


@router.post("/policies", response_model=PolicyResponse, status_code=201)
async def create_policy(
    command: CreatePolicyCommand, actor: ActorDep, session: SessionDep, settings: SettingsDep
) -> PolicyResponse:
    """创建独立场景。"""
    return PolicyResponse.from_policy(
        await RuleService(session, settings).create_policy(command, actor)
    )


@router.get("/policies/{policy_id}", response_model=PolicyResponse)
async def policy(
    policy_id: str, actor: ActorDep, session: SessionDep, settings: SettingsDep
) -> PolicyResponse:
    """读取策略详情。"""
    return PolicyResponse.from_policy(
        await RuleService(session, settings).get_policy(policy_id, actor)
    )


@router.delete("/policies/{policy_id}", response_model=PolicyResponse)
async def delete_policy(
    policy_id: str,
    command: DeletePolicyCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> PolicyResponse:
    """确认删除目录入口，历史版本及运行仍保留。"""
    return PolicyResponse.from_policy(
        await RuleService(session, settings).delete_policy(policy_id, command, actor)
    )


@router.post("/policies/{policy_id}/restore", response_model=PolicyResponse)
async def restore_policy(
    policy_id: str,
    command: RestorePolicyCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> PolicyResponse:
    """恢复软删策略入口，历史版本和运行事实保持不变。"""
    return PolicyResponse.from_policy(
        await RuleService(session, settings).restore_policy(policy_id, command, actor)
    )


@router.patch("/policies/{policy_id}/business-domain", response_model=PolicyResponse)
async def set_workflow_domain(
    policy_id: str, command: SetWorkflowDomainCommand, actor: ActorDep,
    session: SessionDep, settings: SettingsDep,
) -> PolicyResponse:
    """为 Workflow 分配或调整业务域，已有执行场景与版本继续有效。"""
    return PolicyResponse.from_policy(
        await WorkflowManagement(session, settings).set_domain(policy_id, command, actor)
    )


@router.patch("/policies/{policy_id}/state", response_model=PolicyResponse)
async def set_workflow_state(policy_id: str, command: WorkflowStateCommand,
                             actor: ActorDep, session: SessionDep, settings: SettingsDep) -> PolicyResponse:
    """暂停或恢复当前已发布版本；与新运行接受共用父流程行锁。"""
    return PolicyResponse.from_policy(await WorkflowManagement(session, settings).set_state(policy_id, command, actor))


@router.get("/policies/{policy_id}/operations", response_model=PageResponse[WorkflowOperation])
async def workflow_operations(policy_id: str, actor: ActorDep, session: SessionDep,
                              settings: SettingsDep, limit: Limit = 30, offset: Offset = 0) -> object:
    """读取此流程与候选的操作日志，不暴露配置正文或审计原始载荷。"""
    return await WorkflowManagement(session, settings).operations(policy_id, actor, limit=limit, offset=offset)


@router.get("/policies/{policy_id}/versions", response_model=PageResponse[VersionResponse])
async def versions(
    policy_id: str,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
    limit: Limit = 30,
    offset: Offset = 0,
) -> dict[str, object]:
    """列出不可变历史版本。"""
    page = await PolicyDirectoryReader(session).version_records(
        PolicyVersionDirectoryQuery(policy_id=policy_id, limit=limit, offset=offset), actor
    )
    return page.model_dump(mode="json")


@router.post("/policies/{policy_id}/rollback", response_model=PublicationResponse)
async def rollback(
    policy_id: str,
    command: RollbackCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
    metrics: MetricsDep,
) -> object:
    """回到已审核历史版本，必须 CAS 当前版本。"""
    service = RuleService(session, settings, metrics=metrics)
    row = await service.rollback(policy_id, command, actor)
    return await service.project_publication(row)


@router.post("/changes/{change_id}/rollout", response_model=PublicationResponse)
async def start_rollout(
    change_id: str,
    command: StartRolloutCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> PublicationResponse:
    """开始灰度；独立路由防止旧服务把灰度命令当作普通全量发布。"""
    rules = RuleService(session, settings)
    return await rules.project_publication(await rules.start_rollout(change_id, command, actor))


@router.get("/policies/{policy_id}/rollout")
async def policy_rollout(
    policy_id: str,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> RolloutOverview | None:
    """读取本租户最近一轮灰度及其受理统计，尚无记录时返回 null。"""
    policy = await RuleService(session, settings).get_policy(policy_id, actor)
    return await PolicyTrafficService(session).overview(policy)


@router.post("/policies/{policy_id}/rollout", response_model=PublicationResponse)
async def update_rollout(
    policy_id: str,
    command: UpdateRolloutCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> PublicationResponse:
    """按当前灰度修订调整、停止或晋级，只影响后续新受理。"""
    rules = RuleService(session, settings)
    return await rules.project_publication(await rules.update_rollout(policy_id, command, actor))


@router.get("/changes", response_model=PageResponse[ChangeResponse])
async def changes(
    actor: ActorDep,
    session: SessionDep,
    policy_id: str | None = None,
    status: ChangeStatus | None = None,
    limit: Limit = 30,
    offset: Offset = 0,
) -> dict[str, object]:
    """分页候选，可按策略过滤。"""
    page = await PolicyDirectoryReader(session).draft_records(
        ChangeDirectoryQuery(policy_id=policy_id or None, status=status, limit=limit, offset=offset), actor
    )
    return page.model_dump(mode="json")


@router.post("/policies/{policy_id}/changes", response_model=ChangeResponse, status_code=201)
async def create_change(
    policy_id: str,
    command: CreateChangeCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> ChangeResponse:
    """从当前基线创建草稿。"""
    service = RuleService(session, settings)
    row = await service.create(policy_id, command, actor)
    return await service.project_change(row)


@router.get("/changes/{change_id}", response_model=ChangeResponse)
async def change(
    change_id: str, actor: ActorDep, session: SessionDep, settings: SettingsDep
) -> ChangeResponse:
    """读取候选与检查报告。"""
    service = RuleService(session, settings)
    row = await service.get(change_id, actor)
    return await service.project_change(row)


@router.patch("/changes/{change_id}", response_model=ChangeResponse)
async def save_change(
    change_id: str,
    command: SaveChangeCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> ChangeResponse:
    """保存会作废原检查和审批。"""
    service = RuleService(session, settings)
    row = await service.save(change_id, command, actor)
    return await service.project_change(row)


@router.post("/changes/{change_id}/check", response_model=ChangeResponse)
async def check(
    change_id: str,
    command: CheckCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> ChangeResponse:
    """真实图和规则编译，不伪造历史回放状态。"""
    service = RuleService(session, settings)
    row = await service.check(change_id, command, actor)
    return await service.project_change(row)


@router.post("/changes/{change_id}/submit-review", response_model=ChangeResponse)
async def submit_review(
    change_id: str,
    command: RevisionCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> ChangeResponse:
    """提交精确候选给人工审核。"""
    service = RuleService(session, settings)
    row = await service.submit_review(change_id, command, actor)
    return await service.project_change(row)


@router.post("/changes/{change_id}/approve", response_model=ChangeResponse)
async def approve(
    change_id: str,
    command: RevisionCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> ChangeResponse:
    """仅真实人工身份可创建批准。"""
    service = RuleService(session, settings)
    row = await service.approve(change_id, command, actor)
    return await service.project_change(row)


@router.post("/changes/{change_id}/reject", response_model=ChangeResponse)
async def reject(
    change_id: str,
    command: RejectCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> ChangeResponse:
    """仅人工拒绝；保留审核事实并将新 revision 退回待编辑草稿。"""
    service = RuleService(session, settings)
    row = await service.reject(change_id, command, actor)
    return await service.project_change(row)


@router.post("/changes/{change_id}/publish", response_model=PublicationResponse)
async def publish(
    change_id: str,
    command: PublishCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
    metrics: MetricsDep,
) -> object:
    """带幂等键发布，版本冲突不自动 rebase。"""
    service = RuleService(session, settings, metrics=metrics)
    row = await service.publish(change_id, command, actor)
    return await service.project_publication(row)


@router.get("/changes/{change_id}/diff")
async def diff(
    change_id: str, actor: ActorDep, session: SessionDep, settings: SettingsDep
) -> dict[str, object]:
    """文本差异由权威版本生成。"""
    return await RuleService(session, settings).diff(change_id, actor)


@router.post("/rulesets/preview", response_model=RuleSetPreviewResponse)
async def preview_ruleset_node(
    command: RuleSetPreviewCommand, actor: ActorDep
) -> RuleSetPreviewResponse:
    """预览未保存的纯规则节点，不建立 Workflow 运行。"""
    actor.require(Permission.EDIT)
    return await preview_ruleset(command, preview_context(actor.tenant_id, actor.id))


@router.post("/changes/{change_id}/simulate")
async def simulate(
    change_id: str,
    command: SimulationCommand,
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
    database: DatabaseDep,
) -> dict[str, object]:
    """同 Runner 执行候选，实际输入输出留存为 SIMULATION 运行。"""
    from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget

    service = RuleService(session, settings)
    candidate = await service.get(change_id, actor)
    service.assert_revision(candidate, command.expected_revision)
    target = SimulationTarget(
        id=candidate.uid,
        policy_id=(await service.get_policy_by_id(candidate.policy_id, actor)).uid,
        bundle=candidate.bundle,
        revision=candidate.revision,
    )
    await session.rollback()
    return await SimulationService(
        database,
        settings,
        request.app.state.policy_runner,
        metrics=request.app.state.runtime.metrics,
    ).evaluate(target, command.inputs, actor, business_id=command.business_id)



router.include_router(kafka_input_router)
