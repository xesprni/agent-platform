"""DATA_SCAN 持久游标执行；每批全部幂等接受后，才在 fenced 事务推进游标。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from itertools import batched

from pydantic import Field, JsonValue, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.connectors.base import ConnectorRegistry, FetchRequest
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, aware
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.compiler import read_path, validate_value
from agent_platform.modules.policies.schemas import ConnectionSnapshot, JsonObject, StrictModel
from agent_platform.modules.runs.business_identity import BusinessId
from agent_platform.modules.runs.schemas import (
    GenericRunCommand,
    RunClaim,
    RunLimits,
)
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.modules.schedules.models import Schedule
from agent_platform.modules.schedules.schemas import ScanCursor, ScanSpec
from agent_platform.modules.schedules.service import ScheduleService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


class ScanEvent(StrictModel):
    """源端显式提供业务编号和稳定事件 ID，两者分别关联业务对象与接受幂等。

    同事件变更业务输入必须分配新事件标识，不能用 event_id 自动填充 business_id。
    """

    event_id: str = Field(min_length=1, max_length=160)
    business_id: BusinessId
    event_time: datetime
    subject_id: str = Field(min_length=1, max_length=160)
    data: JsonObject

    @field_validator("data", mode="before")
    @classmethod
    def json_column(cls, value: object) -> object:
        """MySQL 协议的 JSON 列可能为字符串，按显式字段解码，不猜测普通字符串。"""
        if isinstance(value, str):
            return json.loads(value)
        return value

    @model_validator(mode="after")
    def aware_event(self) -> ScanEvent:
        if self.event_time.tzinfo is None:
            # MySQL DATETIME 不带时区，扫描契约显式将其解释为 UTC。
            self.event_time = self.event_time.replace(tzinfo=UTC)
        self.event_time = self.event_time.astimezone(UTC)
        return self


class DataScanRunner:
    """从固定来源读取有界批次；外部 I/O 完全位于业务事务外。"""

    def __init__(
        self, database: Database, settings: Settings, connectors: ConnectorRegistry
    ) -> None:
        self.database, self.settings, self.connectors = database, settings, connectors
        self.runs = RunService(database, settings)

    async def evaluate(self, claim: RunClaim) -> JsonObject:
        """只返回该 attempt 接受数与最终游标；崩溃重读靠稳定 request_id 去重。"""
        spec = ScanSpec.model_validate(claim.bundle["scan"])
        connection = ConnectionSnapshot.model_validate(claim.bundle["connection"])
        schedule_id = str(claim.inputs["schedule_id"])
        async with self.database.sessions() as session:
            schedule_internal_id = await session.scalar(
                select(Schedule.id).where(
                    Schedule.uid == parse_public_uid(schedule_id),
                    Schedule.tenant_id == claim.context.tenant_id,
                )
            )
        if schedule_internal_id is None:
            raise DomainError("SCAN_NOT_ACTIVE", "扫描计划不存在", 409)
        window_end = datetime.fromisoformat(str(claim.inputs["window_end"]))
        snapshots = DbSnapshotStore(self.database, claim, self.settings.payload_max_bytes)
        accepted = 0
        scenario = str(claim.bundle.get("scenario") or await self._scenario(claim))
        for _ in range(spec.max_batches):
            cursor, actor = await self._current(claim, schedule_internal_id)
            parameters: JsonObject = {
                "cursor_event_time": cursor.event_time.isoformat(),
                "cursor_event_id": cursor.event_id,
                "window_end": window_end.isoformat(),
            }
            key = "scan:" + digest(
                {
                    "cursor": cursor.model_dump(mode="json"),
                    "connection": connection.model_dump(mode="json"),
                    "operation": spec.operation.model_dump(mode="json"),
                    "window_end": window_end.isoformat(),
                }
            )
            page = await snapshots.get(key)
            if page is None:
                operation = spec.operation.model_copy(update={"max_rows": spec.batch_size})
                result = await self.connectors.get(connection.kind).fetch(
                    FetchRequest(connection=connection, operation=operation, parameters=parameters),
                    claim.context,
                )
                page = {"value": result.value, "truncated": result.truncated}
                await snapshots.put(key, page)
            value = page.get("value")
            if not isinstance(value, dict):
                raise DomainError("SCAN_RESPONSE_INVALID", "扫描数据源响应必须是对象")
            if spec.source_consistency == "watermark":
                self._validate_watermark(value, spec, window_end)
            if spec.operation.outputs:
                value = {
                    name: read_path(value, path) for name, path in spec.operation.outputs.items()
                }
            validate_value(value, spec.operation.output_schema)
            rows = value.get("rows")
            if not isinstance(rows, list):
                raise DomainError("SCAN_RESPONSE_INVALID", "扫描数据源必须返回 rows 数组")
            if not rows:
                if page.get("truncated"):
                    raise DomainError("SCAN_ROW_TOO_LARGE", "单条扫描事件超过字节预算，游标未推进")
                return {
                    "accepted_this_attempt": accepted,
                    "cursor": cursor.model_dump(mode="json"),
                    "caught_up": True,
                }
            events = self._events(rows, cursor, window_end, spec.batch_size)
            for batch in batched(events, RunLimits.SCAN_ACCEPT_BATCH):
                commands = tuple(self._command(claim, scenario, event) for event in batch)
                async with self.database.sessions.begin() as session:
                    schedule = await self._locked_schedule(
                        session, schedule_internal_id, claim, read=True
                    )
                    await self.runs.assert_fenced(session, claim)
                    actor = await ScheduleService.service_actor(session, schedule)
                    actor.require(Permission.DATA_READ)
                    await self.runs.accept_scan_batch(session, commands, actor)
                accepted += len(batch)
            last = events[-1]
            next_cursor = ScanCursor(event_time=last.event_time, event_id=last.event_id)
            async with self.database.sessions.begin() as session:
                schedule = await self._locked_schedule(session, schedule_internal_id, claim)
                await self.runs.assert_fenced(session, claim)
                current = ScanCursor.model_validate(schedule.scan_cursor)
                if current != cursor:
                    raise DomainError("SCAN_CURSOR_CONFLICT", "扫描游标已变更", 409)
                schedule.scan_cursor = next_cursor.model_dump(mode="json")
        cursor, _ = await self._current(claim, schedule_internal_id)
        return {
            "accepted_this_attempt": accepted,
            "cursor": cursor.model_dump(mode="json"),
            "caught_up": False,
        }

    def _command(self, claim: RunClaim, scenario: str, event: ScanEvent) -> GenericRunCommand:
        schedule_id = str(claim.inputs["schedule_id"])
        payload: JsonObject = {
            **event.data,
            "request_id": f"scan:{digest({'schedule': schedule_id, 'event': event.event_id})}",
            "scenario": scenario,
            "subject_id": event.subject_id,
            "event_time": event.event_time.isoformat(),
            "data": event.data,
        }
        return GenericRunCommand(
            kind="RULE",
            mode="DATA_SCAN_EVENT",
            request_id=str(payload["request_id"]),
            business_id=event.business_id,
            scenario=str(payload["scenario"]),
            payload=payload,
            snapshot=claim.bundle["policy_bundle"],
            policy_id=str(claim.bundle["policy_id"]),
            policy_version=int(claim.bundle["policy_version"]),
            deadline_seconds=self.settings.run_deadline_seconds,
            max_attempts=int(claim.bundle["max_attempts"]),
        )

    @staticmethod
    def _validate_watermark(value: JsonObject, spec: ScanSpec, window_end: datetime) -> None:
        """只在源端保证完整摄入到窗口末尾时推进游标，最大事件时间不能替代该水位。"""
        try:
            raw = read_path(value, spec.operation.quality.watermark_path or "")
            if not isinstance(raw, str):
                raise ValueError("水位必须是 ISO 时间")
            watermark = datetime.fromisoformat(raw)
            if watermark.tzinfo is None or watermark < aware(window_end):
                raise ValueError("窗口尚未完整摄入")
        except (DomainError, ValueError) as error:
            raise DomainError(
                "SCAN_WATERMARK_STALE", "源端尚未确认扫描窗口完整，游标保持不变"
            ) from error

    async def _scenario(self, claim: RunClaim) -> str:
        from agent_platform.modules.runs.models import Run

        async with self.database.sessions() as session:
            row = await session.scalar(select(Run.scenario).where(Run.id == claim.internal_id))
            if row is None:
                raise DomainError("RUN_NOT_FOUND", "扫描运行不存在")
            return row

    async def _current(
        self, claim: RunClaim, schedule_internal_id: int
    ) -> tuple[ScanCursor, Actor]:
        async with self.database.sessions.begin() as session:
            schedule = await self._locked_schedule(session, schedule_internal_id, claim, read=True)
            await self.runs.assert_fenced(session, claim)
            actor = await ScheduleService.service_actor(session, schedule)
            actor.require(Permission.DATA_READ)
            return ScanCursor.model_validate(schedule.scan_cursor), actor

    @staticmethod
    async def _locked_schedule(
        session: AsyncSession, schedule_internal_id: int, claim: RunClaim, *, read: bool = False
    ) -> Schedule:
        row = await session.scalar(
            select(Schedule)
            .where(
                Schedule.id == schedule_internal_id, Schedule.tenant_id == claim.context.tenant_id
            )
            .with_for_update(read=read)
        )
        if row is None or row.active_run_id != claim.internal_id:
            raise DomainError("SCAN_NOT_ACTIVE", "当前扫描不再占用计划", 409)
        # 名称/暂停可以变化，但实际扫描参数只允许在上次 run 结束后更改。
        return row

    @staticmethod
    def _events(
        rows: list[JsonValue], cursor: ScanCursor, window_end: datetime, limit: int
    ) -> list[ScanEvent]:
        if len(rows) > limit:
            raise DomainError("SCAN_BATCH_TOO_LARGE", "源端返回超过批次上限")
        result: list[ScanEvent] = []
        previous = (cursor.event_time, cursor.event_id)
        for row in rows:
            try:
                event = ScanEvent.model_validate(row)
            except ValueError as error:
                raise DomainError("SCAN_EVENT_INVALID", "扫描事件结构无效，游标未推进") from error
            key = (event.event_time, event.event_id)
            if key <= previous or event.event_time > aware(window_end):
                raise DomainError("SCAN_ORDER_INVALID", "扫描事件未按稳定游标递增或超出窗口")
            previous = key
            result.append(event)
        return result
