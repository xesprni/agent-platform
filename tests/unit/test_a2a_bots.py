"""离线核对用户契约、资源上限和协议。真实竞争与 SDK 恢复见同名集成测试。"""

import json
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from agent_platform.api.open.a2a import error
from agent_platform.modules.bots import remote
from agent_platform.modules.bots.collaboration import reserve
from agent_platform.modules.bots.items import Progress
from agent_platform.modules.bots.models import Bot, Chain, Memory
from agent_platform.modules.bots.protocol import STATES, Method, Rpc, TaskSend, card
from agent_platform.modules.bots.remote import endpoint, public_pins
from agent_platform.modules.bots.repository import check_enabled, check_revision
from agent_platform.modules.bots.runtime import memory_prompt
from agent_platform.modules.bots.schemas import (
    Delegate,
    Limits,
    MemoryInput,
    Question,
    State,
    Transition,
)
from agent_platform.modules.runs.models import RunStatus
from agent_platform.shared.contracts import DomainError


@pytest.mark.parametrize(
    "value",
    [
        "Bearer abc123",
        "sk-testToken123",
        "Token：123456",
        "api_key = demo",
        "eyJabc.def.ghi",
        "私有密码为xxx",
        "bza_1234567890",
        "ghp_123456789",
        "-----BEGIN RSA PRIVATE KEY-----",
        "sk-\u200btesttoken",
        "password:abc",
    ],
)
def test_memory_secret_boundary(value: str) -> None:
    for field in ("topic", "source", "content"):
        with pytest.raises(ValidationError):
            MemoryInput.model_validate(
                {"topic": "建议", "content": "答复前先核对资料", field: value}
            )


def test_memory_boundaries() -> None:
    facts = [Memory(topic="分类", content="字" * 1900) for _ in range(10)]
    value = memory_prompt(facts)
    assert len(value.encode()) <= Limits.MEMORY_BYTES
    assert json.loads(value) == ["分类", "字" * 1900]
    assert not memory_prompt([])


def test_closed_bot_and_stale_revision() -> None:
    with pytest.raises(DomainError):
        check_enabled(Bot(enabled=False))
    with pytest.raises(DomainError):
        check_revision(2, 1)


@pytest.mark.parametrize(
    ("state", "next_state"),
    [
        (State.PLANNED, State.DONE),
        (State.DONE, State.ACTIVE),
        (State.CANCELED, State.PLANNED),
        (State.NEEDS, State.DONE),
        (State.NEEDS, State.ACTIVE),
        (State.ACTIVE, State.NEEDS),
    ],
)
def test_guarded_transitions(state: State, next_state: State) -> None:
    with pytest.raises(DomainError):
        Progress.validate(state, Transition(revision=1, state=next_state))


def test_confirmation_and_reply() -> None:
    Progress.validate(
        State.ACTIVE,
        Transition(
            revision=1,
            state=State.NEEDS,
            prompt=Question(question="确认吗", context="核验后继续", choices=["继续"]),
        ),
    )
    Progress.validate(State.NEEDS, Transition(revision=2, state=State.ACTIVE, note="继续"))
    with pytest.raises(ValidationError):
        Delegate.model_validate(
            {"kind": "reply", "content": "伪造", "target": "00000000-0000-0000-0000-000000000000"}
        )


def test_chain_cycle_depth_and_fanout() -> None:
    chain = Chain(used=0)
    path = ["A"]
    for target in ("B", "C", "D", "E"):
        path = reserve(chain, path, target)
    with pytest.raises(DomainError, match="重复"):
        reserve(chain, path, "A")
    with pytest.raises(DomainError, match="层级"):
        reserve(chain, path, "F")
    reserve(chain, ["A"], "G")
    assert chain.used == Limits.MESSAGES
    with pytest.raises(DomainError, match="预算"):
        reserve(chain, ["A"], "H")
    assert chain.used == Limits.MESSAGES


def test_agent_card_and_rpc() -> None:
    bot = Bot(name="财务", description="审查", revision=2, uid="public", soul_prompt="private")
    public = card(bot, "https://example.test/")
    assert public.url == "https://example.test/rpc-api/platform/a2a/bots/public"
    assert (
        public.authentication == {"schemes": ["Bearer"]}
        and "private" not in public.model_dump_json()
    )
    assert {m.value for m in Method} == {"tasks/send", "tasks/get", "tasks/cancel"}
    with pytest.raises(ValidationError):
        Rpc.model_validate({"jsonrpc": "1.0", "method": "tasks/send", "params": {}, "id": 1})
    with pytest.raises(ValidationError):
        TaskSend.model_validate(
            {"id": "1", "message": {"role": "agent", "parts": [{"type": "text", "text": "x"}]}}
        )
    assert error(1, -32601, "未知")["id"] == 1


def test_all_run_states_mapped() -> None:
    assert set(STATES) == set(RunStatus)
    assert set(STATES.values()) == {
        "submitted",
        "working",
        "completed",
        "failed",
        "canceled",
        "input-required",
    }
    assert STATES[RunStatus.WAITING_APPROVAL] == "input-required"
    assert STATES[RunStatus.TIMED_OUT] == "failed"


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/card",
        "https://a:b@example.com",
        "https://example.com/?key=secret",
        "https://elsewhere.test/a",
        "https://example.com:4000/a",
        "file:///tmp/agent.json",
    ],
)
def test_origin(url: str) -> None:
    with pytest.raises(DomainError):
        endpoint(url, "https://example.com/card")


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "169.254.169.254",
        "192.168.1.2",
        "::1",
        "fd00::1",
        "::ffff:127.0.0.1",
        "224.0.0.1",
    ],
)
async def test_private_mixed_dns(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    monkeypatch.setattr(
        remote, "validate_resolved_target", AsyncMock(return_value=("8.8.8.8", address))
    )
    with pytest.raises(DomainError):
        await public_pins(httpx.URL("https://partners.test"))


async def test_valid_public_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(remote, "validate_resolved_target", AsyncMock(return_value=("8.8.8.8",)))
    assert await public_pins(endpoint("https://example.test/call")) == {
        "example.test": ("8.8.8.8",)
    }


@pytest.mark.parametrize("response_type", ["redirect", "compressed", "oversize"])
async def test_invalid_remote_response(monkeypatch: pytest.MonkeyPatch, response_type: str) -> None:
    """恶意响应不允许跨站、自动解压或无界读取。"""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from cryptography.fernet import Fernet
    from pydantic import SecretStr

    from agent_platform.bootstrap.database import Database

    db = Mock(spec=Database)
    db.settings = SimpleNamespace(
        bot_remote_timeout_seconds=1, credential_key=SecretStr(Fernet.generate_key().decode())
    )
    gateway = remote.RemoteGateway(db)
    calls = []

    async def handler(self: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        if response_type == "redirect":
            return httpx.Response(307, headers={"Location": "https://elsewhere.test/"})
        if response_type == "compressed":
            return httpx.Response(
                200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(b"{}")
            )
        return httpx.Response(200, stream=httpx.ByteStream(b" " * gateway.MAX_BYTES + b"{}"))

    monkeypatch.setattr(remote, "validate_resolved_target", AsyncMock(return_value=("8.8.8.8",)))
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handler)
    with pytest.raises(DomainError):
        await gateway._fetch(endpoint("https://example.test/card"), "fixture")
    assert len(calls) == 1 and calls[0].host == "8.8.8.8"
