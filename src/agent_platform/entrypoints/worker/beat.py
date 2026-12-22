"""分布式 Celery Beat。每个副本都轮询，共用 Broker 的队列、租约和派发间隔。

Lua 在负责队列的 Redis 主节点内完成选主、续租、限频及入队。进程暂停、进程时钟
偏差或发送回执丢失都不会绕过新主的租约。Redis 异步主从切换可能回退已确认写入，
因此 tick 仍是可重复的唤醒通知，业务执行的权威幂等约束继续由 MySQL 提供。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import IntEnum
from math import ceil
from typing import Final
from uuid import uuid4

from celery import Celery
from celery.beat import Scheduler
from kombu import Connection, Producer
from kombu.exceptions import OperationalError
from kombu.transport.redis import Channel, Transport
from kombu.utils.json import dumps
from redis.exceptions import RedisError

from agent_platform.adapters.valkey_cluster import BrokerChannel
from agent_platform.entrypoints.runtime_health import BeatActivity, Role, RolePhase, RuntimeHealth

logger = logging.getLogger(__name__)


class BeatDefaults:
    """调度只发送服务端固定的周期唤醒，运行频率由 Worker 类型化配置控制。"""

    ENTRY: Final = "mysql-control-tick"
    TASK: Final = "agent_platform.tick"
    LEASE_SECONDS: Final = 15
    POLL_SECONDS: Final = 2.0
    LEASE_POLLS: Final = 3
    MILLISECONDS: Final = 1000


@dataclass(frozen=True, kw_only=True)
class TickLease:
    """进程唯一标识、从 Broker 当前时刻计算的租约和发送最短间隔，单位毫秒。"""

    owner: str
    lease_ms: int
    interval_ms: int


class TickOutcome(IntEnum):
    """单次原子操作回执，区分备用、仅续租和本轮实际入队。"""

    STANDBY = 0
    RENEWED = 1
    PUBLISHED = 2


class TickChannel(Channel):
    """仅用于 Beat 的 Redis 发送通道；Kombu 负责序列化、投递属性与优先级分桶。"""

    lease: TickLease
    outcome: TickOutcome | None = None
    # KEYS 均含传输层真实前缀。分片时这三个键与 Celery Worker 的 BRPOP 在同一槽。
    _POLL: Final = f"""
        local owner = redis.call('GET', KEYS[1])
        if owner and owner ~= ARGV[1] then return {TickOutcome.STANDBY.value} end
        redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2])
        if redis.call('EXISTS', KEYS[2]) == 0 then
            redis.call('LPUSH', KEYS[3], ARGV[4])
            redis.call('SET', KEYS[2], '1', 'PX', ARGV[3])
            return {TickOutcome.PUBLISHED.value}
        end
        return {TickOutcome.RENEWED.value}
    """

    def _put(self, queue: str, message: dict[str, object], **kwargs: object) -> None:
        """复用锁版 Kombu 的正常信封，仅将最后的 LPUSH 换为带租约的原子入队。"""
        priority = self._get_message_priority(message, reverse=False)
        physical_queue = self.global_keyprefix + self._q_for_pri(queue, priority)
        scope = self.global_keyprefix + queue + ":agent-platform:beat:"
        with self.conn_or_acquire() as client:
            result = client.eval(
                self._POLL,
                3,
                scope + "owner",
                scope + "interval",
                physical_queue,
                self.lease.owner,
                self.lease.lease_ms,
                self.lease.interval_ms,
                dumps(message),
            )
        self.outcome = TickOutcome(result)


class ClusterTickChannel(TickChannel, BrokerChannel):
    """分片 Broker 沿用普通 Worker 的槽发现、TLS、凭据和迁槽重连。"""


class TickTransport(Transport):
    """Beat 私有的单节点 Redis 发送通道。"""

    Channel = TickChannel


class ClusterTickTransport(Transport):
    """Beat 私有的分片 Valkey 发送通道。"""

    Channel = ClusterTickChannel


class TickPublisher:
    """在 Beat 进程内复用一个有界通道；断线后下次轮询重新连接并校验租约。"""

    def __init__(self, app: Celery, lease: TickLease) -> None:
        self.app = app
        self.lease = lease
        self.activity = BeatActivity(
            tick_interval_seconds=lease.interval_ms / BeatDefaults.MILLISECONDS,
            lease_seconds=lease.lease_ms / BeatDefaults.MILLISECONDS,
        )
        source: Connection = app.connection_for_write()
        channel_type = source.get_transport_cls().Channel
        if not issubclass(channel_type, Channel):
            raise ValueError("分布式 Beat 需要 Redis 或 Valkey Broker")
        transport = (
            ClusterTickTransport if issubclass(channel_type, BrokerChannel) else TickTransport
        )
        self.connection = source.clone(
            transport=transport, transport_options={**source.transport_options, "max_retries": 0}
        )
        self.channel: TickChannel | None = None

    def poll(self) -> RolePhase:
        """尝试一次受租约约束的标准 Celery 投递，失败或确认未知时由下一轮重新竞争。"""
        if self.channel is None:
            self.connection.ensure_connection(max_retries=0)
            channel = self.connection.default_channel
            if not isinstance(channel, TickChannel):
                raise TypeError("Beat 发送通道必须支持原子选举及投递")
            self.channel = channel
        channel = self.channel
        channel.lease = self.lease
        channel.outcome = None
        options = dict(self.app.conf.beat_schedule[BeatDefaults.ENTRY].get("options", {}))
        options.setdefault("priority", self.app.conf.task_default_priority)
        # send_task 始终走 Broker，避免启用 eager 调试模式时在待命 Beat 本地运行控制任务。
        options.update(producer=Producer(channel), ignore_result=True, retry=False)
        self.app.send_task(BeatDefaults.TASK, **options)
        if channel.outcome is None:
            raise RuntimeError("Beat 唤醒未进入 Redis 队列")
        if channel.outcome == TickOutcome.PUBLISHED:
            self.activity.last_published_at = datetime.now(UTC)
        return RolePhase.STANDBY if channel.outcome == TickOutcome.STANDBY else RolePhase.ACTIVE

    def close(self) -> None:
        """释放当前物理连接；停机或失联通过同一 TTL 自动让其他副本接替。"""
        self.channel = None
        self.connection.release()


class DistributedBeatScheduler(Scheduler):
    """替代本地 shelve 的固定 tick 调度器，所有实例共享 Broker 的时钟和发送资格。"""

    def setup_schedule(self) -> None:
        """Celery 的 lazy 自省不触发此方法，也不会打开连接或覆盖运行中的健康状态。"""
        entry = self.app.conf.beat_schedule[BeatDefaults.ENTRY]
        if len(self.app.conf.beat_schedule) != 1 or entry["task"] != BeatDefaults.TASK:
            raise ValueError("分布式 Beat 只接受项目的固定控制 tick")
        interval = float(entry["schedule"])
        lease_seconds = float(self.app.conf.agent_platform_beat_lease_seconds)
        max_poll = min(
            BeatDefaults.POLL_SECONDS,
            lease_seconds / BeatDefaults.LEASE_POLLS,
            interval,
            self.max_interval,
        )
        # 将一个业务周期等分，避免 5 秒的 tick 被固定 2 秒轮询舍入成每 6 秒一次。
        self.poll_seconds = interval / ceil(interval / max_poll)
        self.publisher = TickPublisher(
            self.app,
            TickLease(
                owner=uuid4().hex,
                lease_ms=ceil(lease_seconds * BeatDefaults.MILLISECONDS),
                interval_ms=ceil(interval * BeatDefaults.MILLISECONDS),
            ),
        )
        self.health = RuntimeHealth.from_environment()
        self.phase = RolePhase.STARTING
        self.health.report(Role.BEAT, self.phase, beat=self.publisher.activity)

    def tick(self) -> float:
        """成功读到其他所有者属于健康待命；无法确定所有者时绝不使用本地状态发送。"""
        try:
            phase = self.publisher.poll()
        except (OperationalError, RedisError, OSError):
            self.publisher.close()
            phase = RolePhase.UNAVAILABLE
        if phase != self.phase:
            logger.log(
                logging.WARNING if phase == RolePhase.UNAVAILABLE else logging.INFO,
                "分布式 Beat 状态变更：%s",
                phase.value,
            )
            self.phase = phase
        self.health.report(Role.BEAT, phase, beat=self.publisher.activity)
        return self.poll_seconds

    def close(self) -> None:
        """进程退出后租约按 Broker 时间到期，接任者遵守原发送间隔。"""
        if not hasattr(self, "publisher"):
            return  # lazy 自省对象未参与选举，也不能覆盖实际进程的状态。
        self.publisher.close()
        self.health.report(Role.BEAT, RolePhase.STOPPED)
