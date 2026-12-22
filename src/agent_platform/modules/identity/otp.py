"""使用cryptography成熟TOTP实现；不自行实现OTP或加密算法。"""

import base64
import secrets
from datetime import UTC, datetime

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.twofactor import InvalidToken
from cryptography.hazmat.primitives.twofactor.totp import TOTP

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.identity.session_contracts import AuthLimits
from agent_platform.shared.branding import ProductBrand


class OtpProvider:
    """secret只以Fernet密文保存；允许相邻一步，最大已用步由数据库原子保存。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.cipher = Fernet(settings.credential_key.get_secret_value().encode())

    @staticmethod
    def _totp(secret: bytes) -> TOTP:
        return TOTP(secret, AuthLimits.TOTP_DIGITS, hashes.SHA1(), AuthLimits.TOTP_STEP_SECONDS)

    def enroll(self, username: str) -> tuple[str, str, str]:
        """返回加密秘密、一次显示的Base32秘密和本地二维码URI。"""
        secret = secrets.token_bytes(20)
        return (
            self.cipher.encrypt(secret).decode(),
            base64.b32encode(secret).decode(),
            self._totp(secret).get_provisioning_uri(
                username, ProductBrand.mfa_name(self.settings.environment)
            ),
        )

    def verify(self, encrypted: str, code: str, now: datetime, last_step: int) -> int | None:
        """返回新消费时间步；已消费步和不匹配值返回空。"""
        totp = self._totp(self.cipher.decrypt(encrypted.encode()))
        step = int(now.replace(tzinfo=UTC).timestamp()) // AuthLimits.TOTP_STEP_SECONDS
        for candidate in (step, step - 1, step + 1):
            if candidate <= last_step:
                continue
            try:
                totp.verify(code.encode(), candidate * AuthLimits.TOTP_STEP_SECONDS)
                return candidate
            except InvalidToken:
                continue
        return None
