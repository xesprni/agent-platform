"""Kafka 输入薄适配：先持久原文，接受/拒绝事实提交后才允许推进 offset。"""

from dataclasses import dataclass

from sqlalchemy import select

from agent_platform.adapters.kafka.config import KafkaSettings
from agent_platform.adapters.kafka.identity import BridgeIdentity
from agent_platform.adapters.kafka.models import InboxStatus
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.messages.contracts import InputRecord as InputRecord
from agent_platform.modules.messages.contracts import MessageSource
from agent_platform.modules.messages.service import KafkaMessageService
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class InputReceipt:
    """仅终态接收回执允许 consumer 提交对应 offset+1。"""

    status: InboxStatus
    run_id: str | None
    error_code: str | None


class KafkaInputService:
    """复用消息应用服务；服务身份每次认证，不从正文读取权限。"""

    RETRYABLE_CODES = KafkaMessageService.RETRYABLE_CODES

    def __init__(self, database: Database, settings: Settings, kafka: KafkaSettings) -> None:
        self.kafka = kafka
        self.identity = BridgeIdentity(database, settings, kafka)
        self.messages = KafkaMessageService(database, settings)

    async def accept(self, record: InputRecord) -> InputReceipt:
        """暂时错误已落表但不确认 offset；再次读取同源坐标继续处理。"""
        actor = await self.identity.actor(Permission.EXECUTE)
        if record.topic != self.kafka.input_topic:
            raise DomainError("KAFKA_TOPIC_FORBIDDEN", "消息不属于配置输入 topic", 403)
        message_id = await self.messages.receive(
            record,
            MessageSource(
                source_id=self.kafka.source_id,
                allowed_scenarios=tuple(self.kafka.allowed_scenarios),
                message_max_bytes=self.kafka.message_max_bytes,
                storage_max_bytes=self.kafka.message_storage_max_bytes,
            ),
            actor,
        )
        row = await self.messages.process(message_id, actor)
        if row.status not in self.messages.TERMINAL_RECEIPTS:
            raise DomainError(
                row.error_code or "SOURCE_UNAVAILABLE", "消息已保存，等待恢复提交", 503
            )
        async with self.messages.database.sessions() as session:
            run_uid = (
                await session.scalar(
                    select(Run.uid).where(Run.id == row.run_id, Run.tenant_id == actor.tenant_id)
                )
                if row.run_id is not None
                else None
            )
        return InputReceipt(
            status=InboxStatus(row.status), run_id=run_uid, error_code=row.error_code
        )
