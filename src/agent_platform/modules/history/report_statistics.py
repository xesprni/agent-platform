"""固定事实的确定性统计，不访问数据库、外部数据源或模型。

调用者必须先核验租户/身份/父运行及回放来源，再传入窄投影；本服务额外
防止窗口、候选与样本关联混用。复杂度与样本、固定节点及字段总数线性相关。
"""

import json
from collections import Counter

from pydantic import JsonValue

from agent_platform.modules.history.contracts import HistorySelection
from agent_platform.modules.history.report_contracts import (
    HistoryReportStatistics,
    ReportEvidence,
    ReportLimits,
    ReportPair,
    ReportQuality,
    ReportQualitySummary,
    ReportQuery,
    ReportRate,
    ReportRunFact,
    ReportSide,
    ReportTiming,
)
from agent_platform.modules.runs.models import TERMINAL_STATUSES, RunStatus
from agent_platform.shared.contracts import DomainError, InputRejectedError


class ReportStatisticsService:
    """以服务端固定事实生成报告；无证据保留未知，不计算准确率或收益。"""

    def calculate(
        self, query: ReportQuery, pairs: tuple[ReportPair, ...]
    ) -> HistoryReportStatistics:
        """返回有界正文；混入范围外/未终结/重复事实时整体拒绝，不偷偷剔除。

        字段路径只读取对象键，不解析表达式或数组索引。真实 null 是已知值，
        缺键才是未知；任一侧失败或缺结果则两种变化均不可比较。
        """
        self._validate(query, pairs)
        evidence = [self._evidence(pair, query.decision_path) for pair in pairs]
        baselines = list(dict.fromkeys(pair.source.version for pair in pairs))
        candidate = pairs[0].replay.version if pairs[0].replay.version.candidate_change_id else None
        result_values = [
            item.result_changed for item in evidence if item.result_changed is not None
        ]
        decision_values = [
            item.decision_changed for item in evidence if item.decision_changed is not None
        ]
        report = HistoryReportStatistics(
            selection=HistorySelection(
                policy_id=query.policy_id, window=query.window, kind=query.kind
            ),
            sample_count=len(pairs),
            comparison_mode="CANDIDATE" if candidate else "ORIGINAL_RECHECK",
            baselines=baselines,
            candidate=candidate,
            decision_path=query.decision_path,
            result_change=_rate(sum(result_values), len(result_values)),
            decision_change=_rate(sum(decision_values), len(decision_values))
            if query.decision_path
            else None,
            result_unknown=len(pairs) - len(result_values),
            decision_unknown=len(pairs) - len(decision_values) if query.decision_path else None,
            baseline=self._side(tuple(pair.source for pair in pairs)),
            replay=self._side(tuple(pair.replay for pair in pairs)),
            evidence=evidence,
        )
        if len(report.model_dump_json().encode()) > ReportLimits.MAX_REPORT_BYTES:
            # 仅此纯计算阶段尚未保存报告或回执；持久化后的容量/完整性异常仍是致命错误。
            raise InputRejectedError("PAYLOAD_TOO_LARGE", "报告证据超过输出上限，请缩小样本集合")
        return report

    @staticmethod
    def _validate(query: ReportQuery, pairs: tuple[ReportPair, ...]) -> None:
        """区分可纠正样本选择和内部固定事实异常；不以同一错误码推断安全性。"""
        if not pairs or len(pairs) > ReportLimits.MAX_SAMPLES:
            raise DomainError("HISTORY_REPORT_INVALID", "报告需要1至100个已存在的回放")
        if tuple(item.replay.run_id for item in pairs) != tuple(query.replay_run_ids):
            raise DomainError("HISTORY_REPORT_INVALID", "回放事实必须与请求集合及顺序一致")
        source_ids = [pair.source.run_id for pair in pairs]
        if len(set(source_ids)) != len(source_ids):
            raise InputRejectedError("HISTORY_REPORT_DUPLICATE_SOURCE", "同一源样本不能重复计数")
        target = pairs[0].replay.version
        for pair in pairs:
            source, replay = pair.source, pair.replay
            if (
                pair.source_run_id != source.run_id
                or source.run_id == replay.run_id
                or source.policy_id != query.policy_id
                or replay.policy_id != query.policy_id
                or source.kind != query.kind
                or replay.kind != "REPLAY"
                or not query.window.start <= source.created_at < query.window.end
            ):
                raise DomainError(
                    "HISTORY_REPORT_SCOPE_INVALID", "样本关联、策略、种类或时间窗不匹配"
                )
            for run in (source, replay):
                if run.status not in TERMINAL_STATUSES:
                    raise InputRejectedError(
                        "HISTORY_REPORT_NOT_TERMINAL", "统计只能使用已终结运行",
                        correction="等已有运行终结后再选择它生成报告，或选择其他已终结样本；不要重发原执行。",
                    )
                version = run.version
                if (version.candidate_change_id is None) != (version.candidate_revision is None):
                    raise DomainError("HISTORY_REPORT_INVALID", "固定候选身份不完整")
                if run.result_available and run.result is None:
                    raise DomainError("HISTORY_REPORT_INVALID", "可用结果缺少真实内容")
                if run.result is not None:
                    if len(_canonical(run.result).encode()) > ReportLimits.MAX_RESULT_BYTES:
                        raise DomainError("PAYLOAD_TOO_LARGE", "单样本结果超过统计上限")
                if run.nodes is not None:
                    if len({node.node_id for node in run.nodes}) != len(run.nodes):
                        raise DomainError("HISTORY_REPORT_INVALID", "固定图节点不能重复")
                    if sum(len(node.fields) for node in run.nodes) > ReportLimits.MAX_FIELDS:
                        raise DomainError("PAYLOAD_TOO_LARGE", "固定字段总量超过统计上限")
            if target.candidate_change_id:
                if replay.version != target:
                    raise InputRejectedError("HISTORY_REPORT_CANDIDATE_MISMATCH", "不能混用不同固定候选")
            elif replay.version.candidate_change_id:
                raise InputRejectedError("HISTORY_REPORT_CANDIDATE_MISMATCH", "原版复核不能混入候选回放，请分别选择样本")
            elif (
                replay.version.bundle_digest != source.version.bundle_digest
                or replay.version.policy_version != source.version.policy_version
            ):
                raise DomainError(
                    "HISTORY_REPORT_CANDIDATE_MISMATCH", "原版复核必须使用各自原始版本"
                )

    @staticmethod
    def _evidence(pair: ReportPair, path: list[str] | None) -> ReportEvidence:
        source, replay = pair.source, pair.replay
        result_changed: bool | None = None
        decision_changed: bool | None = None
        excluded: str | None = None
        if source.status != RunStatus.SUCCEEDED or replay.status != RunStatus.SUCCEEDED:
            excluded = "RUN_NOT_SUCCEEDED"
        elif not source.result_available or not replay.result_available:
            excluded = "RESULT_UNAVAILABLE"
        else:
            result_changed = _canonical(source.result) != _canonical(replay.result)
            if path:
                source_known, source_value = _decision(source.result, path)
                replay_known, replay_value = _decision(replay.result, path)
                if source_known and replay_known:
                    decision_changed = _canonical(source_value) != _canonical(replay_value)
                else:
                    excluded = "DECISION_PATH_MISSING"
        return ReportEvidence(
            source_run_id=source.run_id,
            replay_run_id=replay.run_id,
            baseline=source.version,
            replay_version=replay.version,
            source_status=source.status,
            replay_status=replay.status,
            source_elapsed_ms=_elapsed(source),
            replay_elapsed_ms=_elapsed(replay),
            result_changed=result_changed,
            decision_changed=decision_changed,
            excluded_reason=excluded,
            source_snapshot_keys=source.snapshot_keys,
            replay_snapshot_keys=replay.snapshot_keys,
            snapshot_keys_truncated=source.snapshot_keys_truncated
            or replay.snapshot_keys_truncated,
        )

    @staticmethod
    def _side(runs: tuple[ReportRunFact, ...]) -> ReportSide:
        statuses = Counter(run.status for run in runs)
        nodes: Counter[ReportQuality] = Counter()
        fields: Counter[ReportQuality] = Counter()
        graph_unknown = field_unknown = 0
        for run in runs:
            if run.nodes is None:
                graph_unknown += 1
                continue
            for node in run.nodes:
                nodes[node.status] += 1
                if node.field_contract_known:
                    fields.update(node.fields)
                else:
                    field_unknown += 1
        timing = []
        for status, count in sorted(statuses.items()):
            durations = [
                duration
                for run in runs
                if run.status == status and (duration := _elapsed(run)) is not None
            ]
            timing.append(
                ReportTiming(
                    status=status,
                    samples=count,
                    available=len(durations),
                    total_ms=round(sum(durations), ReportLimits.MILLISECOND_DECIMAL_PLACES)
                    if durations
                    else None,
                    mean_ms=round(
                        sum(durations) / len(durations),
                        ReportLimits.MEAN_MILLISECOND_DECIMAL_PLACES,
                    )
                    if durations
                    else None,
                )
            )
        return ReportSide(
            statuses=dict(statuses),
            failure_rate=_rate(
                statuses[RunStatus.FAILED] + statuses[RunStatus.TIMED_OUT], len(runs)
            ),
            quality=ReportQualitySummary(
                nodes=_quality_rates(nodes),
                fields=_quality_rates(fields),
                graph_unknown_runs=graph_unknown,
                field_contract_unknown_nodes=field_unknown,
                truncated_trace_runs=sum(run.trace_truncated for run in runs),
            ),
            timing=timing,
        )


def _rate(numerator: int, denominator: int) -> ReportRate:
    return ReportRate(
        numerator=numerator,
        denominator=denominator,
        ratio=round(numerator / denominator, ReportLimits.RATIO_DECIMAL_PLACES)
        if denominator
        else None,
    )


def _quality_rates(counts: Counter[ReportQuality]) -> dict[ReportQuality, ReportRate]:
    statuses: tuple[ReportQuality, ...] = ("OK", "MISSING", "STALE", "ERROR", "SKIPPED", "UNKNOWN")
    return {status: _rate(counts[status], counts.total()) for status in statuses}


def _elapsed(run: ReportRunFact) -> float | None:
    """时间缺失或逆序属于未知，不夹成零时长。"""
    if run.completed_at is None or run.completed_at < run.created_at:
        return None
    # DATETIME(6)精度是整数微秒；避免total_seconds乘法产生浮点尾数，
    # MySQL JSON会收短这些尾数，破坏首次返回/回执/正文摘要的一致性。
    delta = run.completed_at - run.created_at
    microseconds = (
        delta.days * ReportLimits.SECONDS_PER_DAY + delta.seconds
    ) * ReportLimits.MICROSECONDS_PER_SECOND + delta.microseconds
    return microseconds / ReportLimits.MICROSECONDS_PER_MILLISECOND


def _decision(value: JsonValue, path: list[str]) -> tuple[bool, JsonValue]:
    for segment in path:
        if not isinstance(value, dict) or segment not in value:
            return False, None
        value = value[segment]
    return True, value


def _canonical(value: JsonValue) -> str:
    """忽略对象键顺序，保留 JSON 类型；避免 Python 将 true 和 1 视为相等。"""
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
    except (ValueError, RecursionError) as error:
        raise DomainError("HISTORY_REPORT_INVALID", "结果不是可比较的有限 JSON") from error
