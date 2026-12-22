"""有界路由标签的Prometheus HTTP指标，每个应用进程显式持有独立注册表。"""

from threading import Lock
from time import monotonic

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from pydantic import BaseModel


class ApiTraffic(BaseModel):
    """本次 API 实例启动以来的 HTTP 完成量、5xx 和平均耗时；SSE 按整个响应计时。"""

    uptime_seconds: int
    completed_requests: int
    server_errors: int
    mean_duration_ms: int | None


class HttpPrometheusMetrics:
    """单进程API指标；多副本由Prometheus按实例采集后聚合，不复用其他工程序列。"""

    def __init__(self) -> None:
        self._started = monotonic()
        self._lock = Lock()
        self._completed_requests = 0
        self._server_errors = 0
        self._total_seconds = 0.0
        self.registry = CollectorRegistry()
        self.audit_failures = Counter(
            "agent_platform_audit_write_failures_total",
            "请求审计持久化失败数",
            registry=self.registry,
        )
        self.requests = Counter(
            "agent_platform_http_requests_total",
            "完成的HTTP请求数",
            ["method", "route", "status", "outcome"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "agent_platform_http_request_duration_seconds",
            "已完成HTTP请求耗时秒，SSE为全流时间",
            ["method", "route"],
            registry=self.registry,
        )

    def observe(self, method: str, route: str, status: int, seconds: float, error: bool) -> None:
        method = (
            method
            if method in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
            else "OTHER"
        )
        # route只能由框架已匹配模板提供，未知URL统一到固定哨兵。
        route = route if isinstance(route, str) else "<unmatched>"
        self.requests.labels(method, route, str(status), "error" if error else "completed").inc()
        self.latency.labels(method, route).observe(seconds)
        # 同一完成通知更新固定数量的聚合值。管理台采样不必遍历所有路由和直方图。
        with self._lock:
            self._completed_requests += 1
            self._server_errors += int(500 <= status < 600)
            self._total_seconds += seconds

    def snapshot(self) -> ApiTraffic:
        """只读本实例的累计值；第一条请求结束前平均耗时尚无样本。"""
        with self._lock:
            return ApiTraffic(
                uptime_seconds=int(monotonic() - self._started),
                completed_requests=self._completed_requests,
                server_errors=self._server_errors,
                mean_duration_ms=(
                    round(self._total_seconds * 1000 / self._completed_requests)
                    if self._completed_requests
                    else None
                ),
            )

    def render(self) -> bytes:
        return generate_latest(self.registry)
