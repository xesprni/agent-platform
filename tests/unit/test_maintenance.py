"""文件、清单和宿主执行边界。不使用真实发布站、凭据或 Docker 服务。"""

import asyncio
import base64
import json
import logging
import multiprocessing
import os
import stat
import time
from pathlib import Path
from threading import Event
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agent_platform import __version__
from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor, get_session
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.file_logging import RoleFileHandler
from agent_platform.modules.diagnostics.logs import LogLimits, LogQuery, LogReader, LogRole
from agent_platform.modules.identity.schemas import Actor, HumanPermissions
from agent_platform.modules.updates.contracts import (
    Instruction,
    Phase,
    Release,
    ReleaseLimits,
    approve_image,
    authenticate_body,
    bearer,
    precedence,
)
from agent_platform.modules.updates.service import UpdateService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.request_context import write_event
from deploy.updater.__main__ import create_executor
from deploy.updater.compose import HostSettings, Installed
from deploy.updater.engine import Engine
from tools.release_manifest import sign

REPOSITORY = "registry.example.com/team/platform"
PREVIOUS = f"{REPOSITORY}@sha256:" + "0" * 64
IMAGE = f"{REPOSITORY}@sha256:" + "1" * 64
KEY = Ed25519PrivateKey.generate()
PUBLIC = base64.b64encode(KEY.public_key().public_bytes_raw()).decode()
TOKEN = os.urandom(32).hex()
RELEASE = Release(
    schema_version=1,
    expires_at="2099-01-01T00:00:00Z",
    version="1.0.2",
    minimum_version="1.0.1",
    published="2026-12-24",
    image=IMAGE,
    security_required=True,
    changelog="测试更新",
    database_backward_compatible=True,
)


def settings(tmp_path: Path) -> Settings:
    return Settings(
        secret_key=TOKEN,
        credential_key=TOKEN,
        log_dir=tmp_path,
        log_max_bytes=2048,
        log_backup_count=30,
        update_signing_public_key=PUBLIC,
        update_allowed_image_prefixes=(REPOSITORY,),
        update_server_url="https://updates.test/manifest.json",
    )


def writer(directory: Path) -> None:
    logger = logging.Logger("agent_platform.http", logging.INFO)
    logger.addHandler(RoleFileHandler(settings(directory), LogRole.API))
    for _ in range(32):
        write_event(
            logger,
            "http.request.completed",
            {"trace_id": str(uuid4()), "status": 200, "cookie": "unsafe"},
        )
    logger.handlers[0].close()


def test_multiprocess_rotation_and_cursor(tmp_path):
    context = multiprocessing.get_context("spawn")
    workers = [context.Process(target=writer, args=(tmp_path,)) for _ in range(3)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(40)
        assert worker.exitcode == 0
    reader = LogReader(tmp_path)
    names = reader.files()
    assert 1 < len(names) <= 31
    entries = []
    for name in names:
        info = (tmp_path / name).stat()
        assert stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= 2048
        entries.extend(reader.read(LogQuery(file=name)).lines)
    traces = {json.loads(row)["trace_id"] for row in entries}
    assert len(entries) == len(traces) == 96 and "unsafe" not in str(entries)
    page = reader.read(LogQuery(file="api.log.1", limit=1))
    trace = json.loads(page.lines[0])["trace_id"]
    assert page.before and reader.read(LogQuery(file="api.log.1", before=page.before)).lines
    assert (
        reader.read(
            LogQuery(file="api.log.1", trace_id=trace, level="INFO", keyword="completed")
        ).lines
        == page.lines
    )


def test_redaction_and_unsafe_files(tmp_path):
    logger = logging.Logger("agent_platform.http", logging.INFO)
    logger.addHandler(RoleFileHandler(settings(tmp_path), LogRole.API))
    try:
        raise RuntimeError("mysql://admin:hidden@db")
    except RuntimeError:
        logger.exception(
            "Bearer hidden Cookie: hidden API-Key=hidden device_code=hidden %s",
            {"password": "hidden"},
            extra={"oauth": {"token": "hidden"}},
        )
    logger.warning({"cookie": "hidden", "access_token": "hidden", "credentials": ["hidden"]})
    logger.handlers[0].close()
    reader = LogReader(tmp_path)
    content = (tmp_path / "api.log").read_text()
    assert "hidden" not in content and "异常" in content
    (tmp_path / "worker.log").symlink_to(tmp_path / "api.log")
    # touch 的 mode 会被进程 umask 裁剪，明确制造不安全权限才能验证拒绝路径。
    (tmp_path / "beat.log").touch()
    (tmp_path / "beat.log").chmod(0o644)
    os.mkfifo(tmp_path / "kafka.log")
    for name in (
        "../api.log",
        "/api.log",
        "api.log.01",
        "worker.log",
        "beat.log",
        "kafka.log",
        "api.log\n",
    ):
        with pytest.raises(DomainError):
            reader.open(name)
    assert reader.files() == ["api.log"]
    with (tmp_path / "api.log").open("w") as stream:
        stream.write(('{"message":"' + "大" * 3000 + '"}\n') * 350)
    result = reader.read(LogQuery(file="api.log", limit=500))
    assert result.before and len(result.model_dump_json().encode()) <= LogLimits.RESPONSE


@pytest.mark.parametrize("version", ["1.0", "01.0.1", "v1.0.1", "1.0.0-01", "1.0.1+x..b", "1.0.1-"])
def test_semver_rejection(version):
    with pytest.raises(ValueError):
        precedence(version)


def test_release_comparison_and_authenticity():
    assert __version__ == "1.0.1"
    example = Release.model_validate_json(
        Path("deploy/update-server/release.example.json").read_bytes()
    )
    assert example.version == __version__
    assert not sign(example, KEY).verify(PUBLIC, (REPOSITORY,), __version__)
    signed = sign(RELEASE, KEY)
    assert signed.verify(PUBLIC, (REPOSITORY,), __version__)
    assert precedence("1.0.1+meta") == precedence("1.0.1")
    assert precedence("1.0.1-rc.2") < precedence("1.0.1-rc.10") < precedence("1.0.1")
    for current in ("1.0.0", "1.0.3"):
        with pytest.raises(DomainError):
            signed.verify(PUBLIC, (REPOSITORY,), current)
    with pytest.raises(DomainError, match="签名"):
        signed.model_copy(update={"release": example}).verify(PUBLIC, (REPOSITORY,), __version__)
    for image in (
        IMAGE.replace("platform", "platform2"),
        IMAGE + "x",
        IMAGE + ";id",
        REPOSITORY + ":latest",
        "--help",
    ):
        with pytest.raises(DomainError):
            approve_image(image, (REPOSITORY,))


@pytest.mark.parametrize(
    "url",
    [
        "http://updates.test",
        "https://user@updates.test",
        "https://localhost",
        "https://127.0.0.1",
        "https://169.254.169.254",
        "https://10.0.0.1",
    ],
)
async def test_outbound_policy(tmp_path, url):
    service = UpdateService(settings(tmp_path).model_copy(update={"update_server_url": url}))
    try:
        with pytest.raises(DomainError) as exc:
            await service.check()
        assert exc.value.status_code < 500
    finally:
        await service.close()


async def test_pinned_release_protocol(tmp_path, monkeypatch):
    from agent_platform.modules.updates import service as module

    async def resolve(url: str) -> tuple[str, ...]:
        return ("8.8.8.8",)

    monkeypatch.setattr(module, "validate_resolved_target", resolve)
    client = UpdateService(settings(tmp_path))
    await client.http.aclose()
    payload = sign(RELEASE, KEY).model_dump_json().encode()

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "8.8.8.8" and request.headers["Host"] == "updates.test"
        assert (
            request.extensions["sni_hostname"] == "updates.test"
            and "authorization" not in request.headers
        )
        return httpx.Response(200, stream=httpx.ByteStream(payload))

    client.http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    assert (await client.check()).available
    payload += b" " * ReleaseLimits.BYTES
    with pytest.raises(DomainError):
        await client.check()
    await client.close()


class FakeCompose:
    """只记录切换和校验，允许控制拉取窗口与失败点。"""

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.switched = []
        self.checked = []
        self.gate = Event()
        self.running = Installed(PREVIOUS, __version__)

    def snapshot(self) -> Installed:
        return self.running

    def pull(self, image: Installed) -> None:
        assert self.gate.wait(5)

    def switch(self, image: Installed) -> None:
        self.running = image
        self.switched.append(image.image)

    def verify(self, version: str) -> None:
        self.checked.append(version)
        if self.fail and version == RELEASE.version:
            raise TimeoutError("secret")


def host(path: Path) -> HostSettings:
    return HostSettings(
        project=path,
        executor_socket=path / "update.sock",
        executor_token=TOKEN,
        signing_public_key=PUBLIC,
        allowed_image_prefixes=(REPOSITORY,),
    )


@pytest.mark.parametrize("fail", [False, True])
async def test_executor_auth_cas_and_recovery(tmp_path, fail):
    docker = FakeCompose(fail)
    engine = Engine(host(tmp_path), docker, initialize=True)
    with pytest.raises(BlockingIOError):
        Engine(host(tmp_path), docker)
    command = Instruction(
        manifest=sign(RELEASE, KEY), current=__version__, generation=engine.progress.generation
    )
    body = command.model_dump_json().encode()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_executor(engine)), base_url="http://updater"
    ) as client:
        assert (await client.get("/status")).status_code == 403
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        assert (await client.post("/apply", content=body)).status_code == 403
        assert (await client.get("/status")).status_code == 403
        client.headers["Authorization"] = f"Bearer {bearer(TOKEN)}"
        assert (await client.get("/status")).status_code == 200
        for delta in (-60, 60):
            stamp = str(int(time.time()) + delta)
            client.headers["X-Timestamp"] = stamp
            client.headers["X-Signature"] = authenticate_body(TOKEN, body, stamp)
            assert (await client.post("/apply", content=body)).status_code == 403
        stamp = str(int(time.time()))
        client.headers["X-Timestamp"] = stamp
        assert (await client.post("/apply", content=body)).status_code == 403
        client.headers["X-Signature"] = authenticate_body(TOKEN, body, stamp)
        assert (await client.post("/apply", content=body + b" ")).status_code == 403
        replies = await asyncio.gather(*(client.post("/apply", content=body) for _ in range(2)))
        assert sorted(r.status_code for r in replies) == [202, 409]
    docker.gate.set()
    engine.close()
    assert docker.switched == ([IMAGE, PREVIOUS] if fail else [IMAGE])
    assert docker.checked == ([RELEASE.version, __version__] if fail else [RELEASE.version])
    recovered = Engine(host(tmp_path), docker)
    assert recovered.progress.phase == (Phase.ROLLED_BACK if fail else Phase.SUCCEEDED)
    with pytest.raises(DomainError):
        recovered.accept(command)
    recovered.close()
    journal = tmp_path / ".platform-update.json"
    assert TOKEN not in journal.read_text() and "secret" not in journal.read_text()
    state = json.loads(journal.read_text())
    assert state["highest_installed_version"] == (__version__ if fail else RELEASE.version)
    # 构造切换后、安装成功落盘前崩溃的独立快照。
    state.update(
        installed_version=__version__,
        installed_image=PREVIOUS,
        highest_installed_version=__version__,
        consecutive_failures=0,
    )
    state["progress"]["phase"] = "verifying"
    journal.write_text(json.dumps(state))
    resumed = Engine(host(tmp_path), docker)
    assert resumed.progress.phase == Phase.ROLLED_BACK and docker.switched[-1] == PREVIOUS
    resumed.close()


async def test_access_and_security_audit(tmp_path):
    from unittest.mock import AsyncMock, MagicMock

    actor = Actor(
        id="user",
        username="test",
        internal_id=7,
        tenant_id="tenant",
        permissions=HumanPermissions.STANDARD,
    )
    session = MagicMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    app = create_app(settings(tmp_path))
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_actor] = lambda: actor
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test/admin/platform/"
    ) as client:
        assert (await client.get("diagnostics/logs")).status_code == 403
        assert (await client.get("system/updates/status")).status_code == 403
        actor = actor.model_copy(update={"permissions": HumanPermissions.ADMIN, "is_admin": True})
        assert (await client.get("diagnostics/logs")).status_code == 403
        assert (await client.get("system/updates/status")).status_code == 403
        assert (await client.post("system/updates/check")).status_code == 403
        actor = actor.model_copy(update={"tenant_id": "default"})
        assert (await client.get("diagnostics/logs")).status_code == 200
        assert session.add.call_args.args[0].category == "security"
        session.commit.assert_awaited_once()


def test_signed_release_fixture():
    """归档的公钥、示例输入与发布签名必须指向同一安装版本。"""
    from agent_platform.modules.updates.contracts import SignedRelease

    directory = Path("deploy/update-server")
    signed = SignedRelease.model_validate_json((directory / "manifest.example.json").read_bytes())
    public_key = (directory / "manifest.example.pub").read_text().strip()
    assert signed.release == Release.model_validate_json(
        (directory / "release.example.json").read_bytes()
    )
    assert not signed.verify(public_key, (REPOSITORY,), __version__)
    assert signed.verify(public_key, (REPOSITORY,), signed.release.minimum_version)
    with pytest.raises(DomainError) as failure:
        signed.verify(public_key, (REPOSITORY,), RELEASE.version)
    assert failure.value.code == "UPDATE_DOWNGRADE"
    for refused in (False, 1, "true"):
        with pytest.raises(ValueError):
            Release.model_validate(
                {**signed.release.model_dump(), "database_backward_compatible": refused}
            )


def test_failed_recovery_blocks_replay(tmp_path):
    """回滚也失败时，当前和重启后的执行器均停止接受新的自动更新。"""

    class Broken(FakeCompose):
        def verify(self, version: str) -> None:
            raise TimeoutError("sensitive")

    deployment = Broken()
    deployment.gate.set()
    engine = Engine(host(tmp_path), deployment, initialize=True)
    command = Instruction(
        manifest=sign(RELEASE, KEY), current=__version__, generation=engine.progress.generation
    )
    engine.accept(command)
    engine.close()
    assert deployment.switched == [IMAGE, PREVIOUS]
    assert engine.progress.phase == Phase.FAILED and engine.progress.manual_recovery
    assert "sensitive" not in engine.progress.model_dump_json()
    restarted = Engine(host(tmp_path), deployment)
    try:
        with pytest.raises(DomainError):
            restarted.accept(
                command.model_copy(update={"generation": restarted.progress.generation})
            )
    finally:
        restarted.close()


def test_log_directory_and_hardlinks(tmp_path):
    """即使链接指向受管目录或同属主文件，也不能经由别名读取。"""
    directory = tmp_path / "private"
    directory.mkdir()
    log = directory / "api.log"
    log.touch(mode=0o600)
    alias = tmp_path / "linked"
    alias.symlink_to(directory, target_is_directory=True)
    with pytest.raises(DomainError):
        LogReader(alias).files()
    with pytest.raises(DomainError):
        LogReader(alias).open("api.log")
    (directory / "worker.log").hardlink_to(log)
    assert LogReader(directory).files() == []


async def test_conversation_original_trace():
    """读取当前会话的初始请求标识，不使用重读详情时的 HTTP 标识。"""
    from unittest.mock import AsyncMock

    from agent_platform.modules.agents.conversations import ConversationService
    from agent_platform.modules.agents.models import AgentRun
    from agent_platform.modules.agents.schemas import AgentRunDetail
    from agent_platform.modules.runs.models import Run

    session = AsyncMock()
    original = str(uuid4())
    session.get.return_value = Run(uid=str(uuid4()), status="SUCCEEDED", request_trace_id=original)
    session.scalar.return_value = str(uuid4())
    extension = AgentRun(run_id=7, thread_id=4, profile_revision=1, writer_stopped=True)
    detail = await ConversationService._describe_run(session, extension)
    assert AgentRunDetail.model_validate(detail).request_trace_id == original
    session.get.return_value.request_trace_id = None
    assert "request_trace_id" not in await ConversationService._describe_run(session, extension)
