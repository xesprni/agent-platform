"""发布清单与宿主机协议。两端用相同的规范化正文、严格版本顺序和镜像边界。

仅允许明确声明数据库向后兼容的发布进入自动更新。具体运维步骤见 docs/system-updates.md。
"""

import base64
import hmac
import json
import re
from datetime import date
from enum import StrEnum
from typing import Final, Literal
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field, field_validator

from agent_platform.shared.contracts import DomainError


class ReleaseLimits:
    """固定协议边界，版本遵循 SemVer 2.0，构建后缀不参与排序。"""

    BYTES: Final = 64 << 10
    COMMAND_BYTES: Final = BYTES * 2
    VERSION = re.compile(
        r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
        r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
        r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    )
    IMAGE = re.compile(
        r"([a-z0-9]+(?:[.-][a-z0-9]+)+(?::[1-9][0-9]{0,4})?"
        r"(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)+)@sha256:[0-9a-f]{64}"
    )


def precedence(version: str) -> tuple[int, int, int, bool, tuple[tuple[int, str], ...]]:
    """预发布数字按数值比较，低于非数字，短前缀优先，正式版最高。"""
    match = ReleaseLimits.VERSION.fullmatch(version)
    if not match or len(version) > 64:
        raise ValueError("版本不符合 SemVer")
    parts: list[tuple[int, str]] = []
    if pre := match[4]:
        for part in pre.split("."):
            if part.isdigit():
                if len(part) > 1 and part.startswith("0"):
                    raise ValueError("预发布数字不允许前导零")
                parts.append((0, part.zfill(64)))
            else:
                parts.append((1, part))
    return int(match[1]), int(match[2]), int(match[3]), not parts, tuple(parts)


def approve_image(image: str, prefixes: tuple[str, ...]) -> None:
    """按完整仓库或目录边界匹配，禁止 tag、参数、路径回退和相似前缀。"""
    match = ReleaseLimits.IMAGE.fullmatch(image)
    if not match or not any(
        prefix.rstrip("/")
        and (match[1] == prefix.rstrip("/") or match[1].startswith(prefix.rstrip("/") + "/"))
        for prefix in prefixes
    ):
        raise DomainError("UPDATE_IMAGE_BLOCKED", "镜像仓库或摘要不在批准范围内", 422)


class Release(BaseModel):
    """签名覆盖所有字段。日期使用 ISO 8601 日历日期。"""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    version: str = Field(max_length=64)
    minimum_version: str = Field(max_length=64)
    image: str = Field(max_length=350)
    published: str = Field(max_length=10)
    changelog: str = Field(min_length=1, max_length=12000)
    security_required: bool
    database_backward_compatible: Literal[True]

    @field_validator("database_backward_compatible", mode="before")
    @classmethod
    def require_compatible(cls, value: object) -> Literal[True]:
        if value is not True:
            raise ValueError("仅允许明确声明兼容的发布")
        return True

    @field_validator("version", "minimum_version")
    @classmethod
    def valid_version(cls, value: str) -> str:
        precedence(value)
        return value

    @field_validator("published")
    @classmethod
    def valid_date(cls, value: str) -> str:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError("发布日期须为 YYYY-MM-DD")
        return value

    def canonical(self) -> bytes:
        """规范化 UTF-8 JSON，不允许未知字段、隐式默认值或空白差异。"""
        return json.dumps(
            self.model_dump(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()


class SignedRelease(BaseModel):
    """签名与原始公钥均采用标准 Base64。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    release: Release
    signature: str = Field(max_length=88)

    def verify(self, key: str, prefixes: tuple[str, ...], current: str) -> bool:
        """验证失败、降级或不兼容抛出业务拒绝，同一优先级返回无更新。"""
        try:
            public = Ed25519PublicKey.from_public_bytes(base64.b64decode(key, validate=True))
            public.verify(base64.b64decode(self.signature, validate=True), self.release.canonical())
        except (ValueError, InvalidSignature):
            raise DomainError(
                "UPDATE_SIGNATURE_INVALID", "更新清单签名无效，请核对发布公钥", 422
            ) from None
        approve_image(self.release.image, prefixes)
        installed = precedence(current)
        target = precedence(self.release.version)
        if installed < precedence(self.release.minimum_version):
            raise DomainError("UPDATE_INCOMPATIBLE", "请先安装最低兼容版本", 409)
        if target < installed:
            raise DomainError("UPDATE_DOWNGRADE", "更新服务返回了旧版本，已拒绝降级", 409)
        return target > installed


class Phase(StrEnum):
    """执行器持久化的唯一更新状态集合。"""

    IDLE = "idle"
    CHECKING = "checking"
    PULLING = "pulling"
    RESTARTING = "restarting"
    VERIFYING = "verifying"
    SUCCEEDED = "succeeded"
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"

    @property
    def active(self) -> bool:
        return self in (Phase.CHECKING, Phase.PULLING, Phase.RESTARTING, Phase.VERIFYING)


class Progress(BaseModel):
    """每次受理更换代号。执行器不可达时 API 返回空进度，避免误报空闲。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    generation: UUID
    phase: Phase
    target: str | None = None
    events: tuple[str, ...] = ()
    manual_recovery: bool = False


class ApplyUpdate(BaseModel):
    """人机确认时绑定版本、完整摘要以及检查时的执行器代号。"""

    model_config = ConfigDict(extra="forbid")
    version: str = Field(min_length=1, max_length=64)
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    generation: UUID


class Instruction(BaseModel):
    """唯一写指令，无路径、命令、环境值或服务名输入。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    manifest: SignedRelease
    current: str = Field(max_length=64)
    generation: UUID


def authenticate_body(token: str, body: bytes) -> str:
    """路径与请求体一起认证。持久化的代号作为一次性防重放条件。"""
    return hmac.digest(token.encode(), b"POST /apply\n" + body, "sha256").hex()
