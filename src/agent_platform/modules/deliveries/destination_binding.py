"""发布校验独立目标引用，接受运行时冻结投递配置，不修改编排包或其摘要。"""

from copy import deepcopy
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.connections.models import Connection, ConnectionRevision
from agent_platform.modules.deliveries.destination_models import (
    DeliveryDestination,
    DeliveryDestinationVersion,
)
from agent_platform.modules.policies.output_contracts import ResultOutput
from agent_platform.modules.policies.schemas import ConnectionSnapshot, JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class DestinationBindings:
    @staticmethod
    async def _load(
        session: AsyncSession, bundle: dict[str, Any], tenant_id: str, *, lock: bool
    ) -> dict[
        str, tuple[DeliveryDestination, DeliveryDestinationVersion, Connection, ConnectionRevision]
    ]:
        identifiers = {
            str(parse_public_uid(output["destination_id"]))
            for output in bundle.get("outputs", [])
            if output.get("destination_id")
        }
        if not identifiers:
            return {}
        query = (
            select(DeliveryDestination, DeliveryDestinationVersion, Connection, ConnectionRevision)
            .join(
                DeliveryDestinationVersion,
                (DeliveryDestinationVersion.destination_id == DeliveryDestination.id)
                & (DeliveryDestinationVersion.version == DeliveryDestination.active_version),
            )
            .join(Connection, Connection.id == DeliveryDestinationVersion.connection_id)
            .join(
                ConnectionRevision,
                (ConnectionRevision.connection_id == Connection.id)
                & (ConnectionRevision.revision == 1),
            )
            .where(
                DeliveryDestination.tenant_id == tenant_id,
                Connection.tenant_id == tenant_id,
                DeliveryDestination.uid.in_(identifiers),
            )
            .order_by(DeliveryDestination.id)
        )
        if lock:
            query = query.with_for_update(read=True).execution_options(populate_existing=True)
        rows = (await session.execute(query)).all()
        result = {row[0].uid: tuple(row) for row in rows}
        if set(result) != identifiers:
            raise DomainError("DESTINATION_NOT_FOUND", "投递目标不存在或不属于当前租户", 404)
        for output in bundle.get("outputs", []):
            if (
                output.get("destination_id")
                and result[str(parse_public_uid(output["destination_id"]))][0].kind
                != output["kind"]
            ):
                raise DomainError("DESTINATION_KIND_MISMATCH", "投递目标类型与引用不一致", 422)
        return result

    @classmethod
    async def validate(cls, session: AsyncSession, bundle: dict[str, Any], tenant_id: str) -> None:
        rows = await cls._load(session, bundle, tenant_id, lock=False)
        for destination, _, connection, _ in rows.values():
            if (
                not destination.enabled
                or destination.deleted_at is not None
                or not connection.enabled
                or connection.deleted_at is not None
            ):
                raise DomainError("DESTINATION_DISABLED", "请启用投递目标后再发布引用", 409)

    @classmethod
    async def freeze(
        cls, session: AsyncSession, bundle: dict[str, Any], tenant_id: str
    ) -> JsonObject | None:
        rows = await cls._load(session, bundle, tenant_id, lock=True)
        if not rows:
            return None
        outputs = deepcopy(bundle.get("outputs", []))
        connections = deepcopy(bundle.get("connections", {}))
        metadata = {}
        for output in outputs:
            identifier = output.pop("destination_id", None)
            if not identifier:
                continue
            target, version, connection, revision = rows[str(parse_public_uid(identifier))]
            public = version.config
            key = f"destination_{target.uid}_{version.version}"
            output["connection_ref"] = key
            for field in ("timeout_seconds", "max_attempts", "retry_deadline_seconds", "max_bytes"):
                output[field] = public[field]
            if target.kind == "kafka":
                output["topic"] = public["topic"]
            else:
                from urllib.parse import urlsplit

                output["path"] = urlsplit(str(public["url"])).path or "/"
            frozen = ResultOutput.model_validate(output)
            output.clear()
            output.update(frozen.model_dump(mode="json"))
            connections[key] = ConnectionSnapshot(
                id=connection.uid,
                revision=1,
                kind=connection.kind,
                config=revision.config,
                secret_ref=connection.uid,
            ).model_dump(mode="json")
            metadata[output["id"]] = {
                "destination_id": target.uid,
                "destination_version": version.version,
                "blocked": "DESTINATION_DISABLED"
                if not target.enabled or target.deleted_at is not None
                else "DESTINATION_CONNECTION_DISABLED"
                if not connection.enabled or connection.deleted_at is not None
                else None,
            }
        return JSON_OBJECT_ADAPTER.validate_python(
            {"outputs": outputs, "connections": connections, "metadata": metadata}
        )
