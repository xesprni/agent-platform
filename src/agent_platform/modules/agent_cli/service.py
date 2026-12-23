"""快速接入与升级用例。外部探测不占用业务事务，最终修订与审计依赖 MySQL CAS。"""

from collections.abc import AsyncGenerator
from dataclasses import dataclass, field

from pydantic import TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.agent_cli.runtime import CliRuntime, health_error
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agent_cli.contracts import (
    CliBinding,
    CliCheck,
    CliConnect,
    CliConnection,
    CliHealth,
    CliPage,
    CliPreset,
    CliProgress,
    CliReceipt,
    CliRevision,
    CliState,
    CliToggle,
    CliUpgrade,
    version_key,
)
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    ModelRetryOptions,
    WorkspaceOptions,
)
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.identity.session_service import SessionService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JsonObject


def _connection(row: JsonObject) -> CliConnection:
    binding = CliBinding.model_validate(row["binding"])
    return CliConnection.model_validate(
        {
            **{key: row[key] for key in ("id", "name", "revision", "enabled")},
            "cli": binding.cli,
            "version": binding.release.version,
            "model_id": binding.model_id,
        }
    )


@dataclass(frozen=True, kw_only=True)
class _Saved:
    uid: str
    binding: CliBinding
    key: str = field(repr=False)


class CliService:
    """复用现有模型连接凭据和私有 Agent 草稿。仅允许可信人工连接管理员操作。"""

    def __init__(self, session: AsyncSession, settings: Settings, runtime: CliRuntime) -> None:
        self.session, self.runtime, self.settings = session, runtime, settings
        self.assets = AgentAssetService(session, settings)

    @staticmethod
    def authorize(actor: Actor) -> None:
        """服务身份和仅有读取权限的主体不能调用隔离引擎。"""
        actor.require(Permission.CONNECTION_MANAGE)
        actor.require(Permission.READ)
        if actor.kind != "human":
            raise DomainError("HUMAN_REQUIRED", "仅人工身份可管理 CLI", 403)

    async def _lock_operator(self, actor: Actor) -> Actor:
        """只在即将落库的短事务中锁住当前会话，外部模型调用期间不持锁。"""
        current = await SessionService(self.session, self.settings).lock_current_actor(actor)
        self.authorize(current)
        return current

    async def presets(self, actor: Actor) -> list[CliPreset]:
        """安装探测不发送凭据或模型请求。"""
        self.authorize(actor)
        await self.session.rollback()
        return await self.runtime.presets()

    async def connections(self, actor: Actor, offset: int, limit: int) -> CliPage:
        """租户过滤及分页先于公开字段投影。"""
        self.authorize(actor)
        page = await self.assets.list(AssetKinds.CLI, actor, offset, limit)
        rows = TypeAdapter(list[JsonObject]).validate_python(page["items"])
        return CliPage(
            items=[_connection(row) for row in rows],
            total=TypeAdapter(int).validate_python(page["total"]),
        )

    async def connect(self, command: CliConnect, actor: Actor) -> CliReceipt:
        """先实测连接，再通过 Profile 创建事务一次提交连接、凭据、草稿与审计。"""
        self.authorize(actor)
        actor.require(Permission.EDIT)
        self.runtime.registry.require(command.cli)
        release = self.runtime.deployment.target(command.cli, command.version)
        binding = CliBinding(cli=command.cli, release=release, model_id=command.model_id)
        await self.session.rollback()
        health = await self.runtime.verify(binding, command.api_key.get_secret_value())
        if health.state != CliState.AVAILABLE:
            raise DomainError("CLI_CONNECT_FAILED", health.guidance, 422)
        actor = await self._lock_operator(actor)
        actor.require(Permission.EDIT)
        assets = AgentAssetService(self.session, self.settings, autocommit=False)
        connection = _connection(await assets.create_cli(command, binding, actor))
        defaults = AgentConfig.for_creation()
        config = defaults.model_copy(
            update={
                "model": defaults.model.model_copy(
                    update={
                        "connection_id": connection.id,
                        "model_id": command.model_id,
                        "streaming": False,
                        "request_timeout_seconds": None,
                        "retry": ModelRetryOptions(max_retries=0),
                    }
                ),
                "workspace": WorkspaceOptions(mode="read_only"),
            }
        )
        profile = await AgentProfileService(self.session, self.settings).create(
            CreateAgentCommand(name=command.name, config=config, visibility="private"), actor
        )
        return CliReceipt(
            connection=connection,
            profile_id=str(profile["id"]),
            state=health.state,
            guidance="私有草稿已保存。请在 Agent 编辑页调试后发布。",
            logs=["模型验证通过", "已加密保存凭据并创建草稿"],
        )

    async def _read(
        self, asset_id: str, command: CliRevision, actor: Actor, *, with_key: bool
    ) -> _Saved:
        self.authorize(actor)
        asset = await self.assets.get(asset_id, AssetKinds.CLI, actor)
        self.assets.assert_mutable(asset)
        if not asset.enabled:
            raise DomainError("ASSET_DISABLED", "请先启用 CLI 连接", 409)
        if asset.revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "连接已更改，请刷新并重新检查", 409)
        binding = CliBinding.model_validate((await self.assets.revision(asset)).config["binding"])
        self.runtime.registry.require(binding.cli)
        key = ""
        if with_key:
            secret = await self.assets.credential(
                asset.uid, AssetKinds.CLI, actor, capability=binding.model_id
            )
            key = str(secret.get("api_key") or "")
        saved = _Saved(uid=asset.uid, binding=binding, key=key)
        await self.session.rollback()
        return saved

    async def verify(self, asset_id: str, command: CliRevision, actor: Actor) -> CliHealth:
        """仅对指定修订发送固定测试请求，失败不修改连接。"""
        saved = await self._read(asset_id, command, actor, with_key=True)
        return await self.runtime.verify(saved.binding, saved.key)

    async def check(self, asset_id: str, command: CliRevision, actor: Actor) -> CliCheck:
        """计算版本优先级并检查目标镜像，认证状态仍需显式验证。"""
        saved = await self._read(asset_id, command, actor, with_key=False)
        cli = saved.binding.cli
        latest = self.runtime.deployment.latest(cli)
        try:
            await self.runtime.inspect(self.runtime.registry.require(cli), latest, offline=True)
        except DomainError as error:
            health = health_error(error)
            return CliCheck(
                state=health.state,
                guidance=health.guidance,
                target_version=None,
                update_available=False,
            )
        newer = version_key(latest.version) > version_key(saved.binding.release.version)
        if not newer and latest != saved.binding.release:
            raise DomainError(
                "CLI_RELEASE_MISMATCH", "当前镜像不是已批准目标，不支持降级或同版替换", 409
            )
        return CliCheck(
            state=CliState.INSTALLED,
            guidance="目标版本已核对，等待确认升级" if newer else "已是最新批准版本",
            target_version=latest.version,
            update_available=newer,
        )

    async def upgrade(
        self, asset_id: str, command: CliUpgrade, actor: Actor
    ) -> AsyncGenerator[CliProgress, None]:
        """预检、CAS 提交再复检。进程内防重，跨进程靠行锁拒绝覆盖，不回写历史。"""
        saved = await self._read(asset_id, command, actor, with_key=True)
        target = self.runtime.deployment.target(saved.binding.cli, command.target_version)
        if version_key(target.version) <= version_key(saved.binding.release.version):
            raise DomainError("CLI_UPDATE_INVALID", "没有更高的已批准版本", 409)
        with self.runtime.upgrade_slot(saved.uid):
            candidate = saved.binding.model_copy(update={"release": target})
            yield CliProgress(message=f"正在验证目标版本 {target.version} 和模型回复")
            health = await self.runtime.verify(candidate, saved.key)
            if health.state != CliState.AVAILABLE:
                raise DomainError(
                    "CLI_UPDATE_FAILED", f"更新前验证失败，未提交。{health.guidance}", 422
                )
            yield CliProgress(message="模型验证通过，正在提交新修订")
            try:
                current = await self._lock_operator(actor)
                connection = _connection(await self.assets.revise_cli(asset_id, command, current))
            finally:
                if self.session.in_transaction():
                    await self.session.rollback()
            yield CliProgress(message=f"已提交 r{connection.revision}，正在复检镜像")
            try:
                await self.runtime.inspect(self.runtime.registry.require(candidate.cli), target)
                result = CliHealth(
                    state=CliState.AVAILABLE,
                    guidance="连接已更新。已有 Agent 需保存新修订并发布才会切换。",
                )
            except DomainError as error:
                result = CliHealth(
                    state=health_error(error).state, guidance=f"已提交，复检失败。{error.message}"
                )
            receipt = CliReceipt(
                connection=connection,
                profile_id=None,
                state=result.state,
                guidance=result.guidance,
                logs=[
                    f"目标 {target.version} 模型验证通过",
                    f"连接修订 r{connection.revision} 已提交",
                    "镜像版本复检通过"
                    if result.state == CliState.AVAILABLE
                    else "镜像复检失败，请核对部署",
                ],
            )
            yield CliProgress(message=result.guidance, receipt=receipt)

    async def toggle(self, asset_id: str, command: CliToggle, actor: Actor) -> CliConnection:
        """停用影响引用此连接的所有 Agent，保留原版本与凭据。"""
        self.authorize(actor)
        return _connection(await self.assets.revise_cli(asset_id, command, actor))
