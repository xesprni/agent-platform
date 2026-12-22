"""真实SQL AST与完整编译验证时间参数诊断；不连接来源或泄露查询正文。"""

from copy import deepcopy

import pytest
from test_feature_contracts import feature_bundle, feature_definition, rolling

from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.shared.contracts import InputRejectedError


def sql_bundle():
    raw = rolling(feature_bundle())
    raw["connections"]["source"] = {
        "id": "local", "revision": 1, "kind": "sql",
        "config": {"host": "127.0.0.1", "database": "synthetic"},
    }
    raw["operations"]["lookup"]["query"] = "SELECT :start AS start, :end AS end"
    return raw


def test_quoted_or_commented_parameter_names_do_not_count_and_correction_compiles():
    raw = sql_bundle()
    raw["operations"]["lookup"]["query"] = (
        "SELECT ':start' AS unbound, :end AS bound, 'source-secret' AS sentinel /* :start */"
    )
    before = deepcopy(raw)
    with pytest.raises(InputRejectedError) as caught:
        PolicyCompiler().compile_snapshot(raw)
    assert caught.value.code == "FEATURE_TIME_PARAMETER_UNUSED"
    message = caught.value.message
    assert 'operations["lookup"].query' in message
    assert 'operations["lookup"].time_parameters' in message
    assert "缺少命名占位符（1）：start" in message
    assert "source-secret" not in message and "SELECT" not in message
    assert raw == before
    raw["operations"]["lookup"]["query"] = "SELECT :start AS start, :end AS end"
    PolicyCompiler().compile_snapshot(raw)


@pytest.mark.parametrize(("mutation", "code", "hints"), [
    (lambda b: b["operations"]["lookup"]["time_parameters"].pop("end"),
     "FEATURE_TIME_PARAMETER_MISSING", ['operations["lookup"].features["count"].window', "window_end"]),
    (lambda b: b["operations"]["lookup"]["time_parameters"]["start"].update(feature="absent"),
     "FEATURE_TIME_PARAMETER_INVALID", ['time_parameters["start"].feature', '"absent"']),
    (lambda b: b["operations"]["lookup"]["features"].update(count=feature_definition()),
     "FEATURE_TIME_PARAMETER_INVALID", ['time_parameters["end"].value', "window_end", "as_of_time"]),
    (lambda b: b["graph"]["nodes"][0].update(bindings={"start": "request.start"}),
     "FEATURE_TIME_PARAMETER_CONFLICT", ['graph.nodes["data"].bindings', 'operations["lookup"].time_parameters', "冲突参数（1）：start"]),
])
def test_time_parameter_rejections_locate_source_fields_without_changing_classification(mutation, code, hints):
    raw = sql_bundle()
    mutation(raw)
    with pytest.raises(InputRejectedError) as caught:
        PolicyCompiler().compile_snapshot(raw)
    assert caught.value.code == code
    for hint in hints:
        assert hint in caught.value.message
    assert "SELECT" not in caught.value.message


def test_diagnostic_bounds_operation_names_and_parameter_sets():
    raw = sql_bundle()
    operation_ref = 'operation\n"' + "x" * 10000
    operation = raw["operations"].pop("lookup")
    raw["operations"][operation_ref] = operation
    raw["graph"]["nodes"][0]["config"]["operation_ref"] = operation_ref
    for index in range(25):
        operation["time_parameters"][f"as_of_{index:02d}"] = {
            "feature": "count", "value": "as_of_time",
        }
    with pytest.raises(InputRejectedError) as caught:
        PolicyCompiler().compile_snapshot(raw)
    message = caught.value.message
    assert caught.value.code == "FEATURE_TIME_PARAMETER_UNUSED"
    assert "缺少命名占位符（25）" in message
    assert "as_of_00" in message and "as_of_09" in message and "as_of_10" not in message
    assert "\n" not in message and "…" in message
    assert len(message) < 700


def test_invalid_parameter_name_is_bounded_before_ast_validation():
    raw = sql_bundle()
    raw["operations"]["lookup"]["time_parameters"] = {
        'invalid\n"' + "x" * 10000: {"feature": "count", "value": "as_of_time"},
    }
    with pytest.raises(InputRejectedError) as caught:
        PolicyCompiler().compile_snapshot(raw)
    message = caught.value.message
    assert caught.value.code == "FEATURE_TIME_PARAMETER_INVALID"
    assert 'operations["lookup"].time_parameters[' in message
    assert len(message) < 250 and "\n" not in message and "…" in message
