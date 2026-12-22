"""连接管理的有界可用性探针；测试池只在管理员明确测试/轮换时创建。"""

import asyncio
import time
from typing import Final
from urllib.parse import urlsplit

from httpx import HTTPStatusError
from sqlalchemy import literal, select
from sqlalchemy.exc import SQLAlchemyError

from agent_platform.adapters.connectors.base import QueryRequest
from agent_platform.adapters.connectors.clickhouse import read_clickhouse
from agent_platform.adapters.connectors.sql import SQLFailurePolicy
from agent_platform.adapters.delivery.redis_policy import validate_redis_target
from agent_platform.adapters.pools.doris_version import DorisVersionError
from agent_platform.adapters.pools.registry import Credential, DefaultPoolFactory, PoolResource
from agent_platform.modules.connections.schemas import ConnectionLifecycleLimits, CredentialInput
from agent_platform.modules.policies.schemas import ConnectionSnapshot
from agent_platform.shared.contracts import DomainError, ToolFeedbackError
from agent_platform.shared.network import validate_literal_host


class ConnectionProbeLimits:
    """清理预留属于总预算，不在超时后无限延长探测。"""

    MAX_RESPONSE_BYTES: Final = 1048576
    CLEANUP_RESERVE_SECONDS: Final = 1.0
    CLEANUP_BUDGET_RATIO: Final = 0.25


async def probe_connection(
    snapshot: ConnectionSnapshot,
    credential: CredentialInput,
    *,
    timeout_seconds: float | None = None,
    trusted_ca_dir: str | None = None,
    allowed_hosts: tuple[str, ...] | list[str] = (),
) -> dict[str, object]:
    """创建、探测和关闭共用有界预算；取消原样传播且清理同样有界。

    本入口用于管理员主动测试及凭据兼容验证，不复用在线业务租约。
    超时或清理失败不能报告PASSED，源端异常正文始终不返回调用方。
    """
    started = time.monotonic()
    # Reject literal loopback/link-local/metadata targets before any pool or
    # driver is created. DNS resolution remains owned by protocol adapters.
    config = snapshot.config
    endpoint_host = config.host
    if snapshot.kind == "http" and config.base_url:
        endpoint_host = urlsplit(config.base_url).hostname
    if endpoint_host:
        validate_literal_host(endpoint_host, allowed_hosts)
    budget = min(
        ConnectionLifecycleLimits.PROBE_DEADLINE_SECONDS,
        snapshot.config.connect_timeout_seconds + snapshot.config.read_timeout_seconds,
        timeout_seconds if timeout_seconds is not None else float("inf"),
    )
    if budget <= 0:
        raise DomainError("CONNECTION_TEST_FAILED", "连接测试预算已耗尽", 504)
    cleanup_budget = min(
        ConnectionProbeLimits.CLEANUP_RESERVE_SECONDS,
        budget * ConnectionProbeLimits.CLEANUP_BUDGET_RATIO,
    )
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget
    resource: PoolResource | None = None
    failure: BaseException | None = None
    try:
        async with asyncio.timeout_at(deadline - cleanup_budget):
            resource = await DefaultPoolFactory(
                trusted_ca_dir, allowed_hosts=allowed_hosts
            ).create(
                snapshot,
                Credential(
                    generation="test",
                    username=credential.username or None,
                    password=credential.password or None,
                    headers=credential.headers,
                ),
                cleanup_deadline=deadline,
            )
            if snapshot.kind == "clickhouse" and resource.client is not None:
                result = await read_clickhouse(resource.client, snapshot, QueryRequest(sql="SELECT 1 AS ready"))
                if result.value["rows"] != [{"ready": 1}]:
                    raise DomainError("CONNECTION_TEST_FAILED", "ClickHouse查询探针未返回预期结果", 502)
            else:
                await _probe_resource(resource)
    except asyncio.CancelledError as error:
        failure = error
        raise
    except DorisVersionError as error:
        failure = error
        raise
    except Exception as error:
        failure = error
        # 退出清理后才构造明确探测失败；清理不确定仍使用普通终止错误。

    finally:
        if resource is not None:
            try:
                async with asyncio.timeout_at(min(deadline, loop.time() + cleanup_budget)):
                    await resource.close()
            except Exception:
                if failure is None or isinstance(failure, Exception):
                    raise DomainError(
                        "CONNECTION_TEST_FAILED", "连接测试资源未能在预算内关闭", 502
                    ) from None
    if failure is not None and resource is None:
        # 工厂未交付完整资源时，不能证明部分创建已清理；保留基础设施终止边界。
        raise DomainError(
            "CONNECTION_TEST_FAILED", "探测资源未完成创建，请核验连接配置及资源状态", 502
        ) from None
    if failure is not None:
        confirmed_rejection = isinstance(failure, HTTPStatusError) or (
            isinstance(failure, SQLAlchemyError)
            and SQLFailurePolicy.classify(failure) == "SQL_SOURCE_REJECTED"
        )
        if confirmed_rejection:
            raise ToolFeedbackError(
                "CONNECTION_TEST_FAILED",
                "连接探测被来源明确拒绝，请核对配置或账号权限；未执行业务命令",
                502,
            ) from None
        raise DomainError(
            "CONNECTION_TEST_FAILED", "连接探测未确认，请核验网络和资源状态", 502
        ) from None
    return {"status": "PASSED", "elapsed_ms": round((time.monotonic() - started) * 1000, 2)}


async def _probe_resource(resource: PoolResource) -> None:
    """沿用已有协议探针，不把创建客户端当成连通成功。"""
    if resource.redis is not None:
        await resource.redis.ping()
        await validate_redis_target(resource.redis)
    elif resource.producer is not None:
        await resource.producer.client.fetch_all_metadata()
    elif resource.engine is not None:
        async with resource.engine.connect() as connection:
            await connection.execute(select(literal(1)))
    elif resource.client is not None:
        async with resource.client.stream(
            "GET", "", headers={"Accept-Encoding": "identity"}
        ) as response:
            response.raise_for_status()
            received = 0
            async for chunk in response.aiter_raw(chunk_size=65536):
                received += len(chunk)
                if received > ConnectionProbeLimits.MAX_RESPONSE_BYTES:
                    raise DomainError("CONNECTION_TEST_RESPONSE_TOO_LARGE", "探测响应超出预算", 502)
    else:
        raise DomainError("CONNECTION_TEST_FAILED", "连接类型未提供有效探针", 502)
