"""可信部署清单与管理接口分离，调用者只能确认已探测的版本，不能指定镜像或命令。"""

import re
from enum import StrEnum
from typing import Annotated, Final, Literal

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator

from agent_platform.adapters.agent_cli.device_bridge import DeviceProtocol, KimiProtocol
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import StrictModel


class CliId(StrEnum):
    """稳定的适配器标识，同时作为部署清单的键。"""

    CLAUDE = "claude"
    CODEX = "codex"
    GEMINI = "gemini"
    OPENCODE = "opencode"
    CURSOR = "cursor"
    AIDER = "aider"
    QWEN = "qwen"
    KIMI = "kimi"
    CODEBUDDY = "codebuddy"
    IFLOW = "iflow"
    TRAE = "trae"


type VerificationUrl = Literal[
    "https://auth.openai.com/codex/device", "https://www.kimi.com/code/authorize_device"
]


VERIFICATION_URLS: Final[dict[CliId, VerificationUrl]] = {
    CliId.CODEX: DeviceProtocol.URL,
    CliId.KIMI: KimiProtocol.URL,
}


class AuthMode(StrEnum):
    """仅标识已实现的官方交互。设备码流程不接收浏览器回调或授权码。"""

    KEY = "api_key"
    DEVICE = "device_code"


class LoginPhase(StrEnum):
    """仅已验证的登录可由原会话一次性提交。"""

    STARTING = "starting"
    WAITING = "waiting"
    VERIFYING = "verifying"
    READY = "ready"
    FAILED = "failed"


class CliState(StrEnum):
    """本地发现不推断认证成功，只有实际推理回执可以证明可用。"""

    UNKNOWN = "unknown"
    INSTALLED = "installed"
    MISSING = "missing"
    UNAUTHENTICATED = "unauthenticated"
    ERROR = "error"
    AVAILABLE = "available"
    DISABLED = "disabled"


class CliLimits:
    """协议上限，避免长标签、参数或命令输出进入日志。"""

    PROVIDER: Final = "cli"
    MAX_MODEL_LENGTH: Final = 96
    MODEL_PATTERN: Final = r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}$"
    VERSION: Final = re.compile(
        r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
        r"(?:-([a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*))?(?:\+[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*)?"
    )
    MAX_VERSION: Final = 96
    MAX_IMAGES: Final = 8
    MAX_DIRECTORY_PROBES: Final = 4
    PROBE: Final = "Reply with exactly OK. No tools."
    OUTPUT_BYTES: Final = 256 * 1024
    INPUT_BYTES: Final = 512 * 1024
    MAX_ENCRYPTED_BYTES: Final = 65535  # MySQL TEXT 按字节限制最终密文。


type VersionKey = tuple[int, int, int, bool, tuple[tuple[int, int | str], ...]]


def version_key(version: str) -> VersionKey:
    """按 SemVer 2.0 比较。忽略构建元数据，预发行数字段按整数排在非数字段前。"""
    if len(version) > CliLimits.MAX_VERSION:
        raise ValueError("版本号过长")
    match = CliLimits.VERSION.fullmatch(version)
    if not match:
        raise ValueError("需要完整的 SemVer 版本")
    major, minor, patch, prerelease = match.groups()
    parts: list[tuple[int, int | str]] = []
    if prerelease:
        for item in prerelease.split("."):
            if item.isdigit():
                if len(item) > 1 and item.startswith("0"):
                    raise ValueError("预发行数字标识不能含前导零")
                parts.append((0, int(item)))
            else:
                parts.append((1, item))
    return int(major), int(minor), int(patch), not prerelease, tuple(parts)


class CliRelease(StrictModel):
    """部署者在所有 API 和 Agent Worker 预装的不可变本地 OCI 镜像。"""

    version: str = Field(min_length=1, max_length=CliLimits.MAX_VERSION)
    image_id: str = Field(pattern="^[0-9a-f]{64}$")

    @field_validator("version")
    @classmethod
    def valid_version(cls, value: str) -> str:
        """拒绝模糊的标签、范围和分支名。"""
        version_key(value)
        return value


class CliDeployment(StrictModel):
    """进程独立的并发上限与时限。空清单时完全不启动外部进程。"""

    releases: dict[CliId, Annotated[list[CliRelease], Field(max_length=CliLimits.MAX_IMAGES)]] = (
        Field(default_factory=dict)
    )
    device_images: dict[
        CliId,
        Annotated[
            list[Annotated[str, Field(pattern="^[0-9a-f]{64}$")]],
            Field(max_length=CliLimits.MAX_IMAGES),
        ],
    ] = Field(default_factory=dict)
    login_seconds: int = Field(default=480, ge=300, le=600)
    login_failure_seconds: int = Field(default=10, ge=3, le=30)
    login_slots: int = Field(default=4, ge=1, le=16)
    tenant_login_slots: int = Field(default=2, ge=1, le=4)
    preset_ttl_seconds: int = Field(default=10, ge=1, le=60)
    concurrency: int = Field(default=3, ge=1, le=8)
    probe_seconds: int = Field(default=6, ge=1, le=15)
    request_seconds: int = Field(default=45, ge=1, le=90)

    @field_validator("device_images", mode="before")
    @classmethod
    def scope_legacy_approvals(cls, value: object, info: ValidationInfo) -> object:
        """历史扁平清单仅在镜像唯一归属可登录 CLI 时转换，不猜测重用镜像的审批范围。"""
        if not isinstance(value, list):
            return value
        grouped: dict[CliId, list[str]] = {}
        releases: dict[CliId, list[CliRelease]] = info.data.get("releases", {})
        for image in value:
            owners = [
                cli
                for cli, entries in releases.items()
                if any(entry.image_id == image for entry in entries)
            ]
            if len(owners) != 1 or owners[0] not in VERIFICATION_URLS:
                raise ValueError("旧设备镜像须唯一归属一种支持登录的 CLI，请按 CLI 分组审批")
            grouped.setdefault(owners[0], []).append(image)
        return grouped

    def device_approved(self, cli: CliId, release: CliRelease) -> bool:
        """精确版本和同一 CLI 下的设备码镜像须同时有效。"""
        return (
            cli in VERIFICATION_URLS
            and release in self.releases.get(cli, [])
            and release.image_id in self.device_images.get(cli, [])
        )

    def latest(self, cli: CliId) -> CliRelease:
        """只从当前受控清单解析目标，空清单不探测宿主环境。"""
        choices = self.releases.get(cli)
        if not choices:
            raise DomainError(
                "CLI_UNCONFIGURED", "未登记镜像，请部署者配置 AGENT_PLATFORM_AGENT_CLI", 409
            )
        return max(choices, key=lambda item: version_key(item.version))

    def target(self, cli: CliId, version: str) -> CliRelease:
        """拒绝过期确认和未授权的手工目标。"""
        latest = self.latest(cli)
        if latest.version != version:
            raise DomainError("CLI_TARGET_CHANGED", "已批准版本已变化，请重新检查更新", 409)
        return latest

    @model_validator(mode="after")
    def unique_versions(self) -> "CliDeployment":
        """禁止同优先级绑定不同构建，保持检查和执行的目标唯一。"""
        for cli, images in self.device_images.items():
            if cli not in VERIFICATION_URLS or len(set(images)) != len(images):
                raise ValueError("设备码审批只允许受支持的 CLI，镜像不得重复")
            if set(images) - {entry.image_id for entry in self.releases.get(cli, [])}:
                raise ValueError("设备码镜像须在对应 CLI 的版本清单内")
        for releases in self.releases.values():
            if len({version_key(item.version) for item in releases}) != len(releases):
                raise ValueError("同一 CLI 不允许重复版本优先级")
        return self


class CliBinding(StrictModel):
    """模型连接不可变修订的一部分，旧运行固定版本、镜像和模型。"""

    protocol: Literal[1] = 1
    auth_mode: AuthMode = AuthMode.KEY
    credential_generation: int = Field(default=0, ge=0)
    # 仅保存平台账号公开标识。停用清除密文后仍须限制谁能重新认证。
    device_owner_uid: str | None = None
    cli: CliId
    release: CliRelease
    model_id: str = Field(pattern=CliLimits.MODEL_PATTERN)


class CliTarget(StrictModel):
    """只接受连接名称和模型。版本用于确认，不能覆盖服务端选择。"""

    cli: CliId
    name: str = Field(min_length=1, max_length=120, pattern=r".*\S.*")
    model_id: str = Field(pattern=CliLimits.MODEL_PATTERN, max_length=CliLimits.MAX_MODEL_LENGTH)
    version: str = Field(min_length=1, max_length=CliLimits.MAX_VERSION)


class CliKey(StrictModel):
    """仅供 API Key 表单使用，设备码入口禁止接收该字段。"""

    api_key: SecretStr = Field(min_length=1, max_length=4096, repr=False)

    @field_validator("api_key")
    @classmethod
    def safe_key(cls, value: SecretStr) -> SecretStr:
        """单行凭据才能作为独立的环境项交给隔离进程。"""
        if not re.fullmatch(r"[!-~]+", value.get_secret_value()):
            raise ValueError("请填写不含空格的 API Key")
        return value


class CliConnect(CliTarget, CliKey):
    """兼容现有 API Key 快速接入。"""


class CliRevision(StrictModel):
    """写入和付费验证均针对页面确认过的修订。"""

    expected_revision: int = Field(ge=1)


class CliRotateKey(CliRevision, CliKey):
    """覆盖已有连接的凭据，验证失败保持原值。"""


class LoginRequest(StrictModel):
    """创建和续登互斥。已有连接的名称、版本、模型只能从当前修订读取。"""

    create: CliTarget | None = None
    connection_id: str | None = Field(default=None, min_length=1, max_length=36)
    expected_revision: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def one_target(self) -> "LoginRequest":
        """拒绝混用新建和续登或不完整的 CAS 信息。"""
        if (self.connection_id is None) != (self.expected_revision is None) or (
            self.create is None
        ) == (self.connection_id is None):
            raise ValueError("请提供唯一的接入目标")
        return self


class LoginView(StrictModel):
    """无秘密的短期状态。URL 只允许完成设备码验证的固定页面。"""

    login_id: str
    phase: LoginPhase
    remaining_seconds: int
    verification_url: VerificationUrl | None = None
    user_code: str | None = Field(default=None, pattern=r"^[A-Z0-9]{4}-[A-Z0-9]{4}$", repr=False)
    guidance: str


class CliUpgrade(CliRevision):
    """目标须仍为服务端清单中最高的已批准版本。"""

    target_version: str = Field(min_length=1, max_length=CliLimits.MAX_VERSION)


class CliToggle(CliRevision):
    """停用后禁止执行和升级，历史修订仍可查询。"""

    enabled: bool
    emergency_revoke: bool = False


class CliHealth(StrictModel):
    """仅携带白名单生成的提示，不传出外部程序原文。"""

    state: CliState
    guidance: str


class CliPreset(CliHealth):
    """适配器目录及当前执行环境的非秘密信息。"""

    cli: CliId
    name: str
    executable: str
    model_id: str | None
    credential: str | None
    region: Literal["国际", "中国大陆"]
    verification_url: VerificationUrl | None = Field(
        json_schema_extra={
            "x-verification-urls-by-cli": {cli.value: VERIFICATION_URLS.get(cli) for cli in CliId}
        }
    )
    supported_versions: list[str]
    device_model: str | None
    connectable: bool
    auth_modes: list[AuthMode]
    login_hint: str
    device_available: bool
    model_hint: str | None = None
    version: str | None


class CliConnection(StrictModel):
    """当前租户的 CLI 模型连接，独立于已发布 Agent 固定的修订。"""

    id: str
    name: str
    cli: CliId
    version: str
    model_id: str
    revision: int
    enabled: bool
    auth_mode: AuthMode
    device_available: bool


class CliPage(StrictModel):
    """分页连接目录。"""

    items: list[CliConnection]
    total: int


class CliCheck(CliHealth):
    """检查只执行无网络的版本探测。"""

    target_version: str | None
    update_available: bool


class CliReceipt(CliHealth):
    """接入和更新结果。复检失败时保留已提交的修订号。"""

    connection: CliConnection
    profile_id: str | None
    logs: list[str]


class CliProgress(StrictModel):
    """更新流的一行。只有最后的 receipt 证明已提交，断流须核验修订。"""

    message: str
    receipt: CliReceipt | None = None
    error_code: str | None = None
    status: int | None = Field(default=None, ge=400, le=599)


class CliSecret(StrictModel):
    """仅供内部传递，永不作为 HTTP schema。只替换一份密文，不保存凭据历史。"""

    cli: CliId
    value: SecretStr = Field(repr=False)
    mode: AuthMode
    expected_revision: int = Field(ge=0)

    def envelope(self, tenant: str, uid: str, operator: int) -> dict[str, str | int]:
        """将厂商、代数、登录身份和连接归属一道加密。"""
        result: dict[str, str | int] = {
            "cli": self.cli.value,
            "tenant": tenant,
            "asset": uid,
            "generation": self.expected_revision + 1,
        }
        if self.mode == AuthMode.DEVICE:
            result["owner"] = operator
        result[self.mode.value] = self.value.get_secret_value()
        return result
