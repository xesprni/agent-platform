"""负载工具的无网络契约：上限/loopback/统计/真实ZEN规模/原子导出。"""

# ruff: noqa: E402
# 工具不属于wheel包，测试显式把仓库根加入导入路径。
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.schemas import ConnectionConfig, ConnectionSnapshot
from agent_platform.shared.observability.contracts import (
    MetricName,
    MetricsOptions,
    Observation,
    Outcome,
    ProcessRole,
    SourceKind,
    SourceLabels,
    Workload,
)
from agent_platform.shared.observability.registry import ProcessMetrics
from tools.load_validation.config import LoadOptions, checked_database_url, scenarios
from tools.load_validation.fixtures import build_bundle, expected_score
from tools.load_validation.report import ReportWriter, Sample, distribution, summarize


def options(**updates):
    return LoadOptions(platform_port=13306, platform_database="agent_platform", **updates)


def runtime_metrics(**updates):
    """使用真实有限 registry，避免健康检查测试仅验证替身自报结果。"""
    from types import SimpleNamespace

    return SimpleNamespace(
        metrics=ProcessMetrics(
            role=ProcessRole.EMBEDDED,
            instrumented=frozenset({MetricName.SOURCE_CALLS, MetricName.POOL_WAIT_SECONDS}),
            options=MetricsOptions(**updates),
        )
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("warmup", 21),
        ("measured", 201),
        ("measured", 0),
        ("concurrency", 9),
        ("rulesets", 33),
        ("delay_ms", 251),
        ("wall_seconds", 181),
        ("run_deadline_seconds", 31),
    ],
)
def test_limits_reject_before_network(field, value):
    with pytest.raises(ValueError):
        options(**{field: value})


@pytest.mark.parametrize(
    "url",
    [
        "mysql+asyncmy://user:secret@example.com:13306/agent_platform",
        "mysql+asyncmy://user:secret@localhost:13306/agent_platform",
        "mysql+asyncmy://user:secret@127.0.0.1:3306/agent_platform",
        "mysql+asyncmy://user:secret@127.0.0.1:13306/other",
        "mysql+asyncmy://user:secret@127.0.0.1:13306/agent_platform?unix_socket=/tmp/mysql.sock",
        "mysql+pymysql://user:secret@127.0.0.1:13306/agent_platform",
    ],
)
def test_external_or_unconfirmed_database_rejected_without_secret(url):
    with pytest.raises(ValueError) as failure:
        checked_database_url(url, options())
    assert "secret" not in str(failure.value)


def test_loopback_confirmed_and_matrix_single_factor():
    checked_database_url("mysql+asyncmy://user:secret@[::1]:13306/agent_platform", options())
    assert [case.delay_ms for case in scenarios(options(), "delay")] == [0, 25, 100]
    assert [case.rulesets for case in scenarios(options(), "rules")] == [1, 8, 32]
    assert all(case.rulesets == 8 for case in scenarios(options(), "delay"))
    with pytest.raises(ValueError):
        scenarios(options(wall_seconds=180), "delay")


def test_quantiles_empty_failures_and_invalid_values():
    assert distribution([])["p99"] is None
    assert distribution([4, 1, 2, 3])["median"] == 2.5
    assert distribution(list(range(1, 101)))["p95"] == 95
    assert distribution([1, 2])["p99_note"].startswith("样本不足")
    for invalid in (-1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            distribution([invalid])


def test_counts_include_pending_and_not_offered():
    samples = [
        Sample(
            phase="measured",
            index=0,
            request_id="0",
            run_id="a",
            status="FAILED",
            end_to_end_seconds=2,
        ),
        Sample(phase="measured", index=1, request_id="1", run_id="b", status="RUNNING"),
        Sample(phase="measured", index=2, request_id="2"),
    ]
    report = summarize(samples, 6, 2)
    counts = report["counts"]
    assert counts == {
        "planned": 6,
        "not_offered": 3,
        "offered": 3,
        "accepted": 2,
        "not_accepted": 1,
        "completed": 1,
        "success": 0,
        "failed": 1,
        "timed_out": 0,
        "cancelled": 0,
        "nonterminal": 1,
        "evidence_verified": 0,
    }
    assert report["completed_per_second"] == 0.5
    assert report["success_end_to_end_seconds"]["n"] == 0
    assert report["all_terminal_end_to_end_seconds"]["n"] == 1
    with pytest.raises(ValueError):
        summarize(samples, 2, 2)


@pytest.mark.parametrize("rulesets", [1, 8, 32])
def test_real_compiler_accepts_every_rule_reaches_result(rulesets):
    connections = {
        "sql": ConnectionSnapshot(
            id="sql",
            revision=1,
            kind="sql",
            config=ConnectionConfig(host="127.0.0.1", database="synthetic"),
        ),
        "http": ConnectionSnapshot(
            id="http",
            revision=1,
            kind="http",
            config=ConnectionConfig(base_url="http://127.0.0.1:12345"),
        ),
    }
    bundle = build_bundle(connections, rulesets)
    plan = PolicyCompiler().compile(bundle)
    assert len(bundle.rules) == rulesets
    assert len(bundle.graph.nodes) == rulesets + 6
    assert plan.output_node == "result"
    assert expected_score(5, rulesets) == sum(16 + index for index in range(rulesets))
    assert bundle.model_dump() == build_bundle(connections, rulesets).model_dump()


@pytest.mark.parametrize("rulesets", [1, 8, 32])
async def test_current_synthetic_source_contract_executes_real_rules_and_shares_fetches(rulesets):
    """固定来源三时刻实际进入证据；真实ZEN结果和共享次数保持原实验口径。"""
    from test_policy_execution import CountingConnector, MemorySnapshots, execution_context

    from agent_platform.adapters.connectors import ConnectorRegistry
    from agent_platform.orchestration.policy_runner import PolicyRunner
    from tools.load_validation.synthetic_evidence import SyntheticSourceContract

    connections = {
        "sql": ConnectionSnapshot(id="sql", revision=1, kind="sql",
            config=ConnectionConfig(host="127.0.0.1", database="synthetic")),
        "http": ConnectionSnapshot(id="http", revision=1, kind="http",
            config=ConnectionConfig(base_url="http://127.0.0.1:12345")),
    }
    sql = CountingConnector({"rows": [{"sample": 5,
        "server_version": SyntheticSourceContract.SOURCE_LABEL,
        **SyntheticSourceContract.metadata()}]})
    http = CountingConnector({"sample": 3, "metadata": SyntheticSourceContract.metadata()})
    store = MemorySnapshots()
    result = await PolicyRunner(ConnectorRegistry({"sql": sql, "http": http})).evaluate(
        PolicyCompiler().compile(build_bundle(connections, rulesets)),
        {"sample": 5}, execution_context(), store)
    assert result.result == {"score": expected_score(5, rulesets)}
    assert sql.calls == http.calls == 1 and len(store.values) == 2
    for envelope in store.values.values():
        assert envelope["evidence_schema_version"] == 2
        assert all(field["temporal_kind"] == "source"
                   for field in envelope["field_evidence"].values())


def test_atomic_report_rejects_paths_and_nonfinite(tmp_path):
    writer = ReportWriter(tmp_path / "new")
    writer.write_json("manifest.json", {"status": "preparing"})
    writer.write_json("manifest.json", {"status": "completed"})
    assert json.loads((tmp_path / "new/manifest.json").read_text())["status"] == "completed"
    assert not list((tmp_path / "new").glob("*.tmp"))
    with pytest.raises(ValueError):
        writer.write_text("../escape", "no")
    with pytest.raises(ValueError):
        writer.write_json("manifest.json", {"value": float("nan")})
    with pytest.raises(FileExistsError):
        ReportWriter(tmp_path / "new")


async def test_budget_cancels_only_bounded_workers(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from tools.load_validation.runner import LoadExperiment

    experiment = LoadExperiment.__new__(LoadExperiment)
    experiment.options = options(measured=200, concurrency=2)
    experiment.samples, experiment.inputs = [], {}
    experiment.fixture = SimpleNamespace(experiment_id="bounded")
    experiment.runtime = runtime_metrics()
    monkeypatch.setattr(experiment, "_checkpoint", lambda: None)
    active = 0
    maximum = 0

    async def blocked(sample, value):
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        try:
            await asyncio.Event().wait()
        finally:
            active -= 1

    monkeypatch.setattr(experiment, "_one", blocked)
    unrelated = asyncio.create_task(asyncio.Event().wait())
    try:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.02):
                await experiment._phase("measured", 200)
        assert maximum == 2 and active == 0
        assert len(experiment.samples) == 2
        assert not unrelated.done()
    finally:
        unrelated.cancel()
        await asyncio.gather(unrelated, return_exceptions=True)


async def test_cleanup_attempts_all_owners_after_first_failure(monkeypatch):
    from types import SimpleNamespace

    from tools.load_validation.runner import LoadExperiment

    called = []

    async def fail():
        called.append("runs")
        raise ValueError("sensitive-driver-message")

    def closer(name):
        async def close():
            called.append(name)

        return close

    experiment = LoadExperiment.__new__(LoadExperiment)
    experiment.fixture = SimpleNamespace(actor=SimpleNamespace(tenant_id="owned"), manifest={})
    experiment.runtime = SimpleNamespace(
        close=closer("runtime"),
        pools=SimpleNamespace(metrics=lambda tenant: {"pools": 0, "leases": 0}),
    )
    experiment.source = SimpleNamespace(close=closer("http"), tasks=set())
    experiment.database = SimpleNamespace(close=closer("database"))
    monkeypatch.setattr(experiment, "_cleanup_runs", fail)
    monkeypatch.setattr(experiment, "_disable_resources", closer("disable"))
    monkeypatch.setattr(experiment, "_checkpoint", lambda: None)
    await experiment._cleanup()
    assert called == ["runs", "disable", "runtime", "http", "database"]
    assert not experiment.cleanup_complete
    assert "sensitive-driver-message" not in json.dumps(experiment.fixture.manifest)


async def test_consecutive_failure_stops_without_replacement(monkeypatch):
    from types import SimpleNamespace

    from tools.load_validation.runner import LoadExperiment

    experiment = LoadExperiment.__new__(LoadExperiment)
    experiment.options = options(measured=30, concurrency=1)
    experiment.samples, experiment.inputs = [], {}
    experiment.fixture = SimpleNamespace(experiment_id="fail-fast")
    experiment.runtime = runtime_metrics()
    monkeypatch.setattr(experiment, "_checkpoint", lambda: None)

    async def failed(sample, value):
        sample.error_family = "domain_error"

    monkeypatch.setattr(experiment, "_one", failed)
    with pytest.raises(ValueError, match="consecutive_errors"):
        await experiment._phase("measured", 30)
    assert len(experiment.samples) == 3


@pytest.mark.parametrize("failure", ["overflow", "timeout", "disabled"])
async def test_health_failure_stops_before_next_submission(monkeypatch, failure):
    from types import SimpleNamespace

    from tools.load_validation.runner import LoadExperiment

    experiment = LoadExperiment.__new__(LoadExperiment)
    experiment.options = options(concurrency=1)
    experiment.samples, experiment.inputs = [], {}
    experiment.fixture = SimpleNamespace(experiment_id="guard")
    experiment.runtime = runtime_metrics(enabled=failure != "disabled", max_series=1)
    monkeypatch.setattr(experiment, "_checkpoint", lambda: None)

    async def completed(sample, value):
        sample.evidence_verified = True
        if failure == "timeout":
            sample.error_family = "source_timeout"
        else:
            for kind in (SourceKind.SQL, SourceKind.HTTP):
                experiment.runtime.metrics.observe(
                    Observation(
                        name=MetricName.SOURCE_CALLS,
                        labels=SourceLabels(
                            source_kind=kind, workload=Workload.ONLINE, outcome=Outcome.SUCCESS
                        ),
                        value=1,
                    )
                )

    monkeypatch.setattr(experiment, "_one", completed)
    reason = "source_timeout" if failure == "timeout" else "metrics_incomplete"
    with pytest.raises(ValueError, match=reason):
        await experiment._phase("measured", 30)
    assert len(experiment.samples) == (0 if failure == "disabled" else 1)


@pytest.mark.parametrize("failure", ["overflow", "pool_timeout", "source_error"])
async def test_health_monitor_cancels_inflight_without_touching_unrelated_task(
    monkeypatch, failure
):
    import asyncio
    from types import SimpleNamespace

    from tools.load_validation.runner import LoadExperiment

    experiment = LoadExperiment.__new__(LoadExperiment)
    experiment.options = options(concurrency=2)
    experiment.samples, experiment.inputs = [], {}
    experiment.fixture = SimpleNamespace(experiment_id="blocked-guard")
    experiment.runtime = runtime_metrics(max_series=1)
    monkeypatch.setattr(experiment, "_checkpoint", lambda: None)
    active, cancelled = 0, 0
    both_started = asyncio.Event()

    async def blocked(sample, value):
        nonlocal active, cancelled
        active += 1
        if active == 2:
            both_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled += 1
            raise
        finally:
            active -= 1

    monkeypatch.setattr(experiment, "_one", blocked)
    unrelated = asyncio.create_task(asyncio.Event().wait())
    phase = asyncio.create_task(experiment._phase("measured", 30))
    try:
        async with asyncio.timeout(2):
            await both_started.wait()
            if failure == "overflow":
                for kind in (SourceKind.SQL, SourceKind.HTTP):
                    experiment.runtime.metrics.observe(
                        Observation(
                            name=MetricName.SOURCE_CALLS,
                            labels=SourceLabels(
                                source_kind=kind, workload=Workload.ONLINE, outcome=Outcome.SUCCESS
                            ),
                            value=1,
                        )
                    )
            else:
                experiment.runtime.metrics.observe(
                    Observation(
                        name=MetricName.SOURCE_CALLS
                        if failure == "source_error"
                        else MetricName.POOL_WAIT_SECONDS,
                        labels=SourceLabels(
                            source_kind=SourceKind.SQL,
                            workload=Workload.ONLINE,
                            outcome=Outcome.ERROR if failure == "source_error" else Outcome.TIMEOUT,
                        ),
                        value=0.1,
                    )
                )
            reason = {
                "overflow": "metrics_incomplete",
                "pool_timeout": "source_timeout",
                "source_error": "SOURCE_ERROR",
            }[failure]
            with pytest.raises(ValueError, match=reason):
                await phase
        assert active == 0 and cancelled == 2
        assert len(experiment.samples) == 2
        assert not unrelated.done()
    finally:
        phase.cancel()
        unrelated.cancel()
        await asyncio.gather(phase, unrelated, return_exceptions=True)


@pytest.mark.parametrize(
    "code,family",
    [
        ("QUERY_TIMEOUT", "source_timeout"),
        ("POOL_TIMEOUT", "source_timeout"),
        ("OTHER_FAILURE", "domain_error"),
    ],
)
async def test_source_timeout_classification_uses_code_without_error_text(code, family):
    from types import SimpleNamespace

    from agent_platform.shared.contracts import DomainError
    from tools.load_validation.runner import LoadExperiment

    async def rejected(command, actor):
        assert command.business_id == "load-validation:isolated"
        assert command.request_id == "isolated"
        raise DomainError(code, "sensitive-driver-message")

    experiment = LoadExperiment.__new__(LoadExperiment)
    experiment.runs = SimpleNamespace(submit=rejected)
    experiment.fixture = SimpleNamespace(scenario="synthetic", actor=object())
    sample = Sample(phase="measured", index=0, request_id="isolated")
    await experiment._one(sample, 1)
    assert sample.error_family == family and sample.service_seconds is not None
    assert "sensitive-driver-message" not in sample.model_dump_json()
