"""FastAPI 应用装配；建表由部署命令执行，首次管理员支持部署命令或网页设置。"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.exceptions import HTTPException

from agent_platform import __version__
from agent_platform.adapters.openrouter_catalog import OpenRouterCatalog
from agent_platform.api import bots, maintenance, metrics
from agent_platform.api.accounts import router as accounts
from agent_platform.api.agents import cli, conversations, profiles, purge, resources
from agent_platform.api.applications import router as applications
from agent_platform.api.audit import router as audit
from agent_platform.api.auth import router as auth
from agent_platform.api.connections import database_executions
from agent_platform.api.connections import router as connections
from agent_platform.api.deliveries import destinations as delivery_destinations
from agent_platform.api.deliveries import router as deliveries
from agent_platform.api.health import components
from agent_platform.api.health import router as health
from agent_platform.api.history import router as history
from agent_platform.api.kafka_triggers import router as kafka_triggers
from agent_platform.api.knowledge import router as knowledge
from agent_platform.api.mcp_connections import router as mcp_connections
from agent_platform.api.messages import router as messages
from agent_platform.api.middleware.body_budget import RequestBodyBudgetMiddleware
from agent_platform.api.middleware.local_console import LocalConsoleMiddleware
from agent_platform.api.middleware.request_logging import RequestLoggingMiddleware
from agent_platform.api.model_connections import providers as model_providers
from agent_platform.api.model_connections import public_catalog
from agent_platform.api.model_connections import router as model_connections
from agent_platform.api.open import a2a
from agent_platform.api.open import router as open_api
from agent_platform.api.open.dependencies import OpenApiError, open_error
from agent_platform.api.policies import llm as policy_llm
from agent_platform.api.policies import router as policies
from agent_platform.api.runs import replays
from agent_platform.api.runs import router as runs
from agent_platform.api.schedules import router as schedules
from agent_platform.api.security import router as security
from agent_platform.api.skills import router as skills
from agent_platform.api.workflow_triggers import inbound as workflow_inbound
from agent_platform.api.workflow_triggers import router as workflow_triggers
from agent_platform.bootstrap.broker import BrokerOptions
from agent_platform.bootstrap.component_status import ComponentMonitor
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.file_logging import role_logging
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.bootstrap.schema import check_schema
from agent_platform.entrypoints.runtime_health import RuntimeHealth
from agent_platform.entrypoints.worker.dispatch import attach_dispatch
from agent_platform.modules.applications.budgets import RedisBudget
from agent_platform.modules.applications.schemas import ExternalEvaluationCommand
from agent_platform.modules.audit.http_rejection import record_http_rejection
from agent_platform.modules.diagnostics.logs import LogRole
from agent_platform.modules.identity.constants import ConsoleSessionError
from agent_platform.modules.identity.tokens import SigningKeyProvider
from agent_platform.modules.updates.service import UpdateService
from agent_platform.modules.workflow_triggers.schemas import TriggerLimits
from agent_platform.shared.branding import ProductBrand
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import ProcessRole
from agent_platform.shared.observability.prometheus_http import HttpPrometheusMetrics


class PlatformApi(FastAPI):
    """鉴权后流式解析正文的入口仍从同一Pydantic模型导出完整协议。"""

    def openapi(self) -> dict[str, object]:
        """注册递归JSON定义，避免局部schema引用被当成文档根引用。"""
        document = super().openapi()
        document["x-console-session-errors"] = {
            code.name: code.value for code in ConsoleSessionError
        }
        schemas = document.setdefault("components", {}).setdefault("schemas", {})
        body = ExternalEvaluationCommand.model_json_schema(
            ref_template="#/components/schemas/{model}"
        )
        schemas.update(body.pop("$defs", {}))
        schemas["ExternalEvaluationCommand"] = body
        schemes = document["components"].setdefault("securitySchemes", {})
        schemes["ApplicationBearer"] = {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "Application credential",
            "description": "应用绑定的长期凭证；禁用立即失效，仅供/rpc-api/platform接口。",
        }
        return document


def create_app(settings: Settings | None = None) -> FastAPI:
    """按进程/循环构建依赖；可注入测试配置但仍使用真实应用库。"""
    configuration = settings or Settings()
    if "*" in configuration.cors_origins:
        raise ValueError("启用认证 Cookie 时必须明确列出可信 CORS 来源")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        # 这些状态只在启动阶段设置。迁移检查和签名密钥校验是启动契约，
        # 就绪探针无需在每次请求重复执行昂贵的全库反射。
        app.state.schema_ready = False
        async with role_logging(configuration, LogRole.API):
            app.state.auth_ready = False
            signing_provider = SigningKeyProvider(configuration)
            signing_provider.validate()
            app.state.auth_ready = True
            database = Database(configuration)
            dispatch = attach_dispatch(database)
            runtime = Runtime(database, configuration, role=ProcessRole.API)
            runtime.start_metrics()
            app.state.redis_budget = RedisBudget(configuration, BrokerOptions())
            app.state.database = database
            app.state.updates = UpdateService(configuration)
            app.state.runtime = runtime
            app.state.policy_runner = runtime.policy_runner
            monitor = ComponentMonitor(
                database, configuration, app.state.role_health, app.state.http_metrics
            )
            app.state.component_monitor = monitor
            app.state.redis_probe = monitor.broker_ready

            async def check_schema_dependency() -> None:
                """检查当前应用库结构，避免数据库只响应探针却缺少业务表。"""
                async with database.engine.connect() as connection:
                    await connection.run_sync(check_schema)

            app.state.signing_key_provider = signing_provider
            app.state.check_schema_dependency = check_schema_dependency
            try:
                await database.prepare()
                app.state.schema_ready = True
                yield
            finally:
                try:
                    await app.state.updates.close()
                    await monitor.close()
                    await app.state.redis_budget.close()
                finally:
                    try:
                        await runtime.close()
                    finally:
                        await dispatch.close()
                        await database.close()

    app = PlatformApi(
        title=ProductBrand.NAME,
        summary="企业级 Agent 编排、对话与工作流决策平台",
        description=(
            "管理台通过 /admin/platform 管理 Agent、技能、知识库、CLI 连接、工作流、规则与运行证据。"
            "Agent CLI 支持 API Key 和经批准的官方设备码登录，验版后显式更新。"
            "规则引擎支持定时扫描、Kafka 与结果投递。"
            "外部应用通过 /rpc-api/platform 提交决策请求并读取本应用结果。"
            "两类身份独立授权。平台支持 MySQL 与 SQL Server 自动初始化。"
        ),
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if configuration.api_docs_enabled else None,
        redoc_url="/redoc" if configuration.api_docs_enabled else None,
        openapi_url="/openapi.json" if configuration.api_docs_enabled else None,
    )
    app.state.http_metrics = HttpPrometheusMetrics()
    app.state.role_health = RuntimeHealth.from_environment()
    app.state.settings = configuration
    app.state.openrouter_catalog = OpenRouterCatalog()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=configuration.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Last-Event-ID", "X-CSRF-Token"],
        expose_headers=["X-Trace-ID"],
    )
    app.add_middleware(
        RequestBodyBudgetMiddleware,
        max_bytes=configuration.payload_max_bytes,
        timeout_seconds=configuration.request_body_timeout_seconds,
    )
    if configuration.local_dev_skip_mfa:
        app.add_middleware(LocalConsoleMiddleware)
    app.add_middleware(RequestLoggingMiddleware, metrics=app.state.http_metrics)
    app.exception_handler(OpenApiError)(open_error)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        """包括正文预算、未知路径及方法拒绝，统一返回安全错误和关联标识。"""
        detail: dict[str, str] = exc.detail if isinstance(exc.detail, dict) else {}
        code = detail.get("code", "HTTP_" + str(exc.status_code))
        await record_http_rejection(request, exc.status_code, code)
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {"code": code, "message": detail.get("message", "请求未被接受")},
                "trace_id": request.state.trace_id,
            },
            headers=exc.headers,
        )

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, exc: DomainError) -> JSONResponse:
        await record_http_rejection(request, exc.status_code, exc.code)
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {"code": exc.code, "message": exc.message},
                "trace_id": request.state.trace_id,
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        await record_http_rejection(request, 422, "VALIDATION_ERROR")
        # 不返回 Pydantic input，避免密码等错误输入泄漏至访问日志/UI。
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "请求字段校验失败",
                    "fields": [
                        ".".join(str(part) for part in item["loc"]) for item in exc.errors()
                    ],
                },
                "trace_id": request.state.trace_id,
            },
        )

    @app.exception_handler(IntegrityError)
    async def conflict(request: Request, exc: IntegrityError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={
                "error": {"code": "RESOURCE_CONFLICT", "message": "资源名称、版本或幂等键冲突"},
                "trace_id": request.state.trace_id,
            },
        )

    @app.exception_handler(SQLAlchemyError)
    async def dependency_unavailable(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        """数据库不可用时拒绝放行；不把SQL、参数或驱动异常返回调用方。"""
        return JSONResponse(
            status_code=503,
            content={
                "error": {"code": "DEPENDENCY_UNAVAILABLE", "message": "服务依赖暂时不可用"},
                "trace_id": request.state.trace_id,
            },
        )

    app.state.workflow_socket_slots = asyncio.Semaphore(TriggerLimits.SOCKETS)
    for router in (
        health.router,
        maintenance.router,
        components.router,
        metrics.router,
        deliveries.router,
        delivery_destinations.router,
        audit.router,
        auth.router,
        accounts.router,
        security.router,
        applications.router,
        open_api.router,
        bots.router,
        a2a.router,
        workflow_triggers.router,
        workflow_inbound.router,
        policies.router,
        policy_llm.router,
        connections.router,
        database_executions.router,
        runs.router,
        messages.router,
        kafka_triggers.router,
        replays.router,
        model_connections.router,
        model_providers.router,
        public_catalog.router,
        knowledge.router,
        mcp_connections.router,
        skills.router,
        resources.router,
        cli.router,
        conversations.router,
        profiles.router,
        purge.router,
        schedules.router,
        history.router,
    ):
        app.include_router(router)
    return app
