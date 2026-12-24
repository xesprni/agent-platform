"""宿主更新状态机。只有宿主检查的镜像身份与落盘记录可决定版本下限。"""

import fcntl
import logging
import os
import stat
import threading
from pathlib import Path
from typing import Final, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from agent_platform.modules.updates.contracts import (
    Instruction,
    Phase,
    Progress,
    ReleaseLimits,
    approve_image,
    precedence,
)
from agent_platform.shared.contracts import DomainError

from .compose import HostSettings, Installed, persist, trusted_path


class Deployment(Protocol):
    """Docker 与隔离测试替身共用的窄接口。"""

    def snapshot(self) -> Installed: ...
    def pull(self, target: Installed) -> None: ...
    def switch(self, target: Installed) -> None: ...
    def verify(self, version: str) -> None: ...


class Journal(BaseModel):
    """安装记录在受理、拉取及失败时保持不变，只有成功才能提高版本下限。"""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    progress: Progress
    installed_version: str
    installed_image: str
    highest_installed_version: str
    consecutive_failures: int = Field(ge=0)
    target_image: str | None = None

    @property
    def installed(self) -> Installed:
        return Installed(self.installed_image, self.installed_version)

    def validate_snapshot(self, prefixes: tuple[str, ...]) -> None:
        """不从不一致的状态推断回退目标，异常记录须由管理员对照备份恢复。"""
        approve_image(self.installed_image, prefixes)
        current = precedence(self.installed_version)
        highest = precedence(self.highest_installed_version)
        if current > highest or (
            self.consecutive_failures >= Engine.FAILURE_LIMIT and not self.progress.manual_recovery
        ):
            raise ValueError("宿主版本或失败计数不一致")
        if self.progress.phase != Phase.IDLE:
            if not self.target_image or not self.progress.target:
                raise ValueError("缺少目标信息")
            approve_image(self.target_image, prefixes)
            target = precedence(self.progress.target)
            if self.progress.phase == Phase.SUCCEEDED:
                if (
                    self.target_image != self.installed_image
                    or self.progress.target != self.installed_version
                    or highest != current
                    or self.consecutive_failures
                ):
                    raise ValueError("成功记录与安装状态不一致")
            elif target <= highest or self.target_image == self.installed_image:
                raise ValueError("目标与安装状态不一致")


def _open_private(path: Path, flags: int) -> int:
    """禁止软硬链接、FIFO、非本人文件与宽松权限。"""
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise PermissionError("宿主状态文件不可信")
        return fd
    except BaseException:
        os.close(fd)
        raise


class Engine:
    """同一项目只允许一位写者。受理先落盘，再启动唯一的更新线程。

    首次受信部署须显式初始化。回退前先同步独立锁文件中的恢复标记，
    即使终态写满磁盘，重启也不会再次执行切换。
    """

    FAILURE_LIMIT: Final = 2
    JOIN_SECONDS: Final = 0.2
    NORMAL: Final = b"0"
    RECOVERING: Final = b"1"

    def __init__(self, settings: HostSettings, deployment: Deployment, *, initialize: bool = False):
        self.settings = settings
        self.deployment = deployment
        trusted_path(settings.project, directory=True)
        self.path = settings.project / ".platform-update.json"
        self._mutex = threading.Lock()
        self._thread: threading.Thread | None = None
        self._closed = False
        self._lease = _open_private(
            settings.project / ".platform-update.lock", os.O_CREAT | os.O_RDWR
        )
        try:
            fcntl.flock(self._lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            marker = os.pread(self._lease, 2, 0)
            if initialize:
                if marker or self.path.exists() or self.path.is_symlink():
                    raise ValueError("禁止覆盖既有宿主状态")
                current = self._snapshot()
                self._save(
                    Journal(
                        progress=Progress(phase=Phase.IDLE, generation=uuid4()),
                        installed_image=current.image,
                        installed_version=current.version,
                        highest_installed_version=current.version,
                        consecutive_failures=0,
                    )
                )
                self._mark(self.NORMAL)
            else:
                self._journal = self._load()
                if marker != self.NORMAL:
                    self._block()
                elif self.progress.phase.active and not self.progress.manual_recovery:
                    self._recover()
        except BaseException:
            os.close(self._lease)
            raise

    def _snapshot(self) -> Installed:
        current = self.deployment.snapshot()
        approve_image(current.image, self.settings.allowed_image_prefixes)
        precedence(current.version)
        return current

    def _load(self) -> Journal:
        with os.fdopen(_open_private(self.path, os.O_RDONLY), "rb") as stream:
            journal = Journal.model_validate_json(stream.read(ReleaseLimits.COMMAND_BYTES))
        journal.validate_snapshot(self.settings.allowed_image_prefixes)
        return journal

    def _mark(self, marker: bytes) -> None:
        if os.pwrite(self._lease, marker, 0) != len(marker):
            raise OSError("未持久化恢复标记")
        os.fsync(self._lease)

    def close(self) -> None:
        """拒绝新的受理，在全部写入结束后才释放进程锁。"""
        with self._mutex:
            if self._closed:
                return
            self._closed = True
            if self._thread:
                self._thread.join()
            os.close(self._lease)

    @property
    def progress(self) -> Progress:
        """发布不可变进度快照。"""
        return self._journal.progress

    def _save(self, journal: Journal) -> None:
        persist(self.path, journal.model_dump_json())
        self._journal = journal

    def _block(self) -> None:
        """磁盘不可信时以内存锁拒绝新指令，不向外暴露异常与文件内容。"""
        progress = self.progress.model_copy(
            update={
                "phase": Phase.FAILED,
                "manual_recovery": True,
                "events": ("宿主状态异常，请人工核验镜像、状态与磁盘",),
            }
        )
        self._journal = self._journal.model_copy(update={"progress": progress})
        logging.getLogger(__name__).error("宿主状态不可靠，已停止自动安装")

    def _advance(self, phase: Phase, message: str, *, locked: bool = False) -> None:
        state = self._journal
        failures = state.consecutive_failures
        if phase == Phase.SUCCEEDED:
            state = state.model_copy(
                update={
                    "installed_version": self.progress.target,
                    "installed_image": state.target_image,
                    "highest_installed_version": self.progress.target,
                }
            )
            failures = 0
        elif phase in (Phase.FAILED, Phase.ROLLED_BACK):
            failures += 1
        progress = self.progress.model_copy(
            update={
                "phase": phase,
                "manual_recovery": locked or failures >= self.FAILURE_LIMIT,
                "events": (*self.progress.events, message)[-ReleaseLimits.EVENTS :],
            }
        )
        self._save(
            state.model_copy(update={"progress": progress, "consecutive_failures": failures})
        )

    def accept(self, command: Instruction) -> Progress:
        """签名、版本与最低兼容版本均以宿主为准。客户端版本仅用于发现错连。"""
        with self._mutex:
            if (
                self._closed
                or self.progress.manual_recovery
                or self.progress.phase.active
                or self.progress.generation != command.generation
            ):
                raise DomainError("UPDATE_BUSY", "重复请求或需要人工核验", 409)
            # 终态刚落盘时旧线程可能尚未退出；必须在新受理落盘前确认写者已离开。
            if self._thread is not None:
                self._thread.join(self.JOIN_SECONDS)
                if self._thread.is_alive():
                    raise DomainError("UPDATE_BUSY", "上次更新仍在结束，请稍后重试", 409)
            # 先验证签名与宿主持久下限，拒绝不可信命令触发 Docker 操作。
            state = self._journal
            prefixes = self.settings.allowed_image_prefixes
            if not command.manifest.verify(
                self.settings.signing_public_key, prefixes, state.highest_installed_version
            ):
                raise DomainError("UPDATE_SAME", "已安装该版本", 409)
            try:
                if self._load() != state or os.pread(self._lease, 2, 0) != self.NORMAL:
                    raise ValueError
                current = self._snapshot()
            except Exception:
                raise DomainError("UPDATE_HOST_INVALID", "请核验宿主状态与运行镜像", 409) from None
            release = command.manifest.release
            floor = max((current.version, state.highest_installed_version), key=precedence)
            if (
                current != state.installed
                or current.version != command.current
                or current.image == release.image
                or precedence(release.version) <= precedence(floor)
                or precedence(current.version) < precedence(release.minimum_version)
            ):
                raise DomainError("UPDATE_HOST_CONFLICT", "宿主版本、部署或兼容要求不一致", 409)
            release.require_fresh()
            progress = Progress(
                phase=Phase.CHECKING,
                generation=uuid4(),
                target=release.version,
                events=("已验证发布签名和运行镜像",),
            )
            try:
                self._save(
                    state.model_copy(update={"progress": progress, "target_image": release.image})
                )
            except OSError:
                self._block()
                raise DomainError("UPDATE_STORAGE", "无法记录更新指令", 409) from None
            self._thread = threading.Thread(target=self._run, args=(command,), daemon=False)
            self._thread.start()
            return progress

    def _run(self, command: Instruction) -> None:
        release = command.manifest.release
        target = Installed(release.image, release.version)
        try:
            self._advance(Phase.PULLING, "已记录原镜像，正在下载新版本")
            self.deployment.pull(target)
            if self._snapshot() != self._journal.installed:
                raise RuntimeError
            release.require_fresh()
            self._advance(Phase.RESTARTING, "正在重启应用服务")
            self.deployment.switch(target)
            self._advance(Phase.VERIFYING, "正在验证新版本与服务就绪状态")
            self.deployment.verify(target.version)
            if self._snapshot() != target:
                raise RuntimeError
            self._advance(Phase.SUCCEEDED, "新版本已通过健康检查")
        except Exception:
            self._recover()

    def _recover(self) -> None:
        """同一次中断只计一次失败。落盘失败保留恢复标记，等待人工核验。"""
        try:
            self._mark(self.RECOVERING)
            if self.progress.phase in (Phase.CHECKING, Phase.PULLING):
                self._advance(Phase.FAILED, "环境核验或下载失败或中断，未变更运行配置")
            else:
                self._rollback()
            self._mark(self.NORMAL)
        except OSError:
            self._block()

    def _rollback(self) -> None:
        previous = self._journal.installed
        try:
            self.deployment.switch(previous)
            self.deployment.verify(previous.version)
            if self._snapshot() != previous:
                raise RuntimeError
        except Exception:
            self._advance(Phase.FAILED, "原版本恢复未通过验证，请立即人工检查", locked=True)
            return
        self._advance(Phase.ROLLED_BACK, "重启或健康验证失败或中断，原镜像已恢复，数据库未回退")
