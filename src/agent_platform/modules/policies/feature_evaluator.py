"""逐字段值与时间质量校验；纯计算，不持有客户端、事务或可变运行状态。

来源可用时刻与水位均必须由受管理来源提供。单位/窗口校验是契约验证，
不声称能证明外部 SQL 的业务含义。错误保留独立字段证据，缺失永不隐式变零。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from typing import Literal

from jsonschema import Draft202012Validator, ValidationError

from agent_platform.modules.policies.compiler import canonical_json, content_digest, read_path
from agent_platform.modules.policies.feature_contracts import (
    FeatureContractLimits,
    FeatureDefinition,
    FeatureDefinitionRef,
    FeatureEvidence,
    feature_schema,
    window_bounds,
)
from agent_platform.modules.policies.schemas import JsonObject, QualityStatus
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class FeatureOwner:
    """固定原始定义的身份；候选重算不改变来源证据的身份。"""

    kind: Literal["operation", "node"]
    reference: str
    bundle_digest: str
    definitions: JsonObject


@dataclass(frozen=True, kw_only=True)
class FeatureEvaluationRequest:
    """单节点/操作的有界特征集合，所有时刻来自可信运行上下文。"""

    owner: FeatureOwner
    definitions: dict[str, FeatureDefinition]
    values: JsonObject
    as_of: datetime
    captured_at: datetime
    raw_response: JsonObject = field(default_factory=dict)
    sources: dict[str, FeatureEvidence] = field(default_factory=dict)
    output_paths: dict[str, str] = field(default_factory=dict)
    truncated: bool = False


@dataclass(frozen=True, kw_only=True)
class FeatureEvaluation:
    """节点消费性与逐字段事实分开；允许 null 的 MISSING 仍保留在证据中。"""

    value: JsonObject
    evidence: dict[str, FeatureEvidence]
    status: QualityStatus
    error_code: str | None


@lru_cache(maxsize=FeatureContractLimits.MAX_VALIDATORS)
def _validator(schema_json: str) -> Draft202012Validator:
    """有限复用已编译校验器，避免每个字段求值都重复建立结构。"""
    import json

    return Draft202012Validator(json.loads(schema_json))


def _time(raw: JsonObject, path: str | None) -> datetime:
    if not path:
        raise DomainError("FEATURE_TIME_UNKNOWN", "缺少特征时间路径")
    try:
        value = read_path(raw, path)
    except DomainError as error:
        raise DomainError("FEATURE_TIME_UNKNOWN", "来源没有提供特征时间证据") from error
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})", value
    ):
        raise DomainError("FEATURE_TIME_INVALID", "特征时间必须为带时区的 RFC3339")
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(UTC)
    except ValueError as error:
        raise DomainError("FEATURE_TIME_INVALID", "特征时间无效") from error


class FeatureContractEvaluator:
    """评估声明与证据；永久质量错误不伪装成可重试网络错误。"""

    def evaluate(self, request: FeatureEvaluationRequest) -> FeatureEvaluation:
        """字段只允许声明过的缺失政策；失败保留其他字段值而不交付下游。"""
        evidence: dict[str, FeatureEvidence] = {}
        values = request.values.copy()
        for name, definition in request.definitions.items():
            ref = FeatureDefinitionRef(
                owner_kind=request.owner.kind,
                owner_ref=request.owner.reference,
                feature_name=name,
                bundle_digest=request.owner.bundle_digest,
                contract_digest=content_digest(request.owner.definitions[name]),
            )
            item = FeatureEvidence(
                definition_ref=ref,
                value_schema_digest=content_digest(feature_schema(definition)),
                unit=definition.unit,
                temporal_kind=definition.temporal.kind,
                status="OK",
                consumable=True,
                as_of_time=request.as_of,
                captured_at=request.captured_at,
            )
            evidence[name] = item
            try:
                if request.truncated:
                    raise DomainError("RESULT_TRUNCATED", "来源结果被截断")
                if name in request.output_paths:
                    try:
                        values[name] = read_path(request.raw_response, request.output_paths[name])
                    except DomainError as error:
                        if error.code != "INPUT_MISSING":
                            raise
                        values[name] = None
                if name not in values or values[name] is None:
                    values[name] = None
                    item.status, item.reason_code = "MISSING", "FEATURE_MISSING"
                    item.consumable = definition.missing == "allow_null"
                    item.degraded = True
                    # 缺失事实也必须在知识截止前可用，不能用 null 绕过水位/时间检查。
                    self._temporal(definition, request, item)
                    continue
                try:
                    _validator(canonical_json(definition.value_schema)).validate(values[name])
                except ValidationError as error:
                    raise DomainError("FEATURE_TYPE_MISMATCH", "特征值不符合声明") from error
                self._temporal(definition, request, item)
            except DomainError as error:
                item.status = (
                    "STALE"
                    if error.code
                    in {
                        "FEATURE_TIME_UNKNOWN",
                        "FEATURE_STALE",
                        "FEATURE_WINDOW_INCOMPLETE",
                        "FEATURE_NOT_YET_AVAILABLE",
                    }
                    else "ERROR"
                )
                item.reason_code, item.consumable = error.code, False
        failures = [(name, item) for name, item in evidence.items() if not item.consumable]
        if failures:
            _, failure = min(failures, key=lambda pair: pair[0])
            return FeatureEvaluation(
                value=values,
                evidence=evidence,
                status=QualityStatus(failure.status),
                error_code=failure.reason_code,
            )
        return FeatureEvaluation(
            value=values, evidence=evidence, status=QualityStatus.OK, error_code=None
        )

    @staticmethod
    def _temporal(
        definition: FeatureDefinition, request: FeatureEvaluationRequest, item: FeatureEvidence
    ) -> None:
        temporal = definition.temporal
        start, end = window_bounds(definition, request.as_of)
        item.expected_window_start, item.expected_window_end = start, end
        if temporal.kind == "constant":
            item.computed_at = request.captured_at
            return
        if temporal.kind == "source":
            item.event_time = _time(request.raw_response, temporal.event_time_path)
            item.available_at = _time(request.raw_response, temporal.available_at_path)
            item.source_watermark = _time(request.raw_response, temporal.watermark_path)
            if start is not None:
                item.window_start = _time(request.raw_response, temporal.window_start_path)
                item.window_end = _time(request.raw_response, temporal.window_end_path)
                if item.window_start != start or item.window_end != end:
                    raise DomainError("FEATURE_WINDOW_MISMATCH", "来源统计边界与固定窗口不符")
        else:
            sources = [request.sources[name] for name in temporal.from_bindings]
            item.source_refs = [source.definition_ref for source in sources]
            item.degraded = item.degraded or any(
                source.degraded or source.status != "OK" for source in sources
            )
            item.computed_at = request.captured_at
            windows = [source for source in sources if source.window_start is not None]
            if windows:
                item.window_start, item.window_end = windows[0].window_start, windows[0].window_end
            elif start is not None:
                raise DomainError("FEATURE_WINDOW_INCOMPATIBLE", "无统计窗口来源不能生成滚动统计")
            for source in sources:
                if not source.consumable:
                    raise DomainError("UPSTREAM_UNAVAILABLE", "特征来源不可消费")
                if source.window_start is not None and (
                    source.window_start != start or source.window_end != end
                ):
                    raise DomainError("FEATURE_WINDOW_INCOMPATIBLE", "不能改变或混合来源统计窗口")
            events = [source.event_time for source in sources if source.event_time is not None]
            available = [
                source.available_at for source in sources if source.available_at is not None
            ]
            watermarks = [
                source.source_watermark for source in sources if source.source_watermark is not None
            ]
            item.event_time = max(events, default=None)
            item.available_at = max(available, default=None)
            item.source_watermark = min(watermarks, default=None)
        if item.event_time is None or item.available_at is None or item.source_watermark is None:
            raise DomainError("FEATURE_TIME_UNKNOWN", "缺少可验证的特征时间")
        if item.available_at > request.as_of:
            raise DomainError("FEATURE_NOT_YET_AVAILABLE", "特征在知识截止时尚不可用")
        if item.event_time > request.as_of or item.source_watermark > request.as_of:
            raise DomainError("FEATURE_TIME_INVALID", "事件或水位不能晚于固定评估时间")
        if (
            definition.freshness.kind == "bounded"
            and (request.as_of - item.source_watermark).total_seconds()
            > definition.freshness.max_age_seconds
        ):
            raise DomainError("FEATURE_STALE", "特征水位超过最大年龄")
        if end is not None and item.source_watermark < end:
            raise DomainError("FEATURE_WINDOW_INCOMPLETE", "来源水位尚未覆盖完整统计窗口")
