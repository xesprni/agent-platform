"""更新协议、宿主权威版本、Docker 适配器与故障恢复的隔离回归。"""

import asyncio
import base64
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from test_maintenance import (
    IMAGE,
    KEY,
    PREVIOUS,
    PUBLIC,
    RELEASE,
    REPOSITORY,
    TOKEN,
    FakeCompose,
    host,
    settings,
)

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.updates.contracts import (
    ApplyUpdate,
    Instruction,
    Phase,
    Release,
    SignedRelease,
    authenticate_body,
    bearer,
)
from agent_platform.modules.updates.service import UpdateService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.network import validate_resolved_target
from deploy.updater import engine as state
from deploy.updater.compose import Compose, Installed, trusted_path
from deploy.updater.engine import Engine
from tools.release_manifest import sign


def command(engine: Engine, release: Release = RELEASE, current: str = "1.0.1") -> Instruction:
    return Instruction(
        manifest=sign(release, KEY), generation=engine.progress.generation, current=current
    )


def test_authority_and_high_water(tmp_path):
    deployment = FakeCompose()
    deployment.gate.set()
    engine = Engine(host(tmp_path), deployment, initialize=True)
    with pytest.raises(DomainError):
        engine.accept(command(engine, current="0.1.0"))
    engine.accept(command(engine))
    engine.close()
    with pytest.raises(DomainError):
        engine.accept(command(engine))
    again = Engine(host(tmp_path), deployment)
    try:
        for version in ("1.0.0", "1.0.1", "1.0.2", "1.0.2+build"):
            forged = RELEASE.model_copy(
                update={"version": version, "minimum_version": "0.1.0", "image": PREVIOUS}
            )
            with pytest.raises(DomainError):
                again.accept(command(again, forged, "0.1.0"))
        deployment.running = Installed(PREVIOUS, "1.0.1")
        with pytest.raises(DomainError):
            again.accept(command(again))
        with pytest.raises(DomainError):
            again.accept(
                command(
                    again,
                    RELEASE.model_copy(update={"version": "1.0.3", "minimum_version": "1.0.2"}),
                )
            )
        assert deployment.switched == [IMAGE]
        assert json.loads(again.path.read_bytes())["highest_installed_version"] == "1.0.2"
    finally:
        again.close()
    with pytest.raises(ValueError):
        Engine(host(tmp_path), deployment, initialize=True)


@pytest.mark.parametrize("second_fails", [True, False])
def test_consecutive_failures_and_reset(tmp_path, second_fails):
    deployment = FakeCompose(True)
    deployment.gate.set()
    for i in range(2):
        engine = Engine(host(tmp_path), deployment, initialize=i == 0)
        engine.accept(command(engine))
        engine.close()
        journal = json.loads(engine.path.read_bytes())
        assert journal["consecutive_failures"] == (i + 1 if deployment.fail else 0)
        assert (
            journal["installed_version"]
            == journal["highest_installed_version"]
            == ("1.0.1" if deployment.fail else "1.0.2")
        )
        assert journal["installed_image"] == (PREVIOUS if deployment.fail else IMAGE)
        deployment.fail = second_fails
    restarted = Engine(host(tmp_path), deployment)
    assert restarted.progress.manual_recovery is second_fails
    if second_fails:
        with pytest.raises(DomainError):
            restarted.accept(command(restarted))
    restarted.close()


@pytest.mark.parametrize("rollback_ok", [True, False])
def test_terminal_enospc_cannot_loop(tmp_path, monkeypatch, rollback_ok):
    class Fault(FakeCompose):
        def verify(self, version: str) -> None:
            if version == RELEASE.version or not rollback_ok:
                raise TimeoutError

    docker = Fault()
    docker.gate.set()
    engine = Engine(host(tmp_path), docker, initialize=True)
    original = state.persist

    def persist(path, content):
        if json.loads(content)["progress"]["phase"] in ("rolled_back", "failed"):
            raise OSError("disk full")
        original(path, content)

    monkeypatch.setattr(state, "persist", persist)
    engine.accept(command(engine))
    engine.close()
    assert engine.progress.phase == Phase.FAILED and engine.progress.manual_recovery
    for _ in range(2):
        restarted = Engine(host(tmp_path), docker)
        assert restarted.progress.manual_recovery
        with pytest.raises(DomainError):
            restarted.accept(command(restarted))
        restarted.close()
    assert docker.switched == [IMAGE, PREVIOUS]


@pytest.mark.parametrize("name", [".platform-update.lock", ".platform-update.json"])
def test_private_state_files(tmp_path, name):
    docker = FakeCompose()
    with pytest.raises(FileNotFoundError):
        Engine(host(tmp_path), docker)
    engine = Engine(host(tmp_path), docker, initialize=True)
    engine.close()
    path = tmp_path / name
    assert path.stat().st_mode & 0o777 == 0o600
    path.chmod(0o640)
    with pytest.raises(PermissionError):
        Engine(host(tmp_path), docker)
    path.rename(tmp_path / "renamed")
    path.symlink_to(tmp_path / "renamed")
    with pytest.raises(OSError):
        Engine(host(tmp_path), docker)


@pytest.mark.parametrize(
    "field",
    ["installed_version", "installed_image", "highest_installed_version", "consecutive_failures"],
)
def test_missing_state_is_not_reset(tmp_path, field):
    docker = FakeCompose()
    engine = Engine(host(tmp_path), docker, initialize=True)
    engine.close()
    data = json.loads(engine.path.read_bytes())
    del data[field]
    engine.path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        Engine(host(tmp_path), docker)


def test_project_and_socket_permissions(tmp_path, monkeypatch):
    folder = tmp_path / "real"
    folder.mkdir(mode=0o750)
    link = tmp_path / "symlink"
    link.symlink_to(folder, target_is_directory=True)
    project = folder / "project"
    project.mkdir(mode=0o700)
    config = project / "compose.yaml"
    env = project / "image.env"
    config.touch(mode=0o640)
    env.touch(mode=0o600)
    Compose(host(project))
    with pytest.raises(ValueError):
        Compose(host(link / "project"))
    for path in (config, env, project):
        mode = path.stat().st_mode
        path.chmod(mode | 0o020)
        with pytest.raises(ValueError):
            Compose(host(project))
        path.chmod(mode)
    trusted_path(folder, directory=True, socket_parent=True)
    for mode in (0o755, 0o770, 0o751):
        folder.chmod(mode)
        with pytest.raises(ValueError):
            trusted_path(folder, directory=True, socket_parent=True)
    folder.chmod(0o750)
    other = os.geteuid() + 10
    monkeypatch.setattr(os, "geteuid", lambda: other)
    with pytest.raises(ValueError):
        trusted_path(folder, directory=True, socket_parent=True)


def test_real_health_and_stub_docker(tmp_path, monkeypatch):
    class Ready(BaseHTTPRequestHandler):
        result = 200
        version = "1.0.1"
        body = b'{"status":"ready"}'

        def do_GET(self):
            self.send_response(self.result)
            self.send_header("X-Platform-Version", self.version)
            self.send_header("Location", "/other")
            self.end_headers()
            self.wfile.write(self.body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Ready)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    (tmp_path / "compose.yaml").touch(mode=0o600)
    (tmp_path / "image.env").write_text("PLATFORM_IMAGE=" + PREVIOUS)
    adapter = Compose(host(tmp_path).model_copy(update={"health_port": server.server_port}))
    ident = "sha256:" + "b" * 64
    label = "1.0.1"
    running = PREVIOUS
    actual = ident
    calls = []

    def run(args, **kwargs):
        nonlocal running
        calls.append(args)
        assert args[0] == "docker" and "shell" not in kwargs and kwargs["check"]
        assert kwargs["cwd"] == tmp_path and TOKEN not in str(kwargs["env"])
        if args[1] == "compose" and "ps" in args:
            output = "1234abcd"
        elif args[1] == "inspect":
            output = f"{actual} {running}"
        elif args[1:3] == ["image", "inspect"]:
            assert "org.opencontainers.image.version" in args[-2]
            output = f"{ident} {label}"
        elif args[1] == "pull":
            output = ""
        else:
            assert args[-7:] == [
                "up",
                "-d",
                "--no-build",
                "--pull",
                "never",
                "--no-deps",
                "platform",
            ]
            running = adapter.environment.read_text().strip().split("=")[1]
            output = ""
        return subprocess.CompletedProcess(args, 0, output)

    monkeypatch.setattr(subprocess, "run", run)
    target = Installed(IMAGE, "1.0.2")
    try:
        assert adapter.snapshot() == Installed(PREVIOUS, label)
        env = adapter.environment
        original = env.rename(tmp_path / "original")
        env.symlink_to(original)
        with pytest.raises(ValueError, match="软链"):
            adapter.snapshot()
        env.unlink()
        original.rename(env)
        env.chmod(0o620)
        with pytest.raises(ValueError, match="权限"):
            adapter.snapshot()
        env.chmod(0o600)
        for invalid in ("", "bad", "1.0.0"):
            label = invalid
            with pytest.raises((RuntimeError, ValueError)):
                adapter.snapshot()
        label = "1.0.1"
        actual = "sha256:" + "f" * 64
        with pytest.raises(RuntimeError):
            adapter.snapshot()
        actual = ident
        with pytest.raises(RuntimeError):
            adapter.pull(target)
        assert not any("up" in args for args in calls)
        label = Ready.version = "1.0.2"
        adapter.pull(target)
        adapter.switch(target)
        assert adapter.snapshot() == target
        Ready.result = 302
        assert not adapter._ready(label)
        Ready.result = 200
        Ready.body = Ready.body.ljust(Compose.HEALTH_BYTES)
        assert adapter._ready(label)
        Ready.body += b" "
        assert not adapter._ready(label)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_cli_and_expiry(tmp_path):
    key = tmp_path / "key"
    output = tmp_path / "signed.json"
    release = tmp_path / "release.json"
    release.write_text(RELEASE.model_dump_json())
    args = [sys.executable, "-m", "tools.release_manifest", "--key", str(key)]
    public = subprocess.check_output([*args, "--generate-key"], text=True).strip()
    assert key.stat().st_mode & 0o777 == 0o600
    cmd = [*args, "--release", str(release), "--prefix", REPOSITORY, "--output", str(output)]
    subprocess.run(cmd, check=True)
    assert SignedRelease.model_validate_json(output.read_bytes()).verify(
        public, (REPOSITORY,), "1.0.1"
    )
    for attempt in (cmd, [*args, "--generate-key"]):
        assert subprocess.run(attempt, capture_output=True).returncode != 0
    output.unlink()
    expired = RELEASE.model_copy(update={"expires_at": "2000-01-01T00:00:00Z"})
    release.write_text(expired.model_dump_json())
    assert subprocess.run(cmd, capture_output=True).returncode != 0 and not output.exists()
    signed = SignedRelease(
        release=expired, signature=base64.b64encode(KEY.sign(expired.canonical())).decode()
    )
    with pytest.raises(DomainError, match="过期"):
        signed.verify(PUBLIC, (REPOSITORY,), "1.0.1")
    engine = Engine(host(tmp_path), FakeCompose(), initialize=True)
    with pytest.raises(DomainError, match="过期"):
        engine.accept(command(engine).model_copy(update={"manifest": signed}))
    engine.close()
    with pytest.raises(DomainError, match="签名"):
        sign(RELEASE, KEY).model_copy(
            update={
                "signature": base64.b64encode(
                    KEY.sign(RELEASE.canonical().split(b"\0", 1)[1])
                ).decode()
            }
        ).verify(PUBLIC, (REPOSITORY,), "1.0.1")
    for bad in (True, 2, 1.0):
        with pytest.raises(ValueError):
            Release.model_validate({**RELEASE.model_dump(), "schema_version": bad})


@pytest.mark.parametrize("address", ["64:ff9b::a9fe:a9fe", "64:ff9b:1::7f00:1"])
async def test_nat64_never_allowed(address):
    with pytest.raises(DomainError):
        await validate_resolved_target(f"https://[{address}]/", allowlist=(address,))


@pytest.mark.parametrize("scenario", ["dns", "fallback", "timeout", "gzip", "redirect"])
async def test_pinned_fetch_boundaries(tmp_path, monkeypatch, scenario):
    from agent_platform.modules.updates import service as module

    client = UpdateService(settings(tmp_path))
    assert client.http.timeout.read == 10 and not client.http.follow_redirects
    await client.http.aclose()
    urls = []

    async def handle(req):
        urls.append(req.url.host)
        assert (
            req.headers["host"] == "updates.test"
            and req.extensions["sni_hostname"] == "updates.test"
        )
        if scenario == "redirect":
            return httpx.Response(302, headers={"location": "https://other.invalid/"})
        if scenario == "gzip":
            return httpx.Response(200, headers={"content-encoding": "gzip"})
        if scenario == "timeout":
            await asyncio.sleep(1)
        if len(urls) == 1:
            raise httpx.ConnectError("no ipv6")
        return httpx.Response(
            200, stream=httpx.ByteStream(sign(RELEASE, KEY).model_dump_json().encode())
        )

    addresses = ("2606:4700:4700::1111", "10.0.0.4" if scenario == "dns" else "8.8.8.8")
    monkeypatch.setattr(module, "validate_resolved_target", AsyncMock(return_value=addresses))
    client.http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    try:
        if scenario == "timeout":
            client.settings.update_timeout_seconds = 0.05
        if scenario == "fallback":
            assert (await client.check()).available and tuple(urls) == addresses
        else:
            with pytest.raises(DomainError):
                await client.check()
            assert len(urls) == (0 if scenario == "dns" else 1)
    finally:
        await client.close()


async def test_ipc_failure_classes(tmp_path, monkeypatch):
    client = UpdateService(settings(tmp_path))
    fetch = AsyncMock()
    monkeypatch.setattr(client, "_fetch", fetch)
    with pytest.raises(DomainError, match="执行器"):
        await client.prepare(
            ApplyUpdate(version="1.0.2", digest=IMAGE.split("@")[1], generation=uuid4())
        )
    fetch.assert_not_called()
    await client.close()
    settings_with_ipc = settings(tmp_path)
    settings_with_ipc.update_executor_socket = tmp_path / "ipc"
    settings_with_ipc.update_executor_token = host(tmp_path).executor_token
    client = UpdateService(settings_with_ipc)
    assert client.executor.timeout.connect == 10 and not client.executor.follow_redirects
    assert client.executor.headers["authorization"] == f"Bearer {bearer(TOKEN)}"
    assert TOKEN not in client.executor.headers["authorization"]

    async def post(url, *, content, headers):
        stamp = headers["X-Timestamp"]
        assert (
            authenticate_body(TOKEN, content, stamp)
            == headers["X-Signature"]
            != authenticate_body(bearer(TOKEN), content, stamp)
        )
        return httpx.Response(code, request=httpx.Request("POST", "http://updater/apply"))

    monkeypatch.setattr(client.executor, "post", post)
    try:
        for code in (403, 409, 422, 500):
            with pytest.raises(DomainError) as caught:
                await client.submit(
                    Instruction(manifest=sign(RELEASE, KEY), current="1.0.1", generation=uuid4())
                )
            assert caught.value.status_code == (code if code < 500 else 503)
    finally:
        await client.close()


def test_environment_normalization(monkeypatch, tmp_path):
    for name in (
        "LOG_DIR",
        "LOG_LEVEL",
        "UPDATE_SERVER_URL",
        "UPDATE_SIGNING_PUBLIC_KEY",
        "UPDATE_ALLOWED_IMAGE_PREFIXES",
        "UPDATE_TEST_PRIVATE_IPS",
        "UPDATE_EXECUTOR_SOCKET",
        "UPDATE_EXECUTOR_TOKEN",
    ):
        monkeypatch.setenv("AGENT_PLATFORM_" + name, "   ")

    def config(**kwargs):
        return Settings(secret_key=TOKEN, credential_key=TOKEN, **kwargs)

    value = config()
    assert value.log_dir == Path("var/logs") and value.log_level == "INFO"
    assert not value.update_server_url and not value.update_signing_public_key
    assert value.update_test_private_ips == value.update_allowed_image_prefixes == ()
    assert value.update_executor_socket is value.update_executor_token is None
    monkeypatch.setenv("AGENT_PLATFORM_UPDATE_EXECUTOR_SOCKET", "  /run/test/ipc.sock  ")
    assert config().update_executor_socket == Path("/run/test/ipc.sock")
    monkeypatch.setenv("AGENT_PLATFORM_UPDATE_TEST_PRIVATE_IPS", '["fd00:0:0::1"]')
    valid = config(
        log_level=" warning ",
        update_signing_public_key=" " + PUBLIC,
        update_server_url=" https://test ",
    )
    assert valid.update_test_private_ips == ("fd00::1",) and valid.log_level == "WARNING"
    assert valid.update_signing_public_key == PUBLIC and valid.update_server_url == "https://test"
    for kwargs in (
        {"environment": "STAGING"},
        {"environment": "PROD"},
        {"environment": "PRODUCTION"},
        {"update_test_private_ips": ["invalid"]},
    ):
        with pytest.raises(ValueError):
            config(**kwargs)
    for key, bad in (
        ("executor_token", TOKEN + " "),
        ("executor_token", TOKEN + "测试"),
        ("signing_public_key", "AAAA"),
    ):
        with pytest.raises(ValueError):
            config(**{"update_" + key: bad})
        with pytest.raises(ValueError):
            type(host(tmp_path)).model_validate({**host(tmp_path).model_dump(), key: bad})


def test_executor_entry_rejects_public_socket_before_open(tmp_path, monkeypatch):
    from deploy.updater import __main__ as entry

    config = host(tmp_path)
    monkeypatch.setattr(entry, "HostSettings", lambda: config)
    monkeypatch.setattr(sys, "argv", ["deploy.updater"])
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError, match="权限"):
        entry.main()
    assert not config.executor_socket.exists()
    assert not (tmp_path / ".platform-update.lock").exists()


def test_host_rejects_drift_and_invalid_journal(tmp_path):
    docker = FakeCompose()
    engine = Engine(host(tmp_path), docker, initialize=True)
    try:
        docker.running = Installed(IMAGE, "1.0.1")
        with pytest.raises(DomainError, match="宿主版本"):
            engine.accept(command(engine))
        docker.running = Installed(PREVIOUS, "1.0.1")
        baseline = json.loads(engine.path.read_bytes())
        for field, value in (
            ("installed_version", "1.2"),
            ("highest_installed_version", "0.1.0"),
            ("installed_image", "bad"),
        ):
            engine.path.write_text(json.dumps({**baseline, field: value}))
            with pytest.raises(DomainError, match="宿主状态"):
                engine.accept(command(engine))
        engine.path.unlink()
        with pytest.raises(DomainError, match="宿主状态"):
            engine.accept(command(engine))
        assert docker.switched == []
    finally:
        engine.close()


@pytest.mark.parametrize("last", ["10.0.0.2", "8.8.8.8"])
async def test_check_all_addresses_before_trying_four(tmp_path, monkeypatch, last):
    from agent_platform.modules.updates import service as module

    addresses = ("2606:4700:4700::1111", "1.1.1.1", "8.8.4.4", "1.0.0.1", last)
    monkeypatch.setattr(module, "validate_resolved_target", AsyncMock(return_value=addresses))
    service = UpdateService(settings(tmp_path))
    read = AsyncMock(side_effect=httpx.ConnectTimeout("timeout"))
    monkeypatch.setattr(service, "_read_address", read)
    try:
        with pytest.raises(DomainError):
            await service.check()
        if last == "10.0.0.2":
            read.assert_not_awaited()
        else:
            assert [call.args[1] for call in read.await_args_list] == list(addresses[:4])
            assert all(call.args[2] == 2.5 for call in read.await_args_list)
    finally:
        await service.close()


def test_previous_writer_must_exit_before_next_accept(tmp_path):
    deployment = FakeCompose()
    deployment.gate.set()
    engine = Engine(host(tmp_path), deployment, initialize=True)
    gate = threading.Event()
    previous = threading.Thread(target=gate.wait, args=(5,))
    previous.start()
    engine._thread = previous
    initial = engine.path.read_bytes()
    try:
        with pytest.raises(DomainError, match="上次更新"):
            engine.accept(command(engine))
        assert engine.path.read_bytes() == initial and engine._thread is previous
        gate.set()
        engine.accept(command(engine))
        assert not previous.is_alive()
    finally:
        gate.set()
        engine.close()
    assert engine.progress.phase == Phase.SUCCEEDED
