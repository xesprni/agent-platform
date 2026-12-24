"""各角色共用的安全 JSON 行日志。只投影平台事件白名单，不渲染异常或参数。

每次追加重新打开稳定的角色锁文件，锁内检查当前文件、轮转、写入并关闭。
不缓存跨 fork 或轮转后失效的 inode。部署要求支持 flock 的本地 POSIX 卷。
"""

import fcntl
import json
import logging
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.diagnostics.logs import LogRole, open_regular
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
            if type(value := event.get(key)) in (int, float):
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
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n"
    ).encode()


class RoleFileHandler(logging.Handler):
    """以独立锁保护同一角色所有进程的轮转，不向默认 handleError 泄漏原记录。"""

    def __init__(self, settings: Settings, role: LogRole):
        super().__init__(settings.log_level)
        self.role = role
        self.path = Path(settings.log_dir) / f"{role}.log"
        self.maximum = settings.log_max_bytes
        self.backups = settings.log_backup_count
        self.warned = False
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open_regular(self.path.with_suffix(".lock"), append=True) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with open_regular(self.path, append=True):
                pass

    def emit(self, record: logging.LogRecord) -> None:
        """本地文件失败不影响请求，首次故障输出固定告警，恢复后复位。"""
        try:
            line = safe_line(record, self.role)
            with open_regular(self.path.with_suffix(".lock"), append=True) as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                with open_regular(self.path, append=True) as stream:
                    size = os.fstat(stream.fileno()).st_size
                    if not size or size + len(line) <= self.maximum:
                        stream.write(line)
                        self.warned = False
                        return
                for number in range(self.backups, 0, -1):
                    source = Path(f"{self.path}.{number - 1}") if number > 1 else self.path
                    try:
                        source.replace(f"{self.path}.{number}")
                    except FileNotFoundError:
                        continue
                with open_regular(self.path, append=True) as stream:
                    stream.write(line)
                self.warned = False
        except Exception:
            if not self.warned:
                print("文件日志写入失败，请检查权限与磁盘空间", file=sys.stderr)
                self.warned = True


def configure_logging(settings: Settings, role: LogRole) -> None:
    """进程入口幂等装配，保留现有控制台处理器。"""
    logger = logging.getLogger("agent_platform")
    for handler in tuple(logger.handlers):
        if isinstance(handler, RoleFileHandler):
            logger.removeHandler(handler)
            handler.close()
    try:
        handler = RoleFileHandler(settings, role)
    except OSError:
        print("文件日志目录不可写，请检查 AGENT_PLATFORM_LOG_DIR", file=sys.stderr)
        return
    logger.addHandler(handler)
    logger.setLevel(settings.log_level)
    print(f"文件日志已启用 {role}，目录 {settings.log_dir}", file=sys.stderr)
    logger.info("logging.started")
