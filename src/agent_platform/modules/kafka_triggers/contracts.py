"""受管理 Kafka 接入的可信参数；消息正文不能提供身份、策略或订阅权限。"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.messages.contracts import InputRecord
from agent_platform.modules.policies.schemas import ConnectionSnapshot


class KafkaTriggerLimits:
    """路由扇出和元数据规模有界；客户端运行预算由入口配置。"""

    PARTITION_BATCH: Final = 32
    MAX_ROUTES: Final = 100
    MAX_PARTITIONS: Final = 512
    PAGE_SIZE: Final = 50
    MAX_PAGE_SIZE: Final = 100
    TOPIC_LENGTH: Final = 200
    GROUP_PREFIX: Final = "ap-managed-"


class InitialPosition(StrEnum):
    """仅首次初始化分区时使用，之后始终沿用持久位置。"""

    LATEST = "LATEST"
    EARLIEST = "EARLIEST"


class ConsumerRuntimeStatus(StrEnum):
    """启用配置与消费进程的短期观测分开表示。"""

    STOPPED = "STOPPED"
    RUNNING = "RUNNING"
    ERROR = "ERROR"
    UNKNOWN = "UNKNOWN"


class IngressStatus(StrEnum):
    """STORED 仅表示完整接入事务已提交，不表示策略已接受或执行完成。"""

    STORED = "STORED"
    NO_ROUTE = "NO_ROUTE"
    FILTERED = "FILTERED"


@dataclass(frozen=True, kw_only=True)
class SubscriptionRuntime:
    """服务端重验后的公开运行配置；分区映射由服务构造只读副本，不含明文秘密。"""

    id: str
    tenant_id: str
    revision: int
    topic: str
    source_id: str
    consumer_group: str
    initial_position: InitialPosition
    connection: ConnectionSnapshot
    credential_generation: int
    actor: Actor
    partition_offsets: Mapping[int, int]


@dataclass(frozen=True, kw_only=True)
class InitializePositionsCommand:
    """SDK 已取得的非负分区边界；只填缺失项，CAS 保护配置变化。"""

    subscription_id: str
    expected_revision: int
    positions: Mapping[int, int]
    expected_credential_generation: int | None = None


@dataclass(frozen=True, kw_only=True)
class SubscriptionScanPage:
    """续扫游标来自候选页，不能因为整页失效而漏掉后续有效订阅。"""

    items: tuple[SubscriptionRuntime, ...]
    next_cursor: str | None


@dataclass(frozen=True, kw_only=True)
class ReceiveKafkaCommand:
    """由受管理消费者提供源坐标与订阅修订，接收事务重新验证其有效性。"""

    subscription_id: str
    expected_revision: int
    record: InputRecord
    expected_credential_generation: int | None = None


@dataclass(frozen=True, kw_only=True)
class IngressReceipt:
    """只有 STORED 能确认分区位置；重读不会新增触发器分支。"""

    status: IngressStatus
    message_id: str | None = None
    route_count: int = 0
