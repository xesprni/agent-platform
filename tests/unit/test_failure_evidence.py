"""有限失败证据不能阻止失败收尾，截断必须显式可见。"""

from agent_platform.modules.runs.evidence import FailureEvidence
from agent_platform.orchestration.policy_runner import EvaluationError
from agent_platform.shared.json import canonical_json


def test_oversized_trace_keeps_summary_and_marks_omissions() -> None:
    error = EvaluationError(
        "QUERY_TIMEOUT",
        "源查询超时",
        [
            {
                "node_id": f"node-{index}",
                "status": "ERROR",
                "error_code": "QUERY_TIMEOUT",
                "output": {"value": "原始大数据" * 1000},
                "engine_trace": {"large": "x" * 1000},
            }
            for index in range(256)
        ],
    )
    evidence = FailureEvidence.build(error, 1024)
    assert len(canonical_json(evidence).encode()) <= 1024
    assert evidence["trace_truncated"] is True
    assert evidence["omitted_nodes"] > 0
    assert evidence["trace"][0]["node_id"] == "node-0"
    assert "output" not in evidence["trace"][0]
    assert "engine_trace" not in evidence["trace"][0]


def test_complete_trace_and_long_error_are_bounded() -> None:
    trace = [{"node_id": "node", "status": "ERROR", "output": {"count": 2}}]
    error = EvaluationError("中" * 1000, "诊" * 1000, trace)
    evidence = FailureEvidence.build(error, 1024)
    assert len(canonical_json(evidence).encode()) <= 1024
    assert evidence["trace"] == trace
    assert evidence["trace_truncated"] is False
