"""从本实验的权威Run/Attempt/Snapshot核对负载，保留未知与失败。"""

from __future__ import annotations

from datetime import datetime

from pydantic import JsonValue
from sqlalchemy import select

from agent_platform.bootstrap.database import Database
from agent_platform.modules.runs.models import Run, RunAttempt, RunSnapshot
from tools.load_validation.config import Limits, LoadOptions
from tools.load_validation.fixtures import expected_score
from tools.load_validation.report import Sample


def elapsed(start: datetime | None, end: datetime | None) -> float | None:
    """字段缺失或时钟倒退返回未知，不将异常耗时夹为零。"""
    if start is None or end is None or end < start:
        return None
    return (end - start).total_seconds()


class EvidenceReader:
    """只查已接受的精确run及租户，单run最多2快照/1attempt。"""

    def __init__(self, database: Database, tenant_id: str, options: LoadOptions) -> None:
        self.database, self.tenant_id, self.options = database, tenant_id, options
        self.worker_environment: dict | None = None
        self.source_version: str | None = None

    async def refresh(self, sample: Sample, input_value: int) -> None:
        """记录状态及时间；只有逐条规则和共享源证据均匹配才verified。"""
        if sample.run_id is None:
            return
        async with self.database.sessions() as session:
            run = await session.scalar(
                select(Run).where(Run.id == sample.run_id, Run.tenant_id == self.tenant_id)
            )
            if run is None:
                raise ValueError("本实验Run缺失")
            attempts = list(
                await session.scalars(
                    select(RunAttempt)
                    .where(RunAttempt.run_id == run.id)
                    .order_by(RunAttempt.attempt)
                    .limit(2)
                )
            )
            snapshots = list(
                await session.scalars(
                    select(RunSnapshot).where(RunSnapshot.run_id == run.id).limit(3)
                )
            )
        sample.status, sample.attempt, sample.trace_id = (
            run.status,
            run.attempt,
            run.request_trace_id,
        )
        sample.end_to_end_seconds = elapsed(run.created_at, run.completed_at)
        if attempts:
            sample.queue_seconds = elapsed(run.created_at, attempts[0].started_at)
            sample.attempt_seconds = elapsed(attempts[0].started_at, attempts[0].ended_at)
            self.worker_environment = attempts[0].environment
        if run.status != "SUCCEEDED":
            sample.error_family = (
                "source_timeout"
                if run.error and run.error.get("code") in Limits.SOURCE_TIMEOUT_CODES
                else "run_failure"
                if run.error
                else None
            )
            return
        trace = {item.get("node_id"): item for item in run.trace or []}
        sample.verified_rulesets = sum(
            trace.get(f"rule_{index}", {}).get("status") == "OK"
            and trace.get(f"rule_{index}", {}).get("output", {}).get("score")
            == 2 * input_value + 2 * Limits.HTTP_SAMPLE + index
            and trace.get(f"rule_{index}", {}).get("engine_trace") is not None
            for index in range(self.options.rulesets)
        )
        sample.snapshots = len(snapshots)
        values = [snapshot.payload.get("value", {}) for snapshot in snapshots]
        sql: dict[str, JsonValue] = next(
            (value for value in values if "server_version" in value), {}
        )
        http: dict[str, JsonValue] = next(
            (value for value in values if "server_version" not in value), {}
        )
        version = sql.get("server_version")
        self.source_version = version if isinstance(version, str) else None
        sample.evidence_verified = (
            len(attempts) == 1
            and sample.attempt == 1
            and sample.verified_rulesets == self.options.rulesets
            and len(trace) == self.options.rulesets + 6
            and sample.snapshots == 2
            and sql.get("sample") == input_value
            and http.get("sample") == Limits.HTTP_SAMPLE
            and isinstance(self.source_version, str)
            and run.result == {"score": expected_score(input_value, self.options.rulesets)}
        )
        if not sample.evidence_verified:
            sample.error_family = "evidence_mismatch"
