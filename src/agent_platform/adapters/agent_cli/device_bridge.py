"""专用于受控镜像内的标准库入口，源码由 PodmanProcess 以隔离模式传入。

通过 crun 传递的一次性私有套接字传输凭据。子进程不继承该文件描述符，
不允许网络回调、临时卷或原始终端转发。与宿主共用提示和文件格式校验。
"""

import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
from datetime import datetime
from typing import IO, Final, Literal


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


class KimiProtocol:
    """仅接受 Kimi 大陆版官方登录产生的单一文件。用户码以外的查询参数均拒绝。"""

    URL: Final[Literal["https://www.kimi.com/code/authorize_device"]] = (
        "https://www.kimi.com/code/authorize_device"
    )
    HOME: Final = "/home/agent/.kimi-code"
    FILE: Final = "kimi-code.json"
    MODEL: Final = "kimi-k3"
    CONFIG: Final = "/etc/agent-kimi/device.toml"
    WAIT: Final = "Waiting for authorization to complete…"

    @classmethod
    def challenge(cls, prompt: str) -> str:
        """只在隔离侧检查完整地址和终端码一致，宿主收到的只有九字节用户码。"""
        lines = prompt.split("\n")
        if len(lines) != 6:
            raise ValueError
        code = lines[2].split(": ")[-1]
        if (
            not DeviceProtocol.CODE.fullmatch(code)
            or lines[0]
            or lines[5]
            or lines[1] != f"Opening browser for Kimi device login: {cls.URL}?user_code={code}"
            or lines[2]
            != f"If the browser did not open, paste the URL above and enter code: {code}"
            or not re.fullmatch(r"Code expires in [1-9][0-9]{0,4}s\.", lines[3])
            or lines[4] != cls.WAIT
        ):
            raise ValueError
        return code

    @classmethod
    def validate(cls, raw: bytes) -> tuple[str, ...]:
        """拒绝撤销标记、额外提供方、非 bearer、非正整数秒及不可打印的令牌。"""
        if not 0 < len(raw) <= DeviceProtocol.FILE_BYTES:
            raise ValueError
        obj = json.loads(raw.decode(), object_pairs_hook=DeviceProtocol.unique)
        if not isinstance(obj, dict) or set(obj) != {
            "access_token",
            "refresh_token",
            "expires_at",
            "expires_in",
            "scope",
            "token_type",
        }:
            raise ValueError
        for name in ("access_token", "refresh_token"):
            if not isinstance(obj[name], str) or not DeviceProtocol.TOKEN.fullmatch(obj[name]):
                raise ValueError
        for name in ("expires_at", "expires_in"):
            if type(obj[name]) is not int or not 0 < obj[name] <= 2**53 - 1:
                raise ValueError
        if (
            obj["token_type"] not in ("Bearer", "bearer")
            or not isinstance(obj["scope"], str)
            or not re.fullmatch(r"[a-zA-Z0-9 .:_/-]{0,512}", obj["scope"])
        ):
            raise ValueError
        return obj["access_token"], obj["refresh_token"]


# 桥脚本运行于 Python 3.11，不能依赖平台包或使用 3.12 的 type 语句。
ProtocolClass = type[DeviceProtocol] | type[KimiProtocol]


def device_for(cli: str) -> ProtocolClass:
    """宿主与镜像使用同一协议分派，未知入口不得沿用其他厂商的文件。"""
    if cli == "kimi":
        return KimiProtocol
    if cli == "codex":
        return DeviceProtocol
    raise ValueError


def read_login(directory: int, protocol: ProtocolClass = DeviceProtocol) -> bytes:
    """从事先独占创建的目录读取固定单文件，拒绝链接、FIFO、超限和读取中被替换。"""
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(protocol.FILE, flags, dir_fd=directory), "rb") as source:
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
        after = os.stat(protocol.FILE, dir_fd=directory, follow_symlinks=False)
        if (info.st_ino, info.st_dev, info.st_ctime_ns, info.st_size) != (
            after.st_ino,
            after.st_dev,
            after.st_ctime_ns,
            len(raw),
        ):
            raise ValueError
    protocol.validate(raw)
    return raw


def _read_prompt(stream: IO[bytes], protocol: ProtocolClass) -> str:
    """按行有界读取，避免等待整个授权流程结束才展示挑战。"""
    prompt = b""
    while len(prompt) < 8192:
        line = stream.readline(1024)
        if not line:
            raise ValueError
        prompt += line
        if protocol is KimiProtocol:
            if line == (KimiProtocol.WAIT + "\n").encode():
                break
        elif b"2. Enter this one-time code" in line:
            prompt += stream.readline(128)
            break
    return protocol.challenge(prompt.decode())


def _prepare(protocol: ProtocolClass, login: bool, env: dict[str, str]) -> int:
    """私有目录创建后立即固定描述符。只恢复受控配置，禁止容器自行打开授权链接。"""
    os.mkdir(protocol.HOME, 0o700)
    root = os.open(protocol.HOME, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    if protocol is DeviceProtocol:
        env["CODEX_HOME"] = protocol.HOME
        return root
    try:
        if shutil.which("xdg-open", path=env["PATH"]):
            raise ValueError
        env["KIMI_CODE_HOME"] = protocol.HOME
        with os.fdopen(
            os.open(
                "config.toml",
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                0o600,
                dir_fd=root,
            ),
            "wb",
        ) as config:
            if login:
                config.write(b"telemetry = false\n")
            else:
                with open(KimiProtocol.CONFIG, "rb") as approved:
                    config.write(approved.read())
        os.mkdir("credentials", 0o700, dir_fd=root)
        directory = os.open(
            "credentials", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root
        )
        return directory
    finally:
        os.close(root)


def run(channel: socket.socket, command: list[str]) -> None:
    """密钥与回复仅过匿名套接字。Kimi 登录提示在 stderr，其余诊断全部丢弃。"""
    previous = os.umask(0o077)
    try:
        _exchange(channel, command)
    finally:
        os.umask(previous)


def _exchange(channel: socket.socket, command: list[str]) -> None:
    """仅在独立桥进程中调整权限掩码，异常也要回收目录 FD 和子进程。"""
    protocol = device_for(command[0].removeprefix("/usr/local/bin/"))
    login = command[1] == "login"
    env = {
        "HOME": "/home/agent",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "NO_COLOR": "1",
        "RUST_LOG": "off",
    }
    directory = _prepare(protocol, login, env)
    try:
        secrets: tuple[str, ...] = ()
        if not login:
            length = int.from_bytes(channel.recv(4, socket.MSG_WAITALL), "big")
            if not 0 < length <= DeviceProtocol.FILE_BYTES:
                raise ValueError
            raw = channel.recv(length, socket.MSG_WAITALL)
            if len(raw) != length:
                raise ValueError
            secrets = protocol.validate(raw)
            fd = os.open(
                protocol.FILE,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                0o600,
                dir_fd=directory,
            )
            with os.fdopen(fd, "wb") as dest:
                dest.write(raw)
        stderr_prompt = login and protocol is KimiProtocol
        child = subprocess.Popen(
            command,
            env=env,
            stdin=subprocess.DEVNULL if login else None,
            stdout=subprocess.DEVNULL if stderr_prompt else subprocess.PIPE,
            stderr=subprocess.PIPE if stderr_prompt else subprocess.DEVNULL,
            close_fds=True,
        )
        try:
            stream = child.stderr if stderr_prompt else child.stdout
            if stream is None:
                raise ValueError
            if login:
                channel.sendall(_read_prompt(stream, protocol).encode())
            output = stream.read(DeviceProtocol.OUTPUT_BYTES + 1)
            if len(output) > DeviceProtocol.OUTPUT_BYTES or child.wait() != 0:
                raise ValueError
            if login:
                if b"://" in output:
                    raise ValueError
                # 部分失败分支的进程退出码仍为零。只接受个人账号成功提示，拒绝工作区切换。
                if stderr_prompt and output != b"Logged in to managed:kimi-code.\n":
                    raise ValueError
                output = read_login(directory, protocol)
            elif any(value.encode() in output for value in secrets):
                raise ValueError
            channel.sendall(len(output).to_bytes(4, "big") + output)
        finally:
            if child.poll() is None:
                child.kill()
            child.wait()
            if stream:
                stream.close()
    finally:
        os.close(directory)


if __name__ == "__main__":
    try:
        with socket.socket(fileno=int(sys.argv[1])) as private:
            run(private, sys.argv[2:])
    except Exception:
        sys.exit(1)
