"""CLI 版本、命令白名单、资源边界与状态投影。所有进程仅在临时目录使用替身。"""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_platform.adapters.agent_cli.process import Invocation, PodmanProcess
from agent_platform.adapters.agent_cli.registry import BUILTINS, CliRegistry
from agent_platform.adapters.agent_cli.runtime import CliRuntime
from agent_platform.modules.agent_cli.contracts import (
    CliBinding,
    CliConnect,
    CliDeployment,
    CliId,
    CliLimits,
    CliRelease,
    CliRevision,
    CliState,
    CliUpgrade,
    version_key,
)
from agent_platform.modules.agent_cli.service import CliService
from agent_platform.modules.agents.model_catalog import ModelCatalog
from agent_platform.modules.agents.schemas import AgentConfig, ModelCapabilities
from agent_platform.modules.identity.schemas import Actor
from agent_platform.shared.contracts import DomainError

RELEASE = CliRelease(version="1.10.2", image_id="a" * 64)


def test_semver_precedence_and_approved_target():
    ordered = [
        "1.9.39",
        "1.10.0-1",
        "1.10.0-alpha",
        "1.10.0-alpha.2",
        "1.10.0-alpha.11",
        "1.10.0-alpha.x",
        "1.10.0-rc.1",
        "1.10.0",
        "2.0.0",
    ]
    assert sorted(reversed(ordered), key=version_key) == ordered
    assert version_key("1.0.0+build.7") == version_key("1.0.0")
    deployment = CliDeployment(releases={CliId.CODEX: [RELEASE]})
    for target in ("9.9.9", "latest", "1.10.2;id", "1.10.2+build", "1.10.1"):
        with pytest.raises(DomainError, match="批准版本"):
            deployment.target(CliId.CODEX, target)
    with pytest.raises(ValidationError):
        CliDeployment(releases={CliId.CODEX: [RELEASE, RELEASE]})
    with pytest.raises(ValidationError):
        CliRelease(version="1.2.3", image_id="registry/name:latest")


@pytest.mark.parametrize(
    "version", ["1.2", "1.02.3", "0.1.2-00", "1.2.3-rc..1", "1.0.1\n", "v1.2.3", "../../bad"]
)
def test_reject_invalid_versions(version: str):
    with pytest.raises(ValidationError):
        CliRelease(version=version, image_id=RELEASE.image_id)


@pytest.mark.parametrize(
    "change",
    [
        {"model_id": "--config"},
        {"model_id": "foo;cat"},
        {"model_id": "../x"},
        {"cli": "shell"},
        {"api_key": "abc\nOTHER=bad"},
        {"image_id": RELEASE.image_id},
        {"path": "/tmp/test"},
        {"args": ["--full-auto"]},
        {"tenant_id": "other"},
    ],
)
def test_request_cannot_supply_options_identity_or_installation(change):
    with pytest.raises(ValidationError):
        CliConnect.model_validate(
            {
                "cli": "codex",
                "version": RELEASE.version,
                "model_id": "gpt",
                "name": "测试",
                "api_key": "fake",
                **change,
            }
        )
    with pytest.raises(ValidationError):
        CliUpgrade.model_validate(
            {"target_version": RELEASE.version, "expected_revision": 1, **change}
        )


def test_scope_and_registry_fail_closed():
    actor = Actor(
        id="1", tenant_id="a", username="test", internal_id=1, permissions=frozenset({"read"})
    )
    with pytest.raises(DomainError, match="权限"):
        CliService.authorize(actor)
    with pytest.raises(DomainError, match="人工"):
        CliService.authorize(
            actor.model_copy(
                update={"kind": "service", "permissions": frozenset({"read", "connections.manage"})}
            )
        )
    with pytest.raises(ValueError, match="重复"):
        CliRegistry([*BUILTINS, BUILTINS[0]])
    for cli in (CliId.CURSOR, CliId.AIDER):
        with pytest.raises(DomainError, match="仅支持安装探测"):
            CliRegistry().require(cli)
    with pytest.raises(DomainError, match="纯文本"):
        ModelCatalog.require(
            {"provider": "cli", "capabilities": ModelCapabilities.unverified().model_dump()},
            AgentConfig.for_creation(),
        )


@pytest.fixture
def fake_podman(tmp_path: Path, monkeypatch):
    """进程只记录模型参数和变量名称，不保存秘密或请求正文。"""
    executable = tmp_path / "podman"
    record = tmp_path / "args.json"
    executable.write_text(f"""#!{sys.executable}
import json,sys,os,time
from pathlib import Path
if sys.argv[1]=='rm':
    Path({str(record.with_suffix(".rm"))!r}).write_text(json.dumps([sys.argv,os.getpid(),os.getpgrp()]))
    sys.exit(0)
if '--version' in sys.argv:
    assert '--network=none' in sys.argv
    assert not any('API_KEY' in key for key in os.environ)
    print('codex-cli 1.10.2')
    sys.exit(0)
action=sys.stdin.read()
Path({str(record)!r}).write_text(json.dumps([sys.argv, list(os.environ)]))
if action=='timeout':
    time.sleep(15)
if action=='oversize':
    print('X' * {CliLimits.OUTPUT_BYTES + 1})
elif action=='auth':
    print('invalid_api_key sensitive-key', file=sys.stderr)
    sys.exit(1)
else:
    print('OK')
""")
    executable.chmod(0o700)
    monkeypatch.setattr("os.geteuid", lambda: 1000)
    monkeypatch.setenv("AGENT_PLATFORM_SECRET_KEY", "server-secret")
    monkeypatch.setattr(PodmanProcess, "BINARY", str(executable))
    return record


@pytest.mark.parametrize(
    ("cli", "expected", "key"),
    [
        (CliId.CODEX, "exec", "CODEX_API_KEY"),
        (CliId.CLAUDE, "--bare", "ANTHROPIC_API_KEY"),
        (CliId.GEMINI, "--output-format", "GEMINI_API_KEY"),
        (CliId.OPENCODE, "openai/demo", "OPENAI_API_KEY"),
        (CliId.QWEN, "--core-tools", "OPENAI_API_KEY"),
        (CliId.KIMI, "--agent-file", "KIMI_MODEL_API_KEY"),
        (CliId.CODEBUDDY, "--tools", "CODEBUDDY_API_KEY"),
    ],
)
async def test_fixed_entry_argv_and_isolated_environment(cli, expected, key, fake_podman):
    adapter = CliRegistry().require(cli)
    call = Invocation(
        adapter=adapter,
        release=RELEASE,
        model="demo",
        prompt=b"$(id) --bad",
        key="sensitive-key",
        seconds=5,
    )
    assert await PodmanProcess().run(call) == "OK"
    argv, env = json.loads(fake_podman.read_text())
    assert expected in argv and f"--entrypoint={adapter.executable}" in argv
    assert "--env=HOME=/home/agent" in argv
    assert {"--init", "--stop-timeout=0", "--read-only-tmpfs=false", "--memory-swap=1g"} <= set(
        argv
    )
    for mount in ("/tmp", "/home/agent"):
        assert f"--tmpfs={mount}:rw,nosuid,nodev,noexec,size=128m,mode=1777" in argv
    for name in PodmanProcess.UNSET_ENV:
        assert argv.index(f"--unsetenv={name}") < argv.index(f"--env={key}")
    assert "--unsetenv-all" in argv and "--http-proxy=false" in argv
    if cli == CliId.QWEN:
        assert "--disabled-slash-commands" in argv
        assert argv[argv.index("--core-tools") + 1] == "NoTools"
        assert "--safe-mode" not in argv and "--allowed-mcp-server-names" in argv
        assert "--env=OPENAI_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1" in argv
        assert (
            f"--mount=type=bind,src={PodmanProcess.QWEN_POLICY},dst=/etc/agent-qwen,ro=true" in argv
        )
    if cli == CliId.KIMI:
        assert {
            "--stdin",
            "--prompt",
            "--env=KIMI_MODEL_NAME=demo",
            "/etc/agent-kimi/answer.md",
        } <= set(argv)
        assert "--env=KIMI_MODEL_BASE_URL=https://api.moonshot.cn/v1" in argv
        assert (
            f"--mount=type=bind,src={PodmanProcess.KIMI_POLICY},dst=/etc/agent-kimi,ro=true" in argv
        )
    if cli == CliId.CODEBUDDY:
        assert {
            "--env=CODEBUDDY_INTERNET_ENVIRONMENT=internal",
            "--strict-mcp-config",
            "--disallowedTools",
            "--verbose",
            "stream-json",
        } <= set(argv)
        assert argv[argv.index("--tools") + 1] == ""
        assert json.loads(argv[argv.index("--mcp-config") + 1]) == {"mcpServers": {}}
    if cli == CliId.GEMINI:
        assert "--env=GEMINI_CLI_TRUST_WORKSPACE=true" in argv
        assert "--env=GEMINI_CLI_SYSTEM_SETTINGS_PATH=/etc/gemini-cli/settings.json" in argv
        assert (
            f"--mount=type=bind,src={PodmanProcess.GEMINI_POLICY},dst=/etc/gemini-cli,ro=true"
            in argv
        )
    if cli == CliId.OPENCODE:
        assert argv[argv.index("--title") + 1] == "Agent"
        assert "--env=OPENCODE_DISABLE_MODELS_FETCH=true" in argv
    assert RELEASE.image_id in argv and "--pull=never" in argv and "--read-only" in argv
    assert f"--env={key}" in argv and key in env and "AGENT_PLATFORM_SECRET_KEY" not in env
    assert "sensitive-key" not in repr(call) + str(argv) and "$(id)" not in str(argv)


async def test_probe_revoke_timeout_output_and_auth(fake_podman):
    runtime = CliRuntime(
        CliDeployment(releases={CliId.CODEX: [RELEASE]}, request_seconds=1, concurrency=1)
    )
    presets = await runtime.presets()
    assert {item.cli for item in presets if item.version} == {CliId.CODEX}
    assert next(item for item in presets if item.cli == CliId.CODEX).state == CliState.INSTALLED
    assert all(item.state == CliState.UNKNOWN for item in presets if item.cli != CliId.CODEX)
    binding = CliBinding(cli=CliId.CODEX, release=RELEASE, model_id="demo")
    for prompt, code in (
        ("auth", "CLI_AUTH"),
        ("oversize", "CLI_OUTPUT_LIMIT"),
        ("timeout", "CLI_TIMEOUT"),
    ):
        with pytest.raises(DomainError) as error:
            await runtime.complete(binding, "sensitive-key", prompt)
        assert error.value.code == code and "sensitive-key" not in str(error.value)
    assert (await runtime.verify(binding, "sensitive-key")).state == CliState.AVAILABLE
    async with runtime.slots:
        with pytest.raises(DomainError, match="名额已满"):
            await runtime.complete(binding, "sensitive-key", "no-op")
    runtime.deployment.releases.clear()
    with pytest.raises(DomainError, match="未批准"):
        await runtime.complete(binding, "sensitive-key", "no-op")


async def test_cancel_releases_slot(fake_podman):
    started = asyncio.Event()

    class ObservedProcess(PodmanProcess):
        async def _exchange(self, process: asyncio.subprocess.Process, prompt: bytes) -> str:
            if prompt:
                started.set()
            return await super()._exchange(process, prompt)

    runtime = CliRuntime(
        CliDeployment(releases={CliId.CODEX: [RELEASE]}, concurrency=1), process=ObservedProcess()
    )
    binding = CliBinding(cli=CliId.CODEX, release=RELEASE, model_id="demo")
    request = asyncio.create_task(runtime.complete(binding, "sensitive-key", "timeout"))
    async with asyncio.timeout(5):
        await started.wait()
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
    assert not runtime.slots.locked()
    argv, pid, group = json.loads(fake_podman.with_suffix(".rm").read_text())
    assert argv[1:4] == ["rm", "--force", "--time=0"] and argv[4].startswith("agent-cli-")
    assert pid == group


def test_structured_replies_and_secrets():
    registry = CliRegistry()
    gemini = registry.require(CliId.GEMINI)
    opencode = registry.require(CliId.OPENCODE)
    assert (
        gemini.reply('{"response":"OK","stats":{"tools":{"totalCalls":0,"byName":{}}}}', "fake")
        == "OK"
    )
    assert (
        opencode.reply(
            '{"type":"reasoning","part":{"text":"hidden"}}\n{"type":"text","part":{"text":"OK"}}',
            "fake",
        )
        == "OK"
    )
    for adapter, raw in [
        (gemini, '{"response":"secret"}'),
        (opencode, '{"type":"error"}'),
        (gemini, '{"response":"OK","error":"secret"}'),
        (gemini, "secret"),
        (registry.require(CliId.CODEX), "secret"),
    ]:
        with pytest.raises(DomainError) as error:
            adapter.reply(raw, "secret")
        assert "secret" not in str(error.value)


async def test_rootful_process_is_rejected(fake_podman, monkeypatch):
    monkeypatch.setattr("os.geteuid", lambda: 0)
    runtime = CliRuntime(CliDeployment(releases={CliId.CODEX: [RELEASE]}))
    item = next(item for item in await runtime.presets() if item.cli == CliId.CODEX)
    assert item.state == CliState.ERROR and "rootless" in item.guidance
    assert not fake_podman.exists()


@pytest.mark.parametrize(
    "tools",
    [
        None,
        {},
        {"totalCalls": 0},
        {"totalCalls": False, "byName": {}},
        {"totalCalls": 1, "byName": {}},
        {"totalCalls": 0, "byName": {"shell": {}}},
        {"totalCalls": 0, "totalSuccess": 1, "byName": {}},
        {"totalCalls": 0, "totalDecisions": {"accept": 1}, "byName": {}},
    ],
)
def test_gemini_requires_explicit_proof_of_no_tools(tools):
    raw = json.dumps({"response": "OK", "stats": {"tools": tools}})
    with pytest.raises(DomainError) as error:
        CliRegistry().require(CliId.GEMINI).reply(raw, "private")
    assert error.value.code == "CLI_RESPONSE"


async def test_missing_gemini_policy_blocks_startup(fake_podman, tmp_path, monkeypatch):
    import tomllib

    policy = PodmanProcess.GEMINI_POLICY
    rule = tomllib.loads((policy / "policies/deny.toml").read_text())["rule"][0]
    assert rule == {"toolName": "*", "decision": "deny", "priority": 999}
    assert json.loads((policy / "settings.json").read_text())["tools"]["core"] == [
        "__agent_platform_no_tool__"
    ]
    monkeypatch.setattr(PodmanProcess, "GEMINI_POLICY", tmp_path)
    with pytest.raises(DomainError, match="禁工具"):
        await PodmanProcess().run(
            Invocation(adapter=CliRegistry().require(CliId.GEMINI), release=RELEASE, seconds=5)
        )
    assert not fake_podman.exists()


@pytest.mark.parametrize(
    ("entry", "mode"),
    [
        (".", 0o777),
        ("policies", 0o775),
        ("policies/deny.toml", 0o664),
        (".", 0o754),
        (".", 0o751),
        ("policies", 0o754),
        ("policies", 0o751),
        ("settings.json", 0o640),
        ("policies/deny.toml", 0o640),
    ],
)
async def test_gemini_policy_requires_container_access(
    fake_podman, tmp_path, monkeypatch, entry, mode
):
    """仅在副本撤去读取或遍历位，或加入组、其他用户写权限，宿主进程仍可读。"""
    import shutil
    from unittest.mock import AsyncMock

    policy = tmp_path / "policy"
    await asyncio.to_thread(shutil.copytree, PodmanProcess.GEMINI_POLICY, policy)
    await asyncio.to_thread((policy / entry).chmod, mode)
    monkeypatch.setattr(PodmanProcess, "GEMINI_POLICY", policy)
    spawn = AsyncMock(side_effect=AssertionError("策略不可读时不能启动 Podman"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    with pytest.raises(DomainError) as error:
        await PodmanProcess().run(
            Invocation(adapter=CliRegistry().require(CliId.GEMINI), release=RELEASE, seconds=5)
        )
    assert (error.value.code, error.value.status_code) == ("CLI_POLICY", 503)
    spawn.assert_not_called()


def test_version_length_rejected_before_regex(monkeypatch):
    over = "1.2.3-" + "x" * CliLimits.MAX_VERSION
    monkeypatch.setattr(CliLimits, "VERSION", None)
    with pytest.raises(ValueError, match="过长"):
        version_key(over)
    with pytest.raises(ValidationError) as invalid:
        CliRelease(version=over, image_id=RELEASE.image_id)
    assert invalid.value.errors()[0]["type"] == "string_too_long"


async def test_directory_singleflight_ttl_and_independent_capacity(monkeypatch):
    from types import SimpleNamespace

    clock = 0
    monkeypatch.setattr(
        "agent_platform.adapters.agent_cli.runtime.time", SimpleNamespace(monotonic=lambda: clock)
    )
    entered, resume = asyncio.Event(), asyncio.Event()
    calls = []

    class Process:
        async def run(self, call: Invocation) -> str:
            calls.append(call)
            if len(calls) == 1:
                entered.set()
                await resume.wait()
            return "OK" if call.prompt else f"codex-cli {call.release.version}"

    runtime = CliRuntime(
        CliDeployment(releases={CliId.CODEX: [RELEASE]}, concurrency=1), process=Process()
    )
    async with asyncio.timeout(3):
        directory = asyncio.gather(*(runtime.presets() for _ in range(12)))
        await entered.wait()
        binding = CliBinding(cli=CliId.CODEX, release=RELEASE, model_id="demo")
        assert (await runtime.verify(binding, "sensitive-key")).state == CliState.AVAILABLE
        resume.set()
        results = await directory
    assert len(calls) == 3
    results[0][0].guidance = "不可传播"
    assert (await runtime.presets())[0].guidance != "不可传播" and len(calls) == 3
    clock += runtime.deployment.preset_ttl_seconds
    async with runtime.slots:
        entries = await runtime.presets()
    assert len(calls) == 4
    assert next(item for item in entries if item.cli == CliId.CODEX).state == CliState.INSTALLED
    runtime.deployment.releases.clear()
    assert all(item.state == CliState.UNKNOWN for item in await runtime.presets())


async def test_directory_does_not_compete_with_connection_check(monkeypatch):
    """用事件精确暂停单连接检查，期间目录和业务应各自有可用名额。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from cryptography.fernet import Fernet
    from pydantic import SecretStr

    entered, resume = asyncio.Event(), asyncio.Event()
    calls = []

    async def run(call: Invocation) -> str:
        calls.append(call)
        if len(calls) == 1:
            entered.set()
            await resume.wait()
        return "OK" if call.prompt else f"codex-cli {call.release.version}"

    runtime = CliRuntime(
        CliDeployment(releases={CliId.CODEX: [RELEASE]}, concurrency=1), process=Mock(run=run)
    )
    binding = CliBinding(cli=CliId.CODEX, release=RELEASE, model_id="demo")
    settings = Mock(credential_key=SecretStr(Fernet.generate_key().decode()))
    service = CliService(AsyncMock(), settings, runtime)
    monkeypatch.setattr(service, "_read", AsyncMock(return_value=SimpleNamespace(binding=binding)))
    async with asyncio.timeout(3):
        check = asyncio.create_task(service.check("test", CliRevision(expected_revision=1), Mock()))
        try:
            await entered.wait()
            entries = await runtime.presets()
            assert (
                next(item for item in entries if item.cli == CliId.CODEX).state
                == CliState.INSTALLED
            )
            assert (await runtime.verify(binding, "temporary-key")).state == CliState.AVAILABLE
            assert await runtime.presets() == entries and len(calls) == 4
        finally:
            resume.set()
            result = await check
    assert result.state == CliState.INSTALLED


@pytest.mark.parametrize("code", ["CLI_BUSY", "CLI_TIMEOUT", "CLI_RUNTIME", "CLI_VERSION"])
async def test_directory_error_shared_only_in_flight(monkeypatch, code):
    """错误只返回给本轮并发调用者，已过期的正常快照不再复用，下一次立即重试。"""
    from types import SimpleNamespace
    from unittest.mock import Mock

    clock = 0
    monkeypatch.setattr(
        "agent_platform.adapters.agent_cli.runtime.time", SimpleNamespace(monotonic=lambda: clock)
    )
    calls = []

    async def run(call: Invocation) -> str:
        calls.append(call)
        if len(calls) == 2:
            # 让同批请求都进入目录读取，再结束本轮探测。
            await asyncio.sleep(0)
            raise DomainError(code, "临时探测异常", 503)
        return f"codex-cli {call.release.version}"

    runtime = CliRuntime(CliDeployment(releases={CliId.CODEX: [RELEASE]}), process=Mock(run=run))
    expected = await runtime.presets()
    deadline = runtime._preset_cache[CliId.CODEX].deadline
    clock = deadline
    failed = await asyncio.gather(*(runtime.presets() for _ in range(4)))
    assert all(
        next(item for item in page if item.cli == CliId.CODEX).state == CliState.ERROR
        for page in failed
    )
    assert CliId.CODEX not in runtime._preset_cache
    assert len(calls) == 2
    recovered = await runtime.presets()
    assert recovered == expected and runtime._preset_cache[CliId.CODEX].deadline > deadline
    assert await runtime.presets() == recovered and len(calls) == 3


async def test_directory_owner_cancellation_wakes_waiter():
    from unittest.mock import Mock

    entered = asyncio.Event()

    async def run(call: Invocation) -> str:
        if not entered.is_set():
            entered.set()
            await asyncio.Event().wait()
        return f"codex-cli {call.release.version}"

    runtime = CliRuntime(CliDeployment(releases={CliId.CODEX: [RELEASE]}), process=Mock(run=run))
    async with asyncio.timeout(3):
        owner = asyncio.create_task(runtime.presets())
        await entered.wait()
        waiter = asyncio.create_task(runtime.presets())
        await asyncio.sleep(0)
        owner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await owner
        entries = await waiter
    assert next(item for item in entries if item.cli == CliId.CODEX).state == CliState.INSTALLED


@pytest.mark.parametrize("failure", ["rm_unavailable", "rm_timeout", "stalled_pipes"])
async def test_process_reaps_after_failed_cleanup(fake_podman, monkeypatch, failure):
    from unittest.mock import AsyncMock

    hang_cleanup = failure == "rm_timeout"
    created = []
    spawn = asyncio.create_subprocess_exec

    async def observe(*args, **kwargs):
        if args[1] == "rm" and not hang_cleanup:
            raise OSError("不可启动")
        process = await spawn(*args, **kwargs)
        if failure == "stalled_pipes":
            # 模拟超限后仍有其他进程持有写端。两个读取器均不会收到 EOF。
            process.stdout = asyncio.StreamReader()
            process.stderr = asyncio.StreamReader()
            process.stdout.feed_data(b"x" * (CliLimits.OUTPUT_BYTES + 1))
        process.wait = AsyncMock(wraps=process.wait)
        created.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", observe)
    monkeypatch.setattr(PodmanProcess, "CLEANUP_SECONDS", 0.35)
    binary = Path(PodmanProcess.BINARY)
    await asyncio.to_thread(
        binary.write_text,
        (await asyncio.to_thread(binary.read_text)).replace(
            "if sys.argv[1]=='rm':", "if sys.argv[1]=='rm':\n    time.sleep(15)"
        ),
    )
    async with asyncio.timeout(4):
        with pytest.raises(DomainError) as error:
            await PodmanProcess().run(
                Invocation(
                    adapter=CliRegistry().require(CliId.CODEX),
                    release=RELEASE,
                    model="demo",
                    key="temporary-key",
                    prompt=b"timeout",
                    seconds=15 if failure == "stalled_pipes" else 1,
                )
            )
    assert error.value.code == ("CLI_OUTPUT_LIMIT" if failure == "stalled_pipes" else "CLI_TIMEOUT")
    assert len(created) == 1 + int(hang_cleanup)
    for process in created:
        assert process.returncode is not None
        process.wait.assert_awaited()


async def test_parallel_stdin_drain_and_early_exit(fake_podman):
    binary = Path(PodmanProcess.BINARY)
    call = Invocation(
        adapter=CliRegistry().require(CliId.CODEX),
        release=RELEASE,
        model="demo",
        key="temporary-key",
        prompt=b"x" * CliLimits.INPUT_BYTES,
        seconds=3,
    )
    script = await asyncio.to_thread(binary.read_text)
    await asyncio.to_thread(
        binary.write_text,
        script.replace(
            "action=sys.stdin.read()",
            f"print('X'*{CliLimits.OUTPUT_BYTES - 10}, flush=True)\naction=sys.stdin.read()",
        ),
    )
    assert (await PodmanProcess().run(call)).endswith("OK")
    await asyncio.to_thread(
        binary.write_text,
        script.replace(
            "action=sys.stdin.read()", "print('invalid_api_key',file=sys.stderr)\nsys.exit(1)"
        ),
    )
    with pytest.raises(DomainError) as error:
        await PodmanProcess().run(call)
    assert error.value.code == "CLI_AUTH"


async def test_chinese_token_estimate_boundary():
    from agent_platform.adapters.agent_runtime.cli_model import CliChat, CliEndpoint

    class Process:
        async def run(self, call: Invocation) -> str:
            return "答" * length if call.prompt else f"codex-cli {call.release.version}"

    runtime = CliRuntime(CliDeployment(releases={CliId.CODEX: [RELEASE]}), process=Process())
    model = CliChat()
    model.configure(
        CliEndpoint(
            runtime=runtime,
            binding=CliBinding(cli=CliId.CODEX, release=RELEASE, model_id="demo"),
            key="temporary-key",
            max_tokens=512,
        )
    )
    length = 512
    assert (await model.ainvoke("问题")).text == "答" * length
    length += 1
    with pytest.raises(DomainError) as error:
        await model.ainvoke("问题")
    assert error.value.code == "CLI_OUTPUT_LIMIT"


@pytest.mark.parametrize(
    "failure", [DomainError("REVISION_CONFLICT", "修订冲突", 409), RuntimeError("不能返回给调用方")]
)
async def test_upgrade_stream_rollback_before_yield(monkeypatch, failure):
    """入口先预读首条进度。错误行发出前必须结束请求事务并审计。"""
    from unittest.mock import AsyncMock, Mock

    from agent_platform.api.agents import cli as routes
    from agent_platform.modules.agent_cli.contracts import CliProgress

    session = Mock()
    session.in_transaction.return_value = True
    session.rollback = AsyncMock()

    async def steps(*args):
        yield CliProgress(message="开始")
        raise failure

    cli = Mock(session=session, upgrade=steps)
    audit = AsyncMock()
    monkeypatch.setattr(routes, "record_http_rejection", audit)
    stream = await routes.upgrade("connection", cli, Mock(), Mock(), Mock())
    assert "开始" in await anext(stream.body_iterator)
    line = await anext(stream.body_iterator)
    session.rollback.assert_awaited_once()
    audit.assert_awaited_once()
    assert json.loads(line)["status"] == (409 if isinstance(failure, DomainError) else 500)
    assert "不能返回给调用方" not in line
    with pytest.raises(StopAsyncIteration):
        await anext(stream.body_iterator)


async def test_upgrade_disconnect_before_headers_releases_slot():
    from unittest.mock import Mock

    from agent_platform.api.agents import cli as routes
    from agent_platform.modules.agent_cli.contracts import CliProgress

    runtime = CliRuntime(CliDeployment())

    async def steps(*args):
        with runtime.upgrade_slot("id"):
            yield CliProgress(message="开始")

    stream = await routes.upgrade("id", Mock(upgrade=steps), Mock(), Mock(), Mock())

    async def disconnect(message):
        raise RuntimeError("客户端已离线")

    with pytest.raises(RuntimeError, match="离线"):
        await stream({"type": "http", "asgi": {"spec_version": "2.4"}}, Mock(), disconnect)
    with runtime.upgrade_slot("id"):
        pass


@pytest.mark.parametrize("missing", ["read", "edit", "connections.manage"])
async def test_connect_checks_current_permissions_after_verify(monkeypatch, missing):
    from secrets import token_hex
    from unittest.mock import AsyncMock, Mock

    from cryptography.fernet import Fernet

    from agent_platform.bootstrap.config import Settings
    from agent_platform.modules.agents.assets import AgentAssetService
    from agent_platform.modules.identity.session_service import SessionService

    permissions = frozenset({"read", "edit", "connections.manage"})
    actor = Actor(
        id="one", tenant_id="test", internal_id=1, username="person", permissions=permissions
    )
    current = actor.model_copy(update={"permissions": permissions - {missing}})
    operator = AsyncMock(return_value=current)
    create = AsyncMock()
    monkeypatch.setattr(SessionService, "lock_current_actor", operator)
    monkeypatch.setattr(AgentAssetService, "create_cli", create)
    process = Mock(run=AsyncMock(side_effect=["codex-cli 1.10.2", "OK"]))
    runtime = CliRuntime(CliDeployment(releases={CliId.CODEX: [RELEASE]}), process=process)
    command = CliConnect.model_validate(
        {
            "cli": "codex",
            "name": "隔离",
            "version": RELEASE.version,
            "model_id": "demo",
            "api_key": "temporary-key",
        }
    )
    with pytest.raises(DomainError, match="权限"):
        settings = Settings(
            _env_file=None, secret_key=token_hex(16), credential_key=Fernet.generate_key().decode()
        )
        await CliService(AsyncMock(), settings, runtime).connect(command, actor)
    assert process.run.await_count == 2
    operator.assert_awaited_once_with(actor)
    create.assert_not_called()


@pytest.mark.parametrize("cancel_source", ["task", "timeout"])
async def test_podman_cleanup_survives_outer_cancellation(fake_podman, monkeypatch, cancel_source):
    """真实替身进程已启动 rm 后再次取消，断言两次 wait 均已完成才交还调用方。"""
    spawn = asyncio.create_subprocess_exec
    cleaning = asyncio.Event()
    release = asyncio.Event()
    started = asyncio.Event()
    finished = set()

    async def observe(*args, **kwargs):
        process = await spawn(*args, **kwargs)
        original = process.wait

        async def wait():
            if args[1] == "rm":
                cleaning.set()
                await release.wait()
            result = await original()
            finished.add(args[1])
            return result

        process.wait = wait
        return process

    async def blocked(self, process, prompt):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", observe)
    monkeypatch.setattr(PodmanProcess, "_exchange", blocked)
    invocation = Invocation(
        adapter=CliRegistry().require(CliId.CODEX),
        release=RELEASE,
        model="test",
        key="temporary-key",
        prompt=b"timeout",
        seconds=5,
    )
    outer = asyncio.timeout(None)

    async def invoke():
        async with outer:
            await PodmanProcess().run(invocation)

    async with asyncio.timeout(4):
        task = asyncio.create_task(invoke())
        await started.wait()
        task.cancel()
        await cleaning.wait()
        if cancel_source == "task":
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
        else:
            outer.reschedule(asyncio.get_running_loop().time())
        await asyncio.sleep(0.03)
        assert not task.done() and "rm" not in finished
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert finished == {"run", "rm"}
    assert "rm" in fake_podman.with_suffix(".rm").read_text()


@pytest.mark.parametrize("concurrency", [1, 3, 8])
async def test_directory_bounded_order_and_isolated_recovery(concurrency):
    from collections import Counter

    class Probe:
        def __init__(self):
            self.calls = Counter()
            self.active = self.peak = 0

        async def run(self, call):
            cli = call.adapter.cli
            self.calls[cli] += 1
            self.active += 1
            self.peak = max(self.active, self.peak)
            try:
                await asyncio.sleep(0)
                if cli == CliId.KIMI and self.calls[cli] == 1:
                    raise DomainError("CLI_TIMEOUT", "探测超时", 504)
                return call.adapter.version_outputs(call.release.version)[0]
            finally:
                self.active -= 1

    releases = {
        adapter.cli: [
            CliRelease(version=(adapter.supported_versions or ("1.0.0",))[-1], image_id=f"{i:064x}")
        ]
        for i, adapter in enumerate(BUILTINS)
    }
    process = Probe()
    runtime = CliRuntime(CliDeployment(releases=releases, concurrency=concurrency), process=process)
    first = await runtime.presets()
    assert [row.cli for row in first] == list(releases)
    assert [row.cli for row in first if row.state != CliState.INSTALLED] == [CliId.KIMI]
    assert process.peak == min(4, concurrency) and process.active == 0
    assert all(row.state == CliState.INSTALLED for row in await runtime.presets())
    assert process.calls == Counter([*releases, CliId.KIMI])
    runtime.deployment.device_images[CliId.CODEX] = [releases[CliId.CODEX][0].image_id]
    assert [row.cli for row in await runtime.presets() if row.device_available] == [CliId.CODEX]
    assert process.calls == Counter([*releases, CliId.KIMI, CliId.CODEX])
