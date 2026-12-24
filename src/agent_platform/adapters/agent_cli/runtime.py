"""CLI 探测、连接校验和 Worker 调用共用相同的注册表、镜像授权与并发边界。"""

import asyncio
import math
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Protocol

from agent_platform.adapters.agent_cli.device_bridge import device_for
from agent_platform.adapters.agent_cli.process import Invocation, PodmanProcess
from agent_platform.adapters.agent_cli.registry import CliAdapter, CliRegistry
from agent_platform.modules.agent_cli.contracts import (
    VERIFICATION_URLS,
    AuthMode,
    CliBinding,
    CliDeployment,
    CliHealth,
    CliId,
    CliLimits,
    CliPreset,
    CliRelease,
    CliState,
    LoginPhase,
)
from agent_platform.modules.agent_cli.logins import Login, LoginSessions
from agent_platform.shared.contracts import DomainError

CredentialSource = str | Callable[[], Awaitable[str]]


class CliProcess(Protocol):
    """替换隔离执行器供测试使用，生产只有 Podman。"""

    async def run(self, call: Invocation) -> str: ...


@dataclass
class _Discovery:
    """只向已加入本轮的请求共享探测结果，取消时唤醒等候者重新探测。"""

    key: str
    done: asyncio.Event = field(default_factory=asyncio.Event)
    items: tuple[CliPreset, ...] | None = None


def health_error(error: DomainError) -> CliHealth:
    """将固定错误码映射成可操作状态，未知故障不伪装成未认证。"""
    state = {
        "CLI_AUTH": CliState.UNAUTHENTICATED,
        "CLI_MISSING": CliState.MISSING,
        "CLI_UNCONFIGURED": CliState.UNKNOWN,
    }.get(error.code, CliState.ERROR)
    return CliHealth(state=state, guidance=error.message)


@dataclass(frozen=True)
class _PresetCache:
    """单 CLI 的健康记录，部署目标或审批变化时失效，不跨进程或身份保存凭据。"""

    release: CliRelease
    approved: bool
    deadline: float
    item: CliPreset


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
        self.logins = LoginSessions(deployment)
        self._login_slots = asyncio.Semaphore(deployment.login_slots)
        self.slots = asyncio.Semaphore(deployment.concurrency)
        self._updating: set[str] = set()
        self._check_slots = asyncio.Semaphore(1)
        self._directory_slots = asyncio.Semaphore(
            min(CliLimits.MAX_DIRECTORY_PROBES, max(1, deployment.concurrency))
        )
        self._discovery: _Discovery | None = None
        self._preset_cache: dict[CliId, _PresetCache] = {}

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

    async def _run(self, request: Invocation, slots: asyncio.Semaphore) -> str:
        if request.release not in self.deployment.releases.get(request.adapter.cli, []):
            raise DomainError("CLI_REVOKED", "当前执行节点未批准此固定镜像，请核对部署清单", 409)
        if slots is not self._directory_slots and slots.locked():
            raise DomainError("CLI_BUSY", "CLI 执行名额已满，请稍后再试", 409)
        async with slots:
            return await self.process.run(request)

    async def inspect(
        self, adapter: CliAdapter, release: CliRelease, *, offline: bool = False
    ) -> None:
        """单连接检查用独立名额。验连、升级和推理的前置验版沿用业务名额。"""
        await self._inspect(adapter, release, self._check_slots if offline else self.slots)

    async def _inspect(
        self, adapter: CliAdapter, release: CliRelease, slots: asyncio.Semaphore
    ) -> None:
        """本地无网络探测，只接受与清单完全一致的版本。"""
        if adapter.supported_versions and release.version not in adapter.supported_versions:
            raise DomainError("CLI_VERSION", "该版本尚未核验，请使用支持清单中的固定版本", 409)
        output = await self._run(
            Invocation(adapter=adapter, release=release, seconds=self.deployment.probe_seconds),
            slots,
        )
        if output not in adapter.version_outputs(release.version):
            raise DomainError("CLI_VERSION", "版本输出与部署清单不符，请核对镜像和入口", 409)

    async def presets(self) -> list[CliPreset]:
        """单进程合并相同目录探测。仅缓存一份无身份/凭据的部署信息，验连与执行始终实时探测。"""
        return [preset.model_copy(deep=True) for preset in await self._directory()]

    async def _directory(self) -> tuple[CliPreset, ...]:
        """同一批调用共享本轮结果。各 CLI 成功时独立更新健康缓存。"""
        while active := self._discovery:
            await active.done.wait()
            if active.items is not None and active.key == self.deployment.model_dump_json():
                return active.items
        key = self.deployment.model_dump_json()
        # 同一事件循环内检查和登记之间无 await。异常只影响本轮，不覆盖旧快照或续期。
        active = _Discovery(key)
        self._discovery = active
        try:
            active.items = tuple(await self._discover())
            return active.items
        finally:
            self._discovery = None
            active.done.set()

    async def _discover(self) -> list[CliPreset]:
        """按注册顺序收集固定大小的预设列表，由目录专属信号量限流。取消时等待容器回收。"""
        tasks = [asyncio.create_task(self._probe(adapter)) for adapter in self.registry.all()]
        try:
            return list(await asyncio.gather(*tasks))
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _probe(self, adapter: CliAdapter) -> CliPreset:
        """健康项逐个过期，每款最多一份。失败项下轮重试，不能续期或回退旧健康状态。"""
        version = None
        release = None
        approved = False
        try:
            release = self.deployment.latest(adapter.cli)
            approved = self.device_available(adapter.cli, release)
            cached = self._preset_cache.get(adapter.cli)
            if (
                cached
                and cached.deadline > time.monotonic()
                and cached.release == release
                and cached.approved == approved
            ):
                return cached.item
            await self._inspect(adapter, release, self._directory_slots)
            version = release.version
            health = CliHealth(
                state=CliState.INSTALLED,
                guidance="可用独立 API Key 接入，认证状态按连接验证"
                if adapter.key_name
                else "仅支持版本探测，尚未开放推理和更新",
            )
        except DomainError as error:
            health = health_error(error)
        item = CliPreset(
            cli=adapter.cli,
            name=adapter.name,
            region=adapter.region,
            supported_versions=list(adapter.supported_versions),
            device_model=adapter.device_model,
            verification_url=VERIFICATION_URLS.get(adapter.cli),
            executable=adapter.executable,
            model_id=adapter.default_model,
            auth_modes=adapter.auth_modes,
            login_hint=adapter.login_hint,
            device_available=version is not None and approved,
            connectable=bool(adapter.key_name and adapter.arguments),
            model_hint=adapter.model_hint,
            credential=adapter.key_name,
            version=version,
            state=health.state,
            guidance=health.guidance,
        )
        if release and version:
            self._preset_cache[adapter.cli] = _PresetCache(
                release=release.model_copy(),
                approved=approved,
                deadline=time.monotonic() + self.deployment.preset_ttl_seconds,
                item=item,
            )
        else:
            self._preset_cache.pop(adapter.cli, None)
        return item

    def device_available(self, cli: CliId, release: CliRelease, model: str | None = None) -> bool:
        """部署者须单独批准设备登录镜像，已有 API Key 镜像不自动获得托管能力。"""
        return self.registry.device_available(self.deployment, cli, release, model)

    async def login(self, item: Login) -> str:
        """独立登录名额与总时限。登录容器销毁后再以全新容器实测，不持有业务会话。"""
        binding = item.target.binding
        adapter = self.registry.require(binding.cli)
        if not self.device_available(binding.cli, binding.release, binding.model_id):
            raise DomainError("CLI_LOGIN_UNAVAILABLE", "此镜像尚未获准官方登录", 409)
        await self._inspect(adapter, binding.release, self._login_slots)
        raw = await self._run(
            Invocation(
                adapter=adapter,
                release=binding.release,
                seconds=max(1, math.ceil(item.deadline - asyncio.get_running_loop().time())),
                device=True,
                challenge=item.challenge,
            ),
            self._login_slots,
        )
        if item.phase != LoginPhase.WAITING:
            raise ValueError
        device_for(binding.cli).validate(raw.encode())
        item.code = None
        item.phase = LoginPhase.VERIFYING
        # 必须再收到原管理台会话的有效轮询。避免失联或已被撤权的登录继续触发计费验证。
        await item.authorized.wait()
        if await self._complete(binding, raw, CliLimits.PROBE, slots=self._login_slots) != "OK":
            raise ValueError
        return raw

    async def complete(self, binding: CliBinding, key: CredentialSource, prompt: str) -> str:
        """固定快照在实际 Worker 上重新验版。无论失败原因都不自动切换或重放。"""
        return await self._complete(binding, key, prompt, slots=self.slots)

    async def _complete(
        self, binding: CliBinding, key: CredentialSource, prompt: str, *, slots: asyncio.Semaphore
    ) -> str:
        """首次验证使用登录池。验版和模型调用依次归还配额，单名额也不重复获取。"""
        adapter = self.registry.require(binding.cli)
        device = binding.auth_mode == AuthMode.DEVICE
        if device and not self.device_available(binding.cli, binding.release, binding.model_id):
            raise DomainError("CLI_LOGIN_UNAVAILABLE", "当前镜像未批准官方账号认证", 409)
        # 某些 CLI 在进入模型和工具策略前展开 @ 文件引用或解释斜杠、Shell 命令。
        if adapter.command_expansion and (
            "@" in prompt
            or any(line.lstrip().startswith(("/", "!")) for line in prompt.splitlines())
        ):
            raise DomainError("CLI_INPUT", "该 CLI 不接受 @ 引用或命令前缀，请改用纯文本", 422)
        body = prompt.encode()
        if len(body) > CliLimits.INPUT_BYTES:
            raise DomainError("CLI_INPUT_LIMIT", "CLI 输入超限，请缩短对话", 409)
        await self._inspect(adapter, binding.release, slots)
        # 已保存的凭据延迟到离线验版结束后再取，避免把验版期间撤销的密钥带入容器。
        if callable(key):
            key = await key()
        if not key:
            raise DomainError("CLI_AUTH", "凭据已失效，请重新认证", 422)
        tokens: tuple[str, ...] = ()
        if device:
            try:
                tokens = device_for(binding.cli).validate(key.encode())
            except (ValueError, KeyError, TypeError, RecursionError):
                raise DomainError("CLI_AUTH", "官方登录已失效，请重新登录", 422) from None
        output = await self._run(
            Invocation(
                adapter=adapter,
                release=binding.release,
                key=key,
                device=device,
                seconds=self.deployment.request_seconds,
                model=binding.model_id,
                prompt=body,
            ),
            slots,
        )
        if any(token in output for token in tokens):
            raise DomainError("CLI_AUTH", "官方登录已失效或响应异常，请重新登录", 422)
        # 原文未包含令牌时，仍须防止 JSON 转义或分段拼接后的回显。
        reply = adapter.reply(output, key, binding.release.version)
        if any(token in reply for token in tokens):
            raise DomainError("CLI_AUTH", "官方登录响应异常，请重新登录", 422)
        return reply

    async def verify(self, binding: CliBinding, key: CredentialSource) -> CliHealth:
        """固定小请求可能计费，成功必须收到严格匹配的回复。"""
        try:
            text = await self.complete(binding, key, CliLimits.PROBE)
            if text != "OK":
                raise DomainError("CLI_PROBE", "未收到预期的 OK，请核对模型和输出协议", 502)
            return CliHealth(state=CliState.AVAILABLE, guidance="版本和模型回复均已验证")
        except DomainError as error:
            return health_error(error)
