"""候选内规则集、数据操作与图绑定的应用服务；复用原保存事务和状态机。"""

from __future__ import annotations

from collections.abc import Callable
from typing import assert_never

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.changes.component_document import (
    CandidateComponentError,
    CandidateDocument,
)
from agent_platform.modules.changes.component_references import component_references
from agent_platform.modules.changes.component_schemas import (
    AddEdgeAction,
    BindConnectionAction,
    CandidateComponentCommand,
    CandidateComponentPage,
    CandidateComponentPageQuery,
    CandidateMutationResult,
    ClearFallbackAction,
    ComponentReference,
    ComponentSummary,
    DeleteOperationCommand,
    DeleteRuleSetCommand,
    DraftPatchAction,
    OperationQuery,
    OperationValidationIssue,
    OperationValidationResult,
    OperationView,
    PatchCandidateCommand,
    RemoveEdgeAction,
    RemoveKafkaInputAction,
    RemoveListBindingAction,
    RemoveLlmBindingAction,
    RemoveNodeAction,
    RuleSetQuery,
    RuleSetView,
    SetControlFlowVersionAction,
    SetFallbackAction,
    SetInputSchemaAction,
    SetOutputSchemaAction,
    UnbindConnectionAction,
    UpsertKafkaInputAction,
    UpsertListBindingAction,
    UpsertLlmBindingAction,
    UpsertNodeAction,
    UpsertOperationCommand,
    UpsertRuleSetCommand,
)
from agent_platform.modules.changes.models import Change
from agent_platform.modules.changes.schemas import SaveChangeCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.service import ConnectionService, ConnectionSnapshotKey
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.lists.service import ListService
from agent_platform.modules.policies.compiler import validate_schema
from agent_platform.modules.policies.contract_version import require_current_policy
from agent_platform.modules.policies.data_operation_validation import validate_data_operation
from agent_platform.modules.policies.feature_validation import validate_operation_features
from agent_platform.modules.policies.schemas import ConnectionSnapshot, DataOperation, JsonObject
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.input_validation import InputValidation
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class CandidateComponentService:
    """只编排局部维护；Agent范围由入口校验，身份及tenant始终由actor提供。

    autocommit=False参与Gateway已有事务，副作用、审计和工具回执由调用者
    一次提交。方法内部不访问外部来源，也不创建模拟或发布事实。
    """

    def __init__(
        self, session: AsyncSession, settings: Settings, *, autocommit: bool = False
    ) -> None:
        self.session = session
        self.settings = settings
        self.rules = RuleService(session, settings, autocommit=autocommit)

    async def _read(self, change_id: str, actor: Actor) -> tuple[Change, JsonObject]:
        change = await self.rules.get(change_id, actor)
        await self.rules.get_policy_by_id(change.policy_id, actor)
        require_current_policy(change.bundle)
        return change, JSON_OBJECT_ADAPTER.validate_python(change.bundle)

    async def _begin(
        self, command: CandidateComponentCommand, actor: Actor
    ) -> tuple[Change, CandidateDocument]:
        actor.require(Permission.EDIT)
        InputValidation.check_size(command.model_dump(mode="json"), self.settings.payload_max_bytes)
        change = await self.rules.get(command.change_id, actor, lock=True)
        self.rules.assert_revision(change, command.expected_revision)
        require_current_policy(change.bundle)
        return change, CandidateDocument(JSON_OBJECT_ADAPTER.validate_python(change.bundle))

    async def _save(
        self,
        command: CandidateComponentCommand,
        document: CandidateDocument,
        changed: list[str],
        actor: Actor,
    ) -> CandidateMutationResult:
        document.require_no_new_dangling()
        change = await self.rules.save(
            command.change_id,
            SaveChangeCommand(expected_revision=command.expected_revision, bundle=document.bundle),
            actor,
        )
        return CandidateMutationResult(
            id=change.uid,
            policy_id=(await self.rules.get_policy_by_id(change.policy_id, actor)).uid,
            revision=change.revision,
            content_digest=change.content_digest,
            status=change.status,
            changed=changed,
        )

    @staticmethod
    def _mapping(bundle: JsonObject, name: str) -> JsonObject:
        value = bundle.get(name, {})
        if not isinstance(value, dict):
            raise InputRejectedError(CandidateComponentError.INVALID, f"候选字段 {name} 必须为对象")
        return value

    @classmethod
    def _object(cls, bundle: JsonObject, container: str, reference: str) -> JsonObject:
        values = cls._mapping(bundle, container)
        if reference not in values:
            raise InputRejectedError(
                CandidateComponentError.NOT_FOUND, f"候选组件 {reference} 不存在", 404
            )
        value = values[reference]
        if not isinstance(value, dict):
            raise InputRejectedError(
                CandidateComponentError.INVALID, f"候选组件 {reference} 必须为对象"
            )
        return value

    @staticmethod
    def _references(bundle: JsonObject, kind: str, reference: str) -> list[ComponentReference]:
        return [
            item
            for item in component_references(bundle)
            if item.kind == kind and item.reference == reference
        ]

    async def _list(
        self, query: CandidateComponentPageQuery, actor: Actor, *, container: str, kind: str
    ) -> CandidateComponentPage:
        change, bundle = await self._read(query.change_id, actor)
        values = self._mapping(bundle, container)
        grouped: dict[str, list[ComponentReference]] = {}
        for reference in component_references(bundle):
            if reference.kind == kind:
                grouped.setdefault(reference.reference, []).append(reference)
        names = sorted(values)[query.offset : query.offset + query.limit]
        result = CandidateComponentPage(
            change_id=change.uid,
            revision=change.revision,
            total=len(values),
            items=[
                ComponentSummary(
                    name=name, content_digest=digest(values[name]), references=grouped.get(name, [])
                )
                for name in names
            ],
        )
        check_size(result.model_dump(mode="json"), self.settings.payload_max_bytes)
        return result

    async def list_rulesets(
        self, query: CandidateComponentPageQuery, actor: Actor
    ) -> CandidateComponentPage:
        """分页规则集摘要，不返回其他组件原文。"""
        return await self._list(query, actor, container="rules", kind="ruleset")

    async def get_ruleset(self, query: RuleSetQuery, actor: Actor) -> RuleSetView:
        """读取指定JDM及图/嵌套规则消费者，不执行内容。"""
        change, bundle = await self._read(query.change_id, actor)
        return RuleSetView(
            change_id=change.uid,
            revision=change.revision,
            rule_ref=query.rule_ref,
            content=self._object(bundle, "rules", query.rule_ref),
            references=self._references(bundle, "ruleset", query.rule_ref),
        )

    async def upsert_ruleset(
        self, command: UpsertRuleSetCommand, actor: Actor
    ) -> CandidateMutationResult:
        """CAS保存一份JDM，完整ZEN检查仍由rules.check执行。"""
        _, document = await self._begin(command, actor)
        document.mapping("rules")[command.rule_ref] = command.content
        return await self._save(command, document, [f"rules.{command.rule_ref}"], actor)

    async def delete_ruleset(
        self, command: DeleteRuleSetCommand, actor: Actor
    ) -> CandidateMutationResult:
        """删除仍被图或其他JDM引用的规则集时拒绝；自身被移除的引用不算消费者。"""
        _, document = await self._begin(command, actor)
        document.remove("rules", command.rule_ref)
        references = self._references(document.bundle, "ruleset", command.rule_ref)
        if references:
            document.reject_references(references)
        return await self._save(command, document, [f"rules.{command.rule_ref}"], actor)

    async def list_operations(
        self, query: CandidateComponentPageQuery, actor: Actor
    ) -> CandidateComponentPage:
        """分页固定候选内操作摘要，不采集实际数据。"""
        return await self._list(query, actor, container="operations", kind="operation")

    async def get_operation(self, query: OperationQuery, actor: Actor) -> OperationView:
        """读取操作原文，连接只投影id/revision/kind，避免扩散无效草稿中的未知字段。"""
        change, bundle = await self._read(query.change_id, actor)
        operation = self._object(bundle, "operations", query.operation_ref)
        connection_ref = operation.get("connection_ref")
        raw_connection = (
            self._mapping(bundle, "connections").get(connection_ref)
            if isinstance(connection_ref, str)
            else None
        )
        connection = (
            {
                key: raw_connection[key]
                for key in ("id", "revision", "kind")
                if key in raw_connection
            }
            if isinstance(raw_connection, dict)
            else None
        )
        return OperationView(
            change_id=change.uid,
            revision=change.revision,
            operation_ref=query.operation_ref,
            operation=operation,
            connection=connection,
            references=self._references(bundle, "operation", query.operation_ref),
        )

    async def upsert_operation(
        self, command: UpsertOperationCommand, actor: Actor
    ) -> CandidateMutationResult:
        """保存明确操作定义，引用的连接必须是当前可用的权威固定快照。"""
        _, document = await self._begin(command, actor)
        raw_connection = self._object(
            document.bundle, "connections", command.operation.connection_ref
        )
        await ConnectionService(self.session, self.settings).validate_snapshot(
            raw_connection, actor
        )
        document.mapping("operations")[command.operation_ref] = command.operation.model_dump(
            mode="json"
        )
        return await self._save(command, document, [f"operations.{command.operation_ref}"], actor)

    async def delete_operation(
        self, command: DeleteOperationCommand, actor: Actor
    ) -> CandidateMutationResult:
        """仍被数据节点引用的操作不得删除，不静默级联图。"""
        _, document = await self._begin(command, actor)
        document.remove("operations", command.operation_ref)
        references = self._references(document.bundle, "operation", command.operation_ref)
        if references:
            document.reject_references(references)
        return await self._save(command, document, [f"operations.{command.operation_ref}"], actor)

    async def validate_operation(
        self, query: OperationQuery, actor: Actor
    ) -> OperationValidationResult:
        """零源端I/O的静态校验；不查询当前秘密，不生成运行或质量证据。"""
        change, bundle = await self._read(query.change_id, actor)
        raw_operation = self._object(bundle, "operations", query.operation_ref)
        issues: list[OperationValidationIssue] = []
        try:
            operation = DataOperation.model_validate(raw_operation)
            connection = ConnectionSnapshot.model_validate(
                self._object(bundle, "connections", operation.connection_ref)
            )
        except ValidationError as error:
            issues.extend(
                OperationValidationIssue(
                    code="INVALID_OPERATION_SCHEMA",
                    message="操作或固定连接字段不符合定义",
                    path=".".join(str(part) for part in issue["loc"]),
                )
                for issue in error.errors(include_input=False)
            )
        except DomainError as error:
            issues.append(
                OperationValidationIssue(
                    code=error.code,
                    message=error.message,
                    path=f"operations.{query.operation_ref}.connection_ref",
                )
            )
        else:
            validators: tuple[Callable[[DataOperation, ConnectionSnapshot], None], ...] = (
                validate_data_operation,
                validate_operation_features,
            )
            for validator in validators:
                try:
                    validator(operation, connection)
                except DomainError as error:
                    if not any(item.code == error.code for item in issues):
                        issues.append(
                            OperationValidationIssue(
                                code=error.code,
                                message=error.message,
                                path=f"operations.{query.operation_ref}",
                            )
                        )
        return OperationValidationResult(
            change_id=change.uid,
            revision=change.revision,
            operation_ref=query.operation_ref,
            status="INVALID" if issues else "VALID",
            issues=issues,
        )

    async def patch(self, command: PatchCandidateCommand, actor: Actor) -> CandidateMutationResult:
        """按具名动作修改图/schema/绑定，一次保存；失败不改变ORM正文。"""
        _, document = await self._begin(command, actor)
        connections = await self._resolve_dependencies(command.actions, actor)
        for action in command.actions:
            self._apply_action(document, action, connections)
        return await self._save(
            command, document, [action.action for action in command.actions], actor
        )

    async def _resolve_dependencies(
        self, actions: list[DraftPatchAction], actor: Actor
    ) -> dict[ConnectionSnapshotKey, ConnectionSnapshot]:
        """连接和名单各一次批量读取，动作循环中不执行数据库查询。"""
        keys = tuple(
            dict.fromkeys(
                ConnectionSnapshotKey(connection_id=action.connection_id, revision=action.revision)
                for action in actions
                if isinstance(action, BindConnectionAction)
            )
        )
        snapshots = await ConnectionService(self.session, self.settings).snapshots(keys, actor)
        bindings = tuple(
            action.binding for action in actions if isinstance(action, UpsertListBindingAction)
        )
        await ListService(self.session, autocommit=False).validate_bindings(bindings, actor)
        return dict(zip(keys, snapshots, strict=True))

    @staticmethod
    def _apply_action(
        document: CandidateDocument,
        action: DraftPatchAction,
        connections: dict[ConnectionSnapshotKey, ConnectionSnapshot],
    ) -> None:
        """动作只改变明确字段，固定依赖已在循环前批量确认。"""
        if isinstance(action, (SetInputSchemaAction, SetOutputSchemaAction)):
            try:
                validate_schema(action.value)
            except DomainError as error:
                # 仅包围纯JSON Schema校验；依赖解析、CAS和持久化错误不能映射。
                raise InputRejectedError(error.code, error.message, error.status_code) from error
            document.bundle[
                "input_schema" if isinstance(action, SetInputSchemaAction) else "output_schema"
            ] = action.value
        elif isinstance(action, SetFallbackAction):
            document.bundle["fallback"] = action.value.model_dump(mode="json")
        elif isinstance(action, ClearFallbackAction):
            document.bundle.pop("fallback", None)
        elif isinstance(action, (UpsertKafkaInputAction, RemoveKafkaInputAction)):
            from agent_platform.modules.policies.kafka_input_contracts import KafkaInputs

            raw = document.bundle.get("kafka_inputs")
            entries = KafkaInputs.model_validate(raw).entries if raw is not None else []
            identifier = (
                action.mapping.trigger_id
                if isinstance(action, UpsertKafkaInputAction)
                else action.trigger_id
            )
            entries = [entry for entry in entries if entry.trigger_id != identifier]
            if isinstance(action, UpsertKafkaInputAction):
                entries.append(action.mapping)
            if entries:
                document.bundle["kafka_inputs"] = KafkaInputs(
                    schema_version=1, entries=entries
                ).model_dump(mode="json")
            else:
                document.bundle.pop("kafka_inputs", None)
        elif isinstance(action, SetControlFlowVersionAction):
            if action.value is None:
                document.mapping("graph").pop("control_flow_version", None)
            else:
                document.mapping("graph")["control_flow_version"] = action.value
        elif isinstance(action, UpsertNodeAction):
            document.upsert_node(action.node)
        elif isinstance(action, RemoveNodeAction):
            document.remove_node(action.node_id)
        elif isinstance(action, AddEdgeAction):
            document.add_edge(action.edge)
        elif isinstance(action, RemoveEdgeAction):
            document.remove_edge(action.edge)
        elif isinstance(action, BindConnectionAction):
            snapshot = connections[
                ConnectionSnapshotKey(connection_id=action.connection_id, revision=action.revision)
            ]
            document.mapping("connections")[action.alias] = snapshot.model_dump(mode="json")
        elif isinstance(action, UnbindConnectionAction):
            document.remove("connections", action.alias)
        elif isinstance(action, UpsertListBindingAction):
            document.mapping("list_bindings")[action.alias] = action.binding.model_dump(mode="json")
        elif isinstance(action, RemoveListBindingAction):
            document.remove("list_bindings", action.alias)
        elif isinstance(action, UpsertLlmBindingAction):
            section = "model_bindings" if action.action == "upsert_model_binding" else "skill_bindings"
            document.mapping(section)[action.alias] = action.binding.model_dump(mode="json")
        elif isinstance(action, RemoveLlmBindingAction):
            section = "model_bindings" if action.action == "remove_model_binding" else "skill_bindings"
            document.remove(section, action.alias)
        else:
            assert_never(action)
