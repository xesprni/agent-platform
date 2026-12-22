"""供 Prometheus 直接抓取当前 API 进程的业务指标与 HTTP 请求统计。"""

from fastapi import APIRouter, Request, Response, status
from prometheus_client.exposition import CONTENT_TYPE_PLAIN_0_0_4

from agent_platform.shared.observability.prometheus import render_prometheus
from agent_platform.shared.observability.registry import ProcessMetrics

router = APIRouter()


@router.get("/metrics", include_in_schema=False)
def scrape(request: Request) -> Response:
    """返回本进程的指标快照；fork 后注册表失效时返回 503。"""
    metrics: ProcessMetrics = request.app.state.runtime.metrics
    snapshot = metrics.scrape_snapshot()
    if not snapshot.owner_valid:
        return Response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response(
        content=render_prometheus(snapshot) + request.app.state.http_metrics.render(),
        media_type=CONTENT_TYPE_PLAIN_0_0_4,
        headers={"Cache-Control": "no-store"},
    )
