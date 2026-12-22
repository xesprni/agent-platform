"""可测试的日历计算，输出统一 UTC，DST 策略明确且不依赖宿主时区。"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from croniter import CroniterBadDateError, croniter

from agent_platform.bootstrap.database import aware
from agent_platform.modules.schedules.schemas import TimetableSpec
from agent_platform.shared.contracts import DomainError


class ScheduleLimits:
    """限制每轮数据库/CPU 扫描规模，避免长停机触发无界追赶。"""

    TICK_BATCH: Final = 100
    CRON_SEARCH: Final = 1000
    COUNT_SEARCH: Final = 1000
    REPORT_DRAFTS: Final = 100


@dataclass(frozen=True)
class DueWindow:
    """仅补最新逻辑时刻；较早区间整体标记漏轮跳过。"""

    scheduled_for: datetime
    next_run_at: datetime
    skipped_from: datetime | None = None
    skipped_to: datetime | None = None
    skipped_count: int | None = None


class ScheduleClock:
    """interval 按 UTC 间隔；cron 按 IANA 本地墙钟，每个重复时刻只执行第一次。"""

    def next(self, spec: TimetableSpec, after: datetime) -> datetime:
        """返回严格晚于 after 的合法逻辑时刻。"""
        after = aware(after)
        if spec.schedule_type == "interval":
            return after + timedelta(seconds=spec.interval_seconds or 1)
        return self._cron(spec, after, forward=True)

    def _cron(self, spec: TimetableSpec, anchor: datetime, *, forward: bool) -> datetime:
        zone = ZoneInfo(spec.timezone)
        local_time = aware(anchor).astimezone(zone)
        local = local_time.replace(tzinfo=None)
        if not forward and local_time.fold:
            # 回拨后的第二段墙钟仍需搜索已经发生的第一段较晚时刻。
            first_offset = local_time.replace(fold=0).utcoffset() or timedelta()
            second_offset = local_time.utcoffset() or timedelta()
            local += first_offset - second_offset
        iterator = croniter(
            spec.cron_expression or "",
            local + (timedelta(microseconds=1) if not forward else timedelta()),
        )
        for _ in range(ScheduleLimits.CRON_SEARCH):
            try:
                candidate = iterator.get_next(datetime) if forward else iterator.get_prev(datetime)
            except CroniterBadDateError as error:
                raise DomainError(
                    "CRON_SEARCH_EXHAUSTED", "cron 表达式没有可用的执行日期", 422
                ) from error
            utc = candidate.replace(tzinfo=zone, fold=0).astimezone(UTC)
            if utc.astimezone(zone).replace(tzinfo=None) != candidate:
                continue
            if (forward and utc > aware(anchor)) or (not forward and utc <= aware(anchor)):
                return utc
        raise DomainError("CRON_SEARCH_EXHAUSTED", "无法在有界搜索内计算 cron 时间", 422)

    def due(self, spec: TimetableSpec, first_due: datetime, now: datetime) -> DueWindow:
        """返回应补的一轮及明确跳过区间；复杂 cron 超过计数预算时不伪造精确次数。"""
        first_due, now = aware(first_due), aware(now)
        if first_due > now:
            raise DomainError("SCHEDULE_NOT_DUE", "计划尚未到期")
        if spec.schedule_type == "interval":
            interval = spec.interval_seconds or 1
            skipped = int((now - first_due).total_seconds() // interval)
            latest = first_due + timedelta(seconds=skipped * interval)
            return DueWindow(
                latest,
                latest + timedelta(seconds=interval),
                first_due if skipped else None,
                latest - timedelta(seconds=interval) if skipped else None,
                skipped,
            )
        latest = max(first_due, self._cron(spec, now, forward=False))
        if latest == first_due:
            return DueWindow(latest, self.next(spec, latest), skipped_count=0)
        cursor, count = first_due, 0
        while cursor < latest and count < ScheduleLimits.COUNT_SEARCH:
            cursor = self.next(spec, cursor)
            count += 1
        skipped_to = self._cron(spec, latest - timedelta(microseconds=1), forward=False)
        return DueWindow(
            latest,
            self.next(spec, latest),
            first_due,
            skipped_to,
            count if cursor == latest else None,
        )

    def preview(self, spec: TimetableSpec, after: datetime, count: int = 5) -> list[str]:
        """预览与实际 tick 使用同一算法，不展示另一种 cron 语义。"""
        result = []
        for _ in range(min(count, 20)):
            after = self.next(spec, after)
            result.append(after.isoformat())
        return result
