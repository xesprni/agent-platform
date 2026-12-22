"""通过真实 ASGI 路由验证 Prometheus 拉取契约，不访问数据库、Redis 或外部服务。"""

from types import SimpleNamespace

import httpx
import pytest
from prometheus_client.parser import text_string_to_metric_families

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.shared.observability.catalog import MetricsLimits
from agent_platform.shared.observability.contracts import (
    MetricName,
    MetricsOptions,
    Observation,
    Outcome,
    ProcessRole,
    RunKind,
    RunLabels,
    SourceKind,
    SourceLabels,
    Workload,
)
from agent_platform.shared.observability.prometheus_http import HttpPrometheusMetrics
from agent_platform.shared.observability.registry import ProcessMetrics


def test_http_snapshot_uses_only_completed_local_requests(monkeypatch):
    monkeypatch.setattr(
        "agent_platform.shared.observability.prometheus_http.monotonic", lambda: 11.0
    )
    metrics = HttpPrometheusMetrics()
    assert metrics.snapshot().mean_duration_ms is None
    monkeypatch.setattr(
        "agent_platform.shared.observability.prometheus_http.monotonic", lambda: 27.1
    )
    metrics.observe("GET", "/one", 200, 0.12, False)
    metrics.observe("GET", "/two", 404, 0.00, False)
    metrics.observe("POST", "/three", 503, 0.18, False)
    assert metrics.snapshot().model_dump() == {
        "uptime_seconds": 16,
        "completed_requests": 3,
        "server_errors": 1,
        "mean_duration_ms": 100,
    }
    fresh = HttpPrometheusMetrics().snapshot()
    assert fresh.completed_requests == 0 and fresh.mean_duration_ms is None


def scrape_client(metrics: ProcessMetrics) -> httpx.AsyncClient:
    """仅提供生产路由所需的进程指标，不启动数据库或周期导出器。"""
    app = create_app(
        Settings(
            _env_file=None,
            secret_key="secret-marker-for-scrape-check-123456",
            credential_key="unused-credential-marker",
        )
    )
    app.state.runtime = SimpleNamespace(metrics=metrics)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://pod.test",
    )


async def test_scrape_exports_cumulative_observations_without_advancing_log_sequence():
    metrics = ProcessMetrics(role=ProcessRole.API, instrumented=frozenset(MetricName))
    source = SourceLabels(
        source_kind=SourceKind.SQL, workload=Workload.ONLINE, outcome=Outcome.SUCCESS
    )
    run = RunLabels(run_kind=RunKind.RULE, outcome=Outcome.SUCCESS)
    for value in (3, 7):
        metrics.observe(Observation(name=MetricName.SOURCE_CALLS, labels=source, value=value))
        metrics.observe(
            Observation(name=MetricName.READY_UNCLAIMED_SAMPLE, labels=run, value=value)
        )
    for seconds in (0.001, 0.5, 61):
        metrics.observe(Observation(name=MetricName.SOURCE_SECONDS, labels=source, value=seconds))

    previous = metrics.snapshot()
    async with scrape_client(metrics) as client:
        first = await client.get("/metrics")
        second = await client.get("/metrics")
    assert first.status_code == second.status_code == 200
    assert first.headers["cache-control"] == "no-store"
    assert first.headers["content-type"].split(";")[0] == "text/plain"
    assert "version=0.0.4" in first.headers["content-type"]
    assert first.text.endswith("\n") and second.text.endswith("\n")
    assert metrics.snapshot().sequence == previous.sequence + 1
    families = {metric.name: metric for metric in text_string_to_metric_families(first.text)}
    second_families = {m.name: m for m in text_string_to_metric_families(second.text)}
    # 抓取不会修改业务计数；HTTP 中间件仍记录已完成的上一次采集请求。
    for name, family in families.items():
        if not name.startswith("agent_platform_"):
            assert family.samples == second_families[name].samples
    assert any(
        s.name == "agent_platform_http_requests_total"
        and s.labels["route"] == "/metrics"
        and s.value == 1
        for s in second_families["agent_platform_http_requests"].samples
    )
    counter = families["agent_platform_source_calls"]
    gauge = families["agent_platform_ready_unclaimed_sample"]
    histogram = families["agent_platform_source_call_seconds"]
    assert (counter.type, gauge.type, histogram.type) == ("counter", "gauge", "histogram")
    assert [(s.name, s.value) for s in counter.samples] == [("agent_platform_source_calls_total", 10)]
    assert [s.value for s in gauge.samples] == [7]
    assert [s.value for s in histogram.samples if s.name.endswith("_count")] == [3]
    assert [s.value for s in histogram.samples if s.name.endswith("_sum")] == pytest.approx(
        [61.501]
    )
    buckets = [s for s in histogram.samples if s.name.endswith("_bucket")]
    for sample, bound in zip(buckets, (*previous.duration_bounds, float("inf")), strict=True):
        assert sample.labels["source_kind"] == "sql" and sample.labels["workload"] == "rule.online"
        assert float(sample.labels["le"]) == bound
        assert sample.value == sum(value <= bound for value in (0.001, 0.5, 61))
    assert buckets[-1].labels["le"] == "+Inf"


async def test_scrape_omits_unsafe_labels_and_records_rejection():
    metrics = ProcessMetrics(
        role=ProcessRole.API,
        instrumented=frozenset(MetricName),
        options=MetricsOptions(max_series=1),
    )
    unsafe = "customer-id-private-canary"
    labels = SourceLabels(source_kind=unsafe, workload=Workload.ONLINE, outcome=Outcome.SUCCESS)
    metrics.observe(Observation(name=MetricName.SOURCE_CALLS, labels=labels))
    run = RunLabels(run_kind=RunKind.RULE, outcome=Outcome.SUCCESS)
    metrics.observe(
        Observation(name=MetricName.DISPATCH_SELECTED, labels=run, value=MetricsLimits.MAX_VALUE)
    )
    metrics.observe(Observation(name=MetricName.DISPATCH_SELECTED, labels=run))
    metrics.observe(Observation(name=MetricName.BROKER_SEND_CALLS, labels=run))
    metrics.record_export_failure()
    async with scrape_client(metrics) as client:
        response = await client.get("/metrics", headers={"Authorization": "Bearer header-canary"})
    assert response.status_code == 200
    families = {metric.name: metric for metric in text_string_to_metric_families(response.text)}
    assert not any(
        s.name == "agent_platform_source_calls_total" for m in families.values() for s in m.samples
    )
    diagnostics = families["agent_platform_metrics_diagnostics"]
    assert diagnostics.type == "counter"
    reasons = {s.labels["reason"]: s.value for s in diagnostics.samples}
    assert reasons == {"rejected": 1, "dropped_series": 1, "overflow": 1, "export_failures": 1}
    for secret in (unsafe, "header-canary", "secret-marker-for-scrape", "unused-credential-marker"):
        assert secret not in response.text


async def test_disabled_scrape_exposes_status_without_fabricating_activity():
    metrics = ProcessMetrics(
        role=ProcessRole.API,
        instrumented=frozenset(MetricName),
        options=MetricsOptions(enabled=False),
    )
    async with scrape_client(metrics) as client:
        response = await client.get("/metrics")
    assert response.status_code == 200
    families = {metric.name: metric for metric in text_string_to_metric_families(response.text)}
    assert [s.value for s in families["agent_platform_metrics_enabled"].samples] == [0]
    assert not any(
        s.name == "agent_platform_source_calls_total" for m in families.values() for s in m.samples
    )


async def test_forked_registry_is_unavailable_to_scraper(monkeypatch):
    metrics = ProcessMetrics(role=ProcessRole.API, instrumented=frozenset(MetricName))
    monkeypatch.setattr("agent_platform.shared.observability.registry.os.getpid", lambda: 999999999)
    async with scrape_client(metrics) as client:
        response = await client.get("/metrics")
    assert response.status_code == 503
    assert response.content == b""
