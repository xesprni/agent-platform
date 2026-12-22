"""固定样例比较兼容 JSON 数字表示，同时防止布尔与数字被 Python 相等规则混淆。"""

import pytest
from pydantic import ValidationError

from agent_platform.modules.changes.checks import CheckRequirements, same_json_value
from agent_platform.modules.changes.schemas import CreatePolicyCommand


@pytest.mark.parametrize(
    "actual,expected,matched",
    [
        ({"score": 1.0}, {"score": 1}, True),
        ({"flag": 1}, {"flag": True}, False),
        ({"flag": [False]}, {"flag": [0]}, False),
        ({"values": [1, "1"]}, {"values": [1.0, "1"]}, True),
        ({"score": None}, {"score": 0}, False),
    ],
)
def test_fixed_result_json_comparison(actual, expected, matched):
    assert same_json_value(actual, expected) is matched


@pytest.mark.parametrize(
    "inputs", [{}, {"business_id": " "}, {"business_id": 7}, {"business_id": " A1"}]
)
def test_new_fixed_sample_rejects_unusable_business_id_but_history_is_readable(inputs):
    sample = {"id": "fixed-1", "inputs": inputs, "expected_result": {"score": 1}}
    history = CheckRequirements.model_validate(
        {"fixed_samples_required": True, "fixed_samples": [sample]}
    )
    with pytest.raises(ValidationError, match="fixed-1.*business_id"):
        CreatePolicyCommand(name="新策略", scenario="sample", check_requirements=history)
    assert history.fixed_samples[0].inputs == inputs


def test_new_fixed_sample_preserves_exact_business_id():
    inputs = {"business_id": "订单-0007", "amount": 10}
    command = CreatePolicyCommand.model_validate(
        {
            "name": "新策略",
            "scenario": "sample",
            "check_requirements": {
                "fixed_samples": [
                    {"id": "fixed-1", "inputs": inputs, "expected_result": {"score": 1}},
                ]
            },
        }
    )
    assert command.check_requirements.fixed_samples[0].inputs == inputs
