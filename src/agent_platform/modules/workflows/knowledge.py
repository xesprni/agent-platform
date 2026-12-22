"""客服 Workflow 的知识检索，只读取固定租户、知识库和修订。"""

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.llm.runtime_contracts import LlmNodeRequest
from agent_platform.modules.policies.schemas import PolicyBundle
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.execution_errors import ClassifiedExecutionError, FailureOrigin
from agent_platform.shared.schemas import JsonObject


async def validate_knowledge_references(
    session: AsyncSession, bundle: PolicyBundle, actor: Actor
) -> None:
    """发布与检查时核验真实资源；多个节点引用同一修订只验证一次。"""
    references = {
        (reference.base_id, reference.revision)
        for node in bundle.graph.nodes
        if (reference := node.config.knowledge) is not None
    }
    if not references:
        return
    from agent_platform.modules.knowledge.service import KnowledgeService

    actor.require(Permission.READ)
    service = KnowledgeService(session)
    for base_id, revision in references:
        await service.require_revision(
            tenant_id=actor.tenant_id, base_id=base_id, revision=revision
        )


async def retrieve_knowledge(
    session: AsyncSession, request: LlmNodeRequest, actor: Actor
) -> JsonObject:
    """缓存命中仍复验资源是否可用；资源撤权或引用损坏不能触发业务兜底答复。"""
    from agent_platform.modules.knowledge.schemas import Search
    from agent_platform.modules.knowledge.service import KnowledgeService

    config = request.node.config.knowledge
    if config is None:
        raise DomainError("WORKFLOW_CONFIG_MISSING", "知识库节点缺少固定修订", 409)
    try:
        query = Search.model_validate(request.inputs).query
    except ValidationError as error:
        raise ClassifiedExecutionError(
            DomainError("KNOWLEDGE_QUERY_INVALID", "问题文本不符合知识库检索要求"), FailureOrigin.INPUT
        ) from error
    service = KnowledgeService(session)
    try:
        return await service.lookup(
            tenant_id=actor.tenant_id, base_id=config.base_id, revision=config.revision, query=query
        )
    except DomainError as error:
        raise ClassifiedExecutionError(error, FailureOrigin.INTEGRITY) from error
