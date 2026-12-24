"""管理员检查与提交。无后台检查或自动执行，清单与执行器使用隔离的客户端。"""

import asyncio
from ipaddress import ip_address
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel

from agent_platform import __version__
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.updates.contracts import (
    ApplyUpdate,
    Instruction,
    Progress,
    Release,
    ReleaseLimits,
    SignedRelease,
    authenticate_body,
)
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.network import pin_resolved_url, validate_resolved_target


class UpdateStatus(BaseModel):
    """允许离线查看配置，进度缺失表示状态未知。"""

    current: str
    server_configured: bool
    executor_configured: bool
    progress: Progress | None


class UpdateCheck(UpdateStatus):
    """仅返回已验签且兼容的发布内容。"""

    release: Release
    available: bool


class UpdateService:
    """API 生命周期内复用连接资源，禁止环境代理、重定向和跨主机共享凭据。"""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.server_configured = bool(
            settings.update_server_url
            and settings.update_signing_public_key
            and settings.update_allowed_image_prefixes
        )
        limits = httpx.Limits(max_connections=4, max_keepalive_connections=0)
        self.http = httpx.AsyncClient(trust_env=False, limits=limits)
        self.executor = None
        self.token = ""
        path = settings.update_executor_socket
        if path and path.is_absolute() and settings.update_executor_token:
            self.token = settings.update_executor_token.get_secret_value()
            self.executor = httpx.AsyncClient(
                transport=httpx.AsyncHTTPTransport(uds=str(path), limits=limits, trust_env=False),
                base_url="http://updater",
                trust_env=False,
                headers={"Authorization": f"Bearer {self.token}"},
            )

    async def close(self) -> None:
        """在进程退出时释放两类连接。"""
        await self.http.aclose()
        if self.executor:
            await self.executor.aclose()

    async def status(self) -> UpdateStatus:
        """只访问显式配置的本机套接字，不向更新服务器发送任何信息。"""
        progress = None
        if self.executor:
            try:
                async with asyncio.timeout(self.settings.update_timeout_seconds):
                    response = await self.executor.get("/status")
                    progress = Progress.model_validate_json(response.raise_for_status().content)
            except (httpx.HTTPError, OSError, TimeoutError, ValueError):
                pass
        return UpdateStatus(
            current=__version__,
            server_configured=self.server_configured,
            executor_configured=self.executor is not None,
            progress=progress,
        )

    async def _fetch(self) -> bytes:
        url = self.settings.update_server_url
        if not self.server_configured:
            raise DomainError("UPDATE_DISABLED", "请先配置更新服务地址、公钥和镜像仓库", 409)
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or "\\" in url
            or not url.isascii()
        ):
            raise DomainError("UPDATE_URL", "更新服务须使用无凭据的 HTTPS 地址", 422)
        addresses = await validate_resolved_target(url)
        if any(
            not ip_address(address).is_global
            and address not in self.settings.update_test_private_ips
            for address in addresses
        ):
            raise DomainError("SSRF_BLOCKED", "更新服务必须使用公开网络地址", 422)
        pinned, host = pin_resolved_url(url, addresses)
        body = bytearray()
        async with self.http.stream(
            "GET",
            pinned,
            headers={"Host": host, "Accept-Encoding": "identity"},
            extensions={"sni_hostname": parsed.hostname},
        ) as response:
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity") != "identity":
                raise ValueError
            async for block in response.aiter_raw():
                if len(body) + len(block) > ReleaseLimits.BYTES:
                    raise ValueError
                body.extend(block)
        return bytes(body)

    async def _manifest(self) -> tuple[SignedRelease, bool]:
        try:
            async with asyncio.timeout(self.settings.update_timeout_seconds):
                signed = SignedRelease.model_validate_json(await self._fetch())
                return signed, signed.verify(
                    self.settings.update_signing_public_key,
                    self.settings.update_allowed_image_prefixes,
                    __version__,
                )
        except (ValueError, TimeoutError, httpx.HTTPError, OSError):
            raise DomainError(
                "UPDATE_CHECK_FAILED", "无法验证更新清单，请检查服务地址、网络和清单格式", 502
            ) from None

    async def check(self) -> UpdateCheck:
        """只在用户主动检查时联网。"""
        signed, available = await self._manifest()
        status = await self.status()
        return UpdateCheck(
            current=status.current,
            server_configured=status.server_configured,
            executor_configured=status.executor_configured,
            progress=status.progress,
            release=signed.release,
            available=available,
        )

    async def prepare(self, command: ApplyUpdate) -> Instruction:
        """再次获取并验签，确认与点击时一致，不信任浏览器提供的镜像。"""
        signed, available = await self._manifest()
        if (
            not available
            or signed.release.version != command.version
            or signed.release.image.split("@")[1] != command.digest
        ):
            raise DomainError("UPDATE_CHANGED", "确认内容已变化，请重新检查更新", 409)
        return Instruction(manifest=signed, current=__version__, generation=command.generation)

    async def submit(self, instruction: Instruction) -> Progress:
        """只发送一次，网络故障时由用户查询结果，禁止重发。"""
        if not self.executor:
            raise DomainError("UPDATE_EXECUTOR_DISABLED", "请先配置本机更新执行器", 409)
        body = instruction.model_dump_json().encode()
        try:
            async with asyncio.timeout(self.settings.update_timeout_seconds):
                response = await self.executor.post(
                    "/apply",
                    content=body,
                    headers={
                        "X-Signature": authenticate_body(self.token, body),
                        "Content-Type": "application/json",
                    },
                )
                if response.status_code == 409:
                    raise DomainError(
                        "UPDATE_CONFLICT", "系统正在更新或检查结果已过期，请刷新进度", 409
                    )
                return Progress.model_validate_json(response.raise_for_status().content)
        except (httpx.HTTPError, TimeoutError, OSError, ValueError):
            raise DomainError(
                "UPDATE_RESULT_UNKNOWN", "未收到更新回执，请查看进度，勿重复提交", 503
            ) from None
