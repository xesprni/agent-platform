"""按投递方式集中读取已发布 Workflow 的目标配置，不建立第二套发布状态。"""

import json
from typing import Literal

import httpx
from pydantic import BaseModel
from sqlalchemy import func, select

from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.deliveries.destination_models import (
    DeliveryDestination,
    DeliveryDestinationVersion,
)
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy, PolicyVersion

DeliveryChannelKind = Literal["kafka", "http", "websocket"]


class ChannelTarget(BaseModel):
    """渠道中的固定输出；独立目标 ID 用于跳转投递记录。"""

    id: str
    target: str
    destination_id: str | None = None


class ChannelWorkflow(BaseModel):
    policy_id: str
    policy_name: str
    business: str
    version: int
    paused: bool
    destinations: list[ChannelTarget]


class ChannelPage(BaseModel):
    items: list[ChannelWorkflow]
    total: int


class DeliveryChannelReader:
    """数据库先按租户、发布指针、目标类型过滤后分页；不读取凭据或业务结果。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    @staticmethod
    def _target(kind: DeliveryChannelKind, output: dict, connections: dict) -> str:
        if kind == "kafka":
            return str(output.get("topic") or "未配置 Topic")
        connection = connections.get(output.get("connection_ref"), {})
        base = (
            connection.get("config", {}).get("base_url", "") if isinstance(connection, dict) else ""
        )
        try:
            url = httpx.URL(base)
            if not url.host or url.userinfo or url.query or url.fragment:
                return "目标配置需复核"
            path = url.path.rstrip("/") + "/" + str(output.get("path") or "/").lstrip("/")
            return str(
                url.copy_with(
                    path=path,
                    scheme=("wss" if url.scheme == "https" else "ws")
                    if kind == "websocket"
                    else url.scheme,
                )
            )
        except (ValueError, httpx.InvalidURL):
            return "目标配置需复核"

    @staticmethod
    def _destination_target(kind: DeliveryChannelKind, version: DeliveryDestinationVersion) -> str:
        """只投影独立目标公开配置，不返回连接认证字段。"""
        config = version.config if isinstance(version.config, dict) else {}
        if kind == "kafka":
            return str(config.get("topic") or "未配置 Topic")
        address = config.get("url")
        if not isinstance(address, str):
            return "目标配置需复核"
        try:
            url = httpx.URL(address)
            if not url.host or url.userinfo or url.query or url.fragment:
                return "目标配置需复核"
            if kind == "websocket" and url.scheme not in {"ws", "wss"}:
                return "目标配置需复核"
            if kind == "http" and url.scheme not in {"http", "https"}:
                return "目标配置需复核"
            return str(url)
        except (ValueError, httpx.InvalidURL):
            return "目标配置需复核"

    @staticmethod
    def _destination_id(output: dict, metadata: object) -> str | None:
        """从发布时冻结的元数据投影独立目标公开 ID，旧内嵌输出保持为空。"""
        if not isinstance(metadata, dict):
            return None
        item = metadata.get(str(output.get("id", "")))
        if not isinstance(item, dict):
            return None
        value = item.get("destination_id")
        return value if isinstance(value, str) else None

    async def list(
        self,
        kind: DeliveryChannelKind,
        actor: Actor,
        *,
        limit: int,
        offset: int,
        policy_id: str | None = None,
    ) -> ChannelPage:
        actor.require(Permission.READ)
        conditions = [
            Policy.tenant_id == actor.tenant_id,
            Policy.deleted_at.is_(None),
            func.json_contains(PolicyVersion.bundle["outputs"], json.dumps({"kind": kind})) == 1,
        ]
        if policy_id:
            conditions.append(Policy.uid == parse_public_uid(policy_id))
        query = (
            select(Policy, PolicyVersion)
            .join(
                PolicyVersion,
                (PolicyVersion.policy_id == Policy.id)
                & (PolicyVersion.version == Policy.active_version)
                & (PolicyVersion.tenant_id == actor.tenant_id),
            )
            .where(*conditions)
        )
        async with self.database.sessions() as session:
            total = await session.scalar(select(func.count()).select_from(query.subquery()))
            rows = (
                await session.execute(
                    query.order_by(Policy.created_at.desc(), Policy.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            destination_ids = set()
            for _, version in rows:
                for output in version.bundle.get("outputs", []):
                    raw = output.get("destination_id") if isinstance(output, dict) else None
                    if isinstance(raw, str):
                        try:
                            destination_ids.add(parse_public_uid(raw))
                        except (TypeError, ValueError):
                            continue
            destinations = {}
            if destination_ids:
                destination_rows = await session.execute(
                    select(DeliveryDestination, DeliveryDestinationVersion)
                    .join(
                        DeliveryDestinationVersion,
                        (DeliveryDestinationVersion.destination_id == DeliveryDestination.id)
                        & (DeliveryDestinationVersion.version == DeliveryDestination.active_version),
                    )
                    .where(
                        DeliveryDestination.tenant_id == actor.tenant_id,
                        DeliveryDestination.uid.in_(destination_ids),
                        DeliveryDestination.deleted_at.is_(None),
                        DeliveryDestinationVersion.tenant_id == actor.tenant_id,
                    )
                )
                destinations = {d.uid: (d, v) for d, v in destination_rows.all()}
        items = []
        for policy, version in rows:
            outputs = version.bundle.get("outputs", [])
            connections = version.bundle.get("connections", {})
            metadata = version.bundle.get("metadata", {})
            metadata = metadata if isinstance(metadata, dict) else {}
            targets = []
            for output in outputs:
                if not isinstance(output, dict) or output.get("kind") != kind:
                    continue
                destination = None
                raw = output.get("destination_id")
                if isinstance(raw, str):
                    try:
                        destination = destinations.get(parse_public_uid(raw))
                    except (TypeError, ValueError):
                        destination = None
                targets.append(
                    ChannelTarget(
                        id=str(output.get("id", "")),
                        target=(
                            self._destination_target(kind, destination[1])
                            if destination is not None and destination[0].kind == kind
                            else self._target(kind, output, connections)
                        ),
                        destination_id=(
                            destination[0].uid
                            if destination is not None and destination[0].kind == kind
                            else self._destination_id(output, metadata)
                        ),
                    )
                )
            items.append(
                ChannelWorkflow(
                    policy_id=policy.uid,
                    policy_name=policy.name,
                    business=policy.scenario,
                    version=version.version,
                    paused=policy.paused,
                    destinations=targets,
                )
            )
        return ChannelPage(items=items, total=total or 0)
