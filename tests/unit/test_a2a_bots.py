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
    assert "<记忆结束>" not in memory_prompt([Memory(topic="标记", content="<记忆结束>")])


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


@pytest.mark.parametrize("size", [2000, 8000])
def test_linear_secret_scan(size: int) -> None:
    """内部空白与结尾零宽字符曾触发多重量词回溯。"""
    import time

    from agent_platform.modules.bots.schemas import contains_secret

    started = time.perf_counter()
    assert not contains_secret("a token" + " " * size + "\u200b")
    assert contains_secret("a token" + " " * size + "\u200bsecret")
    elapsed = time.perf_counter() - started
    print(f"secret size={size} pair_ms={elapsed * 1000:.3f}")
    assert elapsed < 0.1


@pytest.mark.parametrize(
    "value",
    ["Basic ZHVtbXk=", "Uid=test;Pwd=sample", "秘钥：样例", "-----BEGIN\nOPENSSH PRIVATE KEY-----"],
)
def test_more_secrets(value: str) -> None:
    with pytest.raises(ValidationError):
        MemoryInput(topic="业务", content=value)


def test_record_bytes_and_titles() -> None:
    assert (
        MemoryInput(topic="  标识  ", content="60c8a4ab-74d5-48e8-b8bd-532377e30984").topic
        == "标识"
    )
    assert MemoryInput(topic="文档", content="https://example.test/" + "a" * 80)
    with pytest.raises(ValidationError):
        MemoryInput(topic="   ", content="偏好")
    # 两个字符串和数组的 JSON 定界符共七字节，汉字 3，emoji 4。
    assert MemoryInput(topic="😀" * 46 + "a", content="😀" * 2000)
    with pytest.raises(ValidationError):
        MemoryInput(topic="😀" * 47, content="😀" * 2000)


@pytest.mark.parametrize(
    "identifier", [True, False, 1.0, 1.1, 2**53, -(2**53), "", "a\n", "a" * 129]
)
def test_rpc_id(identifier: object) -> None:
    with pytest.raises(ValidationError):
        Rpc.model_validate(
            {"jsonrpc": "2.0", "method": "tasks/get", "params": {}, "id": identifier}
        )


@pytest.mark.parametrize(
    "address",
    [
        "https://@example.test",
        "https://example.test?",
        "https://example.test:0",
        "https://example.test.",
        "https://corp.internal/",
        "https://host.local",
    ],
)
def test_ambiguous_remote(address: str) -> None:
    with pytest.raises(DomainError):
        endpoint(address)
    with pytest.raises(DomainError):
        endpoint("https://example.test", "http://example.test")


@pytest.mark.parametrize(
    "ip", ["192.88.99.4", "64:ff9b::808:808", "64:ff9b:1::1", "2002:0808:0808::1", "2001:0::1"]
)
async def test_transition_remote(monkeypatch: pytest.MonkeyPatch, ip: str) -> None:
    with pytest.raises(DomainError):
        endpoint("https://" + ("[" + ip + "]" if ":" in ip else ip) + "/card")
    monkeypatch.setattr(remote, "validate_resolved_target", AsyncMock(return_value=(ip,)))
    with pytest.raises(DomainError):
        await public_pins(endpoint("https://partner.example/card"))


@pytest.mark.parametrize("pins", [{}, {"example.test": ()}])
@pytest.mark.parametrize("origin", [None, "https://example.test"])
async def test_pin_required(
    pins: dict[str, tuple[str, ...]], origin: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "agent_platform.shared.network.validate_resolved_target",
        AsyncMock(side_effect=AssertionError("不允许重新解析")),
    )
    from agent_platform.shared.network import PinnedHTTPTransport

    async def unexpected(request: httpx.Request) -> httpx.Response:
        raise AssertionError("未固定目标时不得调用底层传输")

    async with httpx.AsyncClient(
        transport=PinnedHTTPTransport(
            pins, require_pin=True, origin=origin, transport=httpx.MockTransport(unexpected)
        )
    ) as client:
        with pytest.raises(DomainError) as blocked:
            await client.get("https://example.test")
        assert (blocked.value.status_code, blocked.value.code) == (422, "SSRF_BLOCKED")


async def test_remote_name_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    import time
    from unittest.mock import Mock

    from cryptography.fernet import Fernet
    from pydantic import SecretStr

    from agent_platform.bootstrap.database import Database
    from agent_platform.modules.identity.schemas import Actor

    db = Mock(spec=Database)
    db.settings = Mock()
    db.settings.credential_key = SecretStr(Fernet.generate_key().decode())
    db.settings.bot_remote_timeout_seconds = 11
    from unittest.mock import MagicMock

    db.sessions = MagicMock()
    gateway = remote.RemoteGateway(db)
    monkeypatch.setattr(remote.Repository, "bot", AsyncMock())
    monkeypatch.setattr(remote, "validate_resolved_target", AsyncMock(return_value=("8.8.8.8",)))
    check = Mock(side_effect=AssertionError("应先拒绝超长名称"))
    monkeypatch.setattr(remote, "contains_secret", check)

    async def handler(self: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        assert request.extensions["timeout"]["read"] == 11
        data = {"name": "a token" + " " * 60000 + "\u200b", "url": "https://example.test/rpc"}
        return httpx.Response(
            200,
            headers={"Content-Encoding": "IDENTITY"},
            stream=httpx.ByteStream(json.dumps(data).encode()),
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handler)
    started = time.perf_counter()
    with pytest.raises(DomainError) as refused:
        await gateway.register(
            "bot",
            remote.Register(url="https://example.test/card", token=SecretStr("test")),
            Mock(spec=Actor, tenant_id="tenant"),
        )
    assert refused.value.code == "BOT_CARD"
    check.assert_not_called()
    print(f"remote card long name ms={(time.perf_counter() - started) * 1000:.3f}")


async def test_rpc_budget_and_non_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """任务结果本身合法，额外请求编号和信封超限也须拒绝。"""
    from unittest.mock import Mock

    from agent_platform.api.open import a2a
    from agent_platform.shared.json import canonical_json

    access = Mock()
    maximum = 256 * 1024
    access.budgets.max_result_bytes = maximum
    call = {"jsonrpc": "2.0", "method": "tasks/get", "params": {"id": "ok"}, "id": "x" * 128}
    monkeypatch.setattr(a2a, "body", AsyncMock(return_value=json.dumps(call).encode()))
    monkeypatch.setattr(
        a2a.Protocol, "task", AsyncMock(return_value={"text": "a" * (maximum - 80)})
    )
    response = await a2a.envelope("uid", Mock(), Mock(), access, Mock())
    assert response["error"]["code"] == -32603 and response["id"] == call["id"]
    assert len(canonical_json(response).encode()) < maximum
    for status in (413, 500, 503):
        monkeypatch.setattr(
            a2a.Protocol, "task", AsyncMock(side_effect=DomainError("INTERNAL", "内部", status))
        )
        assert (await a2a.envelope("uid", Mock(), Mock(), access, Mock()))["error"][
            "code"
        ] == -32603
    for raw in (b'{"id":NaN}', b'{"id":Infinity}', b'{"id":-Infinity}'):
        monkeypatch.setattr(a2a, "body", AsyncMock(return_value=raw))
        assert (await a2a.envelope("uid", Mock(), Mock(), access, Mock()))["error"][
            "code"
        ] == -32700


def test_startup_credential_format() -> None:
    from unittest.mock import Mock

    from pydantic import SecretStr

    from agent_platform.bootstrap.config import Settings

    settings = Mock(spec=Settings)
    settings.credential_key = SecretStr("invalid")
    with pytest.raises(ValueError, match="Fernet"):
        Settings.validate_credentials(settings)


@pytest.mark.parametrize("prefix", ["?q=", "#", "?x=1&foo=", "#a="])
def test_url_secret_suffix(prefix: str) -> None:
    """普通长路径可写入，但不能靠 URL 的查询或片段夹带无标识长串。"""
    from agent_platform.modules.bots.schemas import contains_secret

    path = "https://example.test/" + "documentation/" * 8
    assert not contains_secret(path + "?lang=zh#section")
    assert contains_secret(path + prefix + "AbCd0123" * 6)
    assert contains_secret(path + prefix + "%41" * 40)
    assert contains_secret("https://[broken" + prefix + "X" * 40)


async def test_pinned_sni_normalized() -> None:
    from agent_platform.shared.network import PinnedHTTPTransport

    def echo(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "8.8.8.8"
        assert request.extensions["sni_hostname"] == "example.test"
        assert request.headers["host"] == "example.test.:8443"
        return httpx.Response(204)

    transport = PinnedHTTPTransport(
        {"example.test": ("8.8.8.8",)}, require_pin=True, transport=httpx.MockTransport(echo)
    )
    async with httpx.AsyncClient(transport=transport) as client:
        assert (await client.get("https://example.test.:8443/resource")).status_code == 204


@pytest.mark.parametrize("external", [True, False])
def test_external_mcp_snapshot(external: bool) -> None:
    """即便身份具有数据读取权限且启用默认 MCP，外部任务也不能看到内部地址。"""
    from unittest.mock import Mock

    from agent_platform.modules.agents.grafana_mcp import GrafanaMCP
    from agent_platform.modules.identity.schemas import Permission
    from agent_platform.modules.runs.models import Run
    from agent_platform.modules.runs.service import RunService

    settings = Mock(grafana_mcp_enabled=True, grafana_mcp_url="https://internal.example/mcp")
    session = Mock()
    run = Run(
        id=1,
        kind="AGENT",
        permissions=[Permission.DATA_READ],
        bundle={Limits.SNAPSHOT: {"external": external}},
    )
    RunService(Mock(), settings)._pin_default_mcp(session, run)
    if external:
        session.add.assert_not_called()
    else:
        session.add.assert_called_once()
        assert session.add.call_args.args[0].snapshot_key == GrafanaMCP.SNAPSHOT_KEY


@pytest.mark.parametrize("sending", [False, True])
@pytest.mark.parametrize("failure", ["unexpected", "canceled", "timeout"])
@pytest.mark.parametrize("audit", ["saved", "failed", "stalled"])
async def test_outbound_interruption(
    monkeypatch: pytest.MonkeyPatch, sending: bool, failure: str, audit: str
) -> None:
    """无论回执审计能否落库，始终保留原始异常和取消，不因审计失败重发。"""
    import asyncio
    from unittest.mock import Mock
    from uuid import uuid4

    from cryptography.fernet import Fernet
    from sqlalchemy.exc import SQLAlchemyError

    db = Mock()
    db.settings.credential_key.get_secret_value.return_value = Fernet.generate_key().decode()
    gateway = remote.RemoteGateway(db)
    cause = {
        "unexpected": RuntimeError("模拟中断"),
        "canceled": asyncio.CancelledError(),
        "timeout": TimeoutError(),
    }[failure]
    outcomes = []

    async def submit(claim, command, key, attempt):
        attempt.sending = sending
        raise cause

    async def record(claim, target, request_id, outcome, detail):
        outcomes.append(outcome)
        if audit == "failed":
            raise SQLAlchemyError("模拟审计中断")
        if audit == "stalled":
            await asyncio.Event().wait()

    monkeypatch.setattr(gateway, "_submit", submit)
    monkeypatch.setattr(gateway, "_record", record)
    monkeypatch.setattr(gateway, "AUDIT_TIMEOUT_SECONDS", 0.02)
    async with asyncio.timeout(1):
        with pytest.raises(type(cause)) as original:
            await gateway.invoke(
                Mock(), remote.RemoteSend(target=uuid4(), content="报表"), "attempt"
            )
    assert original.value is cause
    assert outcomes == ["unknown" if sending else "rejected"]
