"""HTTP/WebSocket实例管理入口；秘密和业务执行由应用接入协议处理。"""
from fastapi import APIRouter

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import ActorDep, SessionDep
from agent_platform.modules.workflow_triggers.schemas import (
    CreateWorkflowTrigger,
    TriggerKind,
    UpdateWorkflowTrigger,
    WorkflowTriggerPage,
    WorkflowTriggerView,
)
from agent_platform.modules.workflow_triggers.service import WorkflowTriggerService

router = APIRouter(prefix="/admin/riskcenter/workflow-triggers", tags=["Workflow触发器"])


@router.get("", response_model=WorkflowTriggerPage)
async def directory(kind: TriggerKind, actor: ActorDep, session: SessionDep, limit: Limit = 30, offset: Offset = 0) -> WorkflowTriggerPage:
    """每个类别只显示本租户的实例。"""
    return await WorkflowTriggerService(session).page(actor, kind, limit=limit, offset=offset)


@router.post("", response_model=WorkflowTriggerView, status_code=201)
async def create(command: CreateWorkflowTrigger, actor: ActorDep, session: SessionDep) -> WorkflowTriggerView:
    """单一Workflow和接入应用在创建时固定。"""
    return await WorkflowTriggerService(session).create(command, actor)


@router.get("/{uid}", response_model=WorkflowTriggerView)
async def detail(uid: str, actor: ActorDep, session: SessionDep) -> WorkflowTriggerView:
    """查看实例资料和入站地址，不返回任何应用秘密。"""
    return await WorkflowTriggerService(session).detail(uid, actor)


@router.patch("/{uid}", response_model=WorkflowTriggerView)
async def update(uid: str, command: UpdateWorkflowTrigger, actor: ActorDep, session: SessionDep) -> WorkflowTriggerView:
    """修改说明或暂停/恢复；修订冲突返回409。"""
    return await WorkflowTriggerService(session).update(uid, command, actor)


@router.get("/{uid}/runs")
async def history(uid: str, actor: ActorDep, session: SessionDep, limit: Limit = 30, offset: Offset = 0) -> dict[str, object]:
    """触发历史中的运行仍沿用原运行详情与逐节点追踪入口。"""
    return await WorkflowTriggerService(session).history(uid, actor, limit=limit, offset=offset)
