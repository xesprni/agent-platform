"""首期开放入口仅策略接受与本应用摘要/安全结果读取。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy.exc import SQLAlchemyError

from agent_platform.api.dependencies import DatabaseDep, SettingsDep
from agent_platform.api.open.dependencies import ApplicationDep, EvaluationBodyDep, OpenApiError
from agent_platform.modules.applications.evaluations import (
    AcceptanceRolledBack,
    ApplicationEvaluationService,
)
from agent_platform.modules.applications.schemas import (
    EvaluationPage,
    EvaluationQuery,
    EvaluationSummary,
    ExternalEvaluationResult,
)
from agent_platform.modules.audit.http_rejection import (
    record_acceptance_rollback,
    record_http_rejection,
)
from agent_platform.shared.contracts import DomainError

router = APIRouter(prefix="/rpc-api/riskcenter", tags=["开放策略"])


def safe_error(error: DomainError) -> OpenApiError:
    """运行服务的错误消息不允许向外带出原始SQL、模型或配置。"""
    safe = {
        "UNAUTHENTICATED",
        "INVALID_INPUT",
        "REQUEST_TOO_LARGE",
        "INSUFFICIENT_SCOPE",
        "POLICY_NOT_FOUND",
        "RUN_NOT_FOUND",
        "APPLICATION_RATE_LIMITED",
        "APPLICATION_CONCURRENCY_LIMIT",
        "IDEMPOTENCY_CONFLICT",
        "OUTPUT_PROJECTION_CONFLICT",
        "RESULT_PROJECTION_UNAVAILABLE",
        "POLICY_NOT_PUBLISHED",
        "POLICY_PAUSED",
        "TRIGGER_NOT_FOUND",
        "TRIGGER_DISABLED",
        "TRIGGER_CHANGED",
        "POLICY_DISABLED",
        "POLICY_DELETED",
    }
    return OpenApiError(
        error.code if error.code in safe else "EVALUATION_UNAVAILABLE",
        error.message if error.code in safe else "策略评估请求无法安全完成",
        error.status_code,
    )


@router.post(
    "/policies/{policy_id}/evaluations",
    response_model=EvaluationSummary,
    status_code=202,
    openapi_extra={
        "security": [{"ApplicationBearer": []}],
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {"$ref": "#/components/schemas/ExternalEvaluationCommand"}
                }
            },
        },
    },
)
async def evaluate(
    policy_id: UUID,
    command: EvaluationBodyDep,
    access: ApplicationDep,
    database: DatabaseDep,
    settings: SettingsDep,
    response: Response,
    request: Request,
) -> EvaluationSummary:
    """202只证明持久受理；幂等命中仍不在POST返回结果。"""
    try:
        result = await ApplicationEvaluationService(database, settings).accept(
            str(policy_id), command, access
        )
        response.headers.update({"Location": result.result_url, "Cache-Control": "no-store"})
        return result
    except DomainError as error:
        raise safe_error(error) from None
    except SQLAlchemyError as failure:
        if isinstance(failure, AcceptanceRolledBack):
            await record_acceptance_rollback(request, access.proof.application_uid)
        else:
            await record_http_rejection(request, 503, "ACCEPTANCE_RESULT_UNKNOWN")
        raise OpenApiError(
            "ACCEPTANCE_UNAVAILABLE", "受理结果无法确认，请用原请求标识核验", 503
        ) from None


@router.get(
    "/evaluations",
    response_model=EvaluationPage,
    openapi_extra={"security": [{"ApplicationBearer": []}]},
)
async def evaluations(
    query: Annotated[EvaluationQuery, Query()],
    access: ApplicationDep,
    database: DatabaseDep,
    settings: SettingsDep,
    response: Response,
) -> EvaluationPage:
    """摘要分页与计数均在服务器按本应用和当前授权过滤。"""
    response.headers["Cache-Control"] = "no-store"
    try:
        return await ApplicationEvaluationService(database, settings).page(query, access)
    except DomainError as error:
        raise safe_error(error) from None
    except SQLAlchemyError:
        raise OpenApiError("RESULT_UNAVAILABLE", "结果读取暂不可用", 503) from None


@router.get(
    "/evaluations/{run_id}",
    response_model=ExternalEvaluationResult,
    openapi_extra={"security": [{"ApplicationBearer": []}]},
)
async def evaluation(
    run_id: UUID,
    access: ApplicationDep,
    database: DatabaseDep,
    settings: SettingsDep,
    response: Response,
) -> ExternalEvaluationResult:
    """仅安全结果投影，不开放输入、trace、bundle或原始证据。"""
    response.headers["Cache-Control"] = "no-store"
    try:
        return await ApplicationEvaluationService(database, settings).detail(str(run_id), access)
    except DomainError as error:
        raise safe_error(error) from None
    except SQLAlchemyError:
        raise OpenApiError("RESULT_UNAVAILABLE", "结果读取暂不可用", 503) from None
