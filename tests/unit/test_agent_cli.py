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


def test_structured_replies_and_secrets():
    registry = CliRegistry()
    gemini = registry.require(CliId.GEMINI)
    opencode = registry.require(CliId.OPENCODE)
    assert gemini.reply('{"response":"OK","stats":{}}', "fake") == "OK"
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
