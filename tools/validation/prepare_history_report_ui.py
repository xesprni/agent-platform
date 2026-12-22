"""本机默认租户报告验收夹具：真实服务/DeepAgents/Saver，只有模型推理用有限脚本。

只读复用指定bootstrap身份，严格限制127.0.0.1:13306，不创建或扩权身份。
prepare生成两个真实候选、源模拟、私有Agent四工具链，完成后停用本地占位模型，
暂保留Profile供浏览器读取；cleanup仅停用清单资源并保留审计与报告。
脚本模型显式复用tests/integration，导入不会执行测试fixture。
"""

import argparse
import asyncio
import importlib
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Final, Literal
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field, TypeAdapter
from sqlalchemy import or_, select
from sqlalchemy.engine import make_url

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.models import load_models
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.management import AgentManagementService
from agent_platform.modules.agents.management_schemas import SetAgentEnabledCommand
from agent_platform.modules.agents.models import (
    AgentAsset,
    AgentProfile,
    AgentRun,
    AgentToolReceipt,
)
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    CreateAgentCommand,
    CreateThreadCommand,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    SendMessageCommand,
    UpdateModelConnectionCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.changes.schemas import CreateChangeCommand, CreatePolicyCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.history.contracts import HistoryTrace
from agent_platform.modules.history.report_contracts import HistoryReportDocument
from agent_platform.modules.history.reports import HistoryReportService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.json import digest


class FixtureLimits:
    """已授权目标固定，不能从命令行扩大目标或身份。"""

    ROOT: Final = Path(__file__).resolve().parents[2]
    MANIFEST: Final = ROOT / "artifacts/platform-completion/history-report-ui-fixture.json"
    ACTOR_ID: Final = "24fee277-c6b7-436e-9a9d-22bf3cc3ddd6"
    PREFIX: Final = "本机报告验收"
    MODEL_URL: Final = "http://127.0.0.1:9/v1"
    MODEL_NAME: Final = "scripted-history"
    WORKER_TIMEOUT_SECONDS: Final = 90
    CONTEXT_TOKEN_BUDGET: Final = 128000
    EXECUTION_TOKEN_BUDGET: Final = 200000
    MAX_FIXTURE_RUNS: Final = 100
    TOOLS: Final = ["history.list", "history.trace", "history.replay", "history.report"]


class FixtureManifest(BaseModel):
    """每个服务写入后记录ID，部分失败仍可精确清理，不保存凭据。"""

    nonce: str = Field(pattern=r"^[a-f0-9]{12}$")
    state: Literal["preparing", "prepared", "failed", "cleaned"] = "preparing"
    actor_id: Literal["24fee277-c6b7-436e-9a9d-22bf3cc3ddd6"] = FixtureLimits.ACTOR_ID
    tenant_id: Literal["default"] = "default"
    actor_permissions_digest: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    policy_id: str | None = None
    baseline_candidate_id: str | None = None
    candidate_id: str | None = None
    candidate_digest: str | None = None
    source_run_id: str | None = None
    model_id: str | None = None
    profile_id: str | None = None
    thread_id: str | None = None
    parent_run_id: str | None = None
    replay_run_id: str | None = None
    report_id: str | None = None
    report_digest: str | None = None
    run_statuses: dict[str, str] = Field(default_factory=dict)
    tool_call_ids: list[str] = Field(default_factory=list)
    model_calls: int | None = None
    tool_calls: int | None = None
    writer_stopped: bool | None = None
    model_enabled: bool | None = None
    profile_enabled: bool | None = None
    report_url: str | None = None
    error_type: str | None = None

    @property
    def resource_name(self) -> str:
        """精确名称供清理验证，避免清单ID被替换后触及其他资源。"""
        return f"{FixtureLimits.PREFIX} {self.nonce}"

    def save(self) -> None:
        """同目录替换清单，避免正常异常留下半份JSON。"""
        FixtureLimits.MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        temporary = FixtureLimits.MANIFEST.with_suffix(".tmp")
        temporary.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        temporary.replace(FixtureLimits.MANIFEST)


def fixture_module(name: str) -> ModuleType:
    """只从仓库固定测试目录复用已验证模型/图，模块名称由代码给定。"""
    directory = str(FixtureLimits.ROOT / "tests/integration")
    if directory not in sys.path:
        sys.path.insert(0, directory)
    return importlib.import_module(name)


def synthetic_bundle(score: int) -> JsonObject:
    """复用最小ZEN常量派生图，没有外部数据操作或连接。"""
    return TypeAdapter(JsonObject).validate_python(fixture_module("test_core").bundle(score))


def scripted_model(selection: JsonObject, manifest: FixtureManifest) -> BaseChatModel:
    """已测试的五轮有限脚本从list发现未知source ID，不自行填写统计。"""
    model = fixture_module("test_agent_history_chain").HistoryChainModel(
        selection=selection,
        candidate_id=manifest.candidate_id,
        candidate_digest=manifest.candidate_digest,
    )
    if not isinstance(model, BaseChatModel):
        raise RuntimeError("脚本模型类型不符合真实Worker契约")
    return model


class HistoryReportFixture:
    """仅编排正式应用服务，资源和报告不由工具直接写ORM构造。"""

    def __init__(
        self, database: Database, settings: Settings, actor: Actor, manifest: FixtureManifest
    ) -> None:
        self.database, self.settings, self.actor, self.manifest = (
            database,
            settings,
            actor,
            manifest,
        )

    async def prepare(self) -> None:
        """创建真实两个候选和源模拟，随后调用真实AgentWorker完成四工具链。"""
        async with self.database.sessions() as session:
            rules = RuleService(session, self.settings)
            policy = await rules.create_policy(
                CreatePolicyCommand(
                    name=self.manifest.resource_name, scenario=f"history-ui-{self.manifest.nonce}"
                ),
                self.actor,
            )
            self.manifest.policy_id = policy.id
            self.manifest.save()
            baseline = await rules.create(
                policy.id, CreateChangeCommand(bundle=synthetic_bundle(1)), self.actor
            )
            self.manifest.baseline_candidate_id = baseline.id
            self.manifest.save()
            target = SimulationTarget(
                id=baseline.id,
                policy_id=policy.id,
                revision=baseline.revision,
                bundle=baseline.bundle,
            )
            candidate = await rules.create(
                policy.id, CreateChangeCommand(bundle=synthetic_bundle(2)), self.actor
            )
            self.manifest.candidate_id, self.manifest.candidate_digest = (
                candidate.id,
                candidate.content_digest,
            )
            self.manifest.save()
        result = await SimulationService(self.database, self.settings, PolicyRunner()).evaluate(
            target, {}, self.actor
        )
        self.manifest.source_run_id = str(result["run_id"])
        self.manifest.save()
        if result.get("result") != {"score": 1}:
            raise RuntimeError("源模拟未取得预期的真实ZEN结果")
        async with self.database.sessions() as session:
            model = await AgentAssetService(session, self.settings).create_model(
                ModelConnectionCommand(
                    name=self.manifest.resource_name,
                    base_url=FixtureLimits.MODEL_URL,
                    model_ids=[FixtureLimits.MODEL_NAME],
                    credential=ModelCredential(api_key="synthetic-local-placeholder-not-a-key"),
                ),
                self.actor,
            )
            self.manifest.model_id = str(model["id"])
            self.manifest.save()
            command = CreateAgentCommand(
                name=self.manifest.resource_name,
                visibility="private",
                description="本机合成报告界面验收；真实工具链，模型使用有限脚本替身。",
            )
            command.config.model = RequestModelSelection(
                connection_id=self.manifest.model_id,
                model_id=FixtureLimits.MODEL_NAME,
                streaming=False,
            )
            command.config.tools.builtin = list(FixtureLimits.TOOLS)
            command.config.permissions.policy_ids = [policy.id]
            command.config.memory.context_token_budget = FixtureLimits.CONTEXT_TOKEN_BUDGET
            command.config.execution.max_tokens = FixtureLimits.EXECUTION_TOKEN_BUDGET
            profiles = AgentProfileService(session, self.settings)
            profile = await profiles.create(command, self.actor)
            self.manifest.profile_id = str(profile["id"])
            self.manifest.save()
            await profiles.publish(self.manifest.profile_id, 1, self.actor)
        await self._execute_worker()
        await self.disable_model()
        await self.verify()
        self.manifest.state = "prepared"
        self.manifest.save()

    async def _execute_worker(self) -> None:
        """先打开Saver再接受运行，只有显式model_override可执行此占位模型。"""
        runtime = Runtime(self.database, self.settings)
        persistence = await AgentPersistenceFactory(
            PersistenceOptions(database_url=self.settings.database_url)
        ).open()
        try:
            now = datetime.now(UTC)
            selection: JsonObject = {
                "policy_id": self.manifest.policy_id,
                "kind": "SIMULATION",
                "window": {
                    "start": (now - timedelta(days=1)).isoformat(),
                    "end": (now + timedelta(days=1)).isoformat(),
                },
            }
            conversations = ConversationService(self.database, self.settings)
            if not self.manifest.profile_id:
                raise RuntimeError("缺少真实Profile")
            thread = await conversations.create(
                CreateThreadCommand(
                    profile_id=self.manifest.profile_id, title=self.manifest.resource_name
                ),
                self.actor,
            )
            self.manifest.thread_id = str(thread["id"])
            self.manifest.save()
            accepted = await conversations.send(
                self.manifest.thread_id,
                SendMessageCommand(
                    content="查询本机合成样本，检查固定候选并生成确定性报告。",
                    idempotency_key=new_id(),
                ),
                self.actor,
            )
            self.manifest.parent_run_id = str(accepted["id"])
            self.manifest.save()
            async with asyncio.timeout(FixtureLimits.WORKER_TIMEOUT_SECONDS):
                await AgentWorker(
                    self.database,
                    self.settings,
                    runtime,
                    persistence,
                    model_override=scripted_model(selection, self.manifest),
                ).execute(self.manifest.parent_run_id)
            async with self.database.sessions() as session:
                receipts = (
                    await session.scalars(
                        select(AgentToolReceipt)
                        .where(
                            AgentToolReceipt.run_id == self.manifest.parent_run_id,
                            AgentToolReceipt.tenant_id == self.actor.tenant_id,
                        )
                        .limit(len(FixtureLimits.TOOLS) + 1)
                    )
                ).all()
                calls = {item.tool_call_id: item.result for item in receipts}
                self.manifest.tool_call_ids = sorted(calls)
                if set(calls) != {"list", "trace", "replay", "report"}:
                    raise RuntimeError("未获得完整四工具回执")
                report = HistoryReportDocument.model_validate(calls["report"])
                if (
                    HistoryTrace.model_validate(calls["trace"]).sample.run_id
                    != self.manifest.source_run_id
                ):
                    raise RuntimeError("工具发现的源样本与真实模拟不一致")
                self.manifest.replay_run_id = str(calls["replay"]["run_id"])
                self.manifest.report_id, self.manifest.report_digest = (
                    report.id,
                    report.report_digest,
                )
                self.manifest.report_url = f"/history/reports/{report.id}"
                extension = await session.get(AgentRun, self.manifest.parent_run_id)
                if extension is None:
                    raise RuntimeError("缺少真实AgentRun扩展")
                self.manifest.model_calls, self.manifest.tool_calls = (
                    extension.model_calls,
                    extension.tool_calls,
                )
                self.manifest.writer_stopped = extension.writer_stopped
                if (
                    extension.model_calls != 5
                    or extension.tool_calls != 4
                    or not extension.writer_stopped
                ):
                    raise RuntimeError("脚本调用次数或停写状态不符")
                self.manifest.save()
        finally:
            await runtime.close()
            await persistence.close()

    async def disable_model(self) -> None:
        """仅停用本清单本地占位模型，防止浏览器误启动真实模型请求。"""
        if not self.manifest.model_id:
            return
        async with self.database.sessions() as session:
            row = await session.get(AgentAsset, self.manifest.model_id)
            if (
                row is None
                or row.tenant_id != self.actor.tenant_id
                or row.name != self.manifest.resource_name
                or row.kind != AssetKinds.MODEL
            ):
                raise RuntimeError("模型清单归属不匹配")
            if row.enabled:
                await AgentAssetService(session, self.settings).update_model(
                    row.id,
                    UpdateModelConnectionCommand(expected_revision=row.revision, enabled=False),
                    self.actor,
                )
            self.manifest.model_enabled = False
            self.manifest.save()

    async def _owned_runs(self) -> list[tuple[str, str]]:
        """清理只匹配自建策略/Profile，覆盖异常发生在回执落盘之前的子回放。"""
        if not self.manifest.policy_id:
            return []
        async with self.database.sessions() as session:
            policy = await session.get(Policy, self.manifest.policy_id)
            if (
                policy is None
                or policy.tenant_id != self.actor.tenant_id
                or policy.name != self.manifest.resource_name
            ):
                raise RuntimeError("策略清单归属不匹配")
            scope = Run.policy_id == self.manifest.policy_id
            if self.manifest.profile_id:
                scope = or_(scope, Run.bundle["profile_id"].as_string() == self.manifest.profile_id)
            rows = (
                await session.execute(
                    select(Run.id, Run.status)
                    .where(
                        Run.tenant_id == self.actor.tenant_id,
                        Run.actor_id == self.actor.id,
                        scope,
                    )
                    .limit(FixtureLimits.MAX_FIXTURE_RUNS + 1)
                )
            ).all()
            if len(rows) > FixtureLimits.MAX_FIXTURE_RUNS:
                raise RuntimeError("夹具运行数量异常，拒绝无界清理")
            return [(row.id, row.status) for row in rows]

    async def stop_pending(self) -> None:
        """异常或cleanup通过正式取消接口终止本夹具所有非终态运行。"""
        for run_id, status in await self._owned_runs():
            if status not in TERMINAL_STATUSES:
                if run_id == self.manifest.parent_run_id:
                    await ConversationService(self.database, self.settings).cancel(
                        run_id, self.actor
                    )
                else:
                    await RunService(self.database, self.settings).cancel(run_id, self.actor)
        self.manifest.run_statuses = dict(await self._owned_runs())
        self.manifest.save()
        if any(value not in TERMINAL_STATUSES for value in self.manifest.run_statuses.values()):
            raise RuntimeError("仍有非终态夹具运行，请按清单继续清理")

    async def verify(self) -> None:
        """核对真实终态、父归属和停用模型后仍能按当前身份读取报告。"""
        self.manifest.run_statuses = dict(await self._owned_runs())
        if not self.manifest.report_id or not self.manifest.parent_run_id:
            raise RuntimeError("清单缺少报告或父运行")
        if len(self.manifest.run_statuses) != 3 or any(
            value != "SUCCEEDED" for value in self.manifest.run_statuses.values()
        ):
            raise RuntimeError("源、父Agent和回放必须恰好三条成功终态")
        document = await HistoryReportService(self.database).read(
            self.manifest.report_id, self.actor
        )
        if (
            document.report_digest != self.manifest.report_digest
            or document.statistics.sample_count != 1
            or document.statistics.result_change.numerator != 1
        ):
            raise RuntimeError("读取的不可变报告事实不匹配")
        async with self.database.sessions() as session:
            profile = await session.get(AgentProfile, self.manifest.profile_id)
            if (
                profile is None
                or profile.owner_id != self.actor.id
                or profile.name != self.manifest.resource_name
                or profile.visibility != "private"
            ):
                raise RuntimeError("私有Profile归属不匹配")
            self.manifest.profile_enabled = profile.enabled
            identity = await session.get(Identity, self.actor.id)
            if (
                identity is None
                or digest(sorted(identity.permissions)) != self.manifest.actor_permissions_digest
            ):
                raise RuntimeError("当前身份权限与开始时不同；脚本不会恢复或修改身份")
        self.manifest.save()

    async def cleanup(self) -> None:
        """浏览器验收后停用仅自建资源，保留策略、候选、运行和报告审计。"""
        await self.stop_pending()
        await self.disable_model()
        if self.manifest.profile_id:
            async with self.database.sessions() as session:
                row = await session.get(AgentProfile, self.manifest.profile_id)
                if (
                    row is None
                    or row.tenant_id != self.actor.tenant_id
                    or row.owner_id != self.actor.id
                    or row.name != self.manifest.resource_name
                ):
                    raise RuntimeError("Profile清单归属不匹配")
                await AgentManagementService(session, self.settings).set_enabled(
                    row.id,
                    SetAgentEnabledCommand(
                        expected_revision=row.revision,
                        enabled=False,
                        reason="本机合成报告界面验收结束",
                    ),
                    self.actor,
                )
                self.manifest.profile_enabled = False
        self.manifest.state = "cleaned"
        self.manifest.save()


async def execute(mode: str) -> None:
    """prepare/verify/cleanup均拒绝非本机数据库和其他身份；不输出凭据。"""
    settings = Settings()
    url = make_url(settings.database_url)
    if (
        url.drivername != "mysql+asyncmy"
        or url.host != "127.0.0.1"
        or url.port != 13306
        or url.query
    ):
        raise RuntimeError("此夹具仅允许127.0.0.1:13306的mysql+asyncmy")
    load_models()
    database = Database(settings)
    try:
        async with database.sessions() as session:
            identity = await session.get(Identity, FixtureLimits.ACTOR_ID)
            if (
                identity is None
                or not identity.enabled
                or identity.tenant_id != "default"
                or identity.kind != "human"
                or identity.username != settings.bootstrap_username
            ):
                raise RuntimeError("指定既有bootstrap身份不可用")
            actor = IdentityService.actor(identity)
            for permission in (
                Permission.READ,
                Permission.EDIT,
                Permission.EXECUTE,
                Permission.DATA_READ,
                Permission.PUBLISH,
                Permission.CONNECTION_MANAGE,
            ):
                actor.require(permission)
        existing = FixtureLimits.MANIFEST.exists()
        manifest = (
            FixtureManifest.model_validate_json(FixtureLimits.MANIFEST.read_text(encoding="utf-8"))
            if existing
            else FixtureManifest(
                nonce=uuid4().hex[:12], actor_permissions_digest=digest(sorted(actor.permissions))
            )
        )
        fixture = HistoryReportFixture(database, settings, actor, manifest)
        if mode == "prepare":
            if existing:
                if manifest.state != "prepared":
                    raise RuntimeError("已有非prepared清单，请先cleanup并人工归档，禁止覆盖证据")
                await fixture.verify()
            else:
                manifest.save()
                try:
                    await fixture.prepare()
                except BaseException as error:
                    manifest.state, manifest.error_type = "failed", type(error).__name__
                    manifest.save()
                    await fixture.stop_pending()
                    await fixture.disable_model()
                    raise
        elif not existing:
            raise RuntimeError("没有夹具清单")
        elif mode == "cleanup":
            await fixture.cleanup()
        else:
            await fixture.verify()
        print(manifest.model_dump_json(indent=2))
    finally:
        await database.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["prepare", "verify", "cleanup"])
    asyncio.run(execute(parser.parse_args().mode))
