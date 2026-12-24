"""宿主机唯一 Docker 适配器。固定项目与服务，不使用 shell，不回显命令输出。"""

import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Final

import httpx
from pydantic import DirectoryPath, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from agent_platform.modules.updates.contracts import approve_image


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
    INTERVAL: Final = 2.0

    def __init__(self, settings: HostSettings):
        self.settings = settings
        self.root = settings.project.resolve(strict=True)
        self.environment = self.root / "image.env"
        self.ready_url = f"http://127.0.0.1:{settings.health_port}/health/ready"
        if (
            not settings.project.is_absolute()
            or settings.project.is_symlink()
            or any(
                path.is_symlink() or not path.is_file()
                for path in (self.root / "compose.yaml", self.environment)
            )
        ):
            raise ValueError("批准项目必须使用绝对路径和普通 compose.yaml、image.env")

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

    def _running(self) -> str:
        container = self._compose("ps", "--status", "running", "-q", self.SERVICE)
        if not container or not container.isalnum():
            raise RuntimeError("必须只有一个运行中的服务实例")
        image = self._docker("inspect", "--format", "{{.Config.Image}}", container)
        approve_image(image, self.settings.allowed_image_prefixes)
        return image

    def snapshot(self, version: str) -> str:
        """记录真实正在运行的摘要，禁止环境文件漂移和命中其他版本的探针。"""
        image = self._running()
        if self.environment.read_text().strip() != f"{self.VARIABLE}={image}" or not self._ready(
            version
        ):
            raise RuntimeError("当前实例与部署配置不一致或未就绪")
        return image

    def pull(self, image: str) -> None:
        """Docker 自身校验内容摘要，成功后再次按完整引用查询本地镜像。"""
        approve_image(image, self.settings.allowed_image_prefixes)
        self._docker("pull", "--quiet", image)
        self._docker("image", "inspect", "--format", "{{.Id}}", image)

    def switch(self, image: str) -> None:
        """不重新构建、不更新依赖、不联网补拉，回滚同样使用已保留的本地镜像。"""
        approve_image(image, self.settings.allowed_image_prefixes)
        persist(self.environment, f"{self.VARIABLE}={image}\n")
        self._compose("up", "-d", "--no-build", "--pull", "never", "--no-deps", self.SERVICE)
        if self._running() != image:
            raise RuntimeError("运行镜像与目标不符")

    def _ready(self, version: str) -> bool:
        try:
            with httpx.Client(trust_env=False, timeout=self.INTERVAL) as client:
                response = client.get(self.ready_url)
                return (
                    response.status_code == 200
                    and response.headers.get("X-Platform-Version") == version
                    and response.json().get("status") == "ready"
                )
        except (httpx.HTTPError, ValueError, AttributeError):
            return False

    def verify(self, version: str) -> None:
        """只信任本机固定端口的对应版本与聚合就绪状态。"""
        deadline = time.monotonic() + self.settings.health_seconds
        while time.monotonic() < deadline:
            if self._ready(version):
                return
            time.sleep(min(self.INTERVAL, max(0, deadline - time.monotonic())))
        raise TimeoutError
