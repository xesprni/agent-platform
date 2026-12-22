"""新提示词纯契约：有限变量、本地引用、用户值与历史封装语义隔离。"""
import pytest
from pydantic import ValidationError

from agent_platform.modules.agents.prompt_contract import PromptContractService, PromptInput
from agent_platform.modules.agents.prompt_renderer import PromptContext, PromptRenderer
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    PromptExample,
    StructuredPromptOptions,
)
from agent_platform.shared.contracts import DomainError


def modern(**kwargs):
    return AgentConfig(prompt=StructuredPromptOptions(**kwargs))


@pytest.mark.parametrize('template', ['{input.name}', '{input[0]}', '{input!r}', '{input:>2}', '{unknown}', '{input'])
def test_template_rejects_non_declared_or_executable_syntax(template):
    with pytest.raises(DomainError) as error:
        PromptContractService.configuration(modern(task_template=template))
    assert error.value.code == 'AGENT_TEMPLATE_INVALID'


def test_renderer_escapes_once_and_keeps_context_outside_user_values():
    config = modern(task_template='{{sample}} {input} / {policy_id}', allowed_variables=['input', 'policy_id'])
    PromptContractService.configuration(config)
    value = PromptInput(content='{policy_id}')
    assert PromptRenderer.task(config, value, PromptContext(thread_id='t', policy_id='trusted', scenario='general')) == '{sample} {policy_id} / trusted'


@pytest.mark.parametrize('schema', [{'$ref': 'https://example.invalid/schema'}, {'$id': 'https://example.invalid/'}, {'$dynamicRef': 'file:///secret'}])
def test_schema_never_resolves_remote_or_relative_references(schema):
    with pytest.raises(DomainError) as error:
        PromptContractService.configuration(modern(input_schema=schema))
    assert error.value.code == 'INVALID_AGENT_SCHEMA'


def test_local_defs_and_examples_use_same_schema():
    config = modern(input_mode='json', input_schema={'$defs': {'n': {'type': 'integer'}}, 'type': 'object', 'properties': {'count': {'$ref': '#/$defs/n'}}, 'required': ['count']}, examples=[PromptExample(input={'count': 2}, output='example')])
    PromptContractService.configuration(config)
    PromptContractService.input(config, PromptInput(content='', structured_input={'count': 3}))
    with pytest.raises(DomainError):
        PromptContractService.input(config, PromptInput(content='', structured_input={'count': 'bad'}))
    examples = PromptRenderer.examples(config, PromptContext(thread_id='t', policy_id=None, scenario='general'))
    assert len(examples) == 2 and 'count' in examples[0]['content']


def test_user_schema_does_not_validate_trusted_context_envelope():
    config = modern(input_schema={"type": "string"})
    PromptContractService.configuration(config)
    PromptContractService.input(config, PromptInput(content="hello"))
    with pytest.raises(DomainError):
        PromptContractService.input(config, PromptInput(content="hello", structured_input={}))
    invalid = modern(task_template="{unknown} {input}")
    with pytest.raises(DomainError) as error:
        PromptContractService.configuration(invalid)
    assert error.value.code == "AGENT_TEMPLATE_INVALID"


def test_recursive_or_unresolved_refs_fail_as_safe_domain_errors():
    for schema in ({"$ref":"#"}, {"$ref":"#/$defs/missing"}):
        with pytest.raises(DomainError) as error:
            PromptContractService.validate_value(schema, {}, "AGENT_INPUT_INVALID")
        assert error.value.code in {"INVALID_AGENT_SCHEMA", "AGENT_INPUT_INVALID"}


@pytest.mark.parametrize("value", [
    PromptInput(content="中" * 22000),
    PromptInput(content="", structured_input={"text": "x" * 65535}),
    PromptInput(content="中" * 11000, structured_input={"text": "中" * 11000}),
])
def test_message_projection_rejects_utf8_overflow_before_persistence(value):
    config = modern(input_mode="json" if value.structured_input is not None else "text")
    with pytest.raises(DomainError) as failure:
        PromptContractService.input(config, value)
    assert failure.value.code == "PAYLOAD_TOO_LARGE" and failure.value.status_code == 413
    assert "中" not in failure.value.message


def test_projection_exact_byte_limit_and_only_latest_prompt_protocol():
    value = PromptInput(content="中" * 21845)
    assert len(PromptContractService.projection(value).encode()) == 65535
    PromptContractService.input(modern(), value)
    for version in (1, 2, 3):
        raw = AgentConfig().model_dump(mode="json")
        raw["schema_version"] = version
        with pytest.raises(ValidationError):
            AgentConfig.model_validate(raw)
    raw = AgentConfig().model_dump(mode="json")
    raw["prompt"]["protocol_version"] = 1
    with pytest.raises(ValidationError):
        AgentConfig.model_validate(raw)
    created = CreateAgentCommand(name="默认新协议")
    assert created.config.schema_version == 4 and created.config.prompt.protocol_version == 2
