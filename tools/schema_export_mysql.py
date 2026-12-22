"""官方 MySQL 客户端适配；秘密经 0600 临时配置传递，不进入进程参数。

只用于安装验证，不承担平台业务持久化。Docker 模式通过
host.docker.internal 访问明确 URL 的宿主端口，避免误写容器默认数据库。
"""

import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Final

from sqlalchemy.engine import URL


class ExportError(RuntimeError):
    """可安全显示的交付错误；不得附带驱动异常、客户端原文或凭据。"""


@dataclass(frozen=True, kw_only=True)
class MysqlClientOptions:
    """明确目标与可选客户端容器；URL 不从应用配置推断。"""

    url: URL
    container: str | None = None


class MysqlClient:
    """有界调用官方客户端；失败消息只包含退出码，临时配置始终删除。"""

    TIMEOUT_SECONDS: Final = 120

    def __init__(self, options: MysqlClientOptions) -> None:
        self.options = options

    @staticmethod
    def _quote(value: str) -> str:
        if any(character in value for character in ("\x00", "\n", "\r")):
            raise ExportError("客户端配置不允许换行或空字节")
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    def _configuration(self) -> bytes:
        url = self.options.url
        host = url.host or "127.0.0.1"
        if self.options.container and host in {"localhost", "127.0.0.1", "::1"}:
            host = "host.docker.internal"
        entries = {
            "host": host,
            "port": str(url.port or 3306),
            "user": url.username or "",
            "password": url.password or "",
            "protocol": "TCP",
        }
        return (
            "[client]\n"
            + "".join(f"{key}={self._quote(value)}\n" for key, value in entries.items())
        ).encode()

    def run(self, executable: str, arguments: tuple[str, ...], *, sql: bytes = b"") -> bytes:
        """执行客户端；可选 SQL 仅用于导入已验证的安装脚本。

        Docker 配置与 SQL 共用 stdin，但固定脚本先按行数读取配置后再启动客户端；
        shell 只接收固定程序及独立位置参数，不解释 URL、密码或 SQL 内容。
        """
        configuration = self._configuration()
        container = self.options.container
        try:
            if container:
                script = (
                    "set -eu; umask 077; config=$(mktemp); "
                    "trap 'rm -f \"$config\"' EXIT HUP INT TERM; "
                    'remaining=$1; shift; while [ "$remaining" -gt 0 ]; do IFS= read -r line; '
                    'printf "%s\\n" "$line" >> "$config"; remaining=$((remaining - 1)); done; '
                    'program=$1; shift; "$program" --defaults-extra-file="$config" "$@"'
                )
                command = [
                    "docker",
                    "exec",
                    "-i",
                    container,
                    "sh",
                    "-c",
                    script,
                    "schema-client",
                    str(len(configuration.splitlines())),
                    executable,
                    *arguments,
                ]
                result = subprocess.run(
                    command,
                    input=configuration + sql,
                    capture_output=True,
                    timeout=self.TIMEOUT_SECONDS,
                    check=False,
                )
            else:
                with tempfile.TemporaryDirectory(prefix="ap-schema-client-") as temporary:
                    path = Path(temporary) / "client.cnf"
                    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(descriptor, "wb") as stream:
                        stream.write(configuration)
                    result = subprocess.run(
                        [executable, f"--defaults-extra-file={path}", *arguments],
                        input=sql,
                        capture_output=True,
                        timeout=self.TIMEOUT_SECONDS,
                        check=False,
                    )
        except (OSError, subprocess.TimeoutExpired):
            raise ExportError("官方 MySQL 客户端不可用或执行超时") from None
        if result.returncode:
            raise ExportError(f"官方 MySQL 客户端失败，退出码 {result.returncode}")
        return result.stdout

    def import_script(self, script: bytes) -> None:
        """安装验证入口；目标库为空由调用方预检，绝不隐式创建或清空库。"""
        self.run(
            "mysql",
            ("--default-character-set=utf8mb4", "--", self.options.url.database or ""),
            sql=script,
        )

    def _stream_file(
        self,
        executable: str,
        arguments: tuple[str, ...],
        *,
        source: Path | None = None,
        destination: Path | None = None,
    ) -> None:
        """流式客户端通道；文件正文不载入内存，错误输出留在自动清理的临时文件。"""
        import shutil
        import threading
        from contextlib import ExitStack

        configuration = self._configuration()
        with ExitStack() as stack:
            temporary = stack.enter_context(tempfile.TemporaryDirectory(prefix="ap-schema-client-"))
            container = self.options.container
            if container:
                script = (
                    "set -eu; umask 077; config=$(mktemp); "
                    "trap 'rm -f \"$config\"' EXIT HUP INT TERM; "
                    'remaining=$1; shift; while [ "$remaining" -gt 0 ]; do IFS= read -r line; '
                    'printf "%s\\n" "$line" >> "$config"; remaining=$((remaining - 1)); done; '
                    'program=$1; shift; "$program" --defaults-extra-file="$config" "$@"'
                )
                command = [
                    "docker",
                    "exec",
                    "-i",
                    container,
                    "sh",
                    "-c",
                    script,
                    "schema-client",
                    str(len(configuration.splitlines())),
                    executable,
                    *arguments,
                ]
            else:
                config = Path(temporary) / "client.cnf"
                descriptor = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(configuration)
                command = [executable, f"--defaults-extra-file={config}", *arguments]
            output: int | BinaryIO = subprocess.DEVNULL
            if destination is not None:
                descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                output = stack.enter_context(os.fdopen(descriptor, "wb"))
            errors = stack.enter_context(tempfile.TemporaryFile())
            input_stream = stack.enter_context(source.open("rb")) if source is not None else None
            failed: list[bool] = []
            try:
                process = subprocess.Popen(
                    command, stdin=subprocess.PIPE, stdout=output, stderr=errors
                )
                assert process.stdin is not None
                pipe = process.stdin

                def feed() -> None:
                    try:
                        with pipe:
                            if container:
                                pipe.write(configuration)
                            if input_stream is not None:
                                shutil.copyfileobj(input_stream, pipe, length=1024 * 1024)
                    except (OSError, ValueError):
                        failed.append(True)

                writer = threading.Thread(target=feed, daemon=True)
                writer.start()
                try:
                    code = process.wait(timeout=self.TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise ExportError("官方 MySQL 客户端执行超时；保留现场核查") from None
                finally:
                    writer.join(timeout=5)
                if code or failed or writer.is_alive():
                    raise ExportError("官方 MySQL 流式客户端失败；输出可能不完整")
                if not isinstance(output, int):
                    output.flush()
                    os.fsync(output.fileno())
            except OSError:
                raise ExportError("官方 MySQL 流式客户端不可用；未覆盖已有文件") from None

    def dump_to(self, destination: Path) -> None:
        """完整单库一致性备份，保留例程/事件/触发器；调用方必须停写且禁止并发 DDL。

        新文件以0600创建，失败保留不完整文件但不可作为恢复证明；绝不覆盖旧备份。
        使用具名列 INSERT 防止物理列顺序在恢复时造成位置误配。
        """
        self._stream_file(
            "mysqldump",
            (
                "--single-transaction",
                "--quick",
                "--hex-blob",
                "--complete-insert",
                "--routines",
                "--events",
                "--triggers",
                "--set-gtid-purged=OFF",
                "--no-tablespaces",
                "--default-character-set=utf8mb4",
                "--",
                self.options.url.database or "",
            ),
            destination=destination,
        )

    def import_file(self, source: Path) -> None:
        """流式恢复受保护原件；目标为空和与源库隔离须由调用方先行验证。"""
        self._stream_file(
            "mysql",
            ("--default-character-set=utf8mb4", "--", self.options.url.database or ""),
            source=source,
        )
