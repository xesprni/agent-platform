"""采集实际领取进程的有限运行环境证据；不读取环境变量、主机名或凭据。"""

import os
import platform
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from typing import Final

from pydantic import BaseModel, ConfigDict


class RuntimeEnvironment(BaseModel):
    """缺失发行包版本记为 null，不用锁文件猜测实际已安装版本。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    python_version: str
    python_implementation: str
    system: str
    system_release: str
    machine: str
    process_id: int
    packages: dict[str, str | None]
    bundle_digest: str | None = None


class RuntimeEnvironmentCollector:
    """领取者本地采集；安装包版本进程内固定，运行中升级依赖必须重启进程。"""

    PACKAGES: Final[tuple[str, ...]] = (
        "agent-platform",
        "zen-engine",
        "deepagents",
        "langgraph",
        "langgraph-checkpoint-mysql",
        "SQLAlchemy",
        "httpx",
        "celery",
    )

    @staticmethod
    @lru_cache(maxsize=8)
    def _package_versions(process_id: int) -> tuple[tuple[str, str | None], ...]:
        """以 PID 隔离 prefork 缓存，固定清单限制采集成本及响应大小。"""
        versions: list[tuple[str, str | None]] = []
        for name in RuntimeEnvironmentCollector.PACKAGES:
            try:
                installed = version(name)
            except PackageNotFoundError:
                installed = None
            versions.append((name, installed))
        return tuple(versions)

    def capture(self) -> RuntimeEnvironment:
        """在业务事务外采集，数据库 started_at 标记其所属领取事实。"""
        process_id = os.getpid()
        return RuntimeEnvironment(
            python_version=platform.python_version(),
            python_implementation=platform.python_implementation(),
            system=platform.system(),
            system_release=platform.release(),
            machine=platform.machine(),
            process_id=process_id,
            packages=dict(self._package_versions(process_id)),
        )
