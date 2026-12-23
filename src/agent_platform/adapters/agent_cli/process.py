"""仅调用 Linux rootless Podman 的本地镜像。无主机目录、用户配置或引擎套接字挂载。"""

import asyncio
import os
import signal
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Final
from uuid import uuid4

from agent_platform.adapters.agent_cli.registry import CliAdapter
from agent_platform.modules.agent_cli.contracts import CliLimits, CliRelease
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class Invocation:
    """内部调用参数。探测时凭据、模型和输入均为空。"""

    adapter: CliAdapter
    release: CliRelease
    seconds: int
    model: str | None = None
    prompt: bytes = field(default=b"", repr=False)
    key: str = field(default="", repr=False)


class PodmanProcess:
    """每次调用独立容器。外层超时或取消主动回收，conmon 另设容器硬时限兜底。"""

    BINARY: Final = "/usr/bin/podman"
    CLEANUP_SECONDS: Final = 3
    OPTIONS: Final = (
        "--rm",
        "--pull=never",
        "--read-only",
        "--http-proxy=false",
        "--log-driver=none",
        "--cap-drop=all",
        "--security-opt=no-new-privileges",
        "--user=65532:65532",
        "--pids-limit=128",
        "--memory=1g",
        "--cpus=1",
        "--tmpfs=/tmp:rw,nosuid,nodev,size=128m,mode=1777",
        # Codex 拒绝在系统临时目录下创建辅助入口。单独隔离 HOME，结束后和工作目录一起丢弃。
        "--tmpfs=/home/agent:rw,nosuid,nodev,size=128m,mode=1777",
        "--env=HOME=/home/agent",
        "--workdir=/tmp",
        "--env=NO_COLOR=1",
        "--interactive",
    )

    @staticmethod
    def _environment() -> dict[str, str]:
        return {
            "PATH": "/usr/bin:/bin",
            **{
                name: os.environ[name]
                for name in ("HOME", "XDG_RUNTIME_DIR", "USER")
                if name in os.environ
            },
        }

    async def run(self, call: Invocation) -> str:
        """不经 shell，敏感信息只通过独立环境项和管道传递。异常不含命令输出。"""
        if os.geteuid() == 0:
            raise DomainError("CLI_RUNTIME", "请使用普通服务账号运行 rootless Podman", 503)
        name = f"agent-cli-{uuid4().hex}"
        adapter = call.adapter
        env = self._environment()
        options = [
            f"--name={name}",
            f"--timeout={call.seconds}",
            f"--entrypoint={adapter.executable}",
        ]
        args = ["--version"]
        if call.model is None:
            options.append("--network=none")
        else:
            if not adapter.key_name or not call.key:
                raise DomainError("CLI_AUTH", "请设置 CLI 凭据", 422)
            env[adapter.key_name] = call.key
            options.extend(("--network=agent-cli", f"--env={adapter.key_name}"))
            options.extend(f"--env={item}" for item in adapter.environment)
            args = [item.format(call.model) for item in adapter.arguments]
        try:
            async with asyncio.timeout(call.seconds):
                process = await asyncio.create_subprocess_exec(
                    self.BINARY,
                    "run",
                    *self.OPTIONS,
                    *options,
                    call.release.image_id,
                    *args,
                    env=env,
                    cwd="/",
                    start_new_session=True,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                try:
                    return await self._exchange(process, call.prompt)
                finally:
                    if process.returncode is None:
                        with suppress(ProcessLookupError):
                            os.killpg(process.pid, signal.SIGKILL)
                        await self._cleanup(process, name)
        except TimeoutError:
            raise DomainError("CLI_TIMEOUT", "CLI 调用超时，请检查网络与主机资源", 504) from None
        except OSError:
            raise DomainError(
                "CLI_RUNTIME", "无法启动隔离运行时，请检查 Podman 安装与权限", 503
            ) from None

    async def _cleanup(self, process: asyncio.subprocess.Process, name: str) -> None:
        """只允许清理本次服务端生成的容器名。失败时仍有 --timeout 和 --rm。"""
        with suppress(TimeoutError, OSError):
            async with asyncio.timeout(self.CLEANUP_SECONDS):
                cleanup = await asyncio.create_subprocess_exec(
                    self.BINARY,
                    "rm",
                    "--force",
                    name,
                    cwd="/",
                    env=self._environment(),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    await asyncio.gather(process.wait(), cleanup.wait())
                finally:
                    if cleanup.returncode is None:
                        cleanup.kill()
                        await cleanup.wait()

    @staticmethod
    async def _read(stream: asyncio.StreamReader) -> bytes:
        result = bytearray()
        while chunk := await stream.read(8192):
            result.extend(chunk)
            if len(result) > CliLimits.OUTPUT_BYTES:
                raise DomainError("CLI_OUTPUT_LIMIT", "CLI 输出超限，请缩短请求", 502)
        return bytes(result)

    async def _exchange(self, process: asyncio.subprocess.Process, prompt: bytes) -> str:
        """并行排空两条管道并限制内存。只识别明确认证拒绝，其他错误保守分类。"""
        if not process.stdin or not process.stdout or not process.stderr:
            raise DomainError("CLI_RUNTIME", "CLI 管道不可用", 503)
        process.stdin.write(prompt)
        process.stdin.close()
        readers = [
            asyncio.create_task(self._read(stream)) for stream in (process.stdout, process.stderr)
        ]
        try:
            stdout, stderr = await asyncio.gather(*readers)
            code = await process.wait()
        finally:
            for task in readers:
                task.cancel()
            await asyncio.gather(*readers, return_exceptions=True)
        if code:
            reason = (stderr + stdout).lower()
            if code == 127 or any(
                marker in reason
                for marker in (
                    b"image not known",
                    b"image not found",
                    b"no such image",
                    b"executable file not found",
                )
            ):
                raise DomainError("CLI_MISSING", "请在所有执行节点预装已批准的镜像及 CLI", 409)
            if any(
                marker in reason
                for marker in (
                    b"invalid api key",
                    b"invalid_api_key",
                    b"not logged in",
                    b"unauthorized",
                    b"api_key_invalid",
                    b"authentication_error",
                )
            ):
                raise DomainError("CLI_AUTH", "凭据未登录或已失效，请检查 API Key", 422)
            raise DomainError("CLI_FAILED", "CLI 执行失败，请检查镜像、模型权限与出站网络", 502)
        return stdout.decode(errors="replace").strip()
