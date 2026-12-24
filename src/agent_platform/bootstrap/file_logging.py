"""各角色共用的安全 JSON 行日志。只投影平台事件白名单，不渲染异常或参数。

每次追加重新打开稳定的角色锁文件，锁内检查当前文件、轮转、写入并关闭。
不缓存跨 fork 或轮转后失效的 inode。部署要求支持 flock 的本地 POSIX 卷。
"""

import fcntl
import json
import logging
import math
import os
import queue
import re
import sys
import time
from datetime import UTC, datetime
from logging.handlers import QueueHandler, QueueListener
from typing import Final

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.diagnostics.logs import LogRole, open_directory, open_regular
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


class _FileSink(logging.Handler):
    """只在监听线程内持有跨进程锁。轮转的源和目标都相对于同一个可信目录。"""

    def __init__(self, settings: Settings, role: LogRole):
        super().__init__()
        self.path = settings.log_dir / f"{role}.log"
        self.maximum = settings.log_max_bytes
        self.backups = settings.log_backup_count
        self.warned = False
        self.dropped = 0
        self.reported = 0
        self.next_warning = 0.0

    def report_pressure(self) -> None:
        """只在消费线程或退出时写控制台，生产线程不等 stderr。"""
        now = time.monotonic()
        if self.dropped > self.reported and now >= self.next_warning:
            self.next_warning = now + RoleFileHandler.WARN_SECONDS
            self.reported = self.dropped
            print(f"文件日志入队失败，累计丢弃 {self.reported} 条", file=sys.stderr)

    def _rotate(self) -> None:
        parent = open_directory(self.path.parent)
        try:
            for number in range(self.backups, 0, -1):
                name = self.path.name
                source = f"{name}.{number - 1}" if number > 1 else name
                try:
                    os.replace(source, f"{name}.{number}", src_dir_fd=parent, dst_dir_fd=parent)
                except FileNotFoundError:
                    continue
        finally:
            os.close(parent)

    def emit(self, record: logging.LogRecord) -> None:
        """写入预先脱敏的字节行，磁盘异常只输出固定告警。"""
        try:
            self.report_pressure()
            line = record.msg
            if not isinstance(line, bytes):
                return
            with open_regular(self.path.with_suffix(".lock"), append=True) as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                with open_regular(self.path, append=True) as stream:
                    size = stream.tell()
                    if not size or size + len(line) <= self.maximum:
                        stream.write(line)
                        self.warned = False
                        return
                self._rotate()
                with open_regular(self.path, append=True) as stream:
                    stream.write(line)
                self.warned = False
        except Exception:
            if not self.warned:
                print("文件日志写入失败，请检查权限与磁盘空间", file=sys.stderr)
                self.warned = True


class RoleFileHandler(QueueHandler):
    """生产线程只投影当前上下文并非阻塞入队，队列内不保存原始记录或异常引用。

    每个进程创建自己的队列。fork 的子进程不会等待继承的父线程或复写其队列。
    在停机阶段先阻止新记录，再排空有限队列，最后停止监听器。
    """

    CAPACITY: Final = 2048
    WARN_SECONDS: Final = 30
    METRICS: Final = ("agent_platform.metrics", "agent_platform.adapters.pools.metrics")

    def __init__(self, settings: Settings, role: LogRole):
        self.pending: queue.Queue[logging.LogRecord] = queue.Queue(self.CAPACITY)
        super().__init__(self.pending)
        self.setLevel(settings.log_level)
        self.role = role
        self.sink = _FileSink(settings, role)
        self.sink.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent = open_directory(self.sink.path.parent)
        os.close(parent)
        self.stopped = False
        self._start()

    def _start(self) -> None:
        self.pid = os.getpid()
        self.sink.dropped = self.sink.reported = 0
        self.sink.next_warning = 0.0
        self.writer = QueueListener(self.pending, self.sink)
        self.writer.start()

    def filter(self, record: logging.LogRecord) -> bool:
        """指标另有显式导出器，不参与角色文件轮转。"""
        return record.name not in self.METRICS and bool(super().filter(record))

    def emit(self, record: logging.LogRecord) -> None:
        """不调用 QueueHandler 默认格式化和错误回显，以免泄漏异常或参数。"""
        if self.stopped:
            return
        if self.pid != os.getpid():
            self.pending = queue.Queue(self.CAPACITY)
            self.queue = self.pending
            self._start()
        try:
            line = safe_line(record, self.role)
            self.enqueue(logging.LogRecord(record.name, record.levelno, "", 0, line, (), None))
        except Exception:
            self.sink.dropped += 1

    def flush(self) -> None:
        """仅供显式停机或测试同步，业务请求不调用。"""
        if getattr(self, "pid", None) == os.getpid() and not self.stopped:
            self.pending.join()

    def close(self) -> None:
        """互斥排空后投递结束标记，避免满队列导致 stop 失败。"""
        self.acquire()
        try:
            if getattr(self, "pid", None) == os.getpid() and not self.stopped:
                self.stopped = True
                self.pending.join()
                self.writer.stop()
                self.sink.report_pressure()
                self.sink.close()
            super().close()
        finally:
            self.release()


def stop_logging() -> None:
    """Celery 子进程可能不执行 Python 的 atexit，退出信号中显式排空。"""
    logger = logging.getLogger("agent_platform")
    for handler in tuple(logger.handlers):
        if isinstance(handler, RoleFileHandler):
            logger.removeHandler(handler)
            handler.close()


def configure_logging(settings: Settings, role: LogRole) -> None:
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
    print(f"文件日志已启用 {role}，目录 {settings.log_dir}", file=sys.stderr)
    logger.info("logging.started")
