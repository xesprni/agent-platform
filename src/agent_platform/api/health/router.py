"""健康探针聚合本副本角色和 API 启动时确认的依赖状态。"""

import asyncio
from inspect import isawaitable

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import literal, select
from sqlalchemy.exc import SQLAlchemyError

from agent_platform import __version__
from agent_platform.entrypoints.runtime_health import RuntimeHealth, probe_roles

router = APIRouter(tags=["健康"])


async def _database_ready(request: Request, timeout_seconds: float) -> bool:
    """使用一个 ORM 会话执行轻量查询，确认当前 API 的数据库入口可用。"""
    database = getattr(request.app.state, "database", None)
    if database is None:
        return False
    try:
        async with (
            asyncio.timeout(timeout_seconds),
            database.sessions() as session,
        ):
            await session.execute(select(literal(1)))
    except (SQLAlchemyError, OSError, TimeoutError, AttributeError):
        return False
    return True


async def _redis_ready(request: Request) -> bool:
    """复用 API 生命周期中的 Broker 探针，确认 Redis 入口实际响应 PING。"""
    probe: object | None = getattr(request.app.state, "redis_probe", None)
    if probe is None:
        monitor = getattr(request.app.state, "component_monitor", None)
        probe = getattr(monitor, "broker_ready", None)
    if probe is None:
        return False
    try:
        result: object = probe() if callable(probe) else probe
        if isawaitable(result):
            result = await result
        # 仅接受探针明确返回的布尔值，未配置的 MagicMock/任意对象不能伪装
        # 成 Redis 已就绪。
        return result if type(result) is bool else False
    except (OSError, TimeoutError, SQLAlchemyError, ValueError):
        return False


def _startup_dependency_ready(request: Request, name: str) -> bool:
    """读取启动阶段完成的 schema/认证校验结果，缺少回执时按不可用处理。"""
    return getattr(request.app.state, name, False) is True


@router.get("/health/live")
async def live(request: Request, response: Response) -> dict[str, str]:
    """进程退出或循环长时间停顿时返回 503；外部依赖短暂不可达不触发同步重启。"""
    health: RuntimeHealth = request.app.state.role_health
    result = await asyncio.to_thread(probe_roles, health, readiness=False)
    if not result.healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result.body


@router.get("/health/ready")
async def ready(request: Request, response: Response) -> dict[str, str]:
    """验证角色、数据库和 Redis；schema 与认证密钥使用启动阶段的真实校验结果。

    数据库只借用一个 ORM 会话。迁移版本检查和认证密钥解析在应用启动时完成，
    此处不再嵌套第二个连接或在每次探针请求重复反射。
    """
    health: RuntimeHealth = request.app.state.role_health
    result = await asyncio.to_thread(probe_roles, health, readiness=True)
    database_ready, redis_ready = await asyncio.gather(
        _database_ready(request, health.settings.database_timeout_seconds),
        _redis_ready(request),
    )
    schema_ready = _startup_dependency_ready(request, "schema_ready")
    auth_ready = _startup_dependency_ready(request, "auth_ready")

    response.headers["X-Platform-Version"] = __version__
    body = {
        **result.body,
        "database": "ready" if database_ready else "unavailable",
        "redis": "ready" if redis_ready else "unavailable",
        "schema": "ready" if schema_ready else "unavailable",
        "auth": "ready" if auth_ready else "unavailable",
    }
    ready = result.healthy and database_ready and redis_ready and schema_ready and auth_ready
    body["status"] = "ready" if ready else "unavailable"
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return body
