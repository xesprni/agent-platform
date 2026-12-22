"""LLM 最终证据的纯校验与回放；此模块不依赖数据库和外部客户端。"""

from pydantic import TypeAdapter, ValidationError

from agent_platform.modules.policies.compiler import validate_value
from agent_platform.modules.policies.llm.contracts import LlmLimits
from agent_platform.modules.policies.llm.runtime_contracts import LlmNodeRequest, LlmNodeResult
from agent_platform.modules.policies.llm.validation import llm_output_schema
from agent_platform.shared.contracts import (
    DomainError,
    ExecutionContext,
    SnapshotBatchReader,
    SnapshotStore,
)
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.schemas import JsonObject


class LlmEvidence:
    """组件级身份允许仅更换后继规则的候选回放；提示词、依赖或权限变化必须拒绝。"""

    @staticmethod
    def identity(request: LlmNodeRequest, context: ExecutionContext) -> JsonObject:
        """身份不含重试次数和当前 run ID，保留原始事件时间与身份权限。"""
        config = request.node.config.llm
        if config is None:
            raise DomainError("LLM_MODEL_MISSING", "节点缺少模型配置")
        bundle = request.plan.bundle
        return {"node_id": request.node.id, "config": config.model_dump(mode="json"),
            "output_schema": llm_output_schema(request.node), "inputs": request.inputs,
            "model": bundle.model_bindings[config.model_ref].model_dump(mode="json"),
            "skills": [bundle.skill_bindings[name].model_dump(mode="json") for name in config.skills],
            "tenant_id": context.tenant_id, "actor_id": context.actor_id,
            "permissions": [value for value in sorted(context.permissions)], "as_of_time": context.as_of_time.isoformat()}

    @staticmethod
    def prefix(identity: JsonObject) -> str:
        """键长度固定，全部步骤受同一身份命名空间隔离。"""
        return "llm:" + digest(identity) + ":"

    @staticmethod
    def validate(fixed: JsonObject, identity: JsonObject, request: LlmNodeRequest, key: str) -> LlmNodeResult:
        """固定结果、原始依赖和摘要必须完整；损坏证据不能触发重新生成。"""
        try:
            value = TypeAdapter(JsonObject).validate_python(fixed.get("value"))
            evidence = TypeAdapter(JsonObject).validate_python(fixed.get("evidence"))
            if (fixed.get("schema_version") != LlmLimits.EVIDENCE_VERSION
                or fixed.get("identity") != identity
                or fixed.get("result_digest") != digest({"value": value, "evidence": evidence, "support": fixed.get("support")})):
                raise ValueError("证据不匹配")
            validate_value(value, llm_output_schema(request.node))
            check_size(fixed, LlmLimits.MAX_BYTES)
        except (ValidationError, ValueError, DomainError) as error:
            raise DomainError("LLM_EVIDENCE_MISMATCH", "固定模型结果与节点契约不匹配，禁止重新调用", 409) from error
        return LlmNodeResult(value=value, evidence={**evidence, "reused": True}, evidence_key=key)

    @staticmethod
    async def verify_support(fixed: JsonObject, snapshots: SnapshotStore, prefix: str) -> None:
        """批量校验支撑预留及完成事实；最终摘要不能代替丢失的原始调用证据。"""
        support = fixed.get("support")
        if not isinstance(support, dict) or not support or not isinstance(snapshots, SnapshotBatchReader):
            raise DomainError("LLM_EVIDENCE_MISMATCH", "模型完成证据缺少支撑记录", 409)
        if any(not key.startswith(prefix) or key.endswith(":final") or not isinstance(value, str) for key, value in support.items()):
            raise DomainError("LLM_EVIDENCE_MISMATCH", "模型支撑记录身份无效", 409)
        records = await snapshots.get_many(list(support))
        if set(records) != set(support) or any(digest(value) != support[key] for key, value in records.items()):
            raise DomainError("LLM_EVIDENCE_MISMATCH", "模型支撑记录缺失或内容不匹配", 409)
        check_size(records, LlmLimits.MAX_EVIDENCE_BYTES)

    @classmethod
    async def replay(cls, request: LlmNodeRequest, context: ExecutionContext, snapshots: SnapshotStore) -> LlmNodeResult:
        """回放读取或解析失败属于证据完整性，不能经通用计算异常触发兜底。"""
        try:
            return await cls._replay(request, context, snapshots)
        except DomainError:
            raise
        except Exception as error:
            raise DomainError("LLM_EVIDENCE_MISMATCH", "模型回放证据无法读取或解析", 409) from error

    @classmethod
    async def _replay(cls, request: LlmNodeRequest, context: ExecutionContext, snapshots: SnapshotStore) -> LlmNodeResult:
        """只消费源运行的完成证据，既不解析凭据也不构造工具。"""
        identity = cls.identity(request, context)
        key = cls.prefix(identity) + "final"
        fixed = await snapshots.get(key)
        if fixed is None:
            raise DomainError("SNAPSHOT_MISSING", "回放缺少模型完成证据，禁止调用模型或工具", 409)
        parsed = TypeAdapter(JsonObject).validate_python(fixed)
        await cls.verify_support(parsed, snapshots, cls.prefix(identity))
        return cls.validate(parsed, identity, request, key)
