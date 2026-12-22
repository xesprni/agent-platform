"""模型故障分类只依类型/状态/系统错误号，不能通过供应商正文诱导重试。"""
import errno
import socket
import ssl

import httpx
import openai
import pytest

from agent_platform.adapters.agent_runtime.model_attempts import ModelAttemptPolicy


@pytest.mark.parametrize("status,retry", [(429,True),(503,True),(401,False),(403,False),(404,False),(422,False)])
def test_status_is_explicit_not_response_message(status,retry):
    request = httpx.Request("POST", "http://127.0.0.1/synthetic")
    response = httpx.Response(status, request=request)
    error = openai.APIStatusError("retry timeout 503 secret", response=response, body={})
    assert ModelAttemptPolicy.retryable(error) == retry
    assert "secret" not in ModelAttemptPolicy.failure(error).message


@pytest.mark.parametrize("cause,retry", [(OSError(errno.ECONNRESET, "synthetic"), True),
    (socket.gaierror(socket.EAI_AGAIN, "synthetic"),True), (socket.gaierror(socket.EAI_NONAME, "synthetic"),False),
    (ssl.SSLError("synthetic"),False), (ValueError("timeout ECONNRESET"),False)])
def test_connection_cause_chain_is_allowlisted(cause,retry):
    error = openai.APIConnectionError(request=httpx.Request("POST","http://127.0.0.1/synthetic"))
    error.__cause__ = cause
    assert ModelAttemptPolicy.retryable(error) == retry
