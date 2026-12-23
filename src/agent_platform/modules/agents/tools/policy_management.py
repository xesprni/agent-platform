"""策略生命周期工具的窄适配；业务状态与版本仍由RuleService维护。"""

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.modules.agents.tool_names import PolicyToolNames
from agent_platform.modules.changes.directory import (
    ChangeDirectoryQuery,
    PolicyDirectoryReader,
    PolicyVersionDirectoryQuery,
)
from agent_platform.modules.changes.models import ConfigurationStorage
from agent_platform.modules.changes.schemas import (
    CreatePolicyCommand,
    DeletePolicyCommand,
    RollbackCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import MetricsRecorder
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class PolicyTargetInput(StrictModel):
    """策略标识可从可信会话补全，不能由模型指定租户。"""

    policy_id: str = Field(default="", max_length=36)


class CreatePolicyInput(CreatePolicyCommand, StrictModel):
    """创建策略元对象不发布，范围由固定Profile明确授予。"""


class ListPolicyVersionsInput(PolicyTargetInput):
    """只返回有界固定版本目录，版本正文仍使用rules.get。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=100)


class ListPolicyDraftsInput(StrictModel):
    """目录可进一步限定策略/候选，可信会话只会收紧范围。"""

    policy_id: str | None = Field(default=None, min_length=1, max_length=36)
    change_id: str | None = Field(default=None, min_length=1, max_length=36)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=100)


class RollbackPolicyInput(PolicyTargetInput):
    """回退仅切换已审核版本；幂等键由可信调用标识派生。"""

    target_version: int = Field(ge=1)
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=2000)


class DeletePolicyInput(PolicyTargetInput, DeletePolicyCommand):
    """显式确认所见生效指针，null仅表示尚未发布，不伪造revision。"""


POLICY_MANAGEMENT_SCHEMAS: dict[str, type[BaseModel]] = {
    PolicyToolNames.CREATE: CreatePolicyInput,
    PolicyToolNames.VERSIONS: ListPolicyVersionsInput,
    PolicyToolNames.DRAFTS: ListPolicyDraftsInput,
    PolicyToolNames.ROLLBACK: RollbackPolicyInput,
    PolicyToolNames.DELETE: DeletePolicyInput,
}

POLICY_MANAGEMENT_DESCRIPTIONS: dict[str, str] = {
    PolicyToolNames.CREATE: "在明确租户维护范围创建未发布策略；随后显式创建候选，不自动切换会话",
    PolicyToolNames.VERSIONS: "分页读取授权策略不可变版本摘要；正文使用rules.get的version参数",
    PolicyToolNames.DRAFTS: "分页发现授权范围内当前格式候选及修订，不读取全部候选正文",
    PolicyToolNames.ROLLBACK: "经确认回退已人工审核历史版本，需当前生效版本CAS及原因，不产生新规则正文",
    PolicyToolNames.DELETE: "经确认软删除授权策略，显式确认生效指针及原因，保留历史证据",
}

POLICY_MANAGEMENT_PERMISSIONS: dict[str, Permission] = {
    PolicyToolNames.CREATE: Permission.EDIT,
    PolicyToolNames.VERSIONS: Permission.READ,
    PolicyToolNames.DRAFTS: Permission.READ,
    PolicyToolNames.ROLLBACK: Permission.PUBLISH,
    PolicyToolNames.DELETE: Permission.EDIT,
}


class PolicyManagementAdapter:
    """仅封装生命周期调用与公开投影，不负责可信身份或事务提交。"""

    def __init__(self, settings: Settings, *, metrics: MetricsRecorder | None = None) -> None:
        self.settings, self.metrics = settings, metrics

    async def execute(
        self, session: AsyncSession, arguments: BaseModel, actor: Actor,
        *, config: AgentConfig | ToolConfiguration, idempotency_key: str,
    ) -> JsonObject:
        """调用方已持fence并校验Profile，服务使用调用方事务与原子回执。"""
        rules = RuleService(session, self.settings, autocommit=False, metrics=self.metrics)
        if isinstance(arguments, CreatePolicyInput):
            row = await rules.create_policy(CreatePolicyCommand.model_validate(arguments.model_dump()), actor)
            return {"id": row.uid, "name": row.name, "scenario": row.scenario,
                    "description": row.description, "active_version": row.active_version,
                    "check_requirements": row.check_requirements}
        if isinstance(arguments, ListPolicyVersionsInput):
            versions = await PolicyDirectoryReader(session).versions(
                PolicyVersionDirectoryQuery.model_validate(arguments.model_dump()), actor
            )
            return JSON_OBJECT_ADAPTER.validate_python(versions.model_dump(mode="json"))
        if isinstance(arguments, ListPolicyDraftsInput):
            drafts = await PolicyDirectoryReader(session).drafts(
                ChangeDirectoryQuery.model_validate(arguments.model_dump()), actor,
                selected_policy_ids=None if config.permissions.policy_scope == "tenant" else frozenset(config.permissions.policy_ids),
            )
            return JSON_OBJECT_ADAPTER.validate_python(drafts.model_dump(mode="json"))
        if isinstance(arguments, RollbackPolicyInput):
            publication = await rules.rollback(
                arguments.policy_id,
                RollbackCommand(idempotency_key=idempotency_key, target_version=arguments.target_version,
                                expected_version=arguments.expected_version, reason=arguments.reason), actor,
            )
            projected = await rules.project_publication(publication)
            return {"id": projected.id, "policy_id": projected.policy_id,
                    "version": publication.version, "content_digest": publication.content_digest,
                    "storage": ConfigurationStorage.MYSQL}
        if isinstance(arguments, DeletePolicyInput):
            row = await rules.delete_policy(arguments.policy_id, DeletePolicyCommand(
                expected_active_version=arguments.expected_active_version, reason=arguments.reason
            ), actor)
            return {"id": row.uid, "name": row.name, "active_version": row.active_version,
                    "deleted": row.deleted_at is not None}
        raise DomainError("TOOL_NOT_ALLOWED", "策略生命周期工具未实现", 403)
