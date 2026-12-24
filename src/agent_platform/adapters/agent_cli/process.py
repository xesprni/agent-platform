"""仅调用 Linux rootless Podman 的本地镜像。仅挂载包内只读策略，禁止用户配置或引擎套接字挂载。"""

import asyncio
import hashlib
import os
import signal
import socket
import stat
from collections.abc import Callable
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final
from uuid import uuid4

from anyio import CancelScope

from agent_platform.adapters.agent_cli.device_bridge import DeviceProtocol, device_for
from agent_platform.adapters.agent_cli.registry import CliAdapter
from agent_platform.modules.agent_cli.contracts import CliId, CliLimits, CliRelease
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
    device: bool = False
    challenge: Callable[[str], None] | None = field(default=None, repr=False)


class PodmanProcess:
    """每次调用独立容器。外层超时或取消主动回收，conmon 另设容器硬时限兜底。"""

    BINARY: Final = "/usr/bin/podman"
    CLEANUP_SECONDS: Final = 10
    POLICY_MAX_BYTES: Final = 16 * 1024
    GEMINI_POLICY: Final = Path(__file__).resolve().with_name("gemini_policy")
    QWEN_POLICY: Final = Path(__file__).resolve().with_name("qwen_policy")
    KIMI_POLICY: Final = Path(__file__).resolve().with_name("kimi_policy")
    BRIDGE: Final = Path(__file__).with_name("device_bridge.py").read_text(encoding="utf-8")
    # Podman 在合并调用方显式环境前先删除镜像和 containers.conf 的默认值。
    # 同名端点由适配器重新指定。禁止进程继承代理、备用令牌和预加载配置。
    UNSET_ENV: Final = (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
        "CODEBUDDY_AUTH_TOKEN",
        "CODEBUDDY_BASE_URL",
        "OPENAI_BASE_URL",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_AUTH_TOKEN",
        "KIMI_MODEL_BASE_URL",
        "GOOGLE_GEMINI_BASE_URL",
        "GOOGLE_VERTEX_BASE_URL",
        "GOOGLE_API_KEY",
        "NODE_OPTIONS",
        "LD_PRELOAD",
    )
    OPTIONS: Final = (
        "--rm",
        "--stop-timeout=0",
        "--init",
        "--read-only-tmpfs=false",
        "--pull=never",
        "--read-only",
        "--http-proxy=false",
        *(f"--unsetenv={name}" for name in UNSET_ENV),
        "--unsetenv-all",
        "--env=PATH=/usr/local/bin:/usr/bin:/bin",
        "--log-driver=none",
        "--cap-drop=all",
        "--security-opt=no-new-privileges",
        "--user=65532:65532",
        "--pids-limit=128",
        "--memory=1g",
        "--memory-swap=1g",
        "--cpus=1",
        "--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=128m,mode=1777",
        # Codex 拒绝在系统临时目录下创建辅助入口。单独隔离 HOME，结束后和工作目录一起丢弃。
        "--tmpfs=/home/agent:rw,nosuid,nodev,noexec,size=128m,mode=1777",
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

    @staticmethod
    def _policy_readable(root: Path, files: tuple[tuple[str, str], ...]) -> bool:
        """沿目录描述符逐级打开，内容、权限和摘要均取自同一 FD，拒绝路径替换。

        复核时仅比较元数据，不按名称重读内容。挂载前后的包目录须由部署者只读保护。
        """
        if not root.is_absolute() or "," in str(root) or ".." in root.parts:
            return False
        directories = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        forbidden = stat.S_IWOTH | stat.S_IWGRP
        traverse = stat.S_IROTH | stat.S_IXOTH
        with ExitStack() as stack:
            try:
                parent = os.open(root.anchor, directories)
                stack.callback(os.close, parent)
                # 宿主祖先目录不挂入容器，允许私有安装路径，但也不能被悄悄替换。
                ancestors: list[tuple[int, str, os.stat_result]] = []
                for component in root.parts[1:-1]:
                    child = os.open(component, directories, dir_fd=parent)
                    stack.callback(os.close, child)
                    ancestors.append((parent, component, os.fstat(child)))
                    parent = child
                checked: list[tuple[int, str, os.stat_result]] = []
                for filename, digest in files:
                    directory = parent
                    path = Path(filename)
                    if path.is_absolute() or ".." in path.parts:
                        return False
                    for name in (root.name, *path.parts[:-1]):
                        child = os.open(name, directories, dir_fd=directory)
                        stack.callback(os.close, child)
                        info = os.fstat(child)
                        mode = info.st_mode
                        if (
                            not stat.S_ISDIR(mode)
                            or mode & forbidden
                            or mode & traverse != traverse
                        ):
                            return False
                        checked.append((directory, name, info))
                        directory = child
                    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                    fd = os.open(path.name, flags, dir_fd=directory)
                    with os.fdopen(fd, "rb") as policy:
                        info = os.fstat(fd)
                        if (
                            not stat.S_ISREG(info.st_mode)
                            or info.st_mode & forbidden
                            or not info.st_mode & stat.S_IROTH
                            or not 0 < info.st_size <= PodmanProcess.POLICY_MAX_BYTES
                        ):
                            return False
                        content = policy.read(PodmanProcess.POLICY_MAX_BYTES + 1)
                        if (
                            len(content) != info.st_size
                            or hashlib.sha256(content).hexdigest() != digest
                        ):
                            return False
                        checked.append((directory, path.name, info))
                for directory, name, before in ancestors:
                    after = os.stat(name, dir_fd=directory, follow_symlinks=False)
                    if not os.path.samestat(before, after):
                        return False
                for directory, name, before in checked:
                    after = os.stat(name, dir_fd=directory, follow_symlinks=False)
                    if (
                        not os.path.samestat(before, after)
                        or before.st_ctime_ns != after.st_ctime_ns
                    ):
                        return False
            except OSError:
                return False
        return True

    def _policy_mount(self, adapter: CliAdapter) -> str | None:
        """策略与发布包一起审阅，摘要变化必须重新核验工具限制。"""
        policies = {
            CliId.GEMINI: (
                self.GEMINI_POLICY,
                "/etc/gemini-cli",
                (
                    (
                        "settings.json",
                        "68d1ea7e0e5ac2e73e692d51ccc165cb232f7aad79d8d3c31b74f82d3564843b",
                    ),
                    (
                        "policies/deny.toml",
                        "8cf5ca6867d49f835132deb5c9c2f3b503d6d86f86009072d446cf1a0aba1828",
                    ),
                ),
            ),
            CliId.QWEN: (
                self.QWEN_POLICY,
                "/etc/agent-qwen",
                (
                    (
                        "settings.json",
                        "b1cb383c755c826f51803c8fbf0d2068e70dedec896470037d2e0fee4409a3c1",
                    ),
                ),
            ),
            CliId.KIMI: (
                self.KIMI_POLICY,
                "/etc/agent-kimi",
                (
                    (
                        "answer.md",
                        "94b128f228c26aad3c85d2cbed3db1262f6b88cd8f84799fe097d687d4488e01",
                    ),
                    (
                        "device.toml",
                        "f2d0fbcac9d8f7ad74bd364ee7e2728e3d2d23e02ef6f79c48fa5d0ce5cd71ed",
                    ),
                ),
            ),
        }
        if adapter.cli not in policies:
            return None
        policy, destination, files = policies[adapter.cli]
        if not self._policy_readable(policy, files):
            raise DomainError(
                "CLI_POLICY",
                f"{adapter.name} 禁工具策略缺失、被改动或不可读，请核对部署权限",
                503,
            )
        return f"--mount=type=bind,src={policy},dst={destination},ro=true"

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
            "--entrypoint=/usr/bin/python3"
            if call.device
            else f"--entrypoint={adapter.executable}",
        ]
        if mount := await asyncio.to_thread(self._policy_mount, adapter):
            options.append(mount)
        args = ["--version"]
        if call.device:
            if not adapter.device_login or (not call.challenge and not call.key):
                raise DomainError("CLI_AUTH", "官方登录不可用，请检查受控镜像", 422)
            options.append("--network=agent-cli")
            args = (
                list(adapter.device_login)
                if call.challenge
                else [
                    item.format(call.model)
                    for item in (*adapter.arguments, *adapter.device_arguments)
                ]
            )
        elif call.model is None:
            options.append("--network=none")
        else:
            if not adapter.key_name or not call.key:
                raise DomainError("CLI_AUTH", "请设置 CLI 凭据", 422)
            env[adapter.key_name] = call.key
            options.extend(("--network=agent-cli", f"--env={adapter.key_name}"))
            options.extend(
                f"--env={item.replace('{}', call.model)}" for item in adapter.environment
            )
            args = [item.format(call.model) for item in adapter.arguments]
        process = None
        channel = child = None
        try:
            if call.device:
                channel, child = socket.socketpair()
                channel.setblocking(False)
                options.append(f"--preserve-fd={child.fileno()}")
                args = [
                    "-I",
                    "-B",
                    "-c",
                    self.BRIDGE,
                    str(child.fileno()),
                    adapter.executable,
                    *args,
                ]
            async with asyncio.timeout(call.seconds):
                process = await asyncio.create_subprocess_exec(
                    self.BINARY,
                    *(["--runtime=crun"] if call.device else []),
                    "run",
                    *self.OPTIONS,
                    *options,
                    call.release.image_id,
                    *args,
                    env=env,
                    pass_fds=(child.fileno(),) if child else (),
                    cwd="/",
                    start_new_session=True,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                if channel and child:
                    child.close()
                    return await self._device_exchange(process, channel, call)
                return await self._exchange(process, call.prompt)
        except TimeoutError:
            raise DomainError("CLI_TIMEOUT", "CLI 调用超时，请检查网络与主机资源", 504) from None
        except OSError:
            raise DomainError(
                "CLI_RUNTIME", "无法启动隔离运行时，请检查 Podman 安装与权限", 503
            ) from None

        finally:
            if channel and child:
                channel.close()
                child.close()
            if process is not None:
                await self._finish_process(process, name)

    async def _finish_process(self, process: asyncio.subprocess.Process, name: str) -> None:
        """断流和重复 Task.cancel 都不得打断独立清理任务。完成回收后再传播取消。"""
        cancelled = False
        with CancelScope(shield=True):
            cleanup_task = asyncio.create_task(self._reap(process, name))
            while not cleanup_task.done():
                try:
                    await asyncio.shield(cleanup_task)
                except asyncio.CancelledError:
                    cancelled = True
            cleanup_task.result()
        if cancelled:
            raise asyncio.CancelledError

    async def _reap(self, process: asyncio.subprocess.Process, name: str) -> None:
        """主进程退出、管道排空与强制删除并行。异常写端可能持有管道，不能无限等待。"""
        running = process.returncode is None
        if running:
            self._kill_group(process)

        async def drain() -> None:
            streams = (process.stdout, process.stderr)
            with suppress(TimeoutError):
                async with asyncio.timeout(self.CLEANUP_SECONDS):
                    await asyncio.gather(
                        process.wait(),
                        *(self._discard(stream) for stream in streams if stream),
                        return_exceptions=True,
                    )

        if running:
            await asyncio.gather(drain(), self._cleanup(name))
        else:
            await drain()

    async def _device_exchange(
        self, process: asyncio.subprocess.Process, channel: socket.socket, call: Invocation
    ) -> str:
        """私有通道只接受固定码和有界帧。任何意外输出、截断或协议错误都不透传。"""

        async def receive(count: int) -> bytes:
            result = bytearray()
            while len(result) < count:
                block = await asyncio.get_running_loop().sock_recv(channel, count - len(result))
                if not block:
                    # 进程可能在发送首帧前就已退出，优先采用受控的进程错误。
                    await exchange
                    raise ValueError
                result.extend(block)
            return bytes(result)

        async def transfer() -> str:
            if call.challenge:
                code = (await receive(9)).decode("ascii")
                if not DeviceProtocol.CODE.fullmatch(code):
                    raise ValueError
                call.challenge(code)
            else:
                data = call.key.encode()
                device_for(call.adapter.cli).validate(data)
                await asyncio.get_running_loop().sock_sendall(
                    channel, len(data).to_bytes(4, "big") + data
                )
            size = int.from_bytes(await receive(4), "big")
            if (
                not 0
                < size
                <= (DeviceProtocol.FILE_BYTES if call.challenge else CliLimits.OUTPUT_BYTES)
            ):
                raise ValueError
            response = await receive(size)
            if call.challenge:
                device_for(call.adapter.cli).validate(response)
            return response.decode()

        exchange = asyncio.create_task(self._exchange(process, call.prompt))
        private = asyncio.create_task(transfer())
        try:
            try:
                stdout, result = await asyncio.gather(exchange, private)
            except (BrokenPipeError, ConnectionResetError):
                # 引擎拒绝启动时套接字可能先断开，必须优先保留镜像缺失等进程错误。
                await exchange
                raise
            if stdout:
                raise ValueError
            return result
        except DomainError:
            raise
        except Exception:
            raise DomainError("CLI_FAILED", "官方登录通信异常，请检查隔离环境和网络", 502) from None
        finally:
            for task in (exchange, private):
                task.cancel()
            await asyncio.gather(exchange, private, return_exceptions=True)

    @staticmethod
    async def _discard(stream: asyncio.StreamReader) -> None:
        while await stream.read(8192):
            pass

    @staticmethod
    def _kill_group(process: asyncio.subprocess.Process) -> None:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)

    async def _cleanup(self, name: str) -> None:
        """立即强制回收本次容器。回收命令也独占进程组，异常时由 --timeout 和 --rm 兜底。"""
        cleanup = None
        try:
            async with asyncio.timeout(self.CLEANUP_SECONDS):
                cleanup = await asyncio.create_subprocess_exec(
                    self.BINARY,
                    "rm",
                    "--force",
                    "--time=0",
                    name,
                    cwd="/",
                    env=self._environment(),
                    start_new_session=True,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await cleanup.wait()
        except (TimeoutError, OSError):
            pass
        finally:
            if cleanup is not None and cleanup.returncode is None:
                self._kill_group(cleanup)
                # rm 自身超时也要收割子进程，另设有界的 kill 后等待期。
                with suppress(TimeoutError):
                    async with asyncio.timeout(self.CLEANUP_SECONDS):
                        await cleanup.wait()

    @staticmethod
    async def _write(stream: asyncio.StreamWriter, prompt: bytes) -> None:
        """子进程提前拒绝时仍读取其退出码和诊断，不将管道关闭误报为引擎故障。"""
        try:
            with suppress(BrokenPipeError, ConnectionResetError):
                stream.write(prompt)
                await stream.drain()
        except asyncio.CancelledError:
            # 子进程不读 stdin 时 close 会等待缓冲区排空，取消必须立即丢弃待写数据。
            stream.transport.abort()
            raise
        finally:
            stream.close()
            with suppress(BrokenPipeError, ConnectionResetError):
                await stream.wait_closed()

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
        stdout_task = asyncio.create_task(self._read(process.stdout))
        stderr_task = asyncio.create_task(self._read(process.stderr))
        writer = asyncio.create_task(self._write(process.stdin, prompt))
        try:
            stdout, stderr, _ = await asyncio.gather(stdout_task, stderr_task, writer)
            code = await process.wait()
        finally:
            readers = (stdout_task, stderr_task, writer)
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
        try:
            return stdout.decode().strip()
        except UnicodeDecodeError:
            raise DomainError("CLI_RESPONSE", "CLI 输出编码异常，请检查镜像", 502) from None
