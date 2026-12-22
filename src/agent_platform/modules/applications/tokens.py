"""历史机器JWT编解码；新开放API不接受该票据，保留历史用途校验工具。"""

from datetime import UTC, datetime

import jwt
from pydantic import ValidationError

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.applications.constants import ApplicationLimits, ApplicationScope
from agent_platform.modules.applications.schemas import ApplicationClaims
from agent_platform.modules.identity.session_contracts import AuthLimits
from agent_platform.modules.identity.tokens import SigningKeyProvider
from agent_platform.shared.contracts import DomainError


class ApplicationTokens:
    """不兼容人工JWT、旧HS256或远程密钥；票据不携带资源清单。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def encode(self, claims: ApplicationClaims) -> str:
        """发行用途、受众与kid固定，调用方不能覆盖。"""
        provider = SigningKeyProvider(self.settings)
        return jwt.encode(
            {
                **claims.model_dump(),
                "iss": self.settings.jwt_issuer,
                "aud": ApplicationLimits.AUDIENCE,
            },
            provider.signing_key(),
            algorithm="RS256",
            headers={"kid": provider.key_id, "typ": ApplicationLimits.TOKEN_TYPE},
        )

    def decode(self, token: str) -> ApplicationClaims:
        """先限长验签，再校验类型、UUID及最长五分钟的非滑动期限。"""
        try:
            if len(token.encode()) > AuthLimits.TOKEN_BYTES:
                raise ValueError
            key = SigningKeyProvider(self.settings).verification_key(
                jwt.get_unverified_header(token), ApplicationLimits.TOKEN_TYPE
            )
            payload = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=self.settings.jwt_issuer,
                audience=ApplicationLimits.AUDIENCE,
                leeway=self.settings.jwt_clock_skew_seconds,
                options={
                    "require": [
                        "iss",
                        "aud",
                        "sub",
                        "client_id",
                        "jti",
                        "credential_id",
                        "scope",
                        "authz_revision",
                        "iat",
                        "nbf",
                        "exp",
                    ]
                },
            )
            if payload.get("aud") != ApplicationLimits.AUDIENCE:
                raise ValueError
            claims = ApplicationClaims.model_validate(payload)
            scopes = claims.scope.split(" ") if claims.scope else []
            if (
                any(
                    parse_public_uid(value) is None
                    for value in (claims.sub, claims.client_id, claims.credential_id, claims.jti)
                )
                or claims.client_id != claims.sub
                or claims.authz_revision < 1
                or claims.iat != claims.nbf
                or not 0 < claims.exp - claims.iat <= ApplicationLimits.TOKEN_SECONDS
                or claims.exp <= int(datetime.now(UTC).timestamp())
                or len(set(scopes)) != len(scopes)
                or not set(scopes).issubset(set(ApplicationScope))
            ):
                raise ValueError
            return claims
        except (jwt.InvalidTokenError, ValidationError, ValueError, TypeError):
            raise DomainError("UNAUTHENTICATED", "应用访问令牌无效或已过期", 401) from None
