"""机器票据用途及有限投影的安全边界，不以实现镜像替代集成验证。"""

from datetime import UTC, datetime

import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import JsonValue

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.applications.projection import ResultProjector
from agent_platform.modules.applications.schemas import ApplicationClaims
from agent_platform.modules.applications.tokens import ApplicationTokens
from agent_platform.modules.identity.tokens import SigningKeyProvider
from agent_platform.shared.contracts import DomainError


@pytest.fixture
def token_settings(tmp_path):
    """临时测试密钥仅属主可读，不输出私钥或写入业务配置。"""
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    file = tmp_path / "signing.pem"
    file.write_bytes(
        private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    file.chmod(0o600)
    return Settings(
        _env_file=None,
        secret_key="isolated-application-unit-signing-key",
        credential_key=Fernet.generate_key().decode(),
        jwt_private_key_file=str(file),
        jwt_public_key_file=None,
        jwt_key_id="unit-application",
        jwt_verification_keys={},
    )


def claims():
    """合成票据不包含权限或业务输入。"""
    now = int(datetime.now(UTC).timestamp())
    uid = new_id()
    return ApplicationClaims(
        sub=uid,
        client_id=uid,
        credential_id=new_id(),
        jti=new_id(),
        scope="policy:execute run:read",
        authz_revision=1,
        iat=now,
        nbf=now,
        exp=now + ApplicationLimits.TOKEN_SECONDS,
    )


def test_application_token_roundtrip_and_required_claims(token_settings):
    """同一密钥并不允许跨人工/应用用途或扩大有效期。"""
    tokens = ApplicationTokens(token_settings)
    original = claims()
    assert tokens.decode(tokens.encode(original)) == original
    for changed in (
        {"exp": original.exp + 1},
        {"sub": "not-a-uuid"},
        {"authz_revision": True},
        {"scope": "read"},
        {"client_id": new_id()},
        {"nbf": original.iat - 1},
    ):
        with pytest.raises(DomainError):
            tokens.decode(tokens.encode(original.model_copy(update=changed)))


@pytest.mark.parametrize(
    "changed",
    [
        {"aud": "agent-platform-management"},
        {"aud": ["agent-platform-open-api"]},
        {"credential_id": None},
        {"scope": "run:read run:read"},
    ],
)
def test_application_token_payload_rejection(token_settings, changed):
    """严格受众及声明类型，不接受包含正确值的混合audience。"""
    payload = {
        **claims().model_dump(),
        "iss": token_settings.jwt_issuer,
        "aud": ApplicationLimits.AUDIENCE,
        **changed,
    }
    token = jwt.encode(
        payload,
        SigningKeyProvider(token_settings).signing_key(),
        algorithm="RS256",
        headers={"kid": token_settings.jwt_key_id, "typ": ApplicationLimits.TOKEN_TYPE},
    )
    with pytest.raises(DomainError):
        ApplicationTokens(token_settings).decode(token)


@pytest.mark.parametrize(
    "changed",
    [
        {"typ": "ap-console-at+jwt"},
        {"kid": "unknown"},
        {"jku": "https://untrusted.example/keys"},
        {"x5u": "https://untrusted.example/cert"},
        {"crit": ["unsupported"]},
        {"b64": False},
    ],
)
def test_application_token_header_rejection(token_settings, changed):
    """外部访问不动态下载密钥，不接收人工JWT。"""
    token = jwt.encode(
        {
            **claims().model_dump(),
            "iss": token_settings.jwt_issuer,
            "aud": ApplicationLimits.AUDIENCE,
        },
        SigningKeyProvider(token_settings).signing_key(),
        algorithm="RS256",
        headers={"kid": token_settings.jwt_key_id, "typ": ApplicationLimits.TOKEN_TYPE, **changed},
    )
    with pytest.raises(DomainError):
        ApplicationTokens(token_settings).decode(token)


def test_projection_catalog_only_finite_leaves():
    """对象、动态树、对象数组、引用、无界数组与根路径不能成为字段授权。"""
    schema = {
        "type": "object",
        "properties": {
            "score": {"type": "integer"},
            "nested": {"type": "object", "properties": {"a/b~c": {"type": "string"}}},
            "array": {"type": "array", "maxItems": 3, "items": {"type": "integer"}},
            "unbounded": {"type": "array", "items": {"type": "string"}},
            "objects": {"type": "array", "maxItems": 3, "items": {"type": "object"}},
            "remote": {"$ref": "https://untrusted.example/schema"},
        },
    }
    projector = ResultProjector()
    assert (
        projector.catalog(
            {
                "type": "object",
                "properties": {"x" * (ApplicationLimits.MAX_PATH_LENGTH + 1): {"type": "string"}},
            }
        )
        == {}
    )
    assert set(projector.catalog(schema)) == {"/score", "/nested/a~1b~0c", "/array"}
    for path in ("", "/nested", "/objects", "/*", "/array/0", "/unbounded", "/remote"):
        with pytest.raises(DomainError, match="输出字段"):
            projector.freeze(schema, [path])


def test_projection_intersection_and_empty_fields():
    """始终重建新对象；撤字段即收窄，空授权不解释成完整结果。"""
    schema = {
        "type": "object",
        "required": ["score"],
        "properties": {
            "score": {"type": "integer"},
            "secret": {"type": "string"},
            "optional": {"type": "string"},
        },
    }
    projector = ResultProjector()
    fixed = projector.freeze(schema, ["/score", "/optional"]).model_dump()
    raw = {"score": 7, "secret": "private-sentinel"}
    assert projector.project(raw, fixed, {"/score", "/secret", "/optional"}, 1024) == {"score": 7}
    assert projector.project(raw, fixed, set(), 1024) == {}
    assert raw["secret"] == "private-sentinel"
    for result in ({}, {"score": "7"}):
        with pytest.raises(DomainError) as error:
            projector.project(result, fixed, {"/score"}, 1024)
        assert error.value.status_code == 503
    with pytest.raises(DomainError):
        projector.project(raw, None, set(), 1024)


def test_projection_size_array_types_and_no_whole_object():
    """超体积或超数组边界显式失败，不截断成成功或返回原文。"""
    schema = {
        "type": "object",
        "properties": {
            "values": {"type": "array", "maxItems": 2, "items": {"type": "integer"}},
            "text": {"type": "string"},
        },
    }
    projector = ResultProjector()
    fixed = projector.freeze(schema, ["/values", "/text"]).model_dump()
    for raw in ({"values": [1, 2, 3]}, {"values": [{"private": "hidden"}]}, {"text": "x" * 2000}):
        with pytest.raises(DomainError):
            projector.project(raw, fixed, {"/values", "/text"}, 1024)


def test_optional_parent_requires_object_and_present_required_child():
    """可选父不存在可省略，父类型错误或父存在时必填子缺失均受控失败。"""
    schema = {
        "type": "object",
        "properties": {
            "parent": {
                "type": "object",
                "required": ["leaf"],
                "properties": {"leaf": {"type": "string"}},
            }
        },
    }
    projector = ResultProjector()
    fixed = projector.freeze(schema, ["/parent/leaf"]).model_dump()
    assert projector.project({}, fixed, {"/parent/leaf"}, 1024) == {}
    invalid_results: tuple[dict[str, JsonValue], ...] = (
        {"parent": {}},
        {"parent": []},
        {"parent": "not-object"},
    )
    for result in invalid_results:
        with pytest.raises(DomainError) as error:
            projector.project(result, fixed, {"/parent/leaf"}, 1024)
        assert error.value.status_code == 503


async def test_streaming_body_limit_before_json_decode_and_total_timeout(monkeypatch):
    """认证后按实际流式字节计数；慢小块上传也有总读取截止。"""
    import asyncio

    from starlette.requests import Request

    from agent_platform.api.open.dependencies import OpenApiError, evaluation_body
    from agent_platform.modules.applications.schemas import (
        ApplicationAccessContext,
        ApplicationBudgets,
        ApplicationCredentialProof,
    )
    from agent_platform.modules.identity.schemas import Actor

    access = ApplicationAccessContext(
        proof=ApplicationCredentialProof(
            application_uid=new_id(), credential_uid=new_id(), token_hash="0" * 64
        ),
        actor=Actor(
            id=new_id(),
            internal_id=1,
            tenant_id="synthetic",
            username="service",
            kind="service",
            permissions=frozenset(),
        ),
        application_id=1,
        credential_id=1,
        budgets=ApplicationBudgets(max_body_bytes=1024),
    )
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": [(b"content-type", b"application/json")],
    }

    async def oversized():
        return {"type": "http.request", "body": b"not-json" * 1024, "more_body": False}

    with pytest.raises(OpenApiError) as large:
        await evaluation_body(Request(scope, oversized), access)
    assert large.value.status_code == 413
    monkeypatch.setattr(ApplicationLimits, "BODY_TIMEOUT_SECONDS", 0.01)

    async def slow():
        await asyncio.sleep(0.05)
        return {"type": "http.request", "body": b"{}", "more_body": False}

    with pytest.raises(OpenApiError) as timed_out:
        await evaluation_body(Request(scope, slow), access)
    assert timed_out.value.status_code == 408


def test_long_term_issue_rejects_user_expiry_and_rotation():
    """长期凭据输入不再接受期限、scope、轮换宽限或可信应用身份覆盖。"""
    from pydantic import ValidationError

    from agent_platform.modules.applications.schemas import IssueCredential

    command = {"name": "业务调用凭据", "operation_id": new_id()}
    assert IssueCredential.model_validate(command).name == "业务调用凭据"
    for extra in (
        {"expires_in_seconds": 300},
        {"rotation_grace_seconds": 0},
        {"scope": "run:read"},
        {"application_id": new_id()},
    ):
        with pytest.raises(ValidationError):
            IssueCredential.model_validate({**command, **extra})


def test_business_result_mode_is_explicit_and_old_snapshots_stay_legacy():
    """新模式必须完整v2；旧leaves不被猜成全业务输出，损坏模式失败关闭。"""
    from agent_platform.modules.applications.projection import (
        BusinessResultProjection,
        BusinessResultReader,
    )

    fixed = BusinessResultProjection().model_dump()
    assert fixed == {"version": 2, "mode": "business_result"}
    assert BusinessResultReader.is_business_mode(fixed)
    assert not BusinessResultReader.is_business_mode({"leaves": []})
    for corrupted in (
        {"mode": "business_result", "version": 3},
        {"mode": "business_result", "version": 2, "leaves": []},
    ):
        with pytest.raises(DomainError):
            BusinessResultReader.is_business_mode(corrupted)
    raw = {"score": 7, "nested": {"reasons": ["a", "b"]}}
    result = BusinessResultReader.read(raw, fixed, 1024)
    assert result == raw
    assert result is not raw
    with pytest.raises(DomainError):
        BusinessResultReader.read(raw, {"leaves": []}, 1024)


@pytest.mark.parametrize("result", [None, [], {"value": float("nan")}, {"value": "x" * 2048}])
def test_business_result_type_and_size_fail_closed(result):
    """只允许JSON业务对象，超体积或非法数字不截断、不回退到原始证据。"""
    from agent_platform.modules.applications.projection import BusinessResultReader

    with pytest.raises(DomainError):
        BusinessResultReader.read(result, {"version": 2, "mode": "business_result"}, 1024)


async def test_application_authentication_rejects_jwt_and_internal_keys_before_query(
    token_settings,
):
    """后台JWT、旧外部JWT和bzk不能作为新长期应用凭据进入数据查询。"""
    from unittest.mock import AsyncMock

    from sqlalchemy.ext.asyncio import AsyncSession

    from agent_platform.modules.applications.access import ApplicationAccessService

    session = AsyncMock(spec=AsyncSession)
    for token in (
        ApplicationTokens(token_settings).encode(claims()),
        "agp_" + "x" * 64,
        "bza_short",
    ):
        with pytest.raises(DomainError):
            await ApplicationAccessService(session, token_settings).authenticate(token, lock=True)
    session.execute.assert_not_called()


def test_simple_openapi_only_exposes_workflow_and_a2a_business_endpoints(token_settings):
    """真实装配仅公布评估、结果、Workflow事件与A2A入口，旧OAuth/字段授权/预算管理不再发布。"""
    from agent_platform.api.app import create_app

    paths = create_app(token_settings).openapi()["paths"]
    assert {path for path in paths if path.startswith("/rpc-api/platform/")} == {
        "/rpc-api/platform/policies/{policy_id}/evaluations",
        "/rpc-api/platform/evaluations",
        "/rpc-api/platform/evaluations/{run_id}",
        "/rpc-api/platform/workflow-triggers/{uid}/invoke",
        "/rpc-api/platform/a2a/bots/{bot_uid}",
        "/rpc-api/platform/a2a/bots/{bot_uid}/agent.json",
        "/rpc-api/platform/a2a/bots/{bot_uid}/tasks",
        "/rpc-api/platform/a2a/bots/{bot_uid}/tasks/{task_id}",
        "/rpc-api/platform/a2a/bots/{bot_uid}/tasks/{task_id}/cancel",
    }
    assert not any(path.startswith("/open/v1") for path in paths)
    assert "/oauth/token" not in paths
    assert "/admin/platform/applications/policy-options" not in paths
    assert "/admin/platform/applications/{application_id}/grants" not in paths
    assert "/admin/platform/applications/{application_id}/budgets" not in paths
