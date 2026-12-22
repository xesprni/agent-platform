"""无副作用路由调试；与真实接收共用条件解释器和消息 Schema 契约。"""

from sqlalchemy import select

from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.kafka_triggers.message_routing import MessageRouteMatcher
from agent_platform.modules.kafka_triggers.schemas import (
    MessageRoutePreviewResult,
    MessageRoutesPreviewResponse,
    PreviewMessageRoutesCommand,
)
from agent_platform.modules.policies.kafka_input_mapping import (
    KafkaInputError,
    MessageSchemaContract,
)
from agent_platform.modules.policies.models import Policy
from agent_platform.shared.contracts import DomainError


class MessageRoutingPreview:
    """只能选择当前租户可见 Workflow，不创建消息、Run 或消费者。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def preview(
        self, command: PreviewMessageRoutesCommand, actor: Actor
    ) -> MessageRoutesPreviewResponse:
        actor.require(Permission.READ)
        identifiers = {parse_public_uid(route.policy_id) for route in command.routes}
        async with self.database.sessions() as session:
            policies = set(
                await session.scalars(
                    select(Policy.uid).where(
                        Policy.tenant_id == actor.tenant_id,
                        Policy.uid.in_(identifiers),
                        Policy.deleted_at.is_(None),
                    )
                )
            )
        if policies != identifiers:
            raise DomainError("POLICY_NOT_FOUND", "请选择当前租户可见的 Workflow", 404)
        valid_json, schema_valid, diagnostic = True, True, None
        try:
            value = MessageRouteMatcher.parse(command.sample.encode())
        except (ValueError, UnicodeError, RecursionError):
            value, valid_json, schema_valid, diagnostic = (
                None,
                False,
                False,
                "消息样例不是有效的有界 JSON",
            )
        if valid_json and command.message_schema is not None:
            try:
                MessageSchemaContract.validate_value(command.message_schema, value)
            except KafkaInputError:
                schema_valid, diagnostic = False, "消息样例未通过 Schema 校验"
        return MessageRoutesPreviewResponse(
            valid_json=valid_json,
            schema_valid=schema_valid,
            diagnostic=diagnostic,
            routes=[
                MessageRoutePreviewResult(
                    name=route.name,
                    policy_id=route.policy_id,
                    matched=route.routing_rule is None
                    or (valid_json and MessageRouteMatcher.matches(value, route.routing_rule)),
                )
                for route in command.routes
            ],
        )
