"""精确Origin与绑定Cookie的签名双提交CSRF，业务API仍只信任Bearer。"""

import hashlib
import hmac
import secrets
import time
from typing import Final

from fastapi import Request, Response

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.identity.tokens import opaque_digest
from agent_platform.shared.contracts import DomainError


class BrowserSecurity:
    """安全属性只能由部署配置控制；本地HTTP需明确关闭Secure。"""

    CSRF_COOKIE: Final = "ap-csrf"
    CSRF_HEADER: Final = "X-CSRF-Token"
    CSRF_SECONDS: Final = 1800

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.refresh_cookie = (
            "__Host-ap-refresh" if settings.auth_cookie_secure else "ap-refresh-dev"
        )

    def _sign(self, body: str) -> str:
        return hmac.new(
            self.settings.secret_key.get_secret_value().encode(), body.encode(), hashlib.sha256
        ).hexdigest()

    def bootstrap(self, request: Request, response: Response, refresh: str | None = None) -> str:
        """新CSRF绑定当前刷新凭据，登录和刷新成功后必须替换。"""
        credential = refresh if refresh is not None else request.cookies.get(self.refresh_cookie)
        value = request.cookies.get(self.CSRF_COOKIE, "")
        if not self._valid(value, credential):
            scope = opaque_digest(credential) if credential else "bootstrap"
            body = f"{int(time.time())}.{scope}.{secrets.token_urlsafe(24)}"
            value = f"{body}.{self._sign(body)}"
        response.set_cookie(
            self.CSRF_COOKIE,
            value,
            max_age=self.CSRF_SECONDS,
            httponly=True,
            secure=self.settings.auth_cookie_secure,
            samesite="strict",
            path="/",
        )
        response.headers["Cache-Control"] = "no-store"
        return value

    def _valid(self, value: str, credential: str | None) -> bool:
        """只复用尚有效且绑定当前Cookie的值，避免多标签GET彼此覆盖。"""
        try:
            if not value or len(value) > 512:
                return False
            body, signature = value.rsplit(".", 1)
            issued, scope, _nonce = body.split(".")
            expected_scope = opaque_digest(credential) if credential else "bootstrap"
            age = time.time() - int(issued)
            return (
                hmac.compare_digest(signature, self._sign(body))
                and scope == expected_scope
                and 0 <= age <= self.CSRF_SECONDS
            )
        except (ValueError, TypeError):
            return False

    def verify(self, request: Request, *, allow_cli: bool = False) -> bool:
        """严格JSON且无浏览器元数据/Cookie才进入不发Cookie的CLI兼容路径。"""
        origin = request.headers.get("origin")
        browser = bool(
            origin or request.headers.get("sec-fetch-site") or request.headers.get("cookie")
        )
        if (
            allow_cli
            and not browser
            and request.headers.get("content-type", "").split(";")[0] == "application/json"
        ):
            return False
        if (
            origin not in self.settings.auth_trusted_origins
            or request.headers.get("sec-fetch-site") == "cross-site"
        ):
            raise DomainError("CSRF_REJECTED", "请求来源未通过验证", 403)
        value = request.headers.get(self.CSRF_HEADER, "")
        cookie = request.cookies.get(self.CSRF_COOKIE, "")
        if not hmac.compare_digest(value, cookie) or not self._valid(
            value, request.cookies.get(self.refresh_cookie)
        ):
            raise DomainError("CSRF_REJECTED", "安全验证已失效，请重新获取", 403)
        return True

    def set_refresh(self, response: Response, token: str, remaining_seconds: int) -> None:
        """Max-Age为固定截止的剩余秒数，不从刷新时刻重新给48小时。"""
        response.set_cookie(
            self.refresh_cookie,
            token,
            max_age=max(0, remaining_seconds),
            httponly=True,
            secure=self.settings.auth_cookie_secure,
            samesite="strict",
            path="/",
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"

    def clear(self, response: Response) -> None:
        """清除认证Cookie，并保留禁缓存响应。"""
        for name in (self.refresh_cookie, self.CSRF_COOKIE):
            response.delete_cookie(
                name,
                path="/",
                secure=self.settings.auth_cookie_secure,
                httponly=True,
                samesite="strict",
            )
        response.headers["Cache-Control"] = "no-store"
