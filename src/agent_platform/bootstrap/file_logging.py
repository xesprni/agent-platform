"""各角色共用的安全 JSON 行日志。只投影平台事件白名单，不渲染异常或参数。

每次追加重新打开稳定的角色锁文件，锁内检查当前文件、轮转、写入并关闭。
不缓存跨 fork 或轮转后失效的 inode。部署要求支持 flock 的本地 POSIX 卷。
"""

import asyncio
import fcntl
import json
import logging
import math
import os
import queue
import re
import select
import sys
import threading
import time
import weakref
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from datetime import UTC, datetime
from logging.handlers import QueueHandler, QueueListener
from typing import Final

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.diagnostics.logs import LogRole, open_directory, regular_info
from agent_platform.shared.credential_text import redact_credential_text
from agent_platform.shared.request_context import request_trace_id


class EventFields:
    """仅从 write_event 投影服务端字段；路径只取路由模板，拒绝请求实值。"""

    LEVELS: Final = {
        logging.DEBUG: "DEBUG",
        logging.INFO: "INFO",
        logging.WARNING: "WARNING",
        logging.ERROR: "ERROR",
        logging.CRITICAL: "CRITICAL",
    }
    MESSAGES: Final = {
        "http.request.completed",
        "run.attempt.finished",
        "security.http.rejected",
        "security.audit.unavailable",
        "security.application.acceptance_rolled_back",
        "result.delivery.release_failed_after_receipt",
        "result.delivery.confirmation_failed_during_shutdown",
        "后台任务异常",
        "即时派发已满，等待持久补投",
        "Agent 记忆清理未完成，将在下个周期继续",
        "队列观测采样失败，本轮未更新指标",
        "Agent 会话清理未完成，将按持久进度重试",
        "连接池指标输出失败，不影响业务任务",
        "会话清理达到单次控制时限，后续 tick 继续",
        "logging.started",
        "result.delivery.tick_failed",
    }
    ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
    CODE = re.compile(r"[A-Z][A-Z0-9_]{0,79}")
    ROUTE = re.compile(r"/[a-zA-Z0-9_/{.}:-]{0,255}")
    MODULE = re.compile(r"agent_platform(?:\.[a-z_][a-z0-9_]*){0,12}")


def safe_line(record: logging.LogRecord, role: LogRole) -> bytes:
    """默认丢弃自由文本、位置参数、异常栈、任意 extra 及嵌套对象。"""
    fields: dict[str, object] = {}
    message = "服务事件"
    trace = request_trace_id.get()
    if isinstance(record.msg, str) and record.msg in EventFields.MESSAGES:
        message = record.msg
    event = getattr(record, "platform_event", None)
    if (
        isinstance(event, dict)
        and isinstance(event.get("event"), str)
        and event["event"] in EventFields.MESSAGES
    ):
        message = event["event"]
        trace = trace or event.get("trace_id")
        for key in ("status", "elapsed_ms", "attempt"):
            if (
                isinstance(value := event.get(key), (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
            ):
                fields[key] = value
        for key, pattern in (
            ("method", EventFields.CODE),
            ("error_code", EventFields.CODE),
            ("run_id", EventFields.ID),
            ("route", EventFields.ROUTE),
        ):
            value = event.get(key)
            if isinstance(value, str) and pattern.fullmatch(value):
                fields[key] = redact_credential_text(value)
    if record.exc_info:
        message = "服务出现异常，详细内容已隐藏"
    return (
        json.dumps(
            {
                "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
                "level": EventFields.LEVELS.get(record.levelno, "INFO"),
                "role": role,
                "module": record.name
                if EventFields.MODULE.fullmatch(record.name)
                else "agent_platform",
                "line": record.lineno,
                "trace_id": trace
                if isinstance(trace, str) and EventFields.ID.fullmatch(trace)
                else None,
                "message": message,
                **fields,
            },
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n"
    ).encode()


def _warn(message: str) -> None:
    """单次短写，跳过已满的管道。退出和派生路径不能等待 Python stderr 缓冲锁。"""
    try:
        if select.select([], [2], [], 0)[1]:
            os.write(2, (message + "\n").encode())
    except (OSError, ValueError):
        pass


class _FileSink(logging.Handler):
    """只在监听线程内持有跨进程锁。轮转的源和目标都相对于同一个可信目录。"""

    def __init__(self, settings: Settings, role: LogRole):
        super().__init__()
        self.path = settings.log_dir / f"{role}.log"
        self.maximum = settings.log_max_bytes
        self.backups = settings.log_backup_count
        self.opened: set[int] = set()
        self.cancelled = threading.Event()
        self.warned = False
        self.dropped = 0
        self.reported = 0
        self.next_warning = 0.0

    def createLock(self) -> None:
        """仅一个消费者。shutdown 会先获取每个 Handler 的锁，不能让磁盘 I/O 持有它。"""
        self.lock = None

    @contextmanager
    def _owned(self, fd: int) -> Iterator[int]:
        # 直接管理描述符，避免子进程接触父线程的 BufferedWriter 锁或重复刷新缓冲。
        self.opened.add(fd)
        try:
            yield fd
        finally:
            self.opened.remove(fd)
            os.close(fd)

    @contextmanager
    def _append(self, parent: int, name: str) -> Iterator[tuple[int, int]]:
        flags = os.O_WRONLY | os.O_APPEND | os.O_NONBLOCK | os.O_NOFOLLOW
        try:
            fd = os.open(name, flags | os.O_CREAT, 0o600, dir_fd=parent)
        except FileNotFoundError:
            # macOS 并发首次创建同名角色锁可返回 ENOENT。只重开一次胜出的文件，
            # 仍限定原目录、拒绝软链、复核属主和权限，绝不重放写入。
            fd = os.open(name, flags, dir_fd=parent)
        # 必须先登记再 fstat，文件系统在校验阶段就可能停顿。
        with self._owned(fd):
            yield fd, regular_info(fd).st_size

    def reset_child(self) -> None:
        """只关闭自己的副本，不执行 LOCK_UN，不使用父进程的 Event 或计数。"""
        for fd in self.opened:
            with suppress(OSError):
                os.close(fd)
        self.opened.clear()
        self.cancelled = threading.Event()
        self.warned = False
        self.dropped = self.reported = 0
        self.next_warning = 0.0

    def report_pressure(self) -> None:
        """只在消费线程或退出时写控制台，生产线程不等 stderr。"""
        now = time.monotonic()
        if self.dropped > self.reported and now >= self.next_warning:
            self.next_warning = now + RoleFileHandler.WARN_SECONDS
            self.reported = self.dropped
            _warn(f"文件日志入队失败，累计丢弃 {self.reported} 条")

    def _rotate(self, parent: int) -> None:
        for number in range(self.backups, 0, -1):
            name = self.path.name
            source = f"{name}.{number - 1}" if number > 1 else name
            try:
                os.replace(source, f"{name}.{number}", src_dir_fd=parent, dst_dir_fd=parent)
            except FileNotFoundError:
                continue

    @staticmethod
    def _write(fd: int, line: bytes) -> None:
        # 无缓冲文件允许短写，完整一行始终在同一个角色锁下追加。
        while line:
            count = os.write(fd, line)
            if not count:
                raise OSError
            line = line[count:]

    def _write_locked(self, parent: int, line: bytes) -> None:
        with self._append(parent, self.path.name) as (fd, size):
            if not size or size + len(line) <= self.maximum:
                self._write(fd, line)
                return
        self._rotate(parent)
        with self._append(parent, self.path.name) as (fd, _):
            self._write(fd, line)

    def emit(self, record: logging.LogRecord) -> None:
        """写入预先脱敏的字节行，磁盘异常只输出固定告警。"""
        try:
            self.report_pressure()
            line = record.msg
            if not isinstance(line, bytes):
                return
            with (
                self._owned(open_directory(self.path.parent)) as parent,
                self._append(parent, self.path.with_suffix(".lock").name) as (lock, _),
            ):
                while not self.cancelled.is_set():
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        self.cancelled.wait(RoleFileHandler.LOCK_RETRY_SECONDS)
                else:
                    return
                try:
                    self._write_locked(parent, line)
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)
                self.warned = False
        except Exception:
            if not self.warned:
                _warn("文件日志写入失败，请检查权限与磁盘空间")
                self.warned = True


class _Writer(QueueListener):
    """只在已排空或已丢弃积压、且生产端已暂停时投递一次结束标记。"""

    def __init__(self, owner: "RoleFileHandler"):
        # 超时后线程仍可能持有锁，保留所属处理器供 fork 回调关闭子进程副本。
        self.owner = owner
        self.ending = False
        super().__init__(owner.pending, owner.sink)

    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def wait_until(self, deadline: float) -> bool:
        if self._thread is not None:
            self._thread.join(max(0, deadline - time.monotonic()))
        return not self.alive()


class RoleFileHandler(QueueHandler):
    """生产端只保存脱敏字节。状态锁不覆盖排空、磁盘 I/O、线程退出或 stderr。

    正常派生前排空并停写；若磁盘超时，父进程沿用唯一的在途线程，
    子进程丢弃所有旧句柄和队列。停机与显式 flush 使用同一总时限。
    """

    CAPACITY: Final = 2048
    WARN_SECONDS: Final = 30
    DRAIN_SECONDS: Final = 2.0
    LOCK_RETRY_SECONDS: Final = 0.01
    TIMEOUT_WARNING: Final = "文件日志排空超时，已放弃剩余记录"
    METRICS: Final = ("agent_platform.metrics", "agent_platform.adapters.pools.metrics")
    # logging.shutdown 在 close 前默认再做一次 flush；close 已包含排空。
    flushOnClose = False

    def __init__(self, settings: Settings, role: LogRole):
        self._gate = threading.Lock()
        self.stopped = True
        self._paused = False
        self._timed_out = False
        self.pid = -1
        self.writer: _Writer | None = None
        self.pending: queue.Queue[logging.LogRecord] = queue.Queue(self.CAPACITY)
        super().__init__(self.pending)
        self.setLevel(settings.log_level)
        self.role = role
        self.sink = _FileSink(settings, role)
        self.sink.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent = open_directory(self.sink.path.parent)
        os.close(parent)
        with _fork_lock:
            _live.add(self)
            self.stopped = False
            self._start()

    def createLock(self) -> None:
        """Handler 外层不加锁，避免 logging.shutdown 在排空期间阻止其他线程退出。"""
        self.lock = None

    def _start(self) -> None:
        self.writer = _Writer(self)
        self.writer.start()
        self.pid = os.getpid()

    def filter(self, record: logging.LogRecord) -> bool:
        """指标及其子模块都有独立导出器，不参与角色文件轮转。"""
        return not any(
            record.name == prefix or record.name.startswith(prefix + ".") for prefix in self.METRICS
        ) and bool(super().filter(record))

    def emit(self, record: logging.LogRecord) -> None:
        """不调用默认格式化和错误回显，以免泄漏异常或参数。"""
        try:
            line = safe_line(record, self.role)
            item = logging.LogRecord(record.name, record.levelno, "", 0, line, (), None)
            with self._gate:
                if self.stopped:
                    return
                if self._paused:
                    self.sink.dropped += 1
                    return
                if self.pid != os.getpid() or self.writer is None or self.writer.ending:
                    if self.writer is not None and self.writer.alive():
                        self.sink.dropped += 1
                        return
                    self._start()
                self.enqueue(item)
                self._timed_out = False
        except Exception:
            self.sink.dropped += 1

    def _drain(self, deadline: float, *, stop: bool) -> None:
        """队列与线程共享绝对截止时间。超时仅放弃未消费记录，不强杀正在写盘的线程。"""
        writer = self.writer
        if writer is None or self.pid != os.getpid():
            return
        pending = self.pending
        with pending.all_tasks_done:
            drained = pending.all_tasks_done.wait_for(
                lambda: pending.unfinished_tasks == 0, max(0, deadline - time.monotonic())
            )
        with self._gate:
            if not drained and not writer.ending:
                while True:
                    try:
                        pending.get_nowait()
                        pending.task_done()
                    except queue.Empty:
                        break
                if self.stopped:
                    self.sink.cancelled.set()
            # fork 超时时不投递结束标记，父进程复用原线程，防止两个写者并存。
            if stop and not writer.ending and (drained or self.stopped):
                writer.ending = True
                writer.enqueue_sentinel()
        if stop and writer.ending:
            drained = writer.wait_until(deadline) and drained
        if not drained and not self._timed_out:
            self._timed_out = True
            _warn(self.TIMEOUT_WARNING)
        elif drained:
            self._timed_out = False

    def flush(self) -> None:
        """显式同步有总时限，不在业务请求路径调用。"""
        if not self.stopped:
            self._drain(time.monotonic() + self.DRAIN_SECONDS, stop=False)

    def close(self) -> None:
        """禁止新入队；跨 fork 尚未启动线程的处理器也必须关闭文件接收端。"""
        with self._gate:
            if self.stopped:
                return
            self.stopped = True
        try:
            deadline = time.monotonic() + (0 if self._timed_out else self.DRAIN_SECONDS)
            self._drain(deadline, stop=True)
            self.sink.report_pressure()
        finally:
            self.sink.close()
            super().close()

    def _before_fork(self, deadline: float) -> None:
        with self._gate:
            self._paused = True
        if not self.stopped:
            self._drain(deadline, stop=True)

    def _resume_parent(self) -> None:
        with self._gate:
            if not self.stopped and self.writer is not None and not self.writer.alive():
                self._start()
            # 派生和停机是独立的排空周期，不能沿用 fork 前已经耗尽的预算。
            self._timed_out = self._paused = False

    def _reset_child(self) -> None:
        self._gate = threading.Lock()
        self.sink.reset_child()
        self.pending = queue.Queue(self.CAPACITY)
        self.queue = self.pending
        self.writer = None
        self.pid = -1
        self._timed_out = self._paused = False


_live: weakref.WeakSet[RoleFileHandler] = weakref.WeakSet()
_fork_lock = threading.Lock()
_fork_handlers: tuple[RoleFileHandler, ...] = ()


def _before_fork() -> None:
    global _fork_handlers
    _fork_lock.acquire()
    _fork_handlers = tuple(_live)
    deadline = time.monotonic() + RoleFileHandler.DRAIN_SECONDS
    for handler in _fork_handlers:
        handler._before_fork(deadline)


def _after_fork(*, child: bool) -> None:
    global _fork_handlers
    try:
        for handler in _fork_handlers:
            if child:
                handler._reset_child()
            else:
                handler._resume_parent()
    finally:
        _fork_handlers = ()
        _fork_lock.release()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(
        before=_before_fork,
        after_in_parent=lambda: _after_fork(child=False),
        after_in_child=lambda: _after_fork(child=True),
    )


def stop_logging() -> None:
    """Celery 子进程可能不执行 Python 的 atexit，退出信号中显式排空。"""
    logger = logging.getLogger("agent_platform")
    for handler in tuple(logger.handlers):
        if isinstance(handler, RoleFileHandler):
            logger.removeHandler(handler)
            handler.close()


def configure_logging(settings: Settings, role: LogRole, *, announce: bool = True) -> None:
    """进程入口幂等装配，保留现有控制台处理器。"""
    logger = logging.getLogger("agent_platform")
    stop_logging()
    try:
        handler = RoleFileHandler(settings, role)
    except OSError:
        print("文件日志目录不可写，请检查 AGENT_PLATFORM_LOG_DIR", file=sys.stderr)
        return
    logger.addHandler(handler)
    logger.setLevel(settings.log_level)
    if announce:
        print(f"文件日志已启用 {role}，目录 {settings.log_dir}", file=sys.stderr)
        logger.info("logging.started")


@asynccontextmanager
async def role_logging(settings: Settings, role: LogRole) -> AsyncIterator[None]:
    """独立异步进程退出时最后排空日志，包括启动失败和资源释放异常。"""
    configure_logging(settings, role)
    try:
        yield
    finally:
        await asyncio.to_thread(stop_logging)
