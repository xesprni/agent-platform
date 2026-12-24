"""本机结构化日志的受限文件系统边界，仅接受服务枚举及轮转序号。

检索从文件尾反向扫描，游标为下一页的排他字节上界。单页最多读 2 MiB，
命中行再按序列化字节截断。下载锁定已打开的描述符和初始大小，不跟随追加。
"""

import asyncio
import json
import os
import re
import stat
from collections.abc import AsyncIterator
from contextlib import closing
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO, Final, Literal

from pydantic import BaseModel, Field

from agent_platform.shared.contracts import DomainError


class LogRole(StrEnum):
    """角色共用同一目录，副本各自挂载独立的本地卷。"""

    API = "api"
    WORKER = "worker"
    BEAT = "beat"
    KAFKA = "kafka"
    DELIVERY = "delivery"
    MCP = "mcp"


class LogLimits:
    """查询、响应与轮转的固定资源上限。"""

    FILE = re.compile(r"(?:" + "|".join(LogRole) + r")\.log(?:\.[1-9][0-9]?)?")
    SCAN: Final = 2 << 20
    RESPONSE: Final = 512 << 10
    CHUNK: Final = 64 << 10
    LINES: Final = 500
    BACKUPS: Final = 99


class LogQuery(BaseModel):
    """按字面量匹配，不接受客户端正则表达式。"""

    file: str = Field(max_length=40)
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] | None = None
    keyword: str | None = Field(default=None, max_length=128)
    trace_id: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=100, ge=1, le=LogLimits.LINES)
    before: int | None = Field(default=None, ge=0, le=2**63 - 1)


class LogPage(BaseModel):
    """最新记录在前，空页也可能有后续检索窗口。"""

    lines: list[str]
    before: int | None


def open_directory(path: Path) -> int:
    """通过目录描述符检查属主与权限，由调用方关闭。"""
    parent = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(parent)
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise PermissionError
        return parent
    except BaseException:
        os.close(parent)
        raise


def regular_info(fd: int) -> os.stat_result:
    """读写共用打开后的安全检查；返回同一次系统调用取得的文件大小。"""
    info = os.fstat(fd)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) not in (0o600, 0o640)
    ):
        raise PermissionError
    return info


def open_regular(path: Path, *, dir_fd: int | None = None) -> BinaryIO:
    """只读打开日志。O_NONBLOCK 避免检查类型前被 FIFO 挂起。

    传入的 dir_fd 必须由 open_directory 验证，生命周期由调用方管理。
    """
    parent = open_directory(path.parent) if dir_fd is None else dir_fd
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
    finally:
        if dir_fd is None:
            os.close(parent)
    try:
        regular_info(fd)
        return open(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


class LogReader:
    """仅枚举固定名称，打开文件时重新授权路径。"""

    def __init__(self, directory: Path):
        self.directory = directory

    def files(self) -> list[str]:
        """目录条目总数不影响返回上限，忽略未受管理的文件。"""
        names = []
        directory = None
        try:
            directory = open_directory(self.directory)
            with os.scandir(directory) as entries:
                for entry in entries:
                    if LogLimits.FILE.fullmatch(entry.name):
                        try:
                            with open_regular(self.directory / entry.name, dir_fd=directory):
                                names.append(entry.name)
                        except OSError:
                            continue
        except OSError:
            raise DomainError(
                "LOG_UNAVAILABLE", "无法读取日志目录，请检查挂载和权限", 503
            ) from None
        finally:
            if directory is not None:
                os.close(directory)
        return sorted(names)

    def open(self, name: str) -> BinaryIO:
        """调用方负责关闭；不可用与越权路径返回同一错误。"""
        if LogLimits.FILE.fullmatch(name):
            try:
                return open_regular(self.directory / name)
            except OSError:
                pass
        raise DomainError("LOG_NOT_FOUND", "日志文件不可用，请刷新列表", 404)

    def read(self, query: LogQuery) -> LogPage:
        """返回有界检索页。窗口起点落入上一行时，将该行留至下页。"""
        with closing(self.open(query.file)) as stream:
            end = stream.seek(0, os.SEEK_END)
            if query.before is not None:
                end = min(end, query.before)
            start = max(0, end - LogLimits.SCAN)
            stream.seek(start)
            raw = stream.read(end - start)
        lines: list[str] = []
        size = 0
        cursor = start + len(raw)
        if start:
            index = raw.find(b"\n")
            if index < 0 or index == len(raw) - 1:
                return LogPage(lines=[], before=start)
            raw = raw[index + 1 :]
        for part in reversed(raw.splitlines(keepends=True)):
            if len(part) <= LogLimits.CHUNK and part.endswith(b"\n"):
                try:
                    line = part.decode().rstrip()
                    event = json.loads(line)
                except (ValueError, RecursionError):
                    event = None
                if (
                    isinstance(event, dict)
                    and (not query.level or event.get("level") == query.level)
                    and (not query.trace_id or event.get("trace_id") == query.trace_id)
                    and (not query.keyword or query.keyword in line)
                ):
                    size += len(json.dumps(line).encode()) + 1
                    if size > LogLimits.RESPONSE - 128:
                        break
                    lines.append(line)
            cursor -= len(part)
            if len(lines) == query.limit:
                break
        return LogPage(lines=lines, before=cursor or None)


def chunks(stream: BinaryIO) -> AsyncIterator[bytes]:
    """创建响应时固定大小，不等到发送响应头后第一次迭代才取快照。"""
    try:
        return _read_chunks(stream, os.fstat(stream.fileno()).st_size)
    except OSError:
        stream.close()
        raise


async def _read_chunks(stream: BinaryIO, remaining: int) -> AsyncIterator[bytes]:
    """正常读完、取消或异步生成器关闭时释放描述符。"""
    try:
        while remaining:
            part = await asyncio.to_thread(stream.read, min(remaining, LogLimits.CHUNK))
            if not part:
                return
            remaining -= len(part)
            yield part
    finally:
        stream.close()
