"""专用于受控镜像内的标准库入口，源码由 PodmanProcess 以隔离模式传入。

通过 crun 传递的一次性私有套接字传输凭据。子进程不继承该文件描述符，
不允许网络回调、临时卷或原始终端转发。与宿主共用提示和文件格式校验。
"""

import json
import os
import re
import socket
import stat
import subprocess
import sys
from datetime import datetime
from typing import Final, Literal


class DeviceProtocol:
    """Codex 文件存储与设备码提示白名单。协议变化必须先复核，再批准镜像。"""

    URL: Final[Literal["https://auth.openai.com/codex/device"]] = (
        "https://auth.openai.com/codex/device"
    )
    CODE: Final = re.compile(r"[A-Z0-9]{4}-[A-Z0-9]{4}")
    COLOR: Final = re.compile(r"\x1b\[[0-9;]*m")
    FILE_BYTES: Final = 24 * 1024
    OUTPUT_BYTES: Final = 256 * 1024
    HOME: Final = "/home/agent/.codex"
    FILE: Final = "auth.json"
    JWT: Final = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
    # 排除需要 JSON 二次转义的双引号和反斜杠。
    TOKEN: Final = re.compile(r"[!#-\[\]-~]{8,16384}")

    @classmethod
    def challenge(cls, prompt: str) -> str:
        """整行比较固定 HTTPS 地址，拒绝参数、片段、用户信息和额外网址。"""
        lines = [line.strip(" ") for line in cls.COLOR.sub("", prompt).split("\n")]
        marker = "1. Open this link in your browser and sign in to your account"
        index = lines.index(marker)
        if (
            index + 4 >= len(lines)
            or lines[index + 1] != cls.URL
            or lines[index + 2] != ""
            or lines[index + 3] != "2. Enter this one-time code (expires in 15 minutes)"
            or not cls.CODE.fullmatch(lines[index + 4])
            or sum("://" in line for line in lines) != 1
        ):
            raise ValueError
        return lines[index + 4]

    @staticmethod
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        """拒绝重复字段，避免宿主和 CLI 对同一文件解释不同。"""
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    @classmethod
    def validate(cls, raw: bytes) -> tuple[str, ...]:
        """只允许 ChatGPT 文件凭据。返回防回显所需的值，不解释令牌声明。"""
        if not raw or len(raw) > cls.FILE_BYTES:
            raise ValueError
        obj = json.loads(raw.decode(), object_pairs_hook=cls.unique)
        if (
            not isinstance(obj, dict)
            or set(obj) - {"auth_mode", "OPENAI_API_KEY", "tokens", "last_refresh"}
            or obj.get("auth_mode") != "chatgpt"
            or obj.get("OPENAI_API_KEY") is not None
        ):
            raise ValueError
        stamp = obj["last_refresh"]
        if not isinstance(stamp, str) or datetime.fromisoformat(stamp).tzinfo is None:
            raise ValueError
        tokens = obj["tokens"]
        if not isinstance(tokens, dict) or set(tokens) - {
            "access_token",
            "id_token",
            "refresh_token",
            "account_id",
            "oauth_provenance",
            "login_owner_id",
        }:
            raise ValueError
        source = tokens.get("oauth_provenance")
        if source is not None and (
            not isinstance(source, dict)
            or set(source) != {"issuer", "client_id"}
            or source["issuer"] != "https://auth.openai.com"
            or not isinstance(source["client_id"], str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", source["client_id"])
        ):
            raise ValueError
        for field in ("account_id", "login_owner_id"):
            value = tokens.get(field)
            if value is not None and (
                not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value)
            ):
                raise ValueError
        for field in ("access_token", "id_token", "refresh_token"):
            if not isinstance(tokens[field], str) or not cls.TOKEN.fullmatch(tokens[field]):
                raise ValueError
        if not cls.JWT.fullmatch(tokens["id_token"]) or not cls.JWT.fullmatch(
            tokens["access_token"]
        ):
            raise ValueError
        return tokens["access_token"], tokens["id_token"], tokens["refresh_token"]


def read_login(directory: int) -> bytes:
    """从事先独占创建的目录读取固定单文件，拒绝链接、FIFO、超限和读取中被替换。"""
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(DeviceProtocol.FILE, flags, dir_fd=directory), "rb") as source:
        info = os.fstat(source.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or not 0 < info.st_size <= DeviceProtocol.FILE_BYTES
        ):
            raise ValueError
        raw = source.read(DeviceProtocol.FILE_BYTES + 1)
        after = os.stat(DeviceProtocol.FILE, dir_fd=directory, follow_symlinks=False)
        if (info.st_ino, info.st_dev, info.st_ctime_ns, info.st_size) != (
            after.st_ino,
            after.st_dev,
            after.st_ctime_ns,
            len(raw),
        ):
            raise ValueError
    DeviceProtocol.validate(raw)
    return raw


def run(channel: socket.socket, command: list[str]) -> None:
    """CLI 的 stderr 直接丢弃，stdout 仅在容器内解析。登录成功后才读取文件。"""
    os.umask(0o077)
    os.mkdir(DeviceProtocol.HOME, 0o700)
    directory = os.open(DeviceProtocol.HOME, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    login = command[1] == "login"
    secrets: tuple[str, ...] = ()
    if not login:
        length = int.from_bytes(channel.recv(4, socket.MSG_WAITALL), "big")
        if not 0 < length <= DeviceProtocol.FILE_BYTES:
            raise ValueError
        raw = channel.recv(length, socket.MSG_WAITALL)
        if len(raw) != length:
            raise ValueError
        secrets = DeviceProtocol.validate(raw)
        fd = os.open(
            DeviceProtocol.FILE,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory,
        )
        with os.fdopen(fd, "wb") as dest:
            dest.write(raw)
    env = {
        "HOME": "/home/agent",
        "CODEX_HOME": DeviceProtocol.HOME,
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "NO_COLOR": "1",
        "RUST_LOG": "off",
    }
    child = subprocess.Popen(
        command,
        env=env,
        stdin=subprocess.DEVNULL if login else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    if child.stdout is None:
        raise ValueError
    if login:
        prompt = b""
        while len(prompt) < 8192:
            line = child.stdout.readline(1024)
            if not line:
                raise ValueError
            prompt += line
            if b"2. Enter this one-time code" in line:
                prompt += child.stdout.readline(128)
                break
        code = DeviceProtocol.challenge(prompt.decode())
        channel.sendall(code.encode())
    output = child.stdout.read(DeviceProtocol.OUTPUT_BYTES + 1)
    if len(output) > DeviceProtocol.OUTPUT_BYTES or child.wait() != 0:
        raise ValueError
    if login:
        output = read_login(directory)
    elif any(value.encode() in output for value in secrets):
        raise ValueError
    channel.sendall(len(output).to_bytes(4, "big") + output)
    os.close(directory)


if __name__ == "__main__":
    try:
        with socket.socket(fileno=int(sys.argv[1])) as private:
            run(private, sys.argv[2:])
    except Exception:
        sys.exit(1)
