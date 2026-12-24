"""官方设备码协议的输入拒绝、私有文件边界和会话生命周期。只使用合成数据。"""

import asyncio
import json
import os
from dataclasses import replace

import pytest

from agent_platform.adapters.agent_cli.device_bridge import DeviceProtocol, read_login
from agent_platform.modules.agent_cli.contracts import CliBinding, CliDeployment, CliId, CliRelease
from agent_platform.modules.agent_cli.logins import LoginOwner, LoginSessions, LoginTarget
from agent_platform.shared.contracts import DomainError


def prompt(url: str = DeviceProtocol.URL, code: str = "DEMO-ONLY") -> str:
    return (
        "1. Open this link in your browser and sign in to your account\n"
        f"   \x1b[34m{url}\x1b[0m\n\n"
        "2. Enter this one-time code (expires in 15 minutes)\n"
        f"   {code}\n"
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://auth.openai.com/codex/device",
        "https://auth.openai.com.evil.test/codex/device",
        "https://auth.openai.com@evil.test/codex/device",
        "https://name@auth.openai.com/codex/device",
        "javascript:alert(1)",
        "https://auth.openai.com:443/codex/device",
        DeviceProtocol.URL + "?redirect_uri=https%3A%2F%2Fevil.test",
        DeviceProtocol.URL + "#state=a",
        DeviceProtocol.URL + "/../other",
        DeviceProtocol.URL + "\nhttps://evil.test",
        DeviceProtocol.URL + "%00",
    ],
)
def test_only_exact_official_url(url):
    assert DeviceProtocol.challenge(prompt()) == "DEMO-ONLY"
    with pytest.raises(ValueError):
        DeviceProtocol.challenge(prompt(url))


@pytest.mark.parametrize(
    "code", ["ABC", "0000-0000-long", "ABCD_EFGH", "abcd-EFGH", "DEMO-ONLY authorization"]
)
def test_only_public_device_code(code):
    with pytest.raises(ValueError):
        DeviceProtocol.challenge(prompt(code=code))


def synthetic():
    return json.dumps(
        {
            "auth_mode": "chatgpt",
            "OPENAI_API_KEY": None,
            "last_refresh": "2026-12-01T00:00:00Z",
            "tokens": {
                "access_token": "sample.access.test",
                "id_token": "sample.id.test",
                "refresh_token": "sample-refresh",
            },
        }
    ).encode()


@pytest.mark.parametrize(
    "malformed",
    [
        b"{}",
        synthetic().replace(b"null", b'"alternate"'),
        synthetic().replace(b'"tokens"', b'"tokens":{}, "tokens"'),
        synthetic().replace(b'"refresh_token"', b'"cookie"'),
        synthetic().replace(b'"chatgpt"', b'"apikey"'),
        b"x" * (DeviceProtocol.FILE_BYTES + 1),
    ],
)
def test_store_rejects_non_login_payloads(malformed):
    with pytest.raises((ValueError, KeyError)):
        DeviceProtocol.validate(malformed)


@pytest.mark.parametrize(
    "kind", ["symlink", "hardlink", "oversized", "fifo", "permissions", "directory", "valid"]
)
def test_only_current_regular_file(tmp_path, kind):
    source = tmp_path / "foreign"
    source.write_bytes(synthetic())
    source.chmod(0o600)
    target = tmp_path / DeviceProtocol.FILE
    if kind == "symlink":
        target.symlink_to(source)
    elif kind == "hardlink":
        target.hardlink_to(source)
    elif kind == "directory":
        target.mkdir()
    elif kind == "fifo":
        os.mkfifo(target)
    else:
        target.write_bytes(
            b"x" * (DeviceProtocol.FILE_BYTES + 1) if kind == "oversized" else synthetic()
        )
        target.chmod(0o644 if kind == "permissions" else 0o600)
    fd = os.open(tmp_path, os.O_DIRECTORY | os.O_RDONLY)
    try:
        if kind == "valid":
            assert read_login(fd) == synthetic()
        else:
            with pytest.raises((ValueError, OSError)):
                read_login(fd)
    finally:
        os.close(fd)


async def test_owner_capacity_timeout_and_cancellation():
    config = CliDeployment(tenant_login_slots=1, login_slots=2)
    # 只缩短测试时钟，不放宽生产配置允许的 5–10 分钟。
    sessions = LoginSessions(config.model_copy(update={"login_seconds": 0.12}))
    owner = LoginOwner("one", 1, "session")
    target = LoginTarget(
        binding=CliBinding(
            cli=CliId.CODEX,
            model_id="sample",
            release=CliRelease(version="1.0.0", image_id="a" * 64),
        )
    )
    stopped = []

    async def wait(item):
        item.challenge("DEMO-ONLY")
        try:
            await asyncio.Event().wait()
        finally:
            stopped.append(item.uid)

    first = sessions.start(owner, target, wait)
    for outsider in [
        replace(owner, tenant="two"),
        replace(owner, operator=2),
        replace(owner, session="two"),
    ]:
        with pytest.raises(DomainError, match="不可用"):
            sessions.require(first.login_id, outsider)
    with pytest.raises(DomainError, match="名额"):
        sessions.start(replace(owner, session="next"), target, wait)
    other = replace(owner, tenant="two")
    second = sessions.start(other, target, wait)
    await asyncio.sleep(0)
    await sessions.dispose(sessions.require(second.login_id, other))
    await asyncio.sleep(0.16)
    assert not sessions.items and stopped == [second.login_id, first.login_id]


@pytest.mark.parametrize(("cli", "version"), [(CliId.CODEX, "0.180.0"), (CliId.KIMI, "2.11.0")])
async def test_device_container_receives_only_private_frame_and_approved_flags(
    tmp_path, monkeypatch, cli, version
):
    """真实子进程验证传输边界。合成凭据只能在私有套接字出现，命令与环境不携带它。"""
    import sys

    from agent_platform.adapters.agent_cli.process import Invocation, PodmanProcess
    from agent_platform.adapters.agent_cli.registry import CliRegistry

    executable = tmp_path / "engine"
    executable.write_text(
        f"""#!{sys.executable}
import os, sys, socket
assert sys.argv[1:3] == ["--runtime=crun", "run"]
required = {{"--pull=never","--init","--read-only","--read-only-tmpfs=false",
            "--memory=1g","--memory-swap=1g","--stop-timeout=0","--network=agent-cli",
            "--log-driver=none","--entrypoint=/usr/bin/python3","a"*64}}
assert required.issubset(sys.argv)
assert len([arg for arg in sys.argv if arg.startswith("--tmpfs=")
            and "noexec,size=128m" in arg]) == 2
assert "sample-refresh" not in str(sys.argv) + str(os.environ)
fd = next(int(arg.split("=")[1]) for arg in sys.argv if arg.startswith("--preserve-fd="))
with socket.socket(fileno=fd) as channel:
    size=int.from_bytes(channel.recv(4, socket.MSG_WAITALL), "big")
    assert b"sample-refresh" in channel.recv(size, socket.MSG_WAITALL)
    assert sys.stdin.read() == "probe"
    channel.sendall((2).to_bytes(4,"big")+b"OK")
"""
    )
    executable.chmod(0o700)
    monkeypatch.setattr(PodmanProcess, "BINARY", str(executable))
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    key = synthetic().decode()
    if cli == CliId.KIMI:
        key = json.dumps(
            {
                "access_token": "sample-access",
                "refresh_token": "sample-refresh",
                "expires_at": 2100000000,
                "expires_in": 3600,
                "scope": "code",
                "token_type": "Bearer",
            }
        )
    request = Invocation(
        adapter=CliRegistry().require(cli),
        release=CliRelease(version=version, image_id="a" * 64),
        seconds=5,
        model="test",
        prompt=b"probe",
        key=key,
        device=True,
    )
    assert await PodmanProcess().run(request) == "OK"


def test_login_session_reference_redacted_from_access_and_audit() -> None:
    """会话引用不进入代理与服务日志，保留动作供定位失败阶段。"""
    from pathlib import Path

    from agent_platform.api.middleware.access_fields import safe_request_path

    prefix = "/admin/platform/agent-cli/logins/"
    assert safe_request_path(prefix + "a" * 32 + "/finish") == prefix + "[redacted]/finish"
    for separator in ("/", "//", "///", "%2f", "%2f%2F", "/%2f/"):
        path = prefix.rstrip("/") + separator + "a" * 32 + "%2Ffinish"
        assert "a" * 32 not in safe_request_path(path)
        assert safe_request_path(path).endswith("/[redacted]/finish")
    config = Path("deploy/nginx/default.conf.template").read_text()
    assert '~*/agent-cli/logins/ "[redacted-path]"' in config
    assert config.index("admin/platform|rpc-api/platform") < config.index("admin|rpc-api|api")


@pytest.mark.parametrize("field", ["account_id", "login_owner_id", "client_id"])
def test_malformed_device_identifiers_are_rejected_before_regex(field):
    obj = json.loads(synthetic())
    if field == "client_id":
        obj["tokens"]["oauth_provenance"] = {"issuer": "https://auth.openai.com", field: 7}
    else:
        obj["tokens"][field] = []
    with pytest.raises(ValueError):
        DeviceProtocol.validate(json.dumps(obj).encode())


@pytest.mark.parametrize("symbol", ['"', "\\"])
def test_escaped_token_near_file_limit_is_rejected(symbol):
    obj = json.loads(synthetic())
    obj["tokens"]["refresh_token"] = symbol * 12000
    raw = json.dumps(obj).encode().ljust(DeviceProtocol.FILE_BYTES)
    with pytest.raises(ValueError):
        DeviceProtocol.validate(raw)


def test_ciphertext_budget_accounts_for_outer_json_escaping():
    from cryptography.fernet import Fernet

    from agent_platform.bootstrap.config import Settings
    from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds

    service = AgentAssetService(
        None,
        Settings(
            _env_file=None, secret_key="x" * 40, credential_key=Fernet.generate_key().decode()
        ),
    )
    raw = synthetic().ljust(DeviceProtocol.FILE_BYTES, b"\t")
    DeviceProtocol.validate(raw)
    with pytest.raises(DomainError) as failure:
        service._encrypt_credential(
            AssetKinds.CLI,
            {
                "device_code": raw.decode(),
                "tenant": "a" * 64,
                "asset": "b" * 36,
                "generation": 2,
                "owner": 1,
            },
        )
    assert failure.value.code == "CLI_CREDENTIAL_LIMIT"


@pytest.mark.parametrize("failure", ["missing", "unknown"])
async def test_device_exchange_distinguishes_engine_and_protocol_failure(monkeypatch, failure):
    import socket

    from agent_platform.adapters.agent_cli.process import Invocation, PodmanProcess
    from agent_platform.adapters.agent_cli.registry import CliRegistry

    async def exchange(process, prompt):
        if failure == "missing":
            raise DomainError("CLI_MISSING", "镜像不存在", 409)
        return ""

    adapter = PodmanProcess()
    monkeypatch.setattr(adapter, "_exchange", exchange)
    call = Invocation(
        adapter=CliRegistry().require(CliId.CODEX),
        release=CliRelease(version="1.0.0", image_id="a" * 64),
        seconds=1,
        device=True,
        challenge=lambda _: None,
    )
    left, right = socket.socketpair()
    with left, right:
        left.setblocking(False)
        if failure == "unknown":
            right.sendall(b"malformed")
        right.shutdown(socket.SHUT_WR)
        with pytest.raises(DomainError) as error:
            await adapter._device_exchange(None, left, call)
    assert (error.value.code, error.value.status_code) == (
        ("CLI_MISSING", 409) if failure == "missing" else ("CLI_FAILED", 502)
    )
    assert "malformed" not in str(error.value)


async def test_login_uses_remaining_time_and_independent_validation_slots():
    from unittest.mock import Mock

    from agent_platform.adapters.agent_cli.runtime import CliRuntime
    from agent_platform.modules.agent_cli.contracts import AuthMode
    from agent_platform.modules.agent_cli.logins import Login

    release = CliRelease(version="1.0.0", image_id="a" * 64)
    config = CliDeployment(
        releases={CliId.CODEX: [release]},
        device_images={CliId.CODEX: [release.image_id]},
        login_slots=1,
        concurrency=1,
    )
    item = Login(
        owner=LoginOwner("test", 1, "a"),
        target=LoginTarget(
            binding=CliBinding(
                cli=CliId.CODEX, model_id="demo", release=release, auth_mode=AuthMode.DEVICE
            )
        ),
        deadline=asyncio.get_running_loop().time() + 2.7,
    )
    calls = []

    async def run(call):
        calls.append(call)
        if call.challenge:
            call.challenge("DEMO-ONLY")
            item.authorized.set()
            return synthetic().decode()
        if call.prompt:
            return "OK"
        return "codex-cli 1.0.0"

    runtime = CliRuntime(config, process=Mock(run=run))
    async with runtime.slots, asyncio.timeout(2):
        assert await runtime.login(item) == synthetic().decode()
    assert len(calls) == 4 and calls[1].seconds == 3
    assert calls[-1].prompt and not runtime._login_slots.locked()


async def test_login_revocation_matches_tenant_operator_and_session():
    """单会话与全账号吊销只回收对应的本地任务，等待它们完成清理。"""
    from agent_platform.modules.identity.session_contracts import SessionRevocation

    sessions = LoginSessions(CliDeployment(login_slots=5, tenant_login_slots=4))
    target = LoginTarget(
        binding=CliBinding(
            cli=CliId.CODEX,
            model_id="sample",
            release=CliRelease(version="1.0.0", image_id="a" * 64),
        )
    )
    stopped = set()

    async def wait(item):
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            stopped.add(item.owner)

    owners = [
        LoginOwner("one", 1, "a"),
        LoginOwner("one", 1, "b"),
        LoginOwner("one", 2, "a"),
        LoginOwner("two", 1, "a"),
    ]
    for owner in owners:
        sessions.start(owner, target, wait)
    await asyncio.sleep(0)
    await sessions.revoke(SessionRevocation("one", 1, "a"))
    assert stopped == {owners[0]}
    await sessions.revoke(SessionRevocation("one", 1, None))
    assert stopped == set(owners[:2])
    assert {item.owner for item in sessions.items.values()} == set(owners[2:])
    await sessions.close()
    assert stopped == set(owners)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/admin/platform/agent-cli", "proxy"),
        ("/rpc-api/platform", "proxy"),
        ("/admin/platform-tools", "reject"),
        ("/RPC-API/Platform/events", "reject"),
        ("/V1/users", "reject"),
        ("/OpenApi", "reject"),
        ("/API/other", "reject"),
        ("/agent-cli", "spa"),
    ],
)
def test_nginx_api_prefixes(path, expected):
    """按模板中正则位置的顺序验证旧前缀拦截与合法代理各自的大小写规则。"""
    import re
    from pathlib import Path

    config = Path("deploy/nginx/default.conf.template").read_text()
    result = "spa"
    for flag, pattern, body in re.findall(r"location (~\*?) (\S+) \{([^}]+)", config):
        if re.search(pattern, path, re.I if flag == "~*" else 0):
            result = "proxy" if "proxy_pass" in body else "reject"
            break
    assert result == expected


def test_cross_vendor_files_and_unknown_dispatch_rejected():
    from agent_platform.adapters.agent_cli.device_bridge import KimiProtocol, device_for

    with pytest.raises(ValueError):
        KimiProtocol.validate(synthetic())
    with pytest.raises(ValueError):
        DeviceProtocol.validate(
            json.dumps(
                {
                    "access_token": "fixture-a",
                    "refresh_token": "fixture-b",
                    "expires_at": 1,
                    "expires_in": 1,
                    "scope": "code",
                    "token_type": "Bearer",
                }
            ).encode()
        )
    with pytest.raises(ValueError):
        device_for("qwen")


def test_secret_vendor_is_required_for_every_mode():
    from pydantic import ValidationError

    from agent_platform.modules.agent_cli.contracts import AuthMode, CliSecret

    for mode in AuthMode:
        params = dict(value="fixture", mode=mode, expected_revision=2)
        with pytest.raises(ValidationError):
            CliSecret.model_validate(params)
        for cli in (CliId.KIMI, CliId.CODEX):
            envelope = CliSecret(cli=cli, **params).envelope("tenant", "uid", 1)
            assert envelope["cli"] == cli.value and envelope["generation"] == 3


def test_device_images_scoped_capacity_legacy_and_ambiguity():
    from pydantic import ValidationError

    from agent_platform.modules.agent_cli.contracts import CliLimits

    entries = [
        CliRelease(version=f"2.11.{i}", image_id=f"{i:064x}") for i in range(CliLimits.MAX_IMAGES)
    ]
    ids = [item.image_id for item in entries]
    shared = {CliId.CODEX: entries, CliId.KIMI: entries}
    both = CliDeployment(releases=shared, device_images={cli: ids for cli in shared})
    assert all(both.device_approved(cli, item) for cli in shared for item in entries)
    only = CliDeployment(releases=shared, device_images={CliId.CODEX: ids})
    assert not only.device_approved(CliId.KIMI, entries[0])
    assert not only.device_approved(CliId.CODEX, entries[0].model_copy(update={"version": "9.9.9"}))
    assert CliDeployment.model_validate(
        {"releases": {CliId.KIMI: entries}, "device_images": ids}
    ).device_images == {CliId.KIMI: ids}
    for releases, images in [
        (shared, ids),
        (shared, {CliId.CODEX: [*ids, "b" * 64]}),
        (shared, {CliId.CODEX: [ids[0], ids[0]]}),
        (shared, {CliId.KIMI: ["f" * 64]}),
        ({CliId.QWEN: entries}, ids),
        ({CliId.QWEN: entries}, {CliId.QWEN: ids}),
        (shared, {CliId.CODEX: ["invalid"]}),
        ({}, ids),
    ]:
        with pytest.raises(ValidationError):
            CliDeployment.model_validate({"releases": releases, "device_images": images})


@pytest.mark.parametrize("fault", [ConnectionResetError, BrokenPipeError])
@pytest.mark.parametrize("missing", [True, False])
async def test_device_exchange_socket_failure_preserves_engine_error(monkeypatch, fault, missing):
    import socket
    from unittest.mock import AsyncMock

    from agent_platform.adapters.agent_cli.process import Invocation, PodmanProcess
    from agent_platform.adapters.agent_cli.registry import CliRegistry

    async def exchange(process, prompt):
        await asyncio.sleep(0.01)
        if missing:
            raise DomainError("CLI_MISSING", "镜像不存在", 409)
        return ""

    adapter = PodmanProcess()
    monkeypatch.setattr(adapter, "_exchange", exchange)
    receive = fault is ConnectionResetError
    monkeypatch.setattr(
        asyncio.get_running_loop(),
        "sock_recv" if receive else "sock_sendall",
        AsyncMock(side_effect=fault),
    )
    call = Invocation(
        adapter=CliRegistry().require(CliId.CODEX),
        release=CliRelease(version="1.0.0", image_id="a" * 64),
        seconds=1,
        device=True,
        challenge=(lambda _: None) if receive else None,
        key="" if receive else synthetic().decode(),
    )
    left, right = socket.socketpair()
    with left, right, pytest.raises(DomainError) as error:
        await adapter._device_exchange(None, left, call)
    assert (error.value.code, error.value.status_code) == (
        ("CLI_MISSING", 409) if missing else ("CLI_FAILED", 502)
    )
