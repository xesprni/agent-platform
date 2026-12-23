"""独立有界投递 worker，在平台事务外发送并用同一租约记录观察结果。"""

import asyncio
import logging
from collections.abc import Awaitable
from typing import Final

from aiokafka.errors import KafkaError, MessageSizeTooLargeError, RecordListTooLargeError
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from redis.exceptions import AuthenticationError, ResponseError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy.exc import DBAPIError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from agent_platform.adapters.delivery.sinks import ResultSinkRegistry, SinkUncertain
from agent_platform.adapters.pools.registry import PoolRegistry
from agent_platform.modules.deliveries.service import (
    ClaimStatus,
    DeliveryClaim,
    DeliveryDefaults,
    DeliveryOutcome,
    DeliveryService,
)
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError

logger = logging.getLogger(__name__)


class DeliveryWorkerSettings(BaseSettings):
    """进程的批次、轮询间隔和平台回执保存重试预算，时间均以秒计。"""

    model_config = SettingsConfigDict(env_prefix="AGENT_PLATFORM_DELIVERY_", env_file=".env", extra="ignore")
    concurrency: int = Field(default=16, ge=1, le=64)
    batch_size: int = Field(default=50, ge=1, le=500)
    tick_seconds: float = Field(default=1, ge=0.1, le=60)
    confirmation_attempts: int = Field(default=3, ge=1, le=5)
    confirmation_backoff_seconds: float = Field(default=0.05, ge=0, le=1)


class MySQLOutputErrors:
    """驱动标准错误码用于区分确定拒绝、已回滚事务和可能已提交的断连。"""

    REJECTED: Final = frozenset({1044, 1045, 1054, 1142, 1146})
    ROLLED_BACK: Final = frozenset({1205, 1213})
    CONNECTION_LOST: Final = frozenset({2002, 2003, 2006, 2013})

    @staticmethod
    def code(error: DBAPIError) -> int | None:
        """获取 MySQL 驱动错误号，不记录 SQL 或异常参数。"""
        code = error.orig.args[0] if error.orig is not None and error.orig.args else None
        return code if isinstance(code, int) else None


class DeliveryWorker:
    """每次领取一个目标，外发与记录回执各自遵守独立的错误和超时约束。"""

    def __init__(
        self,
        service: DeliveryService,
        pools: PoolRegistry,
        sinks: ResultSinkRegistry | None = None,
        *,
        settings: DeliveryWorkerSettings | None = None,
    ) -> None:
        self.service, self.pools = service, pools
        self.sinks = sinks or ResultSinkRegistry(service.database.sessions)
        self.settings = settings or DeliveryWorkerSettings()

    async def once(self) -> bool:
        """处理一个已领取目标。保存失败向宿主传播，保留数据库的权威租约状态。"""
        claim = await self.service.claim(distinguish=True)
        if claim is None or claim is ClaimStatus.EMPTY:
            return False
        if claim is ClaimStatus.SKIPPED:
            return True
        receipt: JsonObject | None = None
        try:
            async with asyncio.timeout(claim.request.output.timeout_seconds):
                sink = self.sinks.get(claim.request.output.kind)
                if claim.request.output.kind == "mysql":
                    receipt = await sink.send(claim.request)
                else:
                    if claim.connection is None:
                        raise DomainError("OUTPUT_CONNECTION_MISMATCH", "外部输出缺少固定连接")
                    async with self.pools.lease(claim.connection, claim.context) as resource:
                        receipt = await sink.send(claim.request, resource)
        except asyncio.CancelledError:
            # 取消也可能发生在已取得回执后归还租约期间。
            outcome = (
                DeliveryOutcome(receipt=receipt)
                if receipt is not None
                else self._cancelled_failure(claim.request.output.kind)
            )
            await self._complete_on_shutdown(self._finish(claim, outcome))
            raise
        except Exception as error:
            if receipt is None:
                outcome = self._send_failure(error, claim.request.output.kind)
            else:
                logger.warning("result.delivery.release_failed_after_receipt")
                outcome = DeliveryOutcome(receipt=receipt)
        else:
            outcome = DeliveryOutcome(receipt=receipt)

        # 正常退出时先在有限预算内保存同一观察，避免宿主在提交中途释放数据库连接。
        confirmation = asyncio.create_task(self._finish(claim, outcome))
        try:
            await asyncio.shield(confirmation)
        except asyncio.CancelledError:
            await self._complete_on_shutdown(confirmation)
            raise
        return True

    @staticmethod
    async def _complete_on_shutdown(confirmation: Awaitable[None]) -> None:
        """退出前等待有界保存；落库故障记日志，再由调用者传播原取消信号。"""
        try:
            await confirmation
        except Exception:
            logger.error("result.delivery.confirmation_failed_during_shutdown")

    async def _finish(self, claim: DeliveryClaim, outcome: DeliveryOutcome) -> None:
        """仅重试可恢复的平台事务错误。每次 finish 另开事务并以数据库时钟验证租约。

        提交确认断线也可重交同一观察，已提交或已接管时 finish 返回 False 并终止。
        持续故障保留原状态交由租约恢复，避免构造错误的外部失败回执。
        """
        async with asyncio.timeout(DeliveryDefaults.CONFIRMATION_GRACE_SECONDS):
            for attempt in range(1, self.settings.confirmation_attempts + 1):
                try:
                    await self.service.finish(claim, outcome)
                    return
                except (DBAPIError, PoolTimeout) as error:
                    if isinstance(error, DBAPIError) and not error.connection_invalidated:
                        code = MySQLOutputErrors.code(error)
                        if (
                            code not in MySQLOutputErrors.ROLLED_BACK
                            and code not in MySQLOutputErrors.CONNECTION_LOST
                        ):
                            raise
                    if attempt == self.settings.confirmation_attempts:
                        raise
                await asyncio.sleep(self.settings.confirmation_backoff_seconds * attempt)

    @staticmethod
    def _send_failure(error: Exception, kind: str | None = None) -> DeliveryOutcome:
        """仅分类发送阶段异常，保留目标系统原有的重试与拒绝语义。"""
        if isinstance(error, SinkUncertain):
            if error.code in {"HTTP_CALLBACK_TIMEOUT", "HTTP_CALLBACK_UNKNOWN", "WEBSOCKET_TIMEOUT"}:
                return DeliveryOutcome(error_code=error.code, uncertain=True)
            return DeliveryOutcome(
                error_code=error.code,
                retryable=bool(getattr(error, "auto_retry", False)),
                uncertain=True,
                auto_retry_unknown=bool(getattr(error, "auto_retry", False)),
            )
        if isinstance(error, DomainError):
            if error.code in {"HTTP_CALLBACK_TIMEOUT", "WEBSOCKET_TIMEOUT"}:
                return DeliveryOutcome(error_code=error.code, uncertain=True)
            return DeliveryOutcome(error_code=error.code, retryable=error.status_code >= 500)
        if isinstance(error, AuthenticationError):
            return DeliveryOutcome(error_code="REDIS_AUTH_REJECTED")
        if isinstance(error, OperationalError):
            code = MySQLOutputErrors.code(error)
            if code in MySQLOutputErrors.REJECTED:
                return DeliveryOutcome(error_code="MYSQL_OUTPUT_REJECTED")
            if code in MySQLOutputErrors.ROLLED_BACK:
                return DeliveryOutcome(error_code="MYSQL_OUTPUT_TRANSACTION_RETRY", retryable=True)
            return DeliveryOutcome(
                error_code="OUTPUT_CONFIRMATION_UNKNOWN",
                retryable=True,
                uncertain=True,
                auto_retry_unknown=True,
            )
        if isinstance(error, TimeoutError):
            # HTTP/WS 超时都可能已到达远端，统一保留未知事实并交人工核验。
            if kind == "http":
                return DeliveryOutcome(
                    error_code="HTTP_CALLBACK_TIMEOUT",
                    uncertain=True,
                )
            if kind == "websocket":
                return DeliveryOutcome(error_code="WEBSOCKET_TIMEOUT", uncertain=True)
            return DeliveryOutcome(
                error_code="OUTPUT_CONFIRMATION_UNKNOWN",
                retryable=True,
                uncertain=True,
                auto_retry_unknown=kind in {"kafka", "redis", "mysql"},
            )
        if isinstance(error, (RedisTimeoutError, RedisConnectionError)):
            return DeliveryOutcome(
                error_code="OUTPUT_CONFIRMATION_UNKNOWN",
                retryable=True,
                uncertain=True,
                auto_retry_unknown=True,
            )
        if isinstance(error, ResponseError):
            # Lua 错误保留先前写入的可能性，未知追加需人工核验。
            return DeliveryOutcome(error_code="REDIS_WRITE_UNKNOWN", uncertain=True)
        if isinstance(error, (MessageSizeTooLargeError, RecordListTooLargeError)):
            # Broker明确拒绝体积超限的批次，没有写入事实，不能伪装为确认未知。
            return DeliveryOutcome(error_code="KAFKA_MESSAGE_TOO_LARGE")
        if isinstance(error, KafkaError):
            return DeliveryOutcome(
                error_code="KAFKA_DELIVERY_UNKNOWN",
                retryable=bool(error.retriable),
                uncertain=True,
                auto_retry_unknown=bool(error.retriable),
            )
        if isinstance(error, SQLAlchemyError):
            return DeliveryOutcome(error_code="MYSQL_OUTPUT_REJECTED")
        raise error

    @staticmethod
    def _cancelled_failure(kind: str | None) -> DeliveryOutcome:
        """停机取消不自动重发外部写入，保留是否已到达远端的 UNKNOWN 事实。"""
        if kind == "websocket":
            return DeliveryOutcome(error_code="WEBSOCKET_CANCELLED", uncertain=True)
        if kind == "http":
            return DeliveryOutcome(error_code="HTTP_CALLBACK_CANCELLED", uncertain=True)
        return DeliveryOutcome(error_code="DELIVERY_CANCELLED_UNKNOWN", uncertain=True)
