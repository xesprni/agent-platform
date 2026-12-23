"""结构升级后按主键分页重算只读投影。每批独立提交，不覆盖原始证据，失败可重跑。"""

from typing import Final

from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, async_sessionmaker

from agent_platform.bootstrap.models import load_models
from agent_platform.bootstrap.references import ApplicationSession
from agent_platform.modules.changes.models import Change
from agent_platform.modules.deliveries.models import DeliveryAttempt, ResultDelivery
from agent_platform.modules.runs.models import Run


class Backfill:
    """数值父键不参与变更；固定正文仅在库内提取，不读取敏感载荷。"""

    PAGE: Final = 500

    @classmethod
    async def apply(cls, engine: AsyncEngine | AsyncConnection) -> None:
        """调用方负责持有会话级迁移锁，升级旧库须先停旧版本写入。"""
        load_models()
        sessions = async_sessionmaker(engine, sync_session_class=ApplicationSession)
        profile = Run.bundle["profile_id"].as_string()
        normalized = func.replace(profile, "-", "")
        profile_ref = case(
            (profile.is_(None), None),
            (func.char_length(normalized) == 32, normalized),
            else_="!",
        )
        destination = ResultDelivery.target["destination_id"].as_string()
        most_recent = (
            select(func.max(DeliveryAttempt.started_at))
            .where(DeliveryAttempt.delivery_id == ResultDelivery.id)
            .correlate(ResultDelivery)
            .scalar_subquery()
        )
        schema = Change.bundle["schema_version"]
        for model, statement in (
            (
                Change,
                update(Change).values(
                    schema_version=case((func.json_type(schema) == "INTEGER", schema.as_integer()))
                ),
            ),
            (Run, update(Run).values(agent_profile_ref=profile_ref)),
            (
                ResultDelivery,
                update(ResultDelivery).values(
                    destination_uid=case((func.char_length(destination) == 36, destination)),
                    last_attempt_at=most_recent,
                ),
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
                    await session.execute(
                        statement.where(model.id.in_(ids)).execution_options(
                            synchronize_session=False
                        )
                    )
                    last = ids[-1]
                    total += len(ids)
            print(f"{model.__tablename__} 已核对 {total} 行")
