"""复用平台管理用途会话；MCP不接受外部应用受众或客户端自报scopes。"""

from datetime import UTC

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.identity.service import IdentityService
from agent_platform.shared.contracts import DomainError


class PlatformTokenVerifier:
    """每次请求从 MySQL 解析 JWT/API key；长期会话不能冻结已经撤销的权限。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        # MCP 可独立对外服务，本机控制台的密码会话不能成为 MCP 工具身份。
        self.settings = settings.model_copy(update={"local_dev_skip_mfa": False})

    async def verify_token(self, token: str) -> AccessToken | None:
        """认证失败只返回无效 token，不泄露底层数据库/凭据异常。"""
        try:
            async with self.database.sessions() as session:
                actor = await IdentityService(session, self.settings).authenticate(token)
            return AccessToken(
                token=token,
                client_id=actor.id,
                subject=actor.id,
                scopes=sorted(actor.permissions),
                expires_at=int(actor.token_expires_at.replace(tzinfo=UTC).timestamp())
                if actor.token_expires_at
                else None,
            )
        except DomainError:
            return None

    async def actor(self, permission: str) -> Actor:
        """每次工具调用再次读取实时权限；不从工具 arguments 获取 tenant/actor。"""
        token = get_access_token()
        if token is None:
            raise DomainError("UNAUTHENTICATED", "MCP 调用缺少有效身份", 401)
        async with self.database.sessions() as session:
            actor = await IdentityService(session, self.settings).authenticate(token.token)
        actor.require(permission)
        return actor
