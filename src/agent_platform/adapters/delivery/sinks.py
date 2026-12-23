"""多协议结果适配器；只消费持久固定的载荷和租约，不查询当前策略。"""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_platform.adapters.delivery.redis_policy import validate_redis_target
from agent_platform.adapters.delivery.redis_script import REDIS_DELIVERY_SCRIPT
from agent_platform.adapters.delivery.target_model import PolicyResult
from agent_platform.adapters.pools.registry import PoolResource
from agent_platform.bootstrap.database import aware, new_id
from agent_platform.modules.deliveries.models import DeliveryErrors
from agent_platform.modules.policies.output_contracts import ResultOutput
from agent_platform.modules.policies.schemas import JsonObject, JsonValue
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json


@dataclass(frozen=True, kw_only=True)
class SinkRequest:
    """不可变投递快照；调用方限制体积和I/O总预算，目标不更换事件身份。"""

    delivery_id: str
    tenant_id: str
    event_id: str
    payload: JsonObject
    payload_digest: str
    output: ResultOutput
    redis_command: JsonObject | None
    expires_at: datetime | None
    kafka_key: str | None = None


class SinkUncertain(DomainError):
    """可能已写入且不能安全重放的事实；停止自动恢复等待人工核验。"""

    # 未知结果默认停止自动重试。具备稳定幂等键的协议可由专用子类显式
    # 开启受控重试，不能让所有传输异常都隐式变成可重放。
    auto_retry: bool = False


class SinkRetryableUnknown(SinkUncertain):
    """结果可能未知但协议保证按事件幂等，可在预算内自动重试。"""

    auto_retry = True


class ResultSink(Protocol):
    """每种外部协议实现同一发送契约，返回可安全公开的确认元信息。"""

    async def send(
        self, request: SinkRequest, resource: PoolResource | None = None
    ) -> JsonObject: ...


class KafkaResultSink:
    """Kafka至多提供至少一次结果事件，下游以event_id去重。"""

    async def send(self, request: SinkRequest, resource: PoolResource | None = None) -> JsonObject:
        """等待broker确认并返回坐标，重复事件保持原事件ID。"""
        if resource is None or resource.producer is None or request.output.topic is None:
            raise DomainError("OUTPUT_CLIENT_MISMATCH", "Kafka 输出客户端未装配")
        key: JsonValue = request.kafka_key
        if request.output.kafka is None:
            # 历史意图没有独立冻结的 key，保留原有的分区键与重发语义。
            field = "idempotency_key" if request.output.wallet_withdraw_v1_environment else "run_id"
            key = request.payload.get(field)
        if not isinstance(key, str) or not key:
            raise DomainError("OUTPUT_EVENT_INVALID", "固定 Kafka 正文缺少消息键")
        metadata = await resource.producer.send_and_wait(
            request.output.topic,
            key=key.encode(),
            value=canonical_json(request.payload).encode(),
        )
        return {"topic": metadata.topic, "partition": metadata.partition, "offset": metadata.offset}


class RedisResultSink:
    """仅独立Redis端点；Lua预留+写入+确认保护追加类操作，保留未知而非盲目重复。"""

    PROBE_SECONDS = 60

    async def send(self, request: SinkRequest, resource: PoolResource | None = None) -> JsonObject:
        """校验目标能力后原子写入固定命令，预留未知时拒绝重复追加。"""
        command = request.redis_command
        if (
            resource is None
            or resource.redis is None
            or command is None
            or request.expires_at is None
        ):
            raise DomainError("OUTPUT_CLIENT_MISMATCH", "Redis 输出缺少固定命令或客户端")
        await validate_redis_target(resource.redis, ttl_seconds=self.PROBE_SECONDS)
        marker = (
            "__ap_delivery:"
            + hashlib.sha256(f"{request.tenant_id}:{request.delivery_id}".encode()).hexdigest()
        )
        response = await resource.redis.execute_command(
            "EVAL",
            REDIS_DELIVERY_SCRIPT,
            2,
            str(command["key"]),
            marker,
            request.payload_digest,
            int(aware(request.expires_at).timestamp() * 1000),
            str(command["data_type"]),
            str(command.get("value", "")),
            str(command.get("score", "")),
            canonical_json(command.get("fields", {})),
        )
        if not isinstance(response, list) or len(response) != 2:
            raise SinkUncertain("OUTPUT_CONFIRMATION_UNKNOWN", "Redis 确认格式未知，停止自动补投")
        state = response[0].decode() if isinstance(response[0], bytes) else str(response[0])
        receipt = response[1].decode() if isinstance(response[1], bytes) else str(response[1])
        if state == "UNKNOWN":
            raise SinkUncertain("REDIS_WRITE_UNKNOWN", "Redis 存在未确认写入预留，不能自动重复追加")
        if state != "SENT":
            code = {
                "EXPIRED": "OUTPUT_EXPIRED",
                "WRONGTYPE": "REDIS_TYPE_MISMATCH",
                "CONFLICT": "OUTPUT_EVENT_CONFLICT",
            }.get(state, "REDIS_COMMAND_INVALID")
            raise DomainError(code, "Redis 拒绝固定输出，请检查类型、到期时间或事件冲突")
        return {"data_type": command["data_type"], "receipt": receipt}


class MySQLResultSink:
    """固定目标表只通过ORM读写；唯一事件冲突只有摘要相同才算幂等成功。"""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        """复用宿主应用库会话工厂，不读取连接配置或建立第二套连接池。"""
        self.sessions = sessions

    async def send(self, request: SinkRequest, resource: PoolResource | None = None) -> JsonObject:
        """同库短事务写入不可变事件；外部资源或历史连接配置拒绝重定向。"""
        if resource is not None or request.output.connection_ref is not None:
            raise DomainError(DeliveryErrors.MYSQL_LEGACY_TARGET, "旧外部 MySQL 目标不能重定向到应用库")
        predicate = (
            PolicyResult.tenant_id == request.tenant_id,
            PolicyResult.event_id == request.event_id,
        )
        async with self.sessions() as session:
            existing = await session.scalar(select(PolicyResult).where(*predicate))
            if existing is not None:
                return self._confirmed(existing, request)
            payload = request.payload
            completed = payload.get("completed_at")
            if not isinstance(completed, str):
                raise DomainError("OUTPUT_EVENT_INVALID", "结果事件缺少完成时间")
            policy_version = payload.get("policy_version")
            if policy_version is not None and (
                isinstance(policy_version, bool) or not isinstance(policy_version, int)
            ):
                raise DomainError("OUTPUT_EVENT_INVALID", "结果策略版本不是整数")
            policy_id = payload.get("policy_id")
            if policy_id is not None and not isinstance(policy_id, str):
                raise DomainError("OUTPUT_EVENT_INVALID", "结果策略标识不是字符串")
            row = PolicyResult(
                uid=new_id(),
                tenant_id=request.tenant_id,
                event_id=request.event_id,
                run_id=str(payload["run_id"]),
                policy_id=policy_id,
                policy_version=policy_version,
                request_id=str(payload["request_id"]),
                execution_status=str(payload["execution_status"]),
                payload=payload,
                payload_digest=request.payload_digest,
                completed_at=datetime.fromisoformat(completed).replace(tzinfo=None),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                existing = await session.scalar(select(PolicyResult).where(*predicate))
                if existing is None:
                    raise
                return self._confirmed(existing, request)
            return {"event_id": row.event_id, "result_id": row.uid}

    @staticmethod
    def _confirmed(row: PolicyResult, request: SinkRequest) -> JsonObject:
        if row.payload_digest != request.payload_digest:
            raise DomainError("OUTPUT_EVENT_CONFLICT", "目标已有相同事件标识但不同内容")
        return {"event_id": row.event_id, "result_id": row.uid}


class ResultSinkRegistry:
    """封闭类型注册，添加新协议需要明确实现而非任意命令执行。"""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        from agent_platform.adapters.delivery.web_sinks import HttpCallbackSink, WebSocketPushSink

        self._sinks: dict[str, ResultSink] = {
            "http": HttpCallbackSink(),
            "websocket": WebSocketPushSink(),
            "kafka": KafkaResultSink(),
            "redis": RedisResultSink(),
            "mysql": MySQLResultSink(sessions),
        }

    def get(self, kind: str) -> ResultSink:
        """只解析已注册协议，未知类型在任何外部调用前拒绝。"""
        if kind not in self._sinks:
            raise DomainError("OUTPUT_KIND_UNSUPPORTED", "不支持的结果输出类型")
        return self._sinks[kind]
