"""原始调用事件的脱敏、有界投影和流式部分输出契约。"""

import json

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

from agent_platform.adapters.agent_runtime.event_payloads import (
    EventOutputBuffer,
    EventPayloadLimits,
    EventPayloadSnapshot,
)
from agent_platform.shared.json import canonical_json


def test_snapshot_redacts_secrets_and_keeps_business_arguments():
    source = {"sql": "select id from sample", "parameters": {"password": "hidden"},
              "headers": {"Authorization": "Bearer secret"}, "max_rows": 20001}
    result = EventPayloadSnapshot.capture(source)
    assert result["redacted"] is True
    assert result["data"]["sql"] == source["sql"]
    assert result["data"]["max_rows"] == 20001
    assert "hidden" not in canonical_json(result)
    assert source["parameters"]["password"] == "hidden"


def test_snapshot_only_exposes_public_message_output():
    message = AIMessage(content=[{"type": "text", "text": "正常输出"},
                                 {"type": "reasoning", "text": "private trace"}],
                        additional_kwargs={"reasoning_content": "private trace"})
    result = EventPayloadSnapshot.capture(message)
    assert "正常输出" in canonical_json(result)
    assert "private trace" not in canonical_json(result)
    assert result["redacted"] is True


def test_snapshot_masks_serialized_credentials_and_handles_nonstring_type():
    message = ToolMessage(content='{"password":"never-expose"}', tool_call_id="call-1")
    assert "never-expose" not in canonical_json(EventPayloadSnapshot.capture(message))
    result = EventPayloadSnapshot.capture({"type": ["arbitrary"], "text": "Bearer secret-value"})
    assert "secret-value" not in canonical_json(result)


def test_snapshot_redacts_escaped_quotes_and_partial_credential_strings():
    secret = 'synthetic-prefix"synthetic-tail'
    complete = json.dumps({"password": secret})
    for value in (complete, complete[:-2], '{"password":"synthetic-prefix secret tail'):
        result = canonical_json(EventPayloadSnapshot.capture(value))
        assert "synthetic-prefix" not in result
        assert "synthetic-tail" not in result
        assert "secret tail" not in result


def test_snapshot_bounds_wide_deep_and_large_payloads():
    recursive = {"self": None}
    recursive["self"] = recursive
    for source in (["中文" * 20000] * 1000, recursive, {str(i): "\\\"" * 10000 for i in range(100)}):
        result = EventPayloadSnapshot.capture(source)
        assert result["truncated"] is True
        assert len(canonical_json(result).encode()) <= EventPayloadLimits.MAX_BYTES


def test_stream_buffer_is_bounded_and_retains_partial_output():
    output = EventOutputBuffer()
    output.append(AIMessageChunk(content="已经输出"))
    for _ in range(1000):
        output.append(AIMessageChunk(content="更多内容" * 500))
    result = output.snapshot()
    assert "已经输出" in canonical_json(result)
    assert result["truncated"] is True
    assert len(canonical_json(result).encode()) <= EventPayloadLimits.MAX_BYTES


def test_unknown_object_never_uses_secret_repr():
    class Sensitive:
        def __repr__(self):
            raise AssertionError("不能通过repr读取秘密")
    assert EventPayloadSnapshot.capture(Sensitive())["truncated"] is True


def test_stream_redacts_credentials_split_across_chunks():
    output = EventOutputBuffer()
    for text in ('{"password":"', 'synthetic-secret', '"} Bear', 'er ', 'auth-secret'):
        output.append(AIMessageChunk(content=text))
    result = canonical_json(output.snapshot())
    assert 'synthetic-secret' not in result
    assert 'auth-secret' not in result
    assert output.snapshot()['redacted'] is True


def test_stream_redacts_fragmented_tool_arguments():
    output = EventOutputBuffer()
    for args in ('{"password":"', 'tool-secret', '"}'):
        output.append(AIMessageChunk(content='', tool_call_chunks=[
            {'index': 0, 'id': None, 'name': None, 'args': args}]))
    assert 'tool-secret' not in canonical_json(output.snapshot())


def test_stream_limits_fragments_within_a_single_message():
    output = EventOutputBuffer()
    fragments = [{'index': 0, 'id': None, 'name': None, 'args': 'a'}
                 for _ in range(EventPayloadLimits.MAX_ITEMS)]
    fragments.append({'index': 0, 'id': None, 'name': None,
                      'args': 'beyond-cap-sentinel'})
    output.append(AIMessageChunk(content='', tool_call_chunks=fragments))
    result = output.snapshot()
    assert result['truncated'] is True
    assert result['data']['tool_calls'][0]['arguments'] == 'a' * EventPayloadLimits.MAX_ITEMS
    assert 'beyond-cap-sentinel' not in canonical_json(result)


def test_snapshot_handles_invalid_unicode_without_interrupting_execution():
    result = EventPayloadSnapshot.capture({"key\ud800": "payload\ud800"})
    assert result["truncated"] is True
    assert len(canonical_json(result).encode()) <= EventPayloadLimits.MAX_BYTES


def test_snapshot_marks_key_truncation_as_partial_evidence():
    result = EventPayloadSnapshot.capture({"x" * (EventPayloadLimits.MAX_KEY + 1): 1})
    assert result["truncated"] is True
