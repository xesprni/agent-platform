"""签名用途、OTP成熟实现和浏览器CSRF边界的独立测试。"""

import base64
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from pydantic import SecretStr
from sqlalchemy.engine import ScalarResult
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.entrypoints.signing_key_init import initialize_key
from agent_platform.modules.identity.challenges import ChallengeService
from agent_platform.modules.identity.csrf import BrowserSecurity
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.otp import OtpProvider
from agent_platform.modules.identity.session_contracts import AuthLimits, ChallengePurpose
from agent_platform.modules.identity.tokens import ConsoleTokens, SigningKeyProvider, signing_key
from agent_platform.shared.contracts import DomainError


@pytest.fixture
def security_settings(tmp_path, monkeypatch):
    """测试密钥只写入pytest隔离目录，私钥不进入输出。"""
    monkeypatch.delenv("AGENT_PLATFORM_JWT_PRIVATE_KEY_FILE", raising=False)
    monkeypatch.delenv("AGENT_PLATFORM_JWT_PRIVATE_KEY_B64", raising=False)
    private, public = tmp_path / "private.pem", tmp_path / "public.pem"
    initialize_key(private, public)
    return Settings(
        _env_file=None,
        secret_key="s" * 32,
        credential_key=Fernet.generate_key().decode(),
        jwt_private_key_file=str(private),
        jwt_public_key_file=str(public),
        auth_cookie_secure=False,
        auth_trusted_origins=["https://console.example"],
    )


@pytest.mark.parametrize(
    ("purpose", "lifetime"),
    [
        (ChallengePurpose.ACTIVATION, timedelta(hours=24)),
        (ChallengePurpose.PASSWORD_RESET, timedelta(hours=24)),
        (ChallengePurpose.MFA_LOGIN, timedelta(minutes=5)),
        (ChallengePurpose.MFA_RECOVERY, timedelta(minutes=5)),
    ],
)
async def test_challenge_deadline_by_purpose(security_settings, monkeypatch, purpose, lifetime):
    """签发时按数据库时间与用途确定截止，实际写入的期限与返回值一致。"""
    issued_at = datetime(2026, 10, 1, 12, 34, 56)
    monkeypatch.setattr(
        "agent_platform.modules.identity.challenges.database_now", AsyncMock(return_value=issued_at)
    )
    session = AsyncMock(spec=AsyncSession)
    previous = MagicMock(spec=ScalarResult)
    previous.all.return_value = []
    session.scalars.return_value = previous
    identity = Identity(id=1, tenant_id="test", credential_epoch=1)

    issued = await ChallengeService(session, security_settings).issue(identity, purpose)

    assert issued.expires_at == issued_at + lifetime
    assert session.add.call_args.args[0].expires_at == issued.expires_at


def test_rs256_claims_and_purpose(security_settings):
    """只有可信kid、固定算法、管理受众和完整UUID声明可用于控制台。"""
    codec = ConsoleTokens(security_settings)
    now = utcnow()
    claims = codec.claims(
        sub=new_id(), sid=new_id(), epoch=1, now=now, expires=now + timedelta(hours=1)
    )
    valid = codec.encode(claims)
    assert codec.decode(valid) == claims
    key = signing_key(security_settings.jwt_private_key_file)
    base = {
        **claims.model_dump(),
        "iss": security_settings.jwt_issuer,
        "aud": AuthLimits.MANAGEMENT_AUDIENCE,
    }
    for patch, header in [
        ({"aud": "agent-platform-open-api"}, {}),
        ({"aud": [AuthLimits.MANAGEMENT_AUDIENCE, "agent-platform-open-api"]}, {}),
        ({"sid": "42"}, {}),
        ({"epoch": "1"}, {}),
        ({"exp": claims.iat - 1}, {}),
        ({}, {"kid": "unregistered"}),
        ({}, {"typ": "at+jwt"}),
        ({}, {"jku": "https://evil.example/keys"}),
        ({}, {"crit": ["unknown-extension"]}),
    ]:
        token = jwt.encode(
            {**base, **patch},
            key,
            algorithm="RS256",
            headers={"typ": AuthLimits.CONSOLE_TYPE, "kid": security_settings.jwt_key_id, **header},
        )
        with pytest.raises(DomainError):
            codec.decode(token)
    confused = jwt.encode(
        base,
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .hex(),
        algorithm="HS256",
        headers={"typ": AuthLimits.CONSOLE_TYPE, "kid": security_settings.jwt_key_id},
    )
    with pytest.raises(DomainError):
        codec.decode(confused)


def test_no_silent_missing_key_fallback(security_settings):
    """缺少签名密钥明确拒绝，不临时生成或降级到HS256。"""
    settings = security_settings.model_copy(update={"jwt_private_key_file": None})
    now = utcnow()
    with pytest.raises(DomainError, match="签名密钥"):
        ConsoleTokens(settings).encode(
            ConsoleTokens.claims(
                sub=new_id(), sid=new_id(), epoch=1, now=now, expires=now + timedelta(hours=1)
            )
        )


def test_file_private_key_source_is_explicit(security_settings):
    """仅配置文件来源时使用受限文件私钥。"""
    provider = SigningKeyProvider(security_settings)
    assert provider.signing_key().key_size >= 2048
    provider.validate()


def test_cross_source_public_key_mismatch_fails_closed(security_settings, tmp_path):
    """内联或文件私钥与另一来源公钥不匹配时启动校验拒绝服务。"""
    other_private, other_public = tmp_path / "other-private.pem", tmp_path / "other-public.pem"
    initialize_key(other_private, other_public)
    settings = security_settings.model_copy(update={"jwt_public_key_file": str(other_public)})
    with pytest.raises(DomainError) as caught:
        SigningKeyProvider(settings).validate()
    assert caught.value.code == "SIGNING_KEY_UNAVAILABLE"
    assert caught.value.message == "认证签名公私钥不匹配"


def test_inline_private_file_public_mismatch_fails_closed(security_settings, tmp_path):
    """内联私钥与文件公钥跨来源错配时也拒绝启动。"""
    _, other_public = tmp_path / "other-private.pem", tmp_path / "other-public.pem"
    initialize_key(tmp_path / "other-private.pem", other_public)
    encoded = base64.b64encode(Path(security_settings.jwt_private_key_file).read_bytes()).decode()
    settings = security_settings.model_copy(
        update={
            "jwt_private_key_file": None,
            "jwt_private_key_b64": SecretStr(encoded),
            "jwt_public_key_file": str(other_public),
        }
    )
    with pytest.raises(DomainError) as caught:
        SigningKeyProvider(settings).validate()
    assert caught.value.code == "SIGNING_KEY_UNAVAILABLE"
    assert caught.value.message == "认证签名公私钥不匹配"


@pytest.mark.asyncio
async def test_api_startup_fails_before_database_when_signing_source_is_invalid(
    security_settings, tmp_path
):
    """认证密钥跨源错配在 API 生命周期启动阶段失败，不进入可服务状态。"""
    other_private, other_public = tmp_path / "other-private.pem", tmp_path / "other-public.pem"
    initialize_key(other_private, other_public)
    settings = security_settings.model_copy(update={"jwt_public_key_file": str(other_public)})
    app = create_app(settings)
    with pytest.raises(DomainError, match="公私钥不匹配"):
        async with app.router.lifespan_context(app):
            raise AssertionError("启动不应继续")


def test_inline_private_key_interoperates_with_file_keys(security_settings, monkeypatch):
    """Apollo 提供单行私钥即可签发及验签，与同一把文件密钥签发的令牌互认。"""
    encoded = base64.b64encode(Path(security_settings.jwt_private_key_file).read_bytes()).decode()
    monkeypatch.setenv("AGENT_PLATFORM_JWT_PRIVATE_KEY_B64", encoded)
    inline_settings = Settings(
        _env_file=None,
        secret_key=security_settings.secret_key,
        credential_key=security_settings.credential_key,
        jwt_private_key_file=None,
        jwt_public_key_file=None,
        jwt_key_id=security_settings.jwt_key_id,
    )
    assert encoded not in repr(inline_settings)
    inline, file = ConsoleTokens(inline_settings), ConsoleTokens(security_settings)
    now = utcnow()
    claims = inline.claims(
        sub=new_id(), sid=new_id(), epoch=1, now=now, expires=now + timedelta(minutes=1)
    )
    assert file.decode(inline.encode(claims)) == claims
    assert inline.decode(file.encode(claims)) == claims


@pytest.mark.parametrize("encoded", ["malformed-key-marker!", "bm90LWEtcHJpdmF0ZS1rZXk="])
def test_invalid_inline_key_rejects_without_disclosure(encoded):
    """既拒绝不合法的 Base64，也拒绝可解码但不是私钥的值；错误不携带输入。"""
    settings = Settings(
        _env_file=None,
        secret_key="s" * 32,
        credential_key=Fernet.generate_key().decode(),
        jwt_private_key_file=None,
        jwt_private_key_b64=encoded,
    )
    with pytest.raises(DomainError) as caught:
        SigningKeyProvider(settings).signing_key()
    assert caught.value.code == "SIGNING_KEY_UNAVAILABLE"
    assert encoded not in str(caught.value) and encoded not in repr(settings)


def test_conflicting_signing_keys_do_not_fall_back_to_file(security_settings, monkeypatch):
    """即使两个来源现在含同一把有效私钥，同时配置仍必须拒绝，避免轮换时分歧。"""
    encoded = base64.b64encode(Path(security_settings.jwt_private_key_file).read_bytes()).decode()
    monkeypatch.setenv("AGENT_PLATFORM_JWT_PRIVATE_KEY_B64", encoded)
    settings = Settings(
        _env_file=None,
        secret_key=security_settings.secret_key,
        credential_key=security_settings.credential_key,
        jwt_private_key_file=security_settings.jwt_private_key_file,
    )
    with pytest.raises(DomainError) as caught:
        SigningKeyProvider(settings).signing_key()
    assert caught.value.code == "SIGNING_KEY_UNAVAILABLE"
    assert caught.value.message == "签名私钥不能同时配置文件和内联值"
    assert encoded not in str(caught.value)


def test_env_file_and_process_signing_sources_fail_closed(security_settings, monkeypatch, tmp_path):
    """`.env` 文件与进程环境合并出两种私钥来源时稳定拒绝，不按优先级静默选择。"""
    encoded = base64.b64encode(Path(security_settings.jwt_private_key_file).read_bytes()).decode()
    env_file = tmp_path / "settings.env"
    env_file.write_text(
        f"AGENT_PLATFORM_JWT_PRIVATE_KEY_FILE={security_settings.jwt_private_key_file}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT_PLATFORM_JWT_PRIVATE_KEY_B64", encoded)
    settings = Settings(
        _env_file=env_file,
        secret_key=security_settings.secret_key,
        credential_key=security_settings.credential_key,
    )
    with pytest.raises(DomainError) as caught:
        SigningKeyProvider(settings)
    assert caught.value.code == "SIGNING_KEY_UNAVAILABLE"
    assert caught.value.message == "签名私钥不能同时配置文件和内联值"
    assert encoded not in str(caught.value)


def test_missing_signing_keys_report_actionable_error(monkeypatch):
    """文件和内联来源均缺失时给出稳定提示，且不回显任何输入。"""
    monkeypatch.delenv("AGENT_PLATFORM_JWT_PRIVATE_KEY_FILE", raising=False)
    monkeypatch.delenv("AGENT_PLATFORM_JWT_PRIVATE_KEY_B64", raising=False)
    settings = Settings(
        _env_file=None,
        secret_key="s" * 32,
        credential_key=Fernet.generate_key().decode(),
        jwt_private_key_file=None,
        jwt_private_key_b64=None,
    )
    with pytest.raises(DomainError) as caught:
        SigningKeyProvider(settings).signing_key()
    assert caught.value.code == "SIGNING_KEY_UNAVAILABLE"
    assert caught.value.message == "请配置认证签名密钥"


def test_local_login_token_issuance_works_with_inline_source(security_settings):
    """本地密码登录使用内联来源签发的令牌可立即验签。"""
    encoded = base64.b64encode(Path(security_settings.jwt_private_key_file).read_bytes()).decode()
    inline_settings = Settings(
        _env_file=None,
        secret_key=security_settings.secret_key,
        credential_key=security_settings.credential_key,
        jwt_private_key_b64=encoded,
        jwt_key_id=security_settings.jwt_key_id,
        local_dev_skip_mfa=True,
        auth_trusted_origins=["http://127.0.0.1:5173"],
        cors_origins=["http://127.0.0.1:5173"],
        auth_cookie_secure=False,
    )
    codec = ConsoleTokens(inline_settings)
    now = utcnow()
    claims = codec.claims(
        sub=new_id(), sid=new_id(), epoch=1, now=now, expires=now + timedelta(minutes=1)
    )
    assert codec.decode(codec.encode(claims)) == claims


def request(headers):
    """建立真实Starlette请求，测试协议边界而非模拟验证函数。"""
    return Request(
        {"type": "http", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]}
    )


def test_signed_cookie_csrf_origin_and_refresh_binding(security_settings):
    """跨站、缺header、错误绑定均拒绝；严格无浏览器JSON才保留CLI分支。"""
    guard = BrowserSecurity(security_settings)
    initial, response = request({}), Response()
    token = guard.bootstrap(initial, response)
    headers = {
        "Origin": "https://console.example",
        "X-CSRF-Token": token,
        "Cookie": f"ap-csrf={token}",
    }
    assert guard.verify(request(headers))
    for patch in (
        {"Origin": "https://evil.example"},
        {"X-CSRF-Token": ""},
        {"Cookie": f"ap-csrf={token}; ap-refresh-dev=different-refresh"},
    ):
        with pytest.raises(DomainError):
            guard.verify(request({**headers, **patch}), allow_cli=True)
    assert guard.verify(request({"Content-Type": "application/json"}), allow_cli=True) is False
    with pytest.raises(DomainError):
        guard.verify(request({"Content-Type": "text/plain"}), allow_cli=True)
    assert "httponly" in response.headers["set-cookie"].lower()


def test_totp_consumption_step_and_secret_encryption(security_settings):
    """TOTP时间步防重用由持久服务锁内推进，待绑定秘密不明文入库。"""
    from datetime import UTC

    provider = OtpProvider(security_settings)
    encrypted, secret, uri = provider.enroll("tester")
    now = utcnow()
    timestamp = int(now.replace(tzinfo=UTC).timestamp())
    code = provider._totp(base64.b32decode(secret)).generate(timestamp).decode()
    step = provider.verify(encrypted, code, now, -1)
    assert step is not None
    assert provider.verify(encrypted, code, now, step) is None
    assert secret not in encrypted and "otpauth://totp/" in uri


def test_controlled_signing_rotation_and_revoked_kid(security_settings, tmp_path):
    """旧公钥只在显式验证环内可用，移除后即使缓存存在也拒绝旧kid。"""
    codec = ConsoleTokens(security_settings)
    now = utcnow()
    token = codec.encode(
        codec.claims(sub=new_id(), sid=new_id(), epoch=1, now=now, expires=now + timedelta(hours=1))
    )
    private, public = tmp_path / "next-private.pem", tmp_path / "next-public.pem"
    initialize_key(private, public)
    next_settings = security_settings.model_copy(
        update={
            "jwt_key_id": "console-2",
            "jwt_private_key_file": str(private),
            "jwt_public_key_file": str(public),
            "jwt_verification_keys": {
                security_settings.jwt_key_id: security_settings.jwt_public_key_file
            },
        }
    )
    assert ConsoleTokens(next_settings).decode(token)
    revoked = next_settings.model_copy(update={"jwt_verification_keys": {}})
    with pytest.raises(DomainError):
        ConsoleTokens(revoked).decode(token)


async def test_cancelled_password_work_keeps_concurrency_slot(security_settings, monkeypatch):
    """取消HTTP等待不会让仍运行的Argon2提前释放名额，防止取消攻击突破内存预算。"""
    import asyncio
    import threading

    from agent_platform.modules.identity import passwords

    settings = security_settings.model_copy(
        update={"auth_hash_concurrency": 1, "auth_hash_wait_seconds": 0.05}
    )
    loop = asyncio.get_running_loop()
    started, release = asyncio.Event(), threading.Event()

    class BlockingHash:
        def verify(self, value, encoded):
            loop.call_soon_threadsafe(started.set)
            release.wait(5)
            return True

    monkeypatch.setattr(passwords, "password_hash", lambda: BlockingHash())
    verifier = passwords.PasswordAuthenticator(settings)
    task = asyncio.create_task(verifier.verify("synthetic", "fixed-test-digest"))
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    try:
        with pytest.raises(DomainError) as raised:
            await verifier.verify("synthetic", "fixed-test-digest")
        assert raised.value.code == "AUTH_BUSY"
    finally:
        release.set()


def test_only_current_logout_documents_optional_bearer(security_settings):
    """OpenAPI只对当前Cookie退出标注Bearer可选，全部退出仍要求完整身份链。"""
    from agent_platform.api.app import create_app

    paths = create_app(security_settings).openapi()["paths"]
    current = paths["/admin/riskcenter/auth/logout"]["post"]
    logout_all = paths["/admin/riskcenter/auth/logout-all"]["post"]
    assert current["security"] == [{"HTTPBearer": []}, {}]
    assert {} not in logout_all["security"]
    assert "204" in current["responses"] and "requestBody" not in current
