"""消息人工恢复用例；操作回执、来源关联和新运行在同一短事务中提交。"""

from sqlalchemy import exists, or_, select

from agent_platform.adapters.kafka.models import InboxStatus, KafkaMessageOperation
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.messages.contracts import MessageAction, MessageLimits, OperationStatus
from agent_platform.modules.messages.projections import operation_views
from agent_platform.modules.messages.schemas import (
    MessageOperationCommand,
    MessageOperationResponse,
    MessageReplayCommand,
    MessageReprocessCommand,
    VersionMode,
)
from agent_platform.modules.messages.service import KafkaMessageService
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.replay import ReplayCommand, ReplayService
from agent_platform.modules.runs.schemas import ReprocessRunCommand, RunOrigin, RunSourceKind
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


class MessageOperations:
    """锁定消息串行化人工确认；同键失败也返回原回执，不暗中重做写操作。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.messages = KafkaMessageService(database, settings)
        self.replays = ReplayService(database, settings)

    async def execute(
        self,
        message_id: str,
        command: MessageOperationCommand | MessageReprocessCommand | MessageReplayCommand,
        actor: Actor,
        *,
        action: MessageAction,
        route_id: str | None = None,
    ) -> MessageOperationResponse:
        """接受恢复操作并返回持久回执；业务失败记录安全错误，数据库错误整笔回滚。"""
        actor.require(Permission.READ)
        actor.require(Permission.EXECUTE)
        actor.require(Permission.DATA_READ)
        # 未填写新可选字段时保留旧确认会话的摘要，重读持久回执不产生新操作。
        omitted = (
            {"business_id"}
            if isinstance(command, (MessageReprocessCommand, MessageReplayCommand))
            and command.business_id is None
            else set()
        )
        command_digest = digest(
            {
                "action": action,
                "command": command.model_dump(mode="json", exclude=omitted),
                **({"route_id": route_id} if route_id is not None else {}),
            }
        )
        async with self.database.sessions.begin() as session:
            row = await self.messages.lock(session, message_id, actor)
            from agent_platform.modules.kafka_triggers.routes import KafkaRouteService

            route_service = KafkaRouteService(self.database, self.messages.settings)
            if row.subscription_id is not None and route_id is None:
                raise DomainError("MESSAGE_ROUTE_REQUIRED", "请选择要恢复的策略记录", 409)
            if row.subscription_id is None and route_id is not None:
                raise DomainError("MESSAGE_ROUTE_NOT_FOUND", "历史消息没有该策略分支", 404)
            route = (
                await route_service.lock(session, row.id, route_id, actor)
                if route_id is not None
                else None
            )
            recovery = route if route is not None else row
            existing = await session.scalar(
                select(KafkaMessageOperation).where(
                    KafkaMessageOperation.message_id == row.id,
                    KafkaMessageOperation.actor_id == actor.internal_id,
                    KafkaMessageOperation.idempotency_key == command.idempotency_key,
                )
            )
            if existing:
                if existing.command_digest != command_digest:
                    raise DomainError("IDEMPOTENCY_CONFLICT", "同一操作标识已绑定其他参数", 409)
                return (await operation_views(session, [existing]))[0]
            operation = KafkaMessageOperation(
                uid=new_id(),
                tenant_id=actor.tenant_id,
                message_id=row.id,
                route_id=route.id if route else None,
                actor_id=actor.internal_id,
                idempotency_key=command.idempotency_key,
                command_digest=command_digest,
                action=action,
                status=OperationStatus.FAILED,
                source_run_id=recovery.run_id,
                version_mode=command.version_mode
                if isinstance(command, MessageReprocessCommand)
                else None,
            )
            run = None
            source = (
                await session.scalar(
                    select(Run).where(Run.id == recovery.run_id, Run.tenant_id == actor.tenant_id)
                )
                if recovery.run_id is not None
                else None
            )
            try:
                if action == MessageAction.RETRY:
                    if (
                        recovery.status == InboxStatus.REJECTED
                        and recovery.error_code != MessageLimits.SUBMIT_EXHAUSTED
                    ):
                        raise DomainError(
                            "MESSAGE_REJECTED", "该消息已永久拒绝，原文不能自动修复", 409
                        )
                    run = (
                        await route_service.process_locked(session, row, route, actor)
                        if route is not None
                        else await self.messages.process_locked(session, row, actor)
                    )
                    if run is None:
                        operation.error_code = recovery.error_code
                elif action == MessageAction.REPROCESS and isinstance(
                    command, MessageReprocessCommand
                ):
                    if recovery.run_id is None:
                        raise DomainError("MESSAGE_RUN_REQUIRED", "请先重试提交并产生首个运行", 409)
                    run = await self.messages.runs.accept_reprocessing(
                        session,
                        ReprocessRunCommand(
                            source_run_id=source.uid if source else "",
                            operation_id=operation.uid,
                            message_id=row.uid,
                            use_current_version=command.version_mode == VersionMode.CURRENT,
                            business_id=command.business_id,
                        ),
                        actor,
                    )
                elif action == MessageAction.REPLAY and isinstance(command, MessageReplayCommand):
                    source_run_uid = command.source_run_id or (source.uid if source else None)
                    if source_run_uid is None:
                        raise DomainError("MESSAGE_RUN_REQUIRED", "消息没有可回放的运行", 409)
                    linked = await session.scalar(
                        select(Run.id).where(
                            Run.uid == parse_public_uid(source_run_uid),
                            Run.tenant_id == actor.tenant_id,
                            or_(
                                Run.id == recovery.run_id,
                                exists(
                                    select(KafkaMessageOperation.id).where(
                                        KafkaMessageOperation.message_id == row.id,
                                        KafkaMessageOperation.tenant_id == actor.tenant_id,
                                        KafkaMessageOperation.run_id == Run.id,
                                        KafkaMessageOperation.route_id
                                        == (route.id if route else None),
                                    )
                                ),
                            ),
                        )
                    )
                    if linked is None:
                        raise DomainError("MESSAGE_RUN_MISMATCH", "运行不属于当前消息", 409)
                    operation.source_run_id = linked
                    run = await self.replays.accept(
                        session,
                        ReplayCommand(
                            source_run_id=source_run_uid,
                            business_id=command.business_id,
                            candidate_change_id=command.candidate_change_id,
                            idempotency_key=f"message-replay:{operation.uid}",
                        ),
                        actor,
                        origin=RunOrigin(
                            kind=RunSourceKind.KAFKA, message_id=row.uid, run_id=source_run_uid
                        ),
                    )
                else:
                    raise DomainError("INVALID_MESSAGE_ACTION", "消息操作与参数不匹配")
                if run is not None:
                    operation.run_id = run.id
                    operation.status = OperationStatus.ACCEPTED
            except DomainError as error:
                operation.error_code = error.code
            session.add(operation)
            await session.flush()
            record_audit(
                session,
                actor,
                AuditEvent(
                    action=f"kafka.message.{action.lower()}",
                    resource_id=row.uid,
                    payload={
                        "operation_id": operation.uid,
                        "run_id": run.uid if run else None,
                        "status": operation.status,
                        "error_code": operation.error_code,
                    },
                ),
            )
            return (await operation_views(session, [operation]))[0]
