"""结构升级后按主键分页重算只读投影。每批独立提交，不覆盖原始证据，失败可重跑。"""

import logging
from typing import Final

from sqlalchemy import CursorResult, and_, case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, async_sessionmaker

from agent_platform.bootstrap.models import load_models
from agent_platform.bootstrap.references import ApplicationSession
from agent_platform.modules.changes.models import Change
from agent_platform.modules.deliveries.models import DeliveryAttempt, ResultDelivery
from agent_platform.modules.runs.models import Run

logger = logging.getLogger(__name__)


class Backfill:
    """数值父键不参与变更；固定正文仅在库内提取，不读取敏感载荷。"""

    PAGE: Final = 500
    MIN_VERSION: Final = -(2**31)
    MAX_VERSION: Final = 2**31 - 1

    @classmethod
    async def apply(cls, engine: AsyncEngine | AsyncConnection) -> int:
        """调用方持有会话锁并停写。返回实际变更的总行数，零差异重跑不触发行更新。"""
        load_models()
        sessions = async_sessionmaker(engine, sync_session_class=ApplicationSession)
        profile_field = Run.bundle["profile_id"]
        profile = case((func.json_type(profile_field) == "STRING", profile_field.as_string()))
        normalized = func.replace(profile, "-", "")
        profile_ref = case(
            # 非字符串的损坏标识不能误判成无绑定旧运行。
            (func.coalesce(func.json_type(profile_field), "NULL") == "NULL", None),
            (func.char_length(normalized) == 32, normalized),
            else_="!",
        )
        destination_field = ResultDelivery.target["destination_id"]
        destination = case(
            (func.json_type(destination_field) == "STRING", destination_field.as_string())
        )
        destination_uid = case((func.char_length(destination) == 36, destination))
        most_recent = (
            select(func.max(DeliveryAttempt.started_at))
            .where(DeliveryAttempt.delivery_id == ResultDelivery.id)
            .correlate(ResultDelivery)
            .scalar_subquery()
        )
        schema = Change.bundle["schema_version"]
        # 超长无符号整数转换为 MySQL SIGNED 会回绕，先按十进制位数排除。
        version = case(
            (
                and_(
                    func.json_type(schema) == "INTEGER",
                    func.char_length(schema.as_string()) <= len(str(cls.MIN_VERSION)),
                    schema.as_integer().between(cls.MIN_VERSION, cls.MAX_VERSION),
                ),
                schema.as_integer(),
            )
        )
        changed = 0
        for model, statement in (
            (
                Change,
                update(Change)
                .where(Change.schema_version.is_distinct_from(version))
                .values(schema_version=version),
            ),
            (
                Run,
                update(Run)
                .where(Run.agent_profile_ref.is_distinct_from(profile_ref))
                .values(agent_profile_ref=profile_ref),
            ),
            (
                ResultDelivery,
                update(ResultDelivery)
                .where(
                    or_(
                        ResultDelivery.destination_uid.is_distinct_from(destination_uid),
                        ResultDelivery.last_attempt_at.is_distinct_from(most_recent),
                    )
                )
                .values(destination_uid=destination_uid, last_attempt_at=most_recent),
            ),
        ):
            last = 0
            total = 0
            while True:
                async with sessions.begin() as session:
                    ids = (
                        await session.scalars(
                            select(model.id)
                            .where(model.id > last)
                            .order_by(model.id)
                            .limit(cls.PAGE)
                        )
                    ).all()
                    if not ids:
                        break
                    result = await session.execute(
                        statement.where(model.id.in_(ids)).execution_options(
                            synchronize_session=False
                        )
                    )
                    last = ids[-1]
                    if not isinstance(result, CursorResult):
                        raise RuntimeError("回填未返回更新行数")
                    total += result.rowcount
            logger.info("历史投影 %s 变更 %d 行", model.__tablename__, total)
            changed += total
        return changed
