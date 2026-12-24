"""独立解释器验证真实 fork、flock、满队列及 logging.shutdown 的锁顺序。

从父测试进程设置硬超时，子进程只使用专用临时目录和合成日志。测试脚本直接
进入被测解释器，避免从持有测试插件锁的 pytest 进程派生。
"""

import fcntl
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agent_platform.bootstrap import file_logging
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.file_logging import RoleFileHandler
from agent_platform.modules.diagnostics.logs import LogRole


def _handler(path: Path) -> RoleFileHandler:
    config = Settings(
        log_dir=path, secret_key=os.urandom(32).hex(), credential_key=os.urandom(32).hex()
    )
    return RoleFileHandler(config, LogRole.WORKER)


def _block_write(handler: RoleFileHandler, logger: logging.Logger) -> threading.Event:
    """在持有真实角色锁和日志描述符的情况下暂停写入，另使待写队列饱和。"""
    entered = threading.Event()
    release = threading.Event()
    write = handler.sink._write
    parent = os.getpid()

    def paused(stream, line):
        if os.getpid() == parent and not entered.is_set():
            entered.set()
            assert release.wait(12)
        write(stream, line)

    handler.sink._write = paused
    logger.info("http.request.completed")
    assert entered.wait(3) and len(handler.sink.opened) == 3
    for _ in range(256):
        logger.info("http.request.completed")
    assert handler.pending.full() and handler.sink.dropped == 256 - handler.CAPACITY
    return release


def _fork(path: Path, handler: RoleFileHandler, logger: logging.Logger, stall: bool) -> None:
    release = _block_write(handler, logger)
    descriptors = set(handler.sink.opened)
    old = handler.writer
    initial_queue = handler.pending
    if not stall:
        threading.Timer(0.05, release.set).start()
    start = time.monotonic()
    child = os.fork()
    elapsed = time.monotonic() - start
    if not child:
        assert handler.pid == -1 and handler.writer is None and not handler.sink.opened
        assert handler.pending is not initial_queue and handler.pending.empty()
        for fd in descriptors:
            with pytest.raises(OSError):
                os.fstat(fd)
        print("child inherited_fds=0 pending=0 listeners=0", flush=True)
    else:
        assert elapsed < handler.DRAIN_SECONDS + 1
        assert (old is handler.writer) is stall
        assert old.alive() is stall and handler.writer.alive()
        if stall:
            # 子进程不得用 LOCK_UN 解除父进程仍持有的共享文件描述锁。
            with (path / "worker.lock").open("rb") as probe:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        release.set()
        print(
            f"fork={elapsed:.3f}s parent_fds_before={sorted(descriptors)} parent_listener_count=1",
            flush=True,
        )
    for _ in range(12):
        logger.info("logging.started")
    handler.close()
    assert not handler.writer.alive() and not handler.sink.opened
    if not child:
        os._exit(0)
    status = os.waitpid(child, 0)[1]
    assert os.waitstatus_to_exitcode(status) == 0
    records = [json.loads(line) for line in (path / "worker.log").read_text().splitlines()]
    assert sum(record["message"] == "logging.started" for record in records) == 24
    assert len(records) == 25 + (0 if stall else handler.CAPACITY)
    print(f"parent+child writes={len(records)} child_exit=0 parent_fds_after=0")


def _fork_during_validation(handler: RoleFileHandler, logger: logging.Logger) -> None:
    """文件已打开、尚未完成校验时超时派生，子进程也不能持有未来的锁。"""
    original = file_logging.regular_info
    parent = os.getpid()
    entered = threading.Event()
    release = threading.Event()

    def pause(fd: int) -> os.stat_result:
        if os.getpid() == parent:
            entered.set()
            assert release.wait(12)
        return original(fd)

    file_logging.regular_info = pause
    logger.info("logging.started")
    assert entered.wait(3)
    descriptors = set(handler.sink.opened)
    assert len(descriptors) == 2
    child = os.fork()
    if child:
        release.set()
    else:
        for fd in descriptors:
            with pytest.raises(OSError):
                os.fstat(fd)
        logger.info("logging.started")
    handler.close()
    assert not handler.writer.alive() and not handler.sink.opened
    if not child:
        os._exit(0)
    assert os.waitpid(child, 0)[1] == 0
    assert len(handler.sink.path.read_text().splitlines()) == 2
    print("validation stalled, descriptors=2 child inherited_fds=0 child_exit=0 writes=2")


def _probe(path: Path, case: str) -> None:
    RoleFileHandler.DRAIN_SECONDS = 0.35
    RoleFileHandler.CAPACITY = 16
    logger = logging.Logger("agent_platform.test", logging.INFO)
    handler = _handler(path)
    logger.addHandler(handler)
    if case in ("fork", "fork_timeout"):
        _fork(path, handler, logger, case == "fork_timeout")
        return
    if case == "validation":
        _fork_during_validation(handler, logger)
        return
    if case == "child_close":
        child = os.fork()
        handler.close()
        assert handler.sink._closed and handler.stopped
        if not child:
            assert handler.writer is None and handler.pid == -1
            os._exit(0)
        assert os.waitpid(child, 0)[1] == 0
        return
    if case == "flock":
        with (path / "worker.lock").open("wb") as lock:
            os.fchmod(lock.fileno(), 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX)
            logger.info("logging.started")
            start = time.monotonic()
            handler.close()
            assert handler.writer.wait_until(start + 1.5)
            assert not handler.sink.opened
            print(f"flock close={time.monotonic() - start:.3f}s remaining_fds=0")
        return
    release = _block_write(handler, logger)
    if case == "atexit":
        return
    if case == "shutdown":
        concurrent = threading.Timer(0.05, logger.warning, args=("logging.started",))
        concurrent.start()
    start = time.monotonic()
    if case == "shutdown":
        logging.shutdown()
        assert not concurrent.is_alive()
    else:
        if case == "flush":
            handler.flush()
            assert handler.pending.empty()
        handler.close()
    elapsed = time.monotonic() - start
    assert 0.3 <= elapsed < 0.65
    assert handler.stopped
    print(f"{case} total={elapsed:.3f}s timeout={handler.DRAIN_SECONDS}s queue_full=True")
    release.set()
    assert handler.writer.wait_until(time.monotonic() + 1)
    assert not handler.sink.opened and handler.pending.unfinished_tasks == 0


@pytest.mark.parametrize(
    "case",
    [
        "fork",
        "fork_timeout",
        "validation",
        "child_close",
        "flush",
        "close",
        "flock",
        "shutdown",
        "atexit",
    ],
)
def test_logging_process_lifecycle(tmp_path: Path, case: str) -> None:
    start = time.monotonic()
    result = subprocess.run(
        [sys.executable, __file__, str(tmp_path), case],
        capture_output=True,
        text=True,
        timeout=10,
    )
    elapsed = time.monotonic() - start
    assert result.returncode == 0, (result.stdout, result.stderr)
    warnings = result.stderr.count(RoleFileHandler.TIMEOUT_WARNING)
    assert warnings == (0 if case in ("fork", "child_close") else 1), result.stderr
    assert "Exception ignored" not in result.stderr and "Traceback" not in result.stderr
    print(
        f"{case} exit={result.returncode} wall={elapsed:.3f}s timeout_warnings={warnings}",
        result.stdout.strip(),
    )


if __name__ == "__main__":
    _probe(Path(sys.argv[1]), sys.argv[2])
