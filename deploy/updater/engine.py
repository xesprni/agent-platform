"""单宿主更新状态机。锁与原子状态文件独立于被重建的 API 容器。"""

import fcntl
import threading
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from agent_platform.modules.updates.contracts import Instruction, Phase, Progress, approve_image
from agent_platform.shared.contracts import DomainError

from .compose import HostSettings, persist


class Deployment(Protocol):
    """真实 Docker 与隔离测试替身共用的窄接口。"""

    def snapshot(self, version: str) -> str: ...
    def pull(self, image: str) -> None: ...
    def switch(self, image: str) -> None: ...
    def verify(self, version: str) -> None: ...


class Journal(BaseModel):
    """落盘只保留固定进度、目标和回退依据，绝不写入命令输出或密钥。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    progress: Progress
    previous_image: str | None = None
    previous_version: str | None = None
    target_image: str | None = None


class Engine:
    """持有进程锁直到关闭；所有提交在同一个互斥区消费 generation 并落盘。

    先持久化 RESTARTING，再接触部署配置。重启后只回退可能切换过的操作，
    不重放原指令。回退无法验证时锁住后续自动更新，等待人工恢复。
    """

    def __init__(self, settings: HostSettings, deployment: Deployment):
        self.settings = settings
        self.deployment = deployment
        self.path: Path = settings.project / ".platform-update.json"
        self._lease = (settings.project / ".platform-update.lock").open("a")
        self._mutex = threading.Lock()
        self._thread: threading.Thread | None = None
        try:
            fcntl.flock(self._lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if self.path.exists():
                self._journal = Journal.model_validate_json(self.path.read_bytes())
                self._recover()
            else:
                self._save(Journal(progress=Progress(phase=Phase.IDLE, generation=uuid4())))
        except BaseException:
            self._lease.close()
            raise

    def close(self) -> None:
        """优雅停机等待有界 Docker 和健康检查完成，强制终止由下次启动恢复。"""
        if self._thread:
            self._thread.join()
        self._lease.close()

    @property
    def progress(self) -> Progress:
        """不可变快照仅在完整替换成功后发布。"""
        return self._journal.progress

    def _save(self, journal: Journal) -> None:
        persist(self.path, journal.model_dump_json())
        self._journal = journal

    def _advance(
        self, phase: Phase, message: str, *, previous: str | None = None, locked: bool = False
    ) -> None:
        progress = self.progress.model_copy(
            update={
                "phase": phase,
                "manual_recovery": locked,
                "events": (*self.progress.events, message),
            }
        )
        self._save(
            self._journal.model_copy(
                update={
                    "progress": progress,
                    "previous_image": previous or self._journal.previous_image,
                }
            )
        )

    def accept(self, command: Instruction) -> Progress:
        """校验离线签名、版本和仓库；在返回 202 前持久化唯一受理事实。"""
        with self._mutex:
            if (
                self.progress.manual_recovery
                or self.progress.phase.active
                or self.progress.generation != command.generation
            ):
                raise DomainError("UPDATE_BUSY", "重复请求或需要人工核验", 409)
            if not command.manifest.verify(
                self.settings.signing_public_key,
                self.settings.allowed_image_prefixes,
                command.current,
            ):
                raise DomainError("UPDATE_SAME", "已安装该版本", 409)
            release = command.manifest.release
            progress = Progress(
                phase=Phase.CHECKING,
                generation=uuid4(),
                target=release.version,
                events=("已验证发布签名，正在检查运行环境",),
            )
            self._save(
                Journal(
                    progress=progress, previous_version=command.current, target_image=release.image
                )
            )
            self._thread = threading.Thread(target=self._run, args=(command,), daemon=False)
            self._thread.start()
            return progress

    def _run(self, command: Instruction) -> None:
        release = command.manifest.release
        try:
            previous = self.deployment.snapshot(command.current)
            approve_image(previous, self.settings.allowed_image_prefixes)
            self._advance(Phase.PULLING, "已记录原镜像，正在下载新版本", previous=previous)
            self.deployment.pull(release.image)
            self._advance(Phase.RESTARTING, "正在重启应用服务")
            self.deployment.switch(release.image)
            self._advance(Phase.VERIFYING, "正在验证新版本与服务就绪状态")
            self.deployment.verify(release.version)
            self._advance(Phase.SUCCEEDED, "新版本已通过健康检查")
        except Exception:
            self._recover()

    def _recover(self) -> None:
        phase = self.progress.phase
        if not phase.active:
            return
        if phase in (Phase.CHECKING, Phase.PULLING):
            self._advance(Phase.FAILED, "环境核验或镜像下载失败或中断，未变更运行配置")
            return
        image = self._journal.previous_image
        version = self._journal.previous_version
        try:
            if not image or not version:
                raise ValueError
            approve_image(image, self.settings.allowed_image_prefixes)
            reason = "健康检查未通过或中断" if phase == Phase.VERIFYING else "应用重启失败或中断"
            # RESTARTING / VERIFYING 已持久化，磁盘故障不能阻止恢复旧镜像。
            try:
                self._advance(Phase.RESTARTING, f"{reason}，正在恢复原镜像")
            except OSError:
                pass
            self.deployment.switch(image)
            self.deployment.verify(version)
        except Exception:
            self._advance(Phase.FAILED, "原版本恢复未通过验证，请立即人工检查", locked=True)
            return
        self._advance(Phase.ROLLED_BACK, "原镜像已恢复并通过健康检查，数据库未回退")
