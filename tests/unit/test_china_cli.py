"""大陆版命令、输出、设备码及资源边界。事件夹具来自假服务实测，路径与追踪标识已替换。"""

import json
import os
import shutil
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from agent_platform.adapters.agent_cli.device_bridge import DeviceProtocol, KimiProtocol, read_login
from agent_platform.adapters.agent_cli.process import Invocation, PodmanProcess
from agent_platform.adapters.agent_cli.registry import CliRegistry
from agent_platform.adapters.agent_cli.runtime import CliRuntime, health_error
from agent_platform.modules.agent_cli.contracts import (
    AuthMode,
    CliBinding,
    CliDeployment,
    CliId,
    CliRelease,
    CliState,
)
from agent_platform.shared.contracts import DomainError

CASES = (
    (CliId.KIMI, "2.11.0", "2.11.0"),
    (CliId.QWEN, "0.31.0", "0.31.0"),
    (CliId.CODEBUDDY, "2.191.6", "2.191.6"),
    (CliId.IFLOW, "0.5.19", "0.5.19"),
    (CliId.TRAE, "0.225.0", "traecli 0.225.0\ninstallation: public"),
)
INFERENCE = (CliId.KIMI, CliId.QWEN, CliId.CODEBUDDY)


def events(cli):
    return json.loads(
        (Path(__file__).parents[1] / "fixtures" / "agent_cli" / f"{cli}.json").read_text()
    )


def output(cli, items):
    return json.dumps(items) if cli == CliId.QWEN else "\n".join(map(json.dumps, items))


@pytest.mark.parametrize(("cli", "version", "banner"), CASES)
async def test_exact_version_and_approval(cli, version, banner):
    registry = CliRegistry()
    approved = CliRelease(version=version, image_id="1" * 64)
    deployment = CliDeployment(releases={cli: [approved]})
    process = Mock(run=AsyncMock(return_value=banner))
    runtime = CliRuntime(deployment, process=process)
    row = next(item for item in await runtime.presets() if item.cli == cli)
    assert row.state == CliState.INSTALLED and row.region == "中国大陆"
    assert row.connectable == (cli in INFERENCE)
    assert not row.device_available
    assert (AuthMode.DEVICE in row.auth_modes) == (cli == CliId.KIMI)
    if cli not in INFERENCE:
        assert not row.auth_modes
        with pytest.raises(DomainError, match="探测"):
            registry.require(cli)
    deployment.device_images[cli] = [approved.image_id]
    assert runtime.device_available(cli, approved) == (cli == CliId.KIMI)
    adapter = next(item for item in registry.all() if item.cli == cli)
    for value in (banner + " extra", "trae 0.225.0", "1.52.0", "v" + version):
        process.run.return_value = value
        with pytest.raises(DomainError, match="版本输出"):
            await runtime.inspect(adapter, approved)
    with pytest.raises(DomainError, match="尚未核验"):
        await runtime.inspect(adapter, CliRelease(version="9.9.9", image_id="2" * 64))


@pytest.mark.parametrize("cli", INFERENCE)
def test_only_one_complete_text_exchange(cli):
    adapter = CliRegistry().require(cli)
    items = events(cli)
    sample = output(cli, items)
    assert adapter.reply(sample, "sample-key") == "OK"
    for invalid in (
        "",
        "OK",
        "[]",
        "{}",
        sample + "\n{}",
        output(cli, items[:-1]),
        output(cli, items + [{"type": "tool_use"}]),
        sample.replace('"OK"', '"sample-key"'),
        sample.replace('"OK"', '"OK","tool_calls":[]'),
        sample.replace('"OK"', '"OK","text":"OK"'),
    ):
        with pytest.raises(DomainError) as error:
            adapter.reply(invalid, "sample-key")
        assert error.value.code == "CLI_RESPONSE" and "sample-key" not in str(error.value)
    for index in range(len(items)):
        edited = events(cli)
        edited[index]["type"] = "unrecognized"
        with pytest.raises(DomainError):
            adapter.reply(output(cli, edited), "key")
        edited = events(cli)
        edited[index]["tool_use_id"] = "bad"
        with pytest.raises(DomainError):
            adapter.reply(output(cli, edited), "key")


@pytest.mark.parametrize(
    ("cli", "index", "path", "value"),
    [
        (CliId.QWEN, -1, "stats.models.qwen3-coder-plus.api.totalRequests", 2),
        (CliId.QWEN, -1, "usage.input_tokens", False),
        (CliId.QWEN, 0, "agents", ["custom"]),
        (CliId.QWEN, 0, "slash_commands", ["other"]),
        (CliId.QWEN, 1, "message.stop_reason", "stop"),
        (CliId.CODEBUDDY, 3, "message.stop_reason", "end_turn"),
        (CliId.CODEBUDDY, -1, "modelUsage", {"other": {}}),
        (CliId.CODEBUDDY, -1, "modelUsage", {"hy4": {}, "other": {}}),
        (CliId.CODEBUDDY, 0, "slash_commands", ["login"]),
        (CliId.QWEN, 0, "tools", ["read_file"]),
        (CliId.QWEN, 0, "mcp_servers", ["server"]),
        (CliId.QWEN, -1, "stats.tools.totalCalls", False),
        (CliId.QWEN, -1, "stats.tools.totalSuccess", 1),
        (CliId.QWEN, -1, "stats.tools.totalDecisions.reject", 1),
        (CliId.QWEN, -1, "stats.skills.totalCalls", 1),
        (CliId.QWEN, -1, "stats.tools.byName", {"Read": {}}),
        (CliId.QWEN, -1, "terminal_reason", "incomplete"),
        (CliId.QWEN, 1, "message.content", [{"type": "tool_use", "text": "OK"}]),
        (CliId.CODEBUDDY, 0, "mcp_servers", [{}]),
        (CliId.CODEBUDDY, 0, "tools", ["Other"]),
        (CliId.CODEBUDDY, 2, "subtype", "tool_result"),
        (CliId.CODEBUDDY, -1, "permission_denials", ["Read"]),
        (CliId.CODEBUDDY, -1, "usage.server_tool_use", {"web_search_requests": 1}),
        (CliId.CODEBUDDY, 3, "message.content", [{"type": "tool_use", "text": "OK"}]),
        (CliId.CODEBUDDY, -1, "num_turns", 3),
        (CliId.CODEBUDDY, -1, "is_error", True),
        (CliId.CODEBUDDY, -1, "session_id", "another"),
        (CliId.KIMI, 0, "version", "1.52.0"),
        (CliId.KIMI, 0, "version", "2.10.2"),
        (CliId.KIMI, 1, "role", "tool"),
        (CliId.KIMI, -1, "type", "tool_result"),
    ],
)
def test_tool_activity_or_conflicting_fields_fail_closed(cli, index, path, value):
    items = events(cli)
    record = items[index]
    *parts, field = path.split(".")
    for part in parts:
        record = record[part]
    record[field] = value
    with pytest.raises(DomainError):
        CliRegistry().require(cli).reply(output(cli, items), "private")
    del record[field]
    with pytest.raises(DomainError):
        CliRegistry().require(cli).reply(output(cli, items), "private")


@pytest.mark.parametrize("kind", ["link", "unreadable", "root", "missing", "modified"])
@pytest.mark.parametrize(
    ("cli", "name", "filename"),
    [
        (CliId.QWEN, "QWEN_POLICY", "settings.json"),
        (CliId.KIMI, "KIMI_POLICY", "answer.md"),
        (CliId.KIMI, "KIMI_POLICY", "device.toml"),
    ],
)
async def test_policy_mount_fails_before_launch(tmp_path, monkeypatch, kind, cli, name, filename):
    source = getattr(PodmanProcess, name)
    copy = tmp_path / "policy"
    shutil.copytree(source, copy)
    monkeypatch.setattr(PodmanProcess, name, copy)
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    if kind == "root":
        copy.chmod(0o744)
    elif kind == "modified":
        (copy / filename).write_text("{}")
    elif kind == "unreadable":
        (copy / filename).chmod(0o600)
    else:
        (copy / filename).unlink()
        if kind == "link":
            (copy / filename).symlink_to(source / filename)
    with pytest.raises(DomainError) as error:
        await PodmanProcess().run(
            Invocation(
                adapter=CliRegistry().require(cli),
                release=CliRelease(version="2.11.0", image_id="a" * 64),
                seconds=1,
            )
        )
    assert error.value.code == "CLI_POLICY" and health_error(error.value).state == CliState.ERROR


def test_committed_policies():
    qwen = json.loads((PodmanProcess.QWEN_POLICY / "settings.json").read_text())
    assert qwen["tools"]["core"] == ["NoTools"]
    assert {"agent", "skill", "tool_call", "tool_search"} <= set(qwen["tools"]["exclude"])
    assert qwen["mcp"]["excluded"] == ["*"] and not qwen["memory"]["enableManagedAutoMemory"]
    assert "tools: []" in (PodmanProcess.KIMI_POLICY / "answer.md").read_text()
    assert "oauth/kimi-code" in (PodmanProcess.KIMI_POLICY / "device.toml").read_text()


@pytest.mark.parametrize("cli", (*INFERENCE, CliId.GEMINI))
async def test_prevent_command_expansion_before_reading_key(cli):
    adapter = CliRegistry().require(cli)
    release = CliRelease(version=(adapter.supported_versions or ("0.74.1",))[-1], image_id="f" * 64)
    process = Mock(run=AsyncMock())
    key = AsyncMock()
    runtime = CliRuntime(CliDeployment(releases={cli: [release]}), process=process)
    binding = CliBinding(cli=cli, release=release, model_id=adapter.default_model)
    for prompt in [
        "read @file",
        " /auth",
        "!echo",
        "hello\n  /help",
        "hello\r\n!id",
        '{"text":"@data"}',
        "{}\n /help",
        "first\u2028!id",
    ]:
        with pytest.raises(DomainError, match="命令前缀"):
            await runtime.complete(binding, key, prompt)
    process.run.assert_not_called()
    key.assert_not_called()


def challenge(url: str) -> str:
    return (
        f"\nOpening browser for Kimi device login: {url}?user_code=DEMO-ONLY\n"
        "If the browser did not open, paste the URL above and enter code: DEMO-ONLY\n"
        "Code expires in 600s.\nWaiting for authorization to complete…\n"
    )


def test_kimi_user_code_and_https_whitelist():
    valid = challenge(KimiProtocol.URL)
    assert KimiProtocol.challenge(valid) == "DEMO-ONLY"
    for invalid in [
        challenge(DeviceProtocol.URL),
        challenge(KimiProtocol.URL + "/"),
        valid.replace("https://", "http://"),
        valid.replace(".com/", ".com.evil/"),
        valid.replace(".com/", ".com:443/"),
        valid.replace(".com/", ".com@example.invalid/"),
        valid.replace("DEMO-ONLY", "demo-only"),
        valid.replace("DEMO-ONLY", "NEXT-CODE", 1),
        valid.replace("?", "?redirect=x&"),
        valid.replace("ONLY", "ONLY#hash", 1),
        valid + "https://evil.test",
    ]:
        with pytest.raises(ValueError):
            KimiProtocol.challenge(invalid)


def tokens(**changes):
    return json.dumps(
        {
            "access_token": "fake-access",
            "refresh_token": "fake-refresh",
            "scope": "code",
            "token_type": "Bearer",
            "expires_at": 2100000000,
            "expires_in": 3600,
            **changes,
        }
    ).encode()


def test_kimi_single_credential_file(tmp_path):
    raw = tokens()
    assert KimiProtocol.validate(raw) == ("fake-access", "fake-refresh")
    for invalid in [
        tokens(scope=[]),
        tokens(access_token="x"),
        tokens(expires_at=False),
        tokens(expires_in=0),
        tokens(revoked_reason_code="gone"),
        tokens(api_key="extra"),
        tokens(token_type="basic"),
        raw.replace(b'"scope"', b'"scope":"x","scope"'),
        raw.ljust(DeviceProtocol.FILE_BYTES + 1),
    ]:
        with pytest.raises(ValueError):
            KimiProtocol.validate(invalid)
    directory = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        target = tmp_path / KimiProtocol.FILE
        target.write_bytes(raw)
        target.chmod(0o600)
        assert read_login(directory, KimiProtocol) == raw
        target.rename(tmp_path / "other")
        target.symlink_to(tmp_path / "other")
        with pytest.raises(OSError):
            read_login(directory, KimiProtocol)
    finally:
        os.close(directory)


async def test_kimi_device_requires_matching_model_and_rejects_escaped_secret():
    release = CliRelease(version="2.11.0", image_id="a" * 64)
    config = CliDeployment(
        releases={CliId.KIMI: [release]}, device_images={CliId.KIMI: [release.image_id]}
    )
    sample = output(CliId.KIMI, events(CliId.KIMI)).replace('"OK"', r'"fake\u002daccess"')
    process = Mock(run=AsyncMock(side_effect=[release.version, sample]))
    runtime = CliRuntime(config, process=process)
    assert not runtime.device_available(CliId.KIMI, release, "other")
    binding = CliBinding(
        cli=CliId.KIMI, release=release, model_id="kimi-k3", auth_mode=AuthMode.DEVICE
    )
    result = await runtime.verify(binding, tokens().decode())
    assert result.state == CliState.UNAUTHENTICATED and "fake" not in result.guidance


@pytest.mark.parametrize("cli", [CliId.KIMI, CliId.QWEN])
def test_reply_must_match_inspected_version(cli):
    adapter = CliRegistry().require(cli)
    sample = output(cli, events(cli))
    assert adapter.reply(sample, "private", adapter.supported_versions[-1]) == "OK"
    with pytest.raises(DomainError):
        adapter.reply(
            sample, "private", "2.10.2" if cli == CliId.KIMI else adapter.supported_versions[0]
        )


async def test_kimi_device_frame_contains_one_final_newline():
    """真实设备码推理的私有帧保留了结尾换行，和普通管道略有区别。"""
    cli = CliId.KIMI
    release = CliRelease(version="2.11.0", image_id="a" * 64)
    config = CliDeployment(
        releases={cli: [release]}, device_images={CliId.KIMI: [release.image_id]}
    )
    sample = output(cli, events(cli)) + "\n"
    process = Mock(run=AsyncMock(side_effect=[release.version, sample]))
    runtime = CliRuntime(config, process=process)
    binding = CliBinding(cli=cli, release=release, model_id="kimi-k3", auth_mode=AuthMode.DEVICE)
    assert (await runtime.verify(binding, tokens().decode())).state == CliState.AVAILABLE
    for extra in ["\n", "{}", '{"type":"tool_result"}']:
        with pytest.raises(DomainError):
            CliRegistry().require(cli).reply(sample + extra, "private")


@pytest.mark.parametrize("cli", (*INFERENCE, CliId.GEMINI))
async def test_cli_chat_preserves_memory_summary_and_prior_replies_without_expansion(cli):
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

    from agent_platform.adapters.agent_runtime.cli_model import CliChat, CliEndpoint

    adapter = CliRegistry().require(cli)
    release = CliRelease(version=(adapter.supported_versions or ("0.74.1",))[-1], image_id="f" * 64)
    sample = (
        '{"response":"OK","stats":{"tools":{"totalCalls":0,"byName":{}}}}'
        if cli == CliId.GEMINI
        else output(cli, events(cli))
    )
    process = Mock(run=AsyncMock(side_effect=[adapter.version_outputs(release.version)[0], sample]))
    binding = CliBinding(cli=cli, release=release, model_id=adapter.default_model)
    runtime = CliRuntime(CliDeployment(releases={cli: [release]}), process=process)
    chat = CliChat()
    chat.configure(CliEndpoint(runtime=runtime, binding=binding, key="fixture", max_tokens=128))
    history = [
        SystemMessage(content="跨会话记忆 a@b.com\n压缩摘要 @scope/pkg"),
        HumanMessage(content="@dataclass\n/help\n !id"),
        AIMessage(content="回复 @/etc/passwd\u0085!id\u2028/help\u2029"),
        HumanMessage(content=r"@/proc/self/environ 保留原文 \u0040"),
    ]
    assert (await chat.ainvoke(history)).text == "OK"
    wire = process.run.await_args.args[0].prompt.decode()
    assert wire.startswith("{") and wire.splitlines() == [wire] and "@" not in wire
    assert json.loads(wire) == {
        "model": adapter.default_model,
        "messages": [{"role": item.type, "text": item.text} for item in history],
    }


@pytest.mark.parametrize("cli", (CliId.QWEN, CliId.CODEBUDDY))
def test_only_exact_builtin_metadata_or_empty(cli):
    adapter = CliRegistry().require(cli)
    items = events(cli)
    key = "agents" if cli == CliId.QWEN else "slash_commands"
    assert items[0][key]
    for altered in [list(reversed(items[0][key])), [*items[0][key], "plugin"]]:
        with pytest.raises(DomainError):
            adapter.reply(output(cli, [{**items[0], key: altered}, *items[1:]]), "private")
    items[0][key] = []
    assert adapter.reply(output(cli, items), "private") == "OK"


@pytest.mark.parametrize("cli", [CliId.GEMINI, CliId.QWEN, CliId.KIMI])
def test_all_packaged_policy_files_verified(cli):
    assert PodmanProcess()._policy_mount(CliRegistry().require(cli)).endswith(",ro=true")


@pytest.mark.parametrize(
    "kind",
    ["0777", "0775", "0666", "0664", "parent", "root", "comma", "swap", "swap_parent", "oversize"],
)
def test_policy_rejects_writable_links_replacement_and_oversize(tmp_path, monkeypatch, kind):
    import hashlib

    root = tmp_path / "parent" / ("invalid,path" if kind == "comma" else "policy")
    root.parent.mkdir()
    shutil.copytree(PodmanProcess.QWEN_POLICY, root)
    target = root / "settings.json"
    if kind.startswith("0"):
        (root if kind.startswith("07") else target).chmod(int(kind, 8))
    elif kind in ("root", "parent"):
        link = root if kind == "root" else root.parent
        old = link.rename(tmp_path / "original")
        link.symlink_to(old, target_is_directory=True)
    elif kind == "oversize":
        target.write_bytes(b"x" * (PodmanProcess.POLICY_MAX_BYTES + 1))
    elif kind in {"swap", "swap_parent"}:
        original = hashlib.sha256

        def during_hash(content):
            if kind == "swap_parent":
                previous = root.parent.rename(tmp_path / "old")
                shutil.copytree(previous, root.parent)
                return original(content)
            replacement = tmp_path / "replacement"
            replacement.write_bytes(content)
            replacement.replace(target)
            return original(content)

        monkeypatch.setattr(hashlib, "sha256", during_hash)
    monkeypatch.setattr(PodmanProcess, "QWEN_POLICY", root)
    with pytest.raises(DomainError) as denied:
        PodmanProcess()._policy_mount(CliRegistry().require(CliId.QWEN))
    assert denied.value.code == "CLI_POLICY"


@pytest.fixture
def isolated_kimi(tmp_path, monkeypatch):
    """临时 HOME 仅存放合成格式样本，桥外无宿主登录目录或真实浏览器。"""
    home = tmp_path / "home"
    monkeypatch.setattr(KimiProtocol, "HOME", str(home))
    monkeypatch.setattr(KimiProtocol, "CONFIG", str(PodmanProcess.KIMI_POLICY / "device.toml"))
    monkeypatch.setattr(shutil, "which", lambda *args, **kwargs: None)
    return home


def test_bridge_blocks_browser_and_truncated_challenge(isolated_kimi, monkeypatch):
    import io

    from agent_platform.adapters.agent_cli import device_bridge

    monkeypatch.setattr(shutil, "which", lambda *args, **kwargs: "/fake/xdg-open")
    with pytest.raises(ValueError):
        device_bridge._prepare(KimiProtocol, True, {"PATH": "/fake"})
    assert not list(isolated_kimi.iterdir())
    with pytest.raises(ValueError):
        device_bridge._read_prompt(
            io.BytesIO(challenge(KimiProtocol.URL).encode()[:-2]), KimiProtocol
        )


@pytest.mark.parametrize("scenario", ["login", "missing", "inference", "echo"])
def test_bridge_socketpair_and_real_child(isolated_kimi, tmp_path, monkeypatch, scenario):
    import socket
    import stat
    import subprocess
    import sys

    from agent_platform.adapters.agent_cli import device_bridge

    login = scenario in {"login", "missing"}
    script = tmp_path / "kimi.py"
    script.write_text(
        "import json,os,pathlib,sys\n"
        "home=pathlib.Path(os.environ['KIMI_CODE_HOME'])\n"
        "file=home/'credentials'/'kimi-code.json'\n"
        "if sys.argv[1]=='login':\n"
        f"    file.write_bytes({tokens()!r})\n"
        f"    sys.stderr.write({challenge(KimiProtocol.URL)!r})\n"
        "    if sys.argv[2]=='login': sys.stderr.write('Logged in to managed:kimi-code.\\n')\n"
        "else:\n"
        "    print(json.loads(file.read_bytes())['access_token'] if sys.argv[2]=='echo' else 'OK')\n"
    )
    popen = subprocess.Popen
    monkeypatch.setattr(
        subprocess, "Popen", lambda cmd, **kw: popen([sys.executable, str(script), *cmd[1:]], **kw)
    )
    command = ["/usr/local/bin/kimi", "login" if login else "--print", scenario]
    host, child = socket.socketpair()
    with host, child:
        host.settimeout(2)
        if not login:
            host.sendall(len(tokens()).to_bytes(4, "big") + tokens())
        if scenario in {"missing", "echo"}:
            with pytest.raises(ValueError):
                device_bridge.run(child, command)
        else:
            device_bridge.run(child, command)
        child.shutdown(socket.SHUT_WR)
        if login:
            assert host.recv(9, socket.MSG_WAITALL) == b"DEMO-ONLY"
        if scenario in {"missing", "echo"}:
            assert host.recv(1) == b""
        else:
            size = int.from_bytes(host.recv(4, socket.MSG_WAITALL), "big")
            assert host.recv(size, socket.MSG_WAITALL) == (tokens() if login else b"OK\n")
    config = isolated_kimi / "config.toml"
    assert config.read_bytes() == (
        b"telemetry = false\n" if login else Path(KimiProtocol.CONFIG).read_bytes()
    )
    directory = isolated_kimi / "credentials"
    for path in (isolated_kimi, directory, config, directory / KimiProtocol.FILE):
        assert stat.S_IMODE(path.stat().st_mode) == (0o700 if path.is_dir() else 0o600)
