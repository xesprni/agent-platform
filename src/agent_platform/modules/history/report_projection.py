"""有界 ORM 投影：先核验身份/来源与JSON长度，再读取统计需要的固定片段。

每批最多10个运行，绝不加载完整bundle/inputs或RunSnapshot.payload。大结果与
大trace不传回应用；分别标不可比较/UNKNOWN。长度检查限制传输与反序列化，
不声称消除MySQL解析JSON的成本；主键/快照run_id索引限制扫描范围。
"""

import json
from collections import Counter
from datetime import datetime
from itertools import batched
from typing import Final, Literal

from pydantic import BaseModel, Field, JsonValue, RootModel, ValidationError
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from agent_platform.bootstrap.database import aware
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.changes.models import Change
from agent_platform.modules.history.contracts import HistoryAccessScope
from agent_platform.modules.history.query import HistoryQueryService
from agent_platform.modules.history.report_contracts import (
    ReportLimits,
    ReportNodeFact,
    ReportPair,
    ReportQuality,
    ReportQuery,
    ReportRunFact,
    ReportVersion,
)
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.policies.feature_contracts import FeatureEvidence
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run, RunSnapshot, RunStatus
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class _ProjectedJson(RootModel[JsonValue]):
    """JSON函数返回值的内部类型边界，避免驱动类型泄漏。"""


class ReportRunMetadata(BaseModel):
    """列级固定身份；长度事实是预算提示，实际取值查询仍使用CASE复核。"""

    id: str
    internal_id: int = Field(exclude=True)
    policy_id: str
    kind: Literal["RULE", "SIMULATION", "REPLAY"]
    status: RunStatus
    policy_version: int | None
    candidate_change_id: str | None
    candidate_revision: int | None
    bundle_digest: str
    created_at: datetime
    completed_at: datetime | None
    source_run_id: str | None
    schema_version: int | None
    graph_bytes: int | None
    trace_bytes: int | None
    result_bytes: int | None
    trace_truncated: bool | None
    # 仅由 pairs 中已授权的真实 source_run_id 关联补齐，不读取请求声明的摘要。
    replay_source_digest: str | None = None


class ReportFactProjection:
    """Session由报告用例持有，计算只消费已经授权并固定的源/回放事实。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def metadata(
        self, query: ReportQuery, actor: Actor, scope: HistoryAccessScope
    ) -> tuple[list[ReportRunMetadata], list[ReportRunMetadata]]:
        """回放必须真实指向唯一授权源；请求顺序固定，不按数据库偶然顺序采样。"""
        HistoryQueryService.require_selection(query, actor, scope)
        replay = await self._metadata(query.replay_run_ids, RunService.visible_condition(actor))
        ordered = [replay[run_id] for run_id in query.replay_run_ids if run_id in replay]
        if len(ordered) != len(query.replay_run_ids) or any(
            item.kind != "REPLAY" or item.policy_id != query.policy_id or not item.source_run_id
            for item in ordered
        ):
            raise DomainError("HISTORY_REPORT_NOT_FOUND", "回放不存在或不在授权范围", 404)
        source_ids = [item.source_run_id for item in ordered if item.source_run_id]
        if len(set(source_ids)) != len(source_ids):
            raise InputRejectedError(
                "HISTORY_REPORT_DUPLICATE_SOURCE", "同一源样本不能重复计数",
                correction="从已有回放中为每个源样本选择一条，再用新调用生成报告；不要重新执行回放。",
            )
        source = await self._metadata(
            source_ids, HistoryQueryService.condition(query, actor, scope)
        )
        if len(source) != len(source_ids):
            # 仅在拒绝路径补一次有界查询，区分模型选错窗口与固定来源缺失/不可见。
            # 缺失或撤权不能伪装为可修正输入；完整可见来源才允许修正查询条件。
            visible_source = await self._metadata(source_ids, RunService.visible_condition(actor))
            if len(visible_source) != len(source_ids):
                raise DomainError("HISTORY_SAMPLE_NOT_FOUND", "历史源样本不存在或不在请求范围", 404)
            raise InputRejectedError(
                "HISTORY_SAMPLE_NOT_FOUND", "历史源样本不在请求范围", 404,
                correction="本次未创建报告。核对已授权来源的类型与时间窗口；调整查询条件，不重新执行源业务或回放。",
            )
        return ordered, [source[run_id] for run_id in source_ids]

    async def pairs(
        self, query: ReportQuery, actor: Actor, scope: HistoryAccessScope
    ) -> tuple[ReportPair, ...]:
        """批量核验后按十条一批投影，不逐样本查询Snapshot或整份策略。"""
        replays, sources = await self.metadata(query, actor, scope)
        replays = [
            replay.model_copy(update={"replay_source_digest": source.bundle_digest})
            for source, replay in zip(sources, replays, strict=True)
        ]
        facts: dict[str, ReportRunFact] = {}
        rows = [*sources, *replays]
        total_result_bytes = sum(
            item.result_bytes or 0
            for item in rows
            if (item.result_bytes or 0) <= ReportLimits.MAX_RESULT_BYTES
        )
        if total_result_bytes > ReportLimits.MAX_RESULT_SET_BYTES:
            raise InputRejectedError(
                "PAYLOAD_TOO_LARGE", "报告结果集合超过8MiB比较预算，请缩小样本集合",
                correction="缩小本次报告选择的已有回放集合；不截断事实或重新执行回放。",
            )
        for offset in range(0, len(rows), ReportLimits.BATCH_SIZE):
            facts.update(await self._facts(rows[offset : offset + ReportLimits.BATCH_SIZE], actor))
        return tuple(
            ReportPair(source=facts[source.id], replay=facts[replay.id], source_run_id=source.id)
            for source, replay in zip(sources, replays, strict=True)
        )

    async def _metadata(
        self, ids: list[str], condition: ColumnElement[bool]
    ) -> dict[str, ReportRunMetadata]:
        """只选择固定摘要与JSON长度；不选择任何完整大列。"""
        result: dict[str, ReportRunMetadata] = {}
        for offset in range(0, len(ids), ReportLimits.BATCH_SIZE):
            rows = (
                await self.session.execute(
                    select(
                        Run.uid.label("id"),
                        Run.id.label("internal_id"),
                        Policy.uid.label("policy_id"),
                        Run.kind,
                        Run.status,
                        Run.policy_version,
                        Change.uid.label("candidate_change_id"),
                        Run.candidate_revision,
                        Run.bundle_digest,
                        Run.created_at,
                        Run.completed_at,
                        Run.inputs["source_run_id"].as_string().label("source_run_id"),
                        Run.bundle["schema_version"].as_integer().label("schema_version"),
                        func.octet_length(Run.bundle["graph"]["nodes"]).label("graph_bytes"),
                        func.octet_length(Run.trace).label("trace_bytes"),
                        func.octet_length(Run.result).label("result_bytes"),
                        Run.error["trace_truncated"].as_boolean().label("trace_truncated"),
                    ).join(Policy, Policy.id == Run.policy_id).outerjoin(Change, Change.id == Run.candidate_change_id).where(Run.uid.in_([parse_public_uid(uid) for uid in ids[offset : offset + ReportLimits.BATCH_SIZE]]), condition)
                )
            ).all()
            for row in rows:
                try:
                    item = ReportRunMetadata.model_validate(dict(row._mapping))
                except ValidationError as error:
                    raise DomainError("HISTORY_REPORT_INVALID", "运行固定元数据无效") from error
                result[item.id] = item
        return result

    async def _facts(
        self, metadata: list[ReportRunMetadata], actor: Actor
    ) -> dict[str, ReportRunFact]:
        ids = [item.internal_id for item in metadata]
        graph = Run.bundle["graph"]["nodes"]
        rows = (
            await self.session.execute(
                select(
                    Run.id,
                    case(
                        (func.octet_length(graph) <= ReportLimits.MAX_GRAPH_BYTES, graph),
                        else_=None,
                    ).label("nodes"),
                    case(
                        (func.octet_length(Run.trace) <= ReportLimits.MAX_TRACE_BYTES, Run.trace),
                        else_=None,
                    ).label("trace"),
                    case(
                        (
                            func.octet_length(Run.result) <= ReportLimits.MAX_RESULT_BYTES,
                            Run.result,
                        ),
                        else_=None,
                    ).label("result"),
                ).where(Run.id.in_(ids), RunService.visible_condition(actor))
            )
        ).all()
        payloads = {row.id: (_json(row.nodes), _json(row.trace), _json(row.result)) for row in rows}
        if set(payloads) != set(ids):
            raise DomainError("HISTORY_REPORT_NOT_FOUND", "报告读取期间运行授权已变化", 404)
        field_keys = await self._operation_fields(
            {run_id: _operation_refs(nodes) for run_id, (nodes, _, _) in payloads.items()}, actor
        )
        numbered = (
            select(
                RunSnapshot.run_id,
                RunSnapshot.snapshot_key,
                func.row_number()
                .over(partition_by=RunSnapshot.run_id, order_by=RunSnapshot.snapshot_key)
                .label("position"),
            )
            .where(RunSnapshot.run_id.in_(ids))
            .subquery()
        )
        snapshots = (
            await self.session.execute(
                select(numbered.c.run_id, numbered.c.snapshot_key).where(
                    numbered.c.position <= ReportLimits.MAX_SNAPSHOT_KEYS + 1
                )
            )
        ).all()
        keys: dict[int, list[str]] = {run_id: [] for run_id in ids}
        for snapshot in snapshots:
            keys[snapshot.run_id].append(snapshot.snapshot_key)
        result = {}
        for item in metadata:
            nodes, trace, value = payloads[item.internal_id]
            # JSON null/非对象不当作可比较结果；过大字段保留未知，不制造空对象。
            available = isinstance(value, dict)
            result[item.id] = ReportRunFact(
                run_id=item.id,
                policy_id=item.policy_id,
                kind=item.kind,
                status=item.status,
                version=ReportVersion(
                    policy_version=item.policy_version,
                    candidate_change_id=item.candidate_change_id,
                    candidate_revision=item.candidate_revision,
                    bundle_digest=item.bundle_digest,
                ),
                created_at=aware(item.created_at),
                completed_at=aware(item.completed_at) if item.completed_at else None,
                result=JSON_OBJECT_ADAPTER.validate_python(value) if available else None,
                result_available=available,
                nodes=_nodes(nodes, trace, field_keys.get(item.internal_id), item),
                trace_truncated=bool(
                    item.trace_truncated or (item.trace_bytes or 0) > ReportLimits.MAX_TRACE_BYTES
                ),
                snapshot_keys=tuple(sorted(keys[item.internal_id])[: ReportLimits.MAX_SNAPSHOT_KEYS]),
                snapshot_keys_truncated=len(keys[item.internal_id]) > ReportLimits.MAX_SNAPSHOT_KEYS,
            )
        return result

    # 每个引用的键和三级路径绑定在长度检查与结果中各出现一次。限制 SQL Server
    # 单句最多 512 个字段参数，给可见性谓词、运行键和查询优化器留出余量。
    _SQLSERVER_OPERATION_BATCH: Final = 64

    async def _operation_fields(
        self, references: dict[int, list[str]], actor: Actor
    ) -> dict[int, JsonValue]:
        """仅读固定字段名。分片后仍按整条运行限制字节，不能用部分字段伪造完整分母。"""
        if not any(references.values()):
            return {}
        sqlserver = self.session.get_bind().dialect.name == "mssql"
        size = (
            self._SQLSERVER_OPERATION_BATCH
            if sqlserver
            else (ReportLimits.BATCH_SIZE * ReportLimits.MAX_NODES)
        )
        pairs = ((run_id, ref) for run_id, refs in references.items() for ref in refs)
        result: dict[int, JsonValue] = {}
        used: Counter[int] = Counter()
        for batch in batched(pairs, size):
            grouped: dict[int, list[str]] = {}
            for run_id, ref in batch:
                grouped.setdefault(run_id, []).append(ref)
            operations = []
            for run_id, refs in grouped.items():
                fields = []
                for ref in refs:
                    fields.extend([ref, func.json_keys(Run.bundle["operations"][ref]["features"])])
                expression = func.json_object(*fields)
                operations.append(
                    (
                        Run.id == run_id,
                        case(
                            (
                                func.octet_length(expression) <= ReportLimits.MAX_GRAPH_BYTES,
                                expression,
                            )
                        ),
                    )
                )
            rows = await self.session.execute(
                select(Run.id, case(*operations).label("fields")).where(
                    Run.id.in_(list(grouped)), RunService.visible_condition(actor)
                )
            )
            fragments = rows.all()
            if len(fragments) != len(grouped):
                raise DomainError("HISTORY_REPORT_NOT_FOUND", "报告读取期间运行授权已变化", 404)
            for row in fragments:
                # SQL Server 返回紧凑 JSON 对象文本。拼接后每个后续片段用逗号替代两侧括号。
                if sqlserver and isinstance(row.fields, str):
                    used[row.id] += len(row.fields.encode("utf-8")) - int(row.id in result)
                fragment = _json(row.fields)
                previous = result.get(row.id, {})
                if (
                    used[row.id] > ReportLimits.MAX_GRAPH_BYTES
                    or not isinstance(previous, dict)
                    or not isinstance(fragment, dict)
                ):
                    result[row.id] = None
                else:
                    result[row.id] = {**previous, **fragment}
        return result


def _json(value: object) -> JsonValue:
    """MySQL JSON函数/CASE可能返回文本，统一验证后使用，不泄漏驱动对象。"""
    if isinstance(value, str):
        try:
            return _ProjectedJson.model_validate(json.loads(value)).root
        except (ValueError, ValidationError):
            return None
    return _ProjectedJson.model_validate(value).root


def _operation_refs(nodes: JsonValue) -> list[str]:
    if not isinstance(nodes, list) or len(nodes) > ReportLimits.MAX_NODES:
        return []
    return sorted(
        {
            ref
            for node in nodes
            if isinstance(node, dict)
            and node.get("kind") == "data"
            and isinstance(config := node.get("config"), dict)
            and isinstance(ref := config.get("operation_ref"), str)
            and len(ref) <= 120
        }
    )


def _quality(value: JsonValue) -> ReportQuality:
    if value == "OK":
        return "OK"
    if value == "MISSING":
        return "MISSING"
    if value == "STALE":
        return "STALE"
    if value == "ERROR":
        return "ERROR"
    if value == "SKIPPED":
        return "SKIPPED"
    return "UNKNOWN"


def _nodes(
    nodes: JsonValue, trace: JsonValue, operations: JsonValue, meta: ReportRunMetadata
) -> tuple[ReportNodeFact, ...] | None:
    """未知图/旧字段契约不补零；重复trace的整个节点证据按UNKNOWN处理。"""
    if (
        meta.schema_version not in (None, 1, 2)
        or not isinstance(nodes, list)
        or not nodes
        or len(nodes) > ReportLimits.MAX_NODES
    ):
        return None
    if any(
        not isinstance(node, dict)
        or not isinstance(node.get("id"), str)
        or node.get("kind")
        not in ("context", "data", "list_lookup", "feature", "ruleset", "aggregate", "output")
        for node in nodes
    ):
        return None
    ids = [node["id"] for node in nodes if isinstance(node, dict)]
    if len(set(str(value) for value in ids)) != len(ids):
        return None
    traces = (
        [entry for entry in trace if isinstance(entry, dict)] if isinstance(trace, list) else []
    )
    counts = Counter(str(entry.get("node_id")) for entry in traces)
    unique = {
        str(entry.get("node_id")): entry
        for entry in traces
        if counts[str(entry.get("node_id"))] == 1
    }
    facts: list[ReportNodeFact] = []
    total_fields = 0
    for node in nodes:
        if not isinstance(node, dict) or node.get("kind") not in ("data", "feature", "list_lookup"):
            continue
        node_id, kind = str(node["id"]), node["kind"]
        if not node_id or len(node_id) > 64:
            return None
        if kind == "list_lookup":
            # 名单只有实时查询节点质量，没有普通历史特征字段；明确空分母，不能虚构字段成功。
            facts.append(
                ReportNodeFact(
                    node_id=node_id,
                    kind="list_lookup",
                    status=_quality(unique.get(node_id, {}).get("status")),
                    fields=(),
                    field_contract_known=True,
                )
            )
            continue
        config = node.get("config")
        field_names: JsonValue = None
        owner = node_id
        if meta.schema_version == 2 and isinstance(config, dict):
            if kind == "feature" and isinstance(fields := config.get("features"), dict):
                field_names = list(fields)
            elif kind == "data" and isinstance(operations, dict):
                owner = str(config.get("operation_ref"))
                field_names = operations.get(owner)
        known = isinstance(field_names, list) and all(isinstance(name, str) for name in field_names)
        names = (
            [str(name) for name in field_names] if known and isinstance(field_names, list) else []
        )
        total_fields += len(names)
        if total_fields > ReportLimits.MAX_FIELDS:
            # 字段声明超限不能把已读部分伪装为完整分母。
            return None
        entry = unique.get(node_id, {})
        fields_evidence = entry.get("field_evidence")
        qualities: list[ReportQuality] = []
        for name in names:
            quality: ReportQuality = "UNKNOWN"
            if isinstance(fields_evidence, dict) and name in fields_evidence:
                try:
                    evidence = FeatureEvidence.model_validate(fields_evidence[name])
                    reference = evidence.definition_ref
                    if (
                        reference.owner_kind == ("operation" if kind == "data" else "node")
                        and reference.owner_ref == owner
                        and reference.feature_name == name
                        and (
                            reference.bundle_digest == meta.bundle_digest
                            or (
                                kind == "data"
                                and meta.kind == "REPLAY"
                                and reference.bundle_digest == meta.replay_source_digest
                            )
                        )
                    ):
                        quality = evidence.status
                except ValidationError:
                    pass
            qualities.append(quality)
        facts.append(
            ReportNodeFact(
                node_id=node_id,
                kind="data" if kind == "data" else "feature",
                status=_quality(entry.get("status")),
                fields=tuple(qualities),
                field_contract_known=known,
            )
        )
    return tuple(facts)
