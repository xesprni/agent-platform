"""固定算法和用途的JWT；部署提供的密钥在进程内有界缓存，不动态获取远程密钥。"""

import base64
import hashlib
from collections.abc import Mapping
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey
from pydantic import BaseModel, ConfigDict, SecretStr, StrictInt

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.identity.constants import ConsoleSessionError
from agent_platform.modules.identity.session_contracts import AuthLimits
from agent_platform.shared.contracts import DomainError


class ConsoleClaims(BaseModel):
    """签名后仍校验声明类型；授权只从当前数据库读取。"""

    model_config = ConfigDict(extra="ignore")
    sub: str
    sid: str
    epoch: StrictInt
    iat: StrictInt
    nbf: StrictInt
    exp: StrictInt
    jti: str


def _parse_signing_key(pem: bytes) -> RSAPrivateKey:
    """文件与内联私钥均须为无口令的 RSA PEM；解析错误不得包含私钥正文。"""
    try:
        value = serialization.load_pem_private_key(pem, password=None)
        if not isinstance(value, RSAPrivateKey) or value.key_size < 2048:
            raise ValueError
        return value
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise DomainError("SIGNING_KEY_UNAVAILABLE", "认证签名密钥未正确配置", 503) from None


@lru_cache(maxsize=8)
def signing_key(path: str) -> RSAPrivateKey:
    """只加载管理员配置的RSA私钥；缺失、权限过宽或算法错误均拒绝签发。"""
    try:
        file = Path(path)
        if file.stat().st_mode & 0o077:
            raise ValueError("签名私钥必须仅属主可读写")
        return _parse_signing_key(file.read_bytes())
    except (OSError, ValueError, TypeError):
        raise DomainError("SIGNING_KEY_UNAVAILABLE", "认证签名密钥未正确配置", 503) from None


@lru_cache(maxsize=1)
def _inline_signing_key(encoded: SecretStr) -> RSAPrivateKey:
    """仅缓存当前部署的内联私钥；严格解码单行标准 Base64，不写临时文件。"""
    try:
        pem = base64.b64decode(encoded.get_secret_value(), validate=True)
    except ValueError:
        raise DomainError("SIGNING_KEY_UNAVAILABLE", "认证签名密钥未正确配置", 503) from None
    return _parse_signing_key(pem)


@lru_cache(maxsize=8)
def verification_key(path: str) -> RSAPublicKey:
    """验证密钥文件可单独部署；不接受请求传入的jku/x5u。"""
    try:
        value = serialization.load_pem_public_key(Path(path).read_bytes())
        if not isinstance(value, RSAPublicKey) or value.key_size < 2048:
            raise ValueError
        return value
    except (OSError, ValueError, TypeError):
        raise DomainError("SIGNING_KEY_UNAVAILABLE", "认证验证密钥未正确配置", 503) from None


def opaque_digest(value: str) -> str:
    """仅用于高熵凭据，不代替密码Argon2。"""
    return hashlib.sha256(value.encode()).hexdigest()


class SigningKeyProvider:
    """人工与应用共用受控RSA密钥环；调用方另固定自己的typ和aud。"""

    def __init__(self, settings: Settings) -> None:
        if settings.jwt_private_key_b64 is not None and settings.jwt_private_key_file:
            raise DomainError("SIGNING_KEY_UNAVAILABLE", "签名私钥不能同时配置文件和内联值", 503)
        self.settings = settings

    @property
    def key_id(self) -> str:
        """当前签发kid，不能由请求覆盖。"""
        return self.settings.jwt_key_id

    def signing_key(self) -> RSAPrivateKey:
        """读取唯一配置的私钥来源；不临时生成密钥或回退到其他算法。"""
        if self.settings.jwt_private_key_b64 is not None:
            return _inline_signing_key(self.settings.jwt_private_key_b64)
        if not self.settings.jwt_private_key_file:
            raise DomainError("SIGNING_KEY_UNAVAILABLE", "请配置认证签名密钥", 503)
        return signing_key(self.settings.jwt_private_key_file)

    def validate(self) -> None:
        """启动时解析私钥并核对当前公钥，阻止跨来源错配进入可服务状态。"""
        private = self.signing_key()
        public_path = (
            self.settings.jwt_verification_keys.get(self.key_id)
            or self.settings.jwt_public_key_file
        )
        if not public_path:
            return
        public = verification_key(public_path)
        if public.public_numbers() != private.public_key().public_numbers():
            raise DomainError("SIGNING_KEY_UNAVAILABLE", "认证签名公私钥不匹配", 503)

    def verification_key(self, header: Mapping[str, object], expected_type: str) -> RSAPublicKey:
        """固定算法、类型和已注册kid；拒绝远程URL，错误统一认证失败。"""
        key_id = header.get("kid")
        if (
            header.get("alg") != "RS256"
            or header.get("typ") != expected_type
            or not isinstance(key_id, str)
            or "jku" in header
            or "x5u" in header
            or "crit" in header
            or key_id not in {self.key_id, *self.settings.jwt_verification_keys}
        ):
            raise DomainError("UNAUTHENTICATED", "令牌签名用途无效", 401)
        configured_public = self.settings.jwt_verification_keys.get(key_id)
        if configured_public:
            return verification_key(configured_public)
        if key_id == self.key_id:
            return (
                verification_key(self.settings.jwt_public_key_file)
                if self.settings.jwt_public_key_file
                else self.signing_key().public_key()
            )
        raise DomainError("UNAUTHENTICATED", "令牌签名用途无效", 401)


class ConsoleTokens:
    """新签发只允许RS256；旧HS256是否读取由独立迁移开关控制。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def encode(self, claims: ConsoleClaims) -> str:
        """令牌不携带权限；kid由可信配置指定。"""
        provider = SigningKeyProvider(self.settings)
        return jwt.encode(
            {
                **claims.model_dump(),
                "iss": self.settings.jwt_issuer,
                "aud": AuthLimits.MANAGEMENT_AUDIENCE,
            },
            provider.signing_key(),
            algorithm="RS256",
            headers={"kid": self.settings.jwt_key_id, "typ": AuthLimits.CONSOLE_TYPE},
        )

    def decode(self, token: str) -> ConsoleClaims:
        """先限制长度和头，再验证固定算法、受众、时间及UUID。"""
        try:
            if len(token) > AuthLimits.TOKEN_BYTES:
                raise ValueError
            header = jwt.get_unverified_header(token)
            public = SigningKeyProvider(self.settings).verification_key(
                header, AuthLimits.CONSOLE_TYPE
            )
            payload = jwt.decode(
                token,
                public,
                algorithms=["RS256"],
                issuer=self.settings.jwt_issuer,
                audience=AuthLimits.MANAGEMENT_AUDIENCE,
                leeway=self.settings.jwt_clock_skew_seconds,
                options={
                    "require": ["sub", "sid", "epoch", "jti", "iat", "nbf", "exp", "iss", "aud"],
                    "strict_aud": True,
                },
            )
            claims = ConsoleClaims.model_validate(payload)
            if (
                parse_public_uid(claims.sub) is None
                or parse_public_uid(claims.sid) is None
                or parse_public_uid(claims.jti) is None
                or claims.exp <= claims.iat
                or claims.epoch < 0
                or claims.nbf != claims.iat
                or claims.exp - claims.iat > self.settings.access_token_seconds
            ):
                raise ValueError
            # 时间宽限不延长真实access截止；SSE也按exp结束。
            if claims.exp <= int(datetime.now(UTC).timestamp()):
                raise jwt.ExpiredSignatureError
            return claims
        except jwt.ExpiredSignatureError:
            raise DomainError(ConsoleSessionError.ACCESS_EXPIRED, "访问令牌已过期", 401) from None
        except (jwt.InvalidTokenError, ValueError, TypeError):
            raise DomainError("UNAUTHENTICATED", "登录已失效", 401) from None

    @staticmethod
    def claims(
        *, sub: str, sid: str, epoch: int, now: datetime, expires: datetime
    ) -> ConsoleClaims:
        """使用数据库UTC时间产生必须声明。"""
        return ConsoleClaims(
            sub=sub,
            sid=sid,
            epoch=epoch,
            jti=new_id(),
            iat=int(now.replace(tzinfo=UTC).timestamp()),
            nbf=int(now.replace(tzinfo=UTC).timestamp()),
            exp=int(expires.replace(tzinfo=UTC).timestamp()),
        )
