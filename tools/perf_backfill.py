"""停写升级后按主键分页回填只读投影。可重跑，不覆盖原文，不在应用启动时执行。

部署者显式设置 AGENT_PLATFORM_DATABASE_URL 后运行 uv run python -m tools.perf_backfill。
每批事务提交，失败保留已提交批次，修复后从头重跑。验证见 sql/README.md。
"""

import asyncio
from typing import Final

from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from agent_platform.bootstrap.models import load_models
from agent_platform.bootstrap.references import ApplicationSession
from agent_platform.bootstrap.schema import explicit_url
from agent_platform.modules.changes.models import Change
from agent_platform.modules.deliveries.models import DeliveryAttempt, ResultDelivery
from agent_platform.modules.runs.models import Run


class Backfill:
    """数值父键不参与变更；固定正文仅在库内提取，不读取敏感载荷。"""

    PAGE: Final = 500

    @classmethod
    async def apply(cls, engine: AsyncEngine) -> None:
        """仅部署者选择的单一应用库。不能并行运行有写操作的服务。"""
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


async def main() -> None:
    """校验显式地址后打开一次升级专用连接池。"""
    engine = create_async_engine(explicit_url("AGENT_PLATFORM_DATABASE_URL"), hide_parameters=True)
    try:
        await Backfill.apply(engine)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
