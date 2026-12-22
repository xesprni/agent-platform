"""可复核的计数闭合与 nearest-rank 分位；未知不转零，输出大小有界。"""

from __future__ import annotations

import csv
import io
import json
import math
import statistics
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from tools.load_validation.config import Limits


class Sample(BaseModel):
    """service_seconds 包含提交、执行与证据核验，非 API HTTP 延迟。"""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    phase: Literal["warmup", "measured"]
    index: int = Field(ge=0)
    request_id: str
    run_id: str | None = None
    trace_id: str | None = None
    status: str = "NOT_ACCEPTED"
    cleanup_status: str | None = None
    error_family: str | None = None
    attempt: int = 0
    service_seconds: float | None = Field(default=None, ge=0)
    queue_seconds: float | None = Field(default=None, ge=0)
    attempt_seconds: float | None = Field(default=None, ge=0)
    end_to_end_seconds: float | None = Field(default=None, ge=0)
    verified_rulesets: int = 0
    snapshots: int = 0
    evidence_verified: bool = False


TERMINAL = frozenset({"SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELLED"})


def distribution(values: list[float]) -> dict[str, JsonValue]:
    """p分位使用 sorted[ceil(p*n)-1]，median 使用标准中位数。"""
    if any(not math.isfinite(value) or value < 0 for value in values):
        raise ValueError("耗时必须为有限非负数")
    ordered = sorted(values)
    if not ordered:
        return {
            "n": 0,
            "min": None,
            "median": None,
            "p90": None,
            "p95": None,
            "p99": None,
            "max": None,
            "p99_note": "无样本",
        }
    size = len(ordered)
    return {
        "n": size,
        "min": ordered[0],
        "median": statistics.median(ordered),
        **{f"p{percent}": ordered[math.ceil(percent / 100 * size) - 1] for percent in (90, 95, 99)},
        "max": ordered[-1],
        "p99_note": "样本不足100，接近最大观测值" if size < 100 else "仅为样本分位，不承诺SLA",
    }


def summarize(samples: list[Sample], planned: int, window_seconds: float) -> dict[str, JsonValue]:
    """offered=accepted+not_accepted；accepted=terminal+nonterminal。"""
    if (
        len(samples) > planned
        or planned > Limits.MAX_MEASURED
        or window_seconds < 0
        or not math.isfinite(window_seconds)
    ):
        raise ValueError("样本数或窗口无效")
    accepted = [sample for sample in samples if sample.run_id is not None]
    terminal = [sample for sample in accepted if sample.status in TERMINAL]
    success = [sample for sample in terminal if sample.status == "SUCCEEDED"]
    counts: dict[str, JsonValue] = {
        "planned": planned,
        "not_offered": planned - len(samples),
        "offered": len(samples),
        "accepted": len(accepted),
        "not_accepted": len(samples) - len(accepted),
        "completed": len(terminal),
        "success": len(success),
        "failed": sum(sample.status == "FAILED" for sample in terminal),
        "timed_out": sum(sample.status == "TIMED_OUT" for sample in terminal),
        "cancelled": sum(sample.status == "CANCELLED" for sample in terminal),
        "nonterminal": len(accepted) - len(terminal),
        "evidence_verified": sum(sample.evidence_verified for sample in accepted),
    }
    result: dict[str, JsonValue] = {
        "counts": counts,
        "window_seconds": window_seconds,
        "completed_per_second": len(terminal) / window_seconds if window_seconds else None,
        "successful_per_second": len(success) / window_seconds if window_seconds else None,
    }
    for field in ("service_seconds", "queue_seconds", "attempt_seconds", "end_to_end_seconds"):
        for label, subset in (("all_terminal", terminal), ("success", success)):
            result[f"{label}_{field}"] = distribution(
                [value for sample in subset if (value := getattr(sample, field)) is not None]
            )
    return result


class ReportWriter:
    """仅向新建实验目录原子写固定文件名，拒绝路径穿越及无限输出。"""

    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=False)
        self.directory = directory

    def write_json(self, name: str, value: object) -> None:
        self.write_text(
            name, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        )

    def write_text(self, name: str, content: str) -> None:
        if name not in {
            "manifest.json",
            "samples.json",
            "metrics.json",
            "samples.csv",
            "report.md",
        }:
            raise ValueError("不支持的报告文件名")
        if len(content.encode()) > Limits.REPORT_BYTES:
            raise ValueError("报告超过大小上限")
        temporary = self.directory / (name + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(self.directory / name)

    def samples(self, samples: list[Sample]) -> None:
        """warmup最多20、测量最多200；CSV与JSON共用同一有限样本。"""
        if len(samples) > Limits.MAX_MEASURED + 20:
            raise ValueError("样本输出超过上限")
        rows = [sample.model_dump(mode="json") for sample in samples]
        self.write_json("samples.json", rows)
        stream = io.StringIO()
        writer = csv.DictWriter(stream, fieldnames=list(Sample.model_fields))
        writer.writeheader()
        writer.writerows(rows)
        self.write_text("samples.csv", stream.getvalue())
