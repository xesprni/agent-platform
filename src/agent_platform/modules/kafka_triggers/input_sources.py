"""候选作用域的 Kafka 输入服务；精确历史引用、字段目录和预览共用权限边界。"""

from pydantic import JsonValue, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.identifiers import parse_public_uid, revision_pairs
from agent_platform.modules.changes.models import Change
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.kafka_triggers.input_schemas import (
    KafkaInputPreviewCommand,
    KafkaInputPreviewResponse,
    KafkaInputSourcePage,
    KafkaInputSourcePageQuery,
    KafkaInputSourceQuery,
    KafkaInputSourceResponse,
    KafkaInputSourceSummary,
)
from agent_platform.modules.kafka_triggers.models import (
    KafkaTopicSubscription,
    KafkaTrigger,
    KafkaTriggerRevision,
)
from agent_platform.modules.policies.compiler import validate_schema
from agent_platform.modules.policies.kafka_input_contracts import (
    KafkaInputDiagnostic,
    KafkaInputEntry,
    KafkaInputLimits,
    KafkaInputs,
)
from agent_platform.modules.policies.kafka_input_mapping import (
    KafkaInputError,
    KafkaInputMapper,
    MessageSchemaContract,
)
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json, check_size, digest
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class KafkaInputSourceService:
    """注入调用方Session；不创建运行、提交事务或连接Broker。

    Agent网关持有的事务和候选授权范围保持不变。本服务额外验证候选租户、
    来源历史的策略归属及Schema字节摘要，防止伪造公开UUID/快照。
    """

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings

    async def _candidate(self, change_id: str, actor: Actor) -> tuple[Change, Policy]:
        actor.require(Permission.READ)
        row = (
            await self.session.execute(
                select(Change, Policy)
                .join(Policy, Policy.id == Change.policy_id)
                .where(
                    Change.uid == parse_public_uid(change_id),
                    Change.tenant_id == actor.tenant_id,
                    Policy.tenant_id == actor.tenant_id,
                )
            )
        ).one_or_none()
        if row is None:
            raise DomainError("NOT_FOUND", "候选不存在", 404)
        return row[0], row[1]

    async def list(self, query: KafkaInputSourcePageQuery, actor: Actor) -> KafkaInputSourcePage:
        """仅加载当前策略的来源，不把其他策略Schema聚合到候选上下文。"""
        candidate, policy = await self._candidate(query.change_id, actor)
        conditions = [
            KafkaTrigger.tenant_id == actor.tenant_id,
            KafkaTrigger.policy_id == policy.id,
        ]
        rows = (
            await self.session.execute(
                select(KafkaTrigger, KafkaTopicSubscription.topic)
                .join(
                    KafkaTopicSubscription,
                    KafkaTopicSubscription.id == KafkaTrigger.subscription_id,
                )
                .where(*conditions)
                .order_by(KafkaTrigger.id)
                .offset(query.offset)
                .limit(query.limit)
            )
        ).all()
        total = await self.session.scalar(
            select(func.count()).select_from(KafkaTrigger).where(*conditions)
        )
        return KafkaInputSourcePage(
            change_id=candidate.uid,
            revision=candidate.revision,
            total=total or 0,
            items=[
                KafkaInputSourceSummary(
                    trigger_id=row.uid,
                    name=row.name,
                    topic=topic,
                    revision=row.revision,
                    enabled=row.enabled,
                    has_schema=row.message_schema is not None,
                    schema_digest=digest(row.message_schema)
                    if row.message_schema is not None
                    else None,
                )
                for row, topic in rows
            ],
        )

    async def _revision(
        self, trigger_id: str, revision: int, policy: Policy, actor: Actor
    ) -> KafkaTriggerRevision:
        row = await self.session.scalar(
            select(KafkaTriggerRevision)
            .join(KafkaTrigger, KafkaTrigger.id == KafkaTriggerRevision.trigger_id)
            .where(
                KafkaTrigger.uid == parse_public_uid(trigger_id),
                KafkaTrigger.tenant_id == actor.tenant_id,
                KafkaTriggerRevision.tenant_id == actor.tenant_id,
                KafkaTriggerRevision.revision == revision,
            )
        )
        if row is None or row.definition.get("policy_id") != policy.uid:
            raise DomainError("KAFKA_MAPPING_SOURCE_UNAVAILABLE", "消息来源修订不属于当前策略", 404)
        return row

    async def get(self, query: KafkaInputSourceQuery, actor: Actor) -> KafkaInputSourceResponse:
        """精确读取来源修订；已移动触发器的历史归属仍由该修订证明。"""
        candidate, policy = await self._candidate(query.change_id, actor)
        row = await self._revision(query.trigger_id, query.revision, policy, actor)
        raw_schema = row.definition.get("message_schema")
        schema = (
            JSON_OBJECT_ADAPTER.validate_python(raw_schema) if raw_schema is not None else None
        )
        return KafkaInputSourceResponse(
            change_id=candidate.uid,
            revision=candidate.revision,
            trigger_id=query.trigger_id,
            source_revision=row.revision,
            name=str(row.definition["name"]),
            topic=str(row.definition["topic"]),
            enabled=row.definition.get("enabled") is True,
            message_schema=schema,
            schema_digest=digest(schema) if schema is not None else None,
            fields=MessageSchemaContract.catalog(schema) if schema is not None else [],
        )

    @staticmethod
    def _verify_snapshot(mapping: KafkaInputEntry, definition: JsonObject, policy_uid: str) -> None:
        """只比较固定来源与正文，不让输入快照伪造另一策略的身份。"""
        source = definition.get("message_schema")
        if (
            definition.get("policy_id") != policy_uid
            or source is None
            or digest(source) != mapping.source_schema_digest
            or canonical_json(source) != canonical_json(mapping.source_schema)
        ):
            raise DomainError(
                "KAFKA_MAPPING_SOURCE_UNAVAILABLE", "消息Schema快照与来源修订不一致", 409
            )

    async def validate_entry(self, mapping: KafkaInputEntry, policy: Policy, actor: Actor) -> None:
        """核验一个预览来源；字段映射解释由纯服务单独负责。"""
        row = await self._revision(mapping.trigger_id, mapping.source_revision, policy, actor)
        self._verify_snapshot(mapping, row.definition, policy.uid)

    async def validate_bundle(
        self, bundle: object, policy_id: int, actor: Actor, *, allow_incomplete: bool = False
    ) -> None:
        """至多100个映射由一次历史查询校验，避免循环发出来源数据库请求。"""
        if not isinstance(bundle, dict) or bundle.get("kafka_inputs") is None:
            return
        try:
            mappings = KafkaInputs.model_validate(bundle["kafka_inputs"])
        except ValidationError:
            if allow_incomplete:
                return
            raise DomainError("INVALID_KAFKA_MAPPING", "消息输入映射配置不完整", 422) from None
        policy = await self.session.scalar(
            select(Policy).where(Policy.id == policy_id, Policy.tenant_id == actor.tenant_id)
        )
        if policy is None:
            raise DomainError("POLICY_NOT_FOUND", "策略不存在", 404)
        keys = [
            (parse_public_uid(entry.trigger_id), entry.source_revision)
            for entry in mappings.entries
        ]
        rows = (
            await self.session.execute(
                select(
                    KafkaTrigger.uid, KafkaTriggerRevision.revision, KafkaTriggerRevision.definition
                )
                .join(KafkaTriggerRevision, KafkaTriggerRevision.trigger_id == KafkaTrigger.id)
                .where(
                    KafkaTrigger.tenant_id == actor.tenant_id,
                    KafkaTriggerRevision.tenant_id == actor.tenant_id,
                    revision_pairs(KafkaTrigger.uid, KafkaTriggerRevision.revision, keys),
                )
            )
        ).all()
        definitions = {
            (identifier, revision): definition for identifier, revision, definition in rows
        }
        for mapping in mappings.entries:
            definition = definitions.get((mapping.trigger_id, mapping.source_revision))
            if definition is None:
                raise DomainError("KAFKA_MAPPING_SOURCE_UNAVAILABLE", "消息来源修订不存在", 404)
            self._verify_snapshot(mapping, definition, policy.uid)
            if not allow_incomplete:
                KafkaInputMapper.validate_mapping(mapping)

    async def preview(
        self, change_id: str, command: KafkaInputPreviewCommand, actor: Actor
    ) -> KafkaInputPreviewResponse:
        """只校验本次人工样例，业务拒绝返回安全诊断；身份/来源错误仍作为请求拒绝。"""
        _, policy = await self._candidate(change_id, actor)
        try:
            check_size(command.sample, KafkaInputLimits.MAX_PREVIEW_BYTES)
        except (ValueError, RecursionError):
            return KafkaInputPreviewResponse(
                valid=False, diagnostics=[KafkaInputDiagnostic(code="INVALID_KAFKA_PAYLOAD")]
            )
        check_size(command.model_dump(mode="json"), self.settings.payload_max_bytes)
        await self.validate_entry(command.mapping, policy, actor)
        try:
            evaluation = KafkaInputMapper.map(command.mapping, command.sample, policy.scenario)
            inputs = KafkaInputMapper.inputs(evaluation)
            validate_schema(command.input_schema)
            self._bounded_preview_schema(command.input_schema)
            KafkaInputMapper.validate_inputs(evaluation, command.input_schema, command.mapping)
            return KafkaInputPreviewResponse(
                valid=True, request=evaluation.model_dump(mode="json"), inputs=inputs
            )
        except KafkaInputError as error:
            return KafkaInputPreviewResponse(valid=False, diagnostics=error.diagnostics)
        except DomainError as error:
            return KafkaInputPreviewResponse(
                valid=False, diagnostics=[KafkaInputDiagnostic(code=error.code)]
            )

    @staticmethod
    def _bounded_preview_schema(schema: JsonObject) -> None:
        """预览不展开引用或执行正则；避免未保存Schema在请求内制造无界工作。"""
        check_size(schema, KafkaInputLimits.MAX_SCHEMA_BYTES)
        pending: list[JsonValue] = [schema]
        visited = 0
        while pending:
            visited += 1
            if visited > KafkaInputLimits.MAX_FIELDS:
                raise DomainError("INVALID_SCHEMA", "预览输入类型结构超出预算", 422)
            value = pending.pop()
            if isinstance(value, dict):
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)

        # properties/const 内的业务键不是 Schema 关键字；只在真正的声明节点检查。
        declarations: list[JsonObject] = [schema]
        while declarations:
            declaration = declarations.pop()
            if any(
                key in declaration
                for key in (
                    "$ref", "$dynamicRef", "pattern", "patternProperties",
                    "oneOf", "anyOf", "allOf", "not", "if", "then", "else",
                )
            ):
                raise DomainError("INVALID_SCHEMA", "预览输入类型不支持引用、组合或正则", 422)
            for key in ("properties", "$defs", "definitions", "dependentSchemas"):
                children = declaration.get(key)
                if isinstance(children, dict):
                    declarations.extend(
                        child for child in children.values() if isinstance(child, dict)
                    )
            for key in (
                "items", "additionalProperties", "unevaluatedProperties", "unevaluatedItems",
                "contains", "propertyNames", "contentSchema",
            ):
                child = declaration.get(key)
                if isinstance(child, dict):
                    declarations.append(child)
            children = declaration.get("prefixItems")
            if isinstance(children, list):
                declarations.extend(child for child in children if isinstance(child, dict))
