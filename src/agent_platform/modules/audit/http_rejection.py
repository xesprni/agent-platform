"""失败请求使用独立审计事务，失败时输出可关联的降级事件而不泄露输入。"""

import asyncio
import logging

from fastapi import Request

from agent_platform.api.middleware.access_fields import safe_request_path
from agent_platform.modules.audit.models import RESOURCE_ID_CHARS, AuditRecord
from agent_platform.shared.request_context import write_event

logger = logging.getLogger("agent_platform.security")
logger.setLevel(logging.INFO)
if not logger.hasHandlers():
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)


async def record_http_rejection(request: Request, status: int, code: str) -> None:
    """只接收服务端错误码；数据库失败有明确告警事件，不能静默声称已持久化。"""
    request.state.rejection_audited = True
    database = getattr(request.app.state, "database", None)
    actor = getattr(request.state, "authenticated_actor", None)
    trace = getattr(request.state, "trace_id", None)
    fields = {"trace_id": trace, "status": status, "error_code": code}
    metrics = getattr(request.app.state, "http_metrics", None)
    if database is None:
        if metrics is not None:
            metrics.audit_failures.inc()
        write_event(logger, "security.audit.unavailable", fields)
        return
    resource = safe_request_path(request.url.path)
    if len(resource) > RESOURCE_ID_CHARS:
        # UUID 等长参数会挤掉末尾动作甚至使审计写入失败。优先保留服务端路由模板。
        route = request.scope.get("route")
        resource = safe_request_path(getattr(route, "path", resource))[:RESOURCE_ID_CHARS]
    try:
        async with asyncio.timeout(2):
            # 先释放失败用例的行锁，独立审计事务不能等待本请求尚未退出的业务事务。
            active = getattr(request.state, "business_session", None)
            if active is not None and active.in_transaction():
                await active.rollback()
        async with asyncio.timeout(2), database.sessions.begin() as session:
            session.add(
                AuditRecord(
                    tenant_id=actor.tenant_id
                    if actor
                    else request.app.state.settings.bootstrap_tenant_id,
                    actor_id=actor.internal_id if actor else None,
                    category="security",
                    action="http.request.rejected",
                    outcome="unknown"
                    if "RESULT_UNKNOWN" in code
                    else "failure"
                    if status >= 500
                    else "rejected",
                    trace_id=trace,
                    resource_id=resource,
                    payload={"method": request.method, "status": status, "error_code": code},
                )
            )
    except Exception:
        # 明确记录写入失败，保留原请求响应，禁止把驱动原文或秘密打印到日志。
        if metrics is not None:
            metrics.audit_failures.inc()
        logger.error("security.audit.write_failed trace_id=%s status=%s", trace, status)
