"""宿主机唯一 Docker 适配器。固定项目与服务，不使用 shell，不回显命令输出。"""

import json
import os
import re
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import httpx
from pydantic import DirectoryPath, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from agent_platform.modules.updates.contracts import (
    approve_image,
    precedence,
    validate_public_key,
    validate_token,
)


class HostSettings(BaseSettings):
    """仅从受控宿主环境读取配置，禁止 HTTP 覆盖路径、端口、超时和白名单。"""

    model_config = SettingsConfigDict(
        env_prefix="AGENT_PLATFORM_UPDATE_", hide_input_in_errors=True
    )
    project: DirectoryPath
    executor_socket: Path
    executor_token: SecretStr = Field(min_length=32, repr=False)
    signing_public_key: str = Field(min_length=1)
    allowed_image_prefixes: tuple[str, ...] = Field(min_length=1)
    health_port: int = Field(default=8080, ge=1, le=65535)
    health_seconds: int = Field(default=180, ge=1, le=1800)
    command_seconds: int = Field(default=600, ge=1, le=3600)

    @field_validator("executor_token")
    @classmethod
    def valid_token(cls, value: SecretStr) -> SecretStr:
        validate_token(value.get_secret_value())
        return value

    @field_validator("signing_public_key")
    @classmethod
    def valid_key(cls, value: str) -> str:
        return validate_public_key(value.strip())


@dataclass(frozen=True)
class Installed:
    """宿主观察到的内容摘要及该镜像的 OCI 版本。"""

    image: str
    version: str


def trusted_path(path: Path, *, directory: bool = False, socket_parent: bool = False) -> None:
    """项目允许 root 或本账号维护，套接字目录必须归执行器且其他人无访问权限。"""
    if (
        not path.is_absolute()
        or ".." in path.parts
        or any(p.is_symlink() for p in (path, *path.parents))
    ):
        raise ValueError("部署路径禁止软链与回退")
    info = path.lstat()
    if (
        info.st_uid not in ({os.geteuid()} if socket_parent else {0, os.geteuid()})
        or info.st_mode & (0o027 if socket_parent else 0o022)
        or not (
            stat.S_ISDIR(info.st_mode)
            if directory
            else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        )
    ):
        raise ValueError("部署路径属主、类型或权限无效")


def persist(path: Path, content: str) -> None:
    """同目录临时文件以 0600 落盘，先同步内容再原子替换，最后同步目录。"""
    with tempfile.NamedTemporaryFile(
        dir=path.parent, mode="w", delete=False, encoding="utf-8"
    ) as stream:
        temp = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            temp.replace(path)
            directory = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temp.unlink(missing_ok=True)


class Compose:
    """单个全角色服务 platform。只改专用 image.env，要求起始部署也固定摘要。"""

    SERVICE: Final = "platform"
    VARIABLE: Final = "PLATFORM_IMAGE"
    HEALTH_BYTES: Final = 16 << 10
    IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}")
    INTERVAL: Final = 2.0

    def __init__(self, settings: HostSettings):
        self.settings = settings
        self.root = settings.project
        self.environment = self.root / "image.env"
        self.ready_url = f"http://127.0.0.1:{settings.health_port}/health/ready"
        trusted_path(self.root, directory=True)
        trusted_path(self.root / "compose.yaml")
        trusted_path(self.environment)

    def _docker(self, *args: str) -> str:
        """不继承 Compose 覆盖项、执行器口令或网络代理，输出仅用于内部精确核验。"""
        result = subprocess.run(
            ["docker", *args],
            cwd=self.root,
            check=True,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            text=True,
            timeout=self.settings.command_seconds,
            env={
                key: os.environ[key]
                for key in ("PATH", "HOME", "DOCKER_CONFIG")
                if key in os.environ
            },
        )
        return result.stdout.strip()

    def _compose(self, *args: str) -> str:
        return self._docker(
            "compose",
            "--project-directory",
            str(self.root),
            "-f",
            "compose.yaml",
            "--env-file",
            "image.env",
            *args,
        )

    def _inspect(self, image: str) -> tuple[str, str]:
        """按批准摘要读取镜像配置，拒绝无标签、无效版本或无效内容 ID。"""
        approve_image(image, self.settings.allowed_image_prefixes)
        identity, version = self._docker(
            "image",
            "inspect",
            "--format",
            '{{.Id}} {{index .Config.Labels "org.opencontainers.image.version"}}',
            image,
        ).split(" ")
        if not self.IMAGE_ID.fullmatch(identity):
            raise ValueError("镜像身份无效")
        precedence(version)
        return identity, version

    def _running(self) -> Installed:
        container = self._compose("ps", "--status", "running", "-q", self.SERVICE)
        if not container or not container.isalnum():
            raise RuntimeError("必须只有一个运行中的服务实例")
        actual, image = self._docker(
            "inspect", "--format", "{{.Image}} {{.Config.Image}}", container
        ).split(" ")
        identity, version = self._inspect(image)
        if actual != identity:
            raise RuntimeError("运行实例和批准镜像身份不一致")
        return Installed(image, version)

    def snapshot(self) -> Installed:
        """健康探针只检查服务可用性，版本以 Docker 镜像元数据为准。"""
        trusted_path(self.environment)
        current = self._running()
        trusted_path(self.environment)
        if (
            self.environment.read_text().strip() != f"{self.VARIABLE}={current.image}"
            or not self._ready(current.version)
        ):
            raise RuntimeError("当前实例与部署配置不一致或未就绪")
        return current

    def pull(self, target: Installed) -> None:
        """由 Docker 校验拉取摘要，再验证目标标签与签名版本完全一致。"""
        approve_image(target.image, self.settings.allowed_image_prefixes)
        self._docker("pull", "--quiet", target.image)
        if self._inspect(target.image)[1] != target.version:
            raise RuntimeError("镜像标签不符合清单")

    def switch(self, target: Installed) -> None:
        """回退前也核验本地镜像，不重建或补拉。"""
        if self._inspect(target.image)[1] != target.version:
            raise RuntimeError("镜像版本不匹配")
        persist(self.environment, f"{self.VARIABLE}={target.image}\n")
        self._compose("up", "-d", "--no-build", "--pull", "never", "--no-deps", self.SERVICE)
        if self._running() != target:
            raise RuntimeError("运行镜像与目标不符")

    def _ready(self, version: str) -> bool:
        try:
            with (
                httpx.Client(
                    trust_env=False, timeout=self.INTERVAL, follow_redirects=False
                ) as client,
                client.stream(
                    "GET", self.ready_url, headers={"Accept-Encoding": "identity"}
                ) as response,
            ):
                if (
                    response.status_code != 200
                    or response.headers.get("X-Platform-Version") != version
                    or response.headers.get("content-encoding", "identity") != "identity"
                ):
                    return False
                body = bytearray()
                deadline = time.monotonic() + self.INTERVAL
                for chunk in response.iter_raw():
                    if len(body) + len(chunk) > self.HEALTH_BYTES or time.monotonic() > deadline:
                        return False
                    body.extend(chunk)
                return json.loads(body).get("status") == "ready"
        except (httpx.HTTPError, ValueError, AttributeError, RecursionError):
            return False

    def verify(self, version: str) -> None:
        """只信任本机固定端口的对应版本与聚合就绪状态。"""
        deadline = time.monotonic() + self.settings.health_seconds
        while time.monotonic() < deadline:
            if self._ready(version):
                return
            time.sleep(min(self.INTERVAL, max(0, deadline - time.monotonic())))
        raise TimeoutError
