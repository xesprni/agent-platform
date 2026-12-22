"""后台桥接使用自己的可撤销服务身份，不借用编辑者或消息里的身份。"""

from agent_platform.adapters.kafka.config import KafkaSettings
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.identity.service import IdentityService
from agent_platform.shared.contracts import DomainError


class BridgeIdentity:
    """每次接受/发送前重新认证，身份停用后停止推进 broker offset/结果投递。"""

    def __init__(self, database: Database, settings: Settings, kafka: KafkaSettings) -> None:
        self.database, self.settings, self.kafka = database, settings, kafka

    async def actor(self, permission: str) -> Actor:
        """认证错误直接中断桥接，不能以拒绝消息的方式自动提交偏移。"""
        if not self.kafka.enabled or self.kafka.service_token is None:
            raise DomainError("KAFKA_DISABLED", "Kafka 通道未启用", 503)
        async with self.database.sessions() as session:
            actor = await IdentityService(session, self.settings).authenticate(
                self.kafka.service_token.get_secret_value()
            )
        if actor.kind != "service":
            raise DomainError("SERVICE_IDENTITY_REQUIRED", "Kafka 必须配置独立服务身份", 403)
        actor.require(permission)
        return actor
