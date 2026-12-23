"""显式选择全新隔离验收库，测试后留给调用方销毁。禁止对已有平台库运行。

设置 AGENT_PLATFORM_MIGRATION_TEST_KIND=fresh 或 legacy 和临时应用库地址。
legacy 可预载 3fe119d 的 schema.sql，空库则构造部分执行的 P0/P1 结构。
"""

import asyncio
import os
from datetime import datetime

import pytest
from sqlalchemy import DDL, event, insert, inspect, select, update
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.backfill import Backfill
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now, new_id, utcnow
from agent_platform.bootstrap.db_errors import DatabaseErrors
from agent_platform.bootstrap.migration_lock import migration_lock
from agent_platform.bootstrap.migration_plan import MigrationRecord, revisions
from agent_platform.bootstrap.schema import SchemaError, check_schema, create_schema
from agent_platform.bootstrap.upsert import ensure_rows
from agent_platform.modules.applications.models import ApplicationRateBucket
from agent_platform.modules.changes.models import Change
from agent_platform.modules.deliveries.models import DeliveryAttempt, ResultDelivery
from agent_platform.modules.runs.models import Run
from agent_platform.modules.schedules.models import ScheduleTrigger

pytestmark = pytest.mark.integration


def _partial(connection: Connection) -> None:
    """模拟 P0 已有部分索引、P1 已加列但缺索引、P2 未执行的旧库。"""
    create_schema(connection)
    for index, name in (
        ("ix_run_kind_status_deadline", "run"),
        ("ix_result_delivery_next", "result_delivery"),
        ("ix_change_schema_created", "policy_change"),
        ("ix_change_policy_schema_created", "policy_change"),
    ):
        connection.execute(DDL(f"DROP INDEX {index} ON {name}"))
    connection.execute(DDL("ALTER TABLE policy_change DROP COLUMN schema_version"))


async def _history(database: Database) -> tuple[str, str, datetime]:
    """仅测试旧结构，使用 ORM 具名投影模拟先前版本写入的四组原文。"""
    now, profile, destination = utcnow(), new_id(), new_id()
    async with AsyncSession(database.engine) as session, session.begin():
        await session.execute(
            insert(Change).values(
                tenant_id="legacy",
                policy_id=1,
                revision=1,
                status="DRAFT",
                bundle={"schema_version": 2, "说明": "原文"},
                content_digest="x",
                created_by=1,
                created_at=now,
            )
        )
        await session.execute(
            insert(Run).values(
                tenant_id="legacy",
                client_id=1,
                actor_id=1,
                scenario="legacy",
                request_id=new_id(),
                input_digest="x",
                bundle_digest="x",
                bundle={"profile_id": profile},
                inputs={},
                permissions=[],
                status="SUCCEEDED",
                dispatch_state="DONE",
                attempt=1,
                as_of_time=now,
                next_attempt_at=now,
                created_at=now,
            )
        )
        await session.execute(
            insert(ResultDelivery).values(
                tenant_id="legacy",
                run_id=1,
                actor_id=1,
                output_id="old",
                kind="MYSQL",
                event_id=new_id(),
                target={"destination_id": destination},
                payload={},
                payload_digest="x",
                status="SENT",
                attempt=1,
                max_attempts=1,
                next_attempt_at=now,
                deadline=now,
                created_at=now,
            )
        )
        await session.execute(
            insert(DeliveryAttempt).values(delivery_id=1, attempt=1, status="SENT", started_at=now)
        )
    return profile, destination, now


async def _assert_history(database: Database, history: tuple[str, str, datetime]) -> None:
    profile, destination, started = history
    async with database.sessions() as session:
        change = (await session.scalars(select(Change))).one()
        assert change.schema_version == 2 and change.bundle == {"schema_version": 2, "说明": "原文"}
        run = (await session.scalars(select(Run))).one()
        assert run.agent_profile_ref == profile.replace("-", "") and run.bundle == {
            "profile_id": profile
        }
        delivery = (await session.scalars(select(ResultDelivery))).one()
        assert (delivery.destination_uid, delivery.last_attempt_at) == (destination, started)


async def _assert_projections(database: Database) -> None:
    """旧数据不变时三张表均零写入。区分缺失、非字符串、越界和合法 INT 边界。"""
    assert await Backfill.apply(database.engine) == 0
    for raw, expected in [
        (2147483648, None),
        (-2147483649, None),
        (2147483647, 2147483647),
        (-2147483648, -2147483648),
        ("2", None),
        (True, None),
    ]:
        async with AsyncSession(database.engine) as session, session.begin():
            await session.execute(update(Change).values(bundle={"schema_version": raw}))
            await session.execute(
                update(Run).values(bundle={"profile_id": 123}, agent_profile_ref="bad")
            )
            await session.execute(
                update(ResultDelivery).values(
                    target={"destination_id": True}, destination_uid="bad"
                )
            )
        assert await Backfill.apply(database.engine) >= 2
        assert await Backfill.apply(database.engine) == 0
        async with database.sessions() as session:
            assert await session.scalar(select(Change.schema_version)) == expected
            assert await session.scalar(select(Run.agent_profile_ref)) == "!"
            assert await session.scalar(select(ResultDelivery.destination_uid)) is None


async def _assert_locks(database: Database) -> None:
    """复用同一物理连接跨提交持锁，其他会话必须超时；异常清理后重新获取。"""
    async with migration_lock(database.engine, 1) as connection:
        await connection.commit()
        with pytest.raises(SchemaError, match="迁移锁"):
            async with migration_lock(database.engine, 0):
                pytest.fail("竞争者取得迁移锁")
    with pytest.raises(ValueError, match="测试中断"):
        async with migration_lock(database.engine, 1):
            raise ValueError("测试中断")
    async with migration_lock(database.engine, 1):
        pass


async def _assert_upsert(database: Database) -> None:
    async def debit() -> None:
        async with database.sessions.begin() as session:
            await ensure_rows(session, ApplicationRateBucket.key, [{"key": "First", "tokens": 10}])
            bucket = (
                await session.scalars(
                    select(ApplicationRateBucket)
                    .where(ApplicationRateBucket.key == "First")
                    .with_for_update()
                )
            ).one()
            bucket.tokens -= 1

    await asyncio.gather(*(debit() for _ in range(6)))
    async with database.sessions.begin() as session:
        assert await session.scalar(select(ApplicationRateBucket.tokens)) == 4
        await ensure_rows(session, ApplicationRateBucket.key, [{"key": "first", "tokens": 1}])
        assert len((await session.scalars(select(ApplicationRateBucket))).all()) == 2
        assert abs((await database_now(session) - utcnow()).total_seconds()) < 10
    async with database.sessions.begin() as owner, database.sessions.begin() as competitor:
        await owner.scalar(
            select(ApplicationRateBucket)
            .where(ApplicationRateBucket.key == "First")
            .with_for_update()
        )
        async with asyncio.timeout(3):
            assert (
                await competitor.scalars(
                    select(ApplicationRateBucket.key).with_for_update(skip_locked=True)
                )
            ).all() == ["first"]


async def _assert_filtered_unique(database: Database) -> None:
    now = utcnow()
    async with AsyncSession(database.engine) as session:
        for planned in (None, None, now):
            session.add(
                ScheduleTrigger(
                    schedule_id=1,
                    revision=1,
                    trigger_key=new_id(),
                    input_digest="x",
                    scheduled_for=planned,
                    window_start=now,
                    window_end=now,
                    status="test",
                    details={},
                )
            )
        await session.flush()
        session.add(
            ScheduleTrigger(
                schedule_id=1,
                revision=1,
                trigger_key=new_id(),
                input_digest="x",
                scheduled_for=now,
                window_start=now,
                window_end=now,
                status="test",
                details={},
            )
        )
        with pytest.raises(IntegrityError) as duplicate:
            await session.flush()
        assert DatabaseErrors.code(duplicate.value) in DatabaseErrors.DUPLICATE
        await session.rollback()


async def test_startup_contract() -> None:
    kind = os.getenv("AGENT_PLATFORM_MIGRATION_TEST_KIND")
    if kind not in {"fresh", "legacy"}:
        pytest.skip("需要显式选择一次性双库迁移验收环境")
    settings = Settings(_env_file=None)
    url = make_url(settings.database_url)
    assert url.host in {"127.0.0.1", "localhost"} and (url.database or "").startswith(
        "ap_migration_"
    )
    database = Database(settings)
    history = None
    try:
        async with database.engine.begin() as connection:
            known = await connection.run_sync(lambda conn: set(inspect(conn).get_table_names()))
            assert not known or (
                kind == "legacy" and "schema_migration" not in known and "run" in known
            )
            if kind == "legacy" and not known:
                await connection.run_sync(_partial)
        if kind == "legacy":
            history = await _history(database)
        disabled = Database(settings.model_copy(update={"database_auto_migrate": False}))
        try:
            with pytest.raises(SchemaError):
                await disabled.prepare()
        finally:
            await disabled.close()
        await _assert_locks(database)

        def interrupt(conn, cursor, statement, parameters, context, executemany):
            if "CREATE INDEX ix_run_kind_status_deadline" in statement:
                raise SQLAlchemyError("测试中断")

        event.listen(database.engine.sync_engine, "before_cursor_execute", interrupt)
        try:
            with pytest.raises(SchemaError, match="SQL"):
                await database.prepare()
        finally:
            event.remove(database.engine.sync_engine, "before_cursor_execute", interrupt)
        await asyncio.gather(*(database.prepare() for _ in range(3)))
        async with database.engine.begin() as connection:
            await connection.run_sync(check_schema)
        if history:
            await _assert_history(database, history)
            await _assert_projections(database)
        statements: list[str] = []

        def capture(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement.lower())

        event.listen(database.engine.sync_engine, "before_cursor_execute", capture)
        try:
            await database.prepare()
        finally:
            event.remove(database.engine.sync_engine, "before_cursor_execute", capture)
        assert all(
            "lock" not in stmt and stmt.lstrip().startswith(("select", "show full tables"))
            for stmt in statements
        )
        async with database.sessions() as session:
            records = (
                await session.scalars(select(MigrationRecord).order_by(MigrationRecord.version))
            ).all()
            assert [item.checksum for item in records] == [
                step.checksum for step in revisions(url.get_backend_name() == "mssql")
            ]
        await _assert_upsert(database)
        await _assert_filtered_unique(database)
        async with database.sessions.begin() as session:
            await session.execute(
                update(MigrationRecord)
                .where(MigrationRecord.version == 1)
                .values(checksum="corrupt")
            )
        with pytest.raises(SchemaError, match="校验和"):
            await database.prepare()
    finally:
        await database.close()
