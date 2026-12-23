"""CLI 探测、连接校验和 Worker 调用共用相同的注册表、镜像授权与并发边界。"""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol

from agent_platform.adapters.agent_cli.process import Invocation, PodmanProcess
from agent_platform.adapters.agent_cli.registry import CliAdapter, CliRegistry
from agent_platform.modules.agent_cli.contracts import (
    CliBinding,
    CliDeployment,
    CliHealth,
    CliLimits,
    CliPreset,
    CliRelease,
    CliState,
)
from agent_platform.shared.contracts import DomainError


class CliProcess(Protocol):
    """替换隔离执行器供测试使用，生产只有 Podman。"""

    async def run(self, call: Invocation) -> str: ...


def health_error(error: DomainError) -> CliHealth:
    """将固定错误码映射成可操作状态，未知故障不伪装成未认证。"""
    state = {
        "CLI_AUTH": CliState.UNAUTHENTICATED,
        "CLI_MISSING": CliState.MISSING,
        "CLI_UNCONFIGURED": CliState.UNKNOWN,
    }.get(error.code, CliState.ERROR)
    return CliHealth(state=state, guidance=error.message)


class CliRuntime:
    """由进程 Runtime 持有，禁止跨循环共享。并发已满时快速失败，避免无限等待。"""

    def __init__(
        self,
        deployment: CliDeployment,
        *,
        process: CliProcess | None = None,
        registry: CliRegistry | None = None,
    ) -> None:
        self.deployment = deployment
        self.process = process or PodmanProcess()
        self.registry = registry or CliRegistry()
        self.slots = asyncio.Semaphore(deployment.concurrency)
        self._updating: set[str] = set()

    @contextmanager
    def upgrade_slot(self, uid: str) -> Iterator[None]:
        """同一事件循环按数据库规范化的连接 ID 防重，断流或取消后立即释放。"""
        if uid in self._updating:
            raise DomainError("CLI_BUSY", "此连接正在更新，请稍后刷新", 409)
        self._updating.add(uid)
        try:
            yield
        finally:
            self._updating.discard(uid)

    async def _run(self, request: Invocation) -> str:
        if request.release not in self.deployment.releases.get(request.adapter.cli, []):
            raise DomainError("CLI_REVOKED", "当前执行节点未批准此固定镜像，请核对部署清单", 409)
        if self.slots.locked():
            raise DomainError("CLI_BUSY", "CLI 执行名额已满，请稍后再试", 409)
        async with self.slots:
            return await self.process.run(request)

    async def inspect(self, adapter: CliAdapter, release: CliRelease) -> None:
        """本地无网络探测，只返回与清单完全一致的版本。"""
        output = await self._run(
            Invocation(adapter=adapter, release=release, seconds=self.deployment.probe_seconds)
        )
        if output not in adapter.version_outputs(release.version):
            raise DomainError("CLI_VERSION", "版本输出与部署清单不符，请核对镜像和入口", 409)

    async def presets(self) -> list[CliPreset]:
        """顺序探测固定小目录，未配置的条目不产生 I/O。"""
        items = []
        for adapter in self.registry.all():
            version = None
            try:
                release = self.deployment.latest(adapter.cli)
                await self.inspect(adapter, release)
                version = release.version
                health = CliHealth(
                    state=CliState.INSTALLED,
                    guidance="可用独立 API Key 接入，认证状态按连接验证"
                    if adapter.key_name
                    else "仅支持版本探测，尚未开放推理和更新",
                )
            except DomainError as error:
                health = health_error(error)
            items.append(
                CliPreset(
                    cli=adapter.cli,
                    name=adapter.name,
                    executable=adapter.executable,
                    model_id=adapter.default_model,
                    credential=adapter.key_name,
                    version=version,
                    state=health.state,
                    guidance=health.guidance,
                )
            )
        return items

    async def complete(self, binding: CliBinding, key: str, prompt: str) -> str:
        """固定快照在实际 Worker 上重新验版。无论失败原因都不自动切换或重放。"""
        adapter = self.registry.require(binding.cli)
        body = prompt.encode()
        if len(body) > CliLimits.INPUT_BYTES:
            raise DomainError("CLI_INPUT_LIMIT", "CLI 输入超限，请缩短对话", 409)
        await self.inspect(adapter, binding.release)
        output = await self._run(
            Invocation(
                adapter=adapter,
                release=binding.release,
                key=key,
                seconds=self.deployment.request_seconds,
                model=binding.model_id,
                prompt=body,
            )
        )
        return adapter.reply(output, key)

    async def verify(self, binding: CliBinding, key: str) -> CliHealth:
        """固定小请求可能计费，成功必须收到严格匹配的回复。"""
        try:
            text = await self.complete(binding, key, CliLimits.PROBE)
            if text != "OK":
                raise DomainError("CLI_PROBE", "未收到预期的 OK，请核对模型和输出协议", 502)
            return CliHealth(state=CliState.AVAILABLE, guidance="版本和模型回复均已验证")
        except DomainError as error:
            return health_error(error)
