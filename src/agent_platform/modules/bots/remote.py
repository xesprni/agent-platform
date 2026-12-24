"""外部委派只提交明确文本。同源卡片、全地址公网校验、固定 IP 与 TLS 共同约束出站。"""

import asyncio
import ipaddress
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import Field, SecretStr, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.models import RunSnapshot
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest
from agent_platform.shared.network import (
    PinnedHTTPTransport,
    validate_resolved_target,
    validate_url_syntax,
)
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JsonObject, StrictModel

from .collaboration import origin, reserve
from .models import Chain, Remote
from .protocol import Method
from .repository import Repository, audit_actor, check_enabled, lock_claim, missing
from .runtime import Fixed
from .schemas import Body, Limits, View, contains_secret


class Register(StrictModel):
    """令牌只在登记时提交，以后只可停用并重新登记。"""

    url: str = Field(max_length=2048)
    token: SecretStr = Field(min_length=1, max_length=2048)


class RemoteSend(StrictModel):
    """模型仅能选登记的目标，无权指定地址或认证头。"""

    target: UUID
    content: Body


def endpoint(raw: str, origin: str | None = None) -> httpx.URL:
    """禁止重定向、凭据型地址和卡片换源。"""
    try:
        if "@" in urlsplit(raw).netloc or "?" in raw or "#" in raw or urlsplit(raw).port == 0:
            raise ValueError
        url = httpx.URL(validate_url_syntax(raw))
        if url.host.lower().endswith((".", ".local", ".internal")):
            raise ValueError
        if url.scheme != "https" or not url.host or url.userinfo or "%" in url.host or "\\" in raw:
            raise ValueError
        try:
            literal = ipaddress.ip_address(url.host)
        except ValueError:
            pass
        else:
            require_public(str(literal))
        if origin:
            source = httpx.URL(origin)
            if (source.scheme, source.host, source.port) != (url.scheme, url.host, url.port):
                raise ValueError
        return url
    except (httpx.InvalidURL, ValueError):
        raise DomainError("BOT_ENDPOINT", "远端须使用同源 HTTPS 地址", 422) from None


BLOCKED_NETWORKS: Final = tuple(
    ipaddress.ip_network(prefix)
    for prefix in ("192.88.99.0/24", "64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")
)


def require_public(address: str) -> None:
    """域名的每条解析和字面地址遵守相同公网限制。"""
    ip = ipaddress.ip_address(address)
    if (
        not ip.is_global
        or any(ip in network for network in BLOCKED_NETWORKS)
        or ip.is_multicast
        or ip.is_reserved
        or getattr(ip, "ipv4_mapped", None)
    ):
        raise DomainError("SSRF_BLOCKED", "远端必须是公网服务", 422)


async def public_pins(url: httpx.URL) -> dict[str, tuple[str, ...]]:
    """平台通用连接器允许部分私网，本入口额外要求所有记录均可公网路由。"""
    addresses = await validate_resolved_target(str(url))
    if not addresses:
        raise DomainError("SSRF_BLOCKED", "未找到可验证的公网地址", 422)
    for address in addresses:
        require_public(address)
    return {url.host.lower().rstrip("."): addresses}


@dataclass
class Submission:
    """每次尝试独享状态，只有发送前复核通过才可能存在未知副作用。"""

    request_id: str
    sending: bool = False


class RemoteGateway:
    """远端发送前持久预留，未知结果永不自动重发。"""

    MAX_BYTES: Final = 65536
    AUDIT_TIMEOUT_SECONDS: Final = 2

    def __init__(self, db: Database):
        self.db = db
        self.cipher = Fernet(db.settings.credential_key.get_secret_value().encode())

    async def _fetch(
        self,
        url: httpx.URL,
        token: str,
        body: JsonObject | None = None,
        *,
        before_send: Callable[[], Awaitable[None]] | None = None,
    ) -> JsonObject:
        try:
            async with asyncio.timeout(self.db.settings.bot_remote_timeout_seconds):
                transport = PinnedHTTPTransport(await public_pins(url), require_pin=True)
                async with httpx.AsyncClient(
                    timeout=self.db.settings.bot_remote_timeout_seconds,
                    transport=transport,
                    trust_env=False,
                    follow_redirects=False,
                ) as client:
                    if before_send:
                        await before_send()
                    async with client.stream(
                        "POST" if body else "GET",
                        url,
                        headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"},
                        json=body,
                    ) as response:
                        if 400 <= response.status_code < 500 and response.status_code != 408:
                            raise DomainError("BOT_REMOTE_REFUSED", "远端拒绝请求", 502)
                        response.raise_for_status()
                        if (
                            response.headers.get("Content-Encoding", "identity").lower()
                            != "identity"
                        ):
                            raise ValueError
                        raw = bytearray()
                        async for part in response.aiter_raw():
                            if len(raw) + len(part) > self.MAX_BYTES:
                                raise ValueError
                            raw.extend(part)
                        return JSON_OBJECT_ADAPTER.validate_json(bytes(raw))
        except (httpx.HTTPError, TimeoutError, ValueError, ValidationError):
            raise DomainError("BOT_REMOTE", "远端响应无效或结果未知，请核验", 502) from None

    async def register(self, uid: str, command: Register, actor: Actor) -> View:
        """仅管理员可绑定自己的角色，正文中的远端 URL 必须与发现地址同源。"""
        actor.require(Permission.APPLICATIONS_MANAGE)
        async with self.db.sessions() as session:
            await Repository(session, actor).bot(uid)
        url = endpoint(command.url)
        token = command.token.get_secret_value()
        if not token.isascii() or not token.isprintable() or " " in token:
            raise DomainError("BOT_TOKEN", "凭据格式错误", 422)
        card = await self._fetch(url, token)
        name, raw = card.get("name"), card.get("url")
        if (
            not isinstance(name, str)
            or len(name) > 80
            or not name.strip()
            or not isinstance(raw, str)
            or len(raw) > 2048
            or contains_secret(name)
            or token in raw
            or token in name
        ):
            raise DomainError("BOT_CARD", "卡片缺少名称或地址", 422)
        target = endpoint(raw, str(url))
        async with self.db.sessions.begin() as session:
            # 发现卡片期间可能撤销管理员资格，登记前重读有效身份。
            owner = await session.scalar(
                select(Identity).where(
                    Identity.id == actor.internal_id,
                    Identity.tenant_id == actor.tenant_id,
                    Identity.uid == actor.id,
                    Identity.enabled.is_(True),
                )
            )
            if owner is None:
                raise missing()
            current = await AuthorizationReader(session).actor(owner)
            current.require(Permission.APPLICATIONS_MANAGE)
            repo = Repository(session, current)
            bot = await repo.bot(uid, write=True)
            if (
                await session.scalar(
                    select(func.count(Remote.id)).where(
                        Remote.bot_id == bot.id,
                        Remote.tenant_id == repo.tenant,
                        Remote.enabled.is_(True),
                    )
                )
                or 0
            ) >= Limits.PAGE:
                raise DomainError("BOT_REMOTE_LIMIT", "每个助手最多登记 100 个启用的远端", 409)
            row = Remote(
                uid=new_id(),
                bot_id=bot.id,
                tenant_id=repo.tenant,
                name=name,
                card_url=str(url),
                endpoint=str(target),
                encrypted_token=self.cipher.encrypt(token.encode()).decode(),
            )
            session.add(row)
            repo.audit("remote.register", row.uid)
            return View(uid=row.uid)

    async def disable(self, uid: str, remote_uid: UUID, actor: Actor) -> None:
        """停用不能撤回已发送请求。"""
        actor.require(Permission.APPLICATIONS_MANAGE)
        async with self.db.sessions.begin() as session:
            repo = Repository(session, actor)
            bot = await repo.bot(uid, write=True)
            row = await session.scalar(
                select(Remote)
                .where(
                    Remote.bot_id == bot.id,
                    Remote.uid == str(remote_uid),
                    Remote.tenant_id == actor.tenant_id,
                )
                .with_for_update()
            )
            if not row:
                raise missing()
            row.enabled = False
            repo.audit("remote.disable", row.uid)

    async def invoke(self, claim: RunClaim, command: RemoteSend, key: str) -> JsonObject:
        """单次出站无重试，不转发记忆、平台凭据、上下文或内部身份。"""
        attempt = Submission(new_id())
        outcome = "rejected"
        detail = ""
        try:
            result = await self._submit(claim, command, key, attempt)
            outcome = "accepted"
            return result
        except BaseException as exc:
            if isinstance(exc, DomainError):
                detail = exc.code
            elif isinstance(exc, asyncio.CancelledError):
                detail = "CANCELED"
            else:
                detail = "UNEXPECTED"
            # 发送后只有确切拒绝或传输层阻止连接能排除副作用，其他异常都不得重发。
            if attempt.sending and detail not in ("BOT_REMOTE_REFUSED", "SSRF_BLOCKED"):
                outcome = "unknown"
            raise
        finally:
            try:
                async with asyncio.timeout(self.AUDIT_TIMEOUT_SECONDS):
                    await self._record(claim, command.target, attempt.request_id, outcome, detail)
            except (SQLAlchemyError, TimeoutError):
                # 预留记录仍是防重凭据。审计库故障不能改写调用结果或取消信号。
                logging.getLogger(__name__).warning(
                    "远端委派审计未写入，回执号 %s", attempt.request_id
                )

    async def _record(
        self, claim: RunClaim, target: UUID, request_id: str, outcome: str, detail: str
    ) -> None:
        """独立短事务只作归因，即使原账号已停用也能保存结果。"""
        async with self.db.sessions.begin() as session:
            owner = await session.scalar(
                select(Identity).where(
                    Identity.tenant_id == claim.context.tenant_id,
                    Identity.uid == claim.context.actor_id,
                )
            )
            if owner:
                Repository(session, audit_actor(owner)).audit(
                    "remote." + outcome, str(target), request_id + " " + detail
                )

    async def _submit(
        self, claim: RunClaim, command: RemoteSend, key: str, attempt: Submission
    ) -> JsonObject:
        if contains_secret(command.content):
            raise DomainError("BOT_SECRET", "不可委派疑似包含凭据的消息", 422)
        fixed = Fixed.model_validate(claim.bundle[Limits.SNAPSHOT])
        async with self.db.sessions.begin() as session:
            await lock_claim(session, claim)
            actor = await AgentProfileAccess.require_run(session, claim, database=self.db)
            actor.require(Permission.APPLICATIONS_MANAGE)
            repo = Repository(session, actor)
            turn = await origin(repo, claim)
            bot = await repo.bot(fixed.bot, write=True)
            check_enabled(bot)
            target = str(command.target)
            row = await session.scalar(
                select(Remote)
                .where(
                    Remote.bot_id == bot.id,
                    Remote.uid == target,
                    Remote.tenant_id == repo.tenant,
                    Remote.enabled.is_(True),
                )
                .with_for_update()
            )
            if not row or target not in fixed.remotes or not actor.is_admin:
                raise missing()
            address = endpoint(row.endpoint, row.card_url)
            try:
                token = self.cipher.decrypt(row.encrypted_token).decode()
            except (InvalidToken, UnicodeError):
                raise DomainError("BOT_TOKEN", "远端凭据不可用，请重新登记", 409) from None
            chain = await session.get(Chain, turn.chain_id, with_for_update=True)
            if not chain or chain.tenant_id != repo.tenant:
                raise missing()
            receipt = "bot:remote:" + digest(key)
            if await session.scalar(
                select(RunSnapshot.id).where(
                    RunSnapshot.run_id == claim.internal_id, RunSnapshot.snapshot_key == receipt
                )
            ):
                raise DomainError("BOT_SENT", "已预留远端发送，请核验结果", 409)
            reserve(chain, turn.path, target)
            request_id = attempt.request_id
            session.add(
                RunSnapshot(
                    run_id=claim.internal_id,
                    attempt=claim.attempt,
                    snapshot_key=receipt,
                    payload={
                        "request": request_id,
                        "remote": target,
                        "correlation_id": chain.uid,
                        "hop_depth": len(turn.path),
                    },
                )
            )
            repo.audit("remote.reserve", row.uid, request_id)

        async def recheck() -> None:
            # DNS 解析可能耗时，完成后再检查停用、撤权和取消，不持锁等待网络。
            async with self.db.sessions.begin() as current:
                await lock_claim(current, claim)
                current_actor = await AgentProfileAccess.require_run(
                    current, claim, database=self.db
                )
                current_actor.require(Permission.APPLICATIONS_MANAGE)
                await origin(Repository(current, current_actor), claim)
                if not await current.scalar(
                    select(Remote.enabled).where(
                        Remote.id == row.id,
                        Remote.bot_id == bot.id,
                        Remote.tenant_id == current_actor.tenant_id,
                    )
                ):
                    raise missing()

            attempt.sending = True

        response = await self._fetch(
            address,
            token,
            {
                "jsonrpc": "2.0",
                "method": Method.SEND,
                "id": request_id,
                "params": {
                    "id": request_id,
                    "message": {
                        "role": "user",
                        "parts": [{"type": "text", "text": command.content}],
                    },
                },
            },
            before_send=recheck,
        )
        if (
            response.get("jsonrpc") == "2.0"
            and response.get("id") == request_id
            and isinstance(response.get("error"), dict)
            and "result" not in response
        ):
            raise DomainError("BOT_REMOTE_REFUSED", "远端拒绝请求", 502)
        result = response.get("result")
        if (
            response.get("jsonrpc") != "2.0"
            or response.get("id") != request_id
            or not isinstance(result, dict)
            or "error" in response
            or result.get("id") != request_id
            or not isinstance(result.get("status"), dict)
        ):
            raise DomainError("BOT_REMOTE", "无法确认远端受理", 502)
        return {
            "id": request_id,
            "status": result.get("status"),
            "artifacts": result.get("artifacts"),
        }
