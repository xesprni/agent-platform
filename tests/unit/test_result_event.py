"""结果协议兼容、空兜底和原失败结果的纯投影验证。"""

import pytest

from agent_platform.modules.deliveries.result_event import result_event_fields


@pytest.mark.parametrize("result", [None, {}, {"score": 90}])
def test_unconfigured_event_keeps_original_v1_fields(result):
    assert result_event_fields(bundle={}, result=result, fallback_result=None) == {
        "schema_version": 1,
        "result": result,
    }


@pytest.mark.parametrize(
    ("result", "fallback", "effective", "source"),
    [
        ({"score": 90}, None, {"score": 90}, "EXECUTION"),
        (None, {"score": 0}, {"score": 0}, "FALLBACK"),
        (None, {}, {}, "FALLBACK"),
        (None, None, None, "NONE"),
    ],
)
def test_v2_uses_persisted_result_not_current_configuration(result, fallback, effective, source):
    assert result_event_fields(
        bundle={"fallback": {"result": {"score": 777}}},
        result=result,
        fallback_result=fallback,
    ) == {
        "schema_version": 2,
        "result": effective,
        "execution_result": result,
        "result_source": source,
    }
