"""双库实测锁互斥、认证并发、JSON 标量和字面搜索。复用独立租户与真实 ORM 会话。"""

import asyncio
import json
from datetime import timedelta

import pytest
from sqlalchemy import JSON, String, cast, delete, func, literal, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from test_agent_management_usage import accepted
from test_core import core as core

from agent_platform.bootstrap.database import Database, new_id, utcnow
from agent_platform.bootstrap.db_errors import DatabaseErrors
from agent_platform.bootstrap.migration_lock import migration_lock
from agent_platform.bootstrap.sdk_schema import SdkSchemaService, SdkSchemaSettings
from agent_platform.modules.agents.usage import AgentUsageService
from agent_platform.modules.deliveries.models import ResultDelivery
from agent_platform.modules.deliveries.schemas import DeliveryQuery
from agent_platform.modules.deliveries.service import DeliveryService
from agent_platform.modules.identity.schemas import LoginCommand
from agent_platform.modules.identity.session_models import AuthThrottle
from agent_platform.modules.identity.session_service import SessionService
from agent_platform.modules.identity.tokens import opaque_digest
from agent_platform.modules.runs.models import Run, RunSnapshot
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def _parent(database: Database, tenant: str) -> int:
    """构造没有其他子记录的测试父行，子行写入和父行删除都走引用守卫。"""
    now = utcnow()
    async with AsyncSession(database.engine) as session, session.begin():
        row = Run(
            tenant_id=tenant,
            client_id=1,
            actor_id=1,
            scenario="guard",
            request_id=new_id(),
            input_digest="x",
            bundle_digest="x",
            bundle={},
            inputs={},
            permissions=[],
            status="SUCCEEDED",
            dispatch_state="DONE",
            attempt=1,
            as_of_time=now,
            next_attempt_at=now,
            created_at=now,
            result=None,
        )
        session.add(row)
        await session.flush()
        return row.id


@pytest.mark.parametrize("delete_first", [True, False])
async def test_parent_delete_and_child_insert_are_serial(core, delete_first):
    db, _, actor = core
    key = await _parent(db, actor.tenant_id)
    entered = asyncio.Event()
    release = asyncio.Event()

    async def write(delete_parent: bool, first: bool):
        async with db.sessions.begin() as session:
            if delete_parent:
                await session.execute(delete(Run).where(Run.id == key))
            else:
                session.add(RunSnapshot(run_id=key, snapshot_key="sample", payload={}, attempt=1))
                await session.flush()
            if first:
                entered.set()
                await release.wait()

    async with asyncio.timeout(10):
        owner = asyncio.create_task(write(delete_first, True))
        await entered.wait()
        other = asyncio.create_task(write(not delete_first, False))
        await asyncio.sleep(0.15)
        assert not other.done()
        release.set()
        await owner
        with pytest.raises(IntegrityError) as error:
            await other
        assert isinstance(error.value.orig, ValueError)
    async with db.sessions() as session:
        assert (await session.get(Run, key) is None) == delete_first
        assert (
            await session.scalar(select(RunSnapshot).where(RunSnapshot.run_id == key)) is None
        ) == delete_first


async def test_parallel_first_login(core):
    db, settings, actor = core
    account = new_id()

    async def login():
        async with db.sessions() as session:
            auth = SessionService(session, settings)
            with pytest.raises(DomainError) as failed:
                await auth.login(
                    LoginCommand(username=account, password=new_id(), tenant_id=actor.tenant_id)
                )
            assert failed.value.code == auth.invalid().code

    await asyncio.gather(*(login() for _ in range(4)))
    keys = [
        opaque_digest(f"{actor.tenant_id}:account:{actor.tenant_id}:{account}"),
        opaque_digest(f"{actor.tenant_id}:source:internal"),
    ]
    async with db.sessions() as session:
        assert (
            await session.scalars(
                select(AuthThrottle.attempts).where(AuthThrottle.bucket_hash.in_(keys))
            )
        ).all() == [4, 4]


async def test_usage_scalar_preview_and_message_search(core):
    db, _, actor = core
    _, _, claim, _, config = await accepted(core, context_token_budget=128000)
    now = utcnow()
    async with db.sessions.begin() as session:
        view = await AgentUsageService(session).read(claim.run_id, actor)
        assert view.instrumentation == "physical_requests"
        assert view.fixed_limits["context_token_budget"] == config.memory.context_token_budget
        session.add(
            ResultDelivery(
                tenant_id=actor.tenant_id,
                run_id=claim.internal_id,
                actor_id=actor.internal_id,
                output_id="review",
                kind="mysql",
                event_id=new_id(),
                target={},
                payload={"result": "标量[^a]%_/"},
                payload_digest="x",
                max_attempts=1,
                next_attempt_at=now,
                deadline=now + timedelta(minutes=1),
            )
        )
    result = await DeliveryService(db).list(
        DeliveryQuery(run_id=claim.run_id, message="[^a]%_/"), actor
    )
    assert result["total"] == 1
    assert "标量[^a]%_/" in result["items"][0]["message_preview"]


async def test_literal_wildcards_with_statement_cache(core):
    db, _, _ = core
    async with db.sessions() as session:
        for term in ("[", "]", "[^a]", "%", "_", "/", "/[", "[ab]"):
            for method in ("contains", "startswith", "endswith"):
                for value in (term, "b"):
                    condition = getattr(literal(value), method)(term, autoescape=True)
                    assert (await session.scalar(select(literal(1)).where(condition))) == (
                        1 if value == term else None
                    )


async def test_cancelled_lock_is_released(core):
    db, _, _ = core
    locked = asyncio.Event()

    async def wait():
        async with migration_lock(db.engine, 2):
            locked.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(wait())
    await asyncio.wait_for(locked.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with migration_lock(db.engine, 2):
        pass


async def test_json_null_and_missing_paths(core):
    db, _, actor = core
    key = await _parent(db, actor.tenant_id)
    async with db.sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == key).values(result=JSON.NULL))
        assert await session.scalar(select(cast(Run.result, String)).where(Run.id == key)) == "null"
        if db.engine.dialect.name == "mssql":
            for raw in ("null", "42", '"标量"', "{损坏", None, "[]", "{}"):
                row = (
                    await session.execute(
                        select(
                            func.json_keys(literal(raw, String)),
                            func.json_length(literal(raw, String)),
                            func.json_keys(literal(raw, String), "$.missing"),
                            func.json_length(literal(raw, String), "$.missing"),
                        )
                    )
                ).one()
                assert tuple(row) == (
                    ("[]", 0, None, None) if raw in ("[]", "{}") else (None, None, None, None)
                )
            for value in (None, 42, "文本", {"checks": [None, 1, "abc"]}):
                await session.execute(
                    update(Run)
                    .where(Run.id == key)
                    .values(result=JSON.NULL if value is None else value)
                )
                row = (
                    await session.execute(
                        select(
                            func.json_type(Run.result["a"]),
                            func.json_length(Run.result, "$.a"),
                            func.json_keys(Run.result["a"]),
                            func.json_contains(Run.result, json.dumps("b")),
                            func.json_overlaps(
                                func.json_extract(Run.result, "$.checks[*].samples[*].run_id"),
                                '["id"]',
                            ),
                        ).where(Run.id == key)
                    )
                ).one()
                assert tuple(row) == (None, None, None, 0, 0)
        else:
            assert (
                await session.scalar(
                    select(func.json_length(Run.result, "$.a")).where(Run.id == key)
                )
                is None
            )


async def test_statement_timeout_and_connection_reuse(core):
    db, settings, actor = core
    key = await _parent(db, actor.tenant_id)
    limited = Database(
        settings.model_copy(
            update={
                "database_statement_timeout_seconds": 1,
                "db_pool_size": 1,
                "db_max_overflow": 0,
            }
        )
    )
    try:
        stmt = select(Run.id).where(Run.id == key).with_for_update()
        async with db.sessions.begin() as owner:
            await owner.scalar(stmt)
            async with asyncio.timeout(8):
                if db.engine.dialect.name == "mssql":
                    with pytest.raises(DBAPIError) as failure:
                        async with limited.sessions.begin() as waiter:
                            await waiter.scalar(stmt)
                    assert DatabaseErrors.connection_lost(failure.value)
                else:
                    with pytest.raises(TimeoutError):
                        async with asyncio.timeout(0.25), limited.sessions.begin() as waiter:
                            await waiter.scalar(stmt)
        async with limited.sessions.begin() as waiter:
            assert await waiter.scalar(stmt) == key
    finally:
        await limited.close()


async def test_sdk_timeout_releases_connection(core):
    """总预算覆盖持锁后的初始化工作。取消时放弃物理连接，下一持有者仍可取锁。"""
    db, _, _ = core
    service = SdkSchemaService(db.engine, SdkSchemaSettings(initialize_timeout_seconds=0.5))
    started = asyncio.Event()

    async def blocked(connection):
        started.set()
        await asyncio.Event().wait()

    service.initialize_on = blocked
    async with asyncio.timeout(5):
        with pytest.raises(DomainError) as failure:
            await service.initialize()
    assert started.is_set() and failure.value.code == "SDK_INITIALIZATION_FAILED"
    async with migration_lock(db.engine, 1):
        pass


async def test_mixed_delete_and_insert_lock_parents_in_one_order(core):
    """相反方向删除与引用共用同一全序。输家只能收到引用拒绝，不能死锁或留下悬挂子行。"""
    db, _, actor = core
    left, right = [await _parent(db, actor.tenant_id) for _ in range(2)]
    barrier = asyncio.Barrier(2)

    async def swap(remove, keep):
        try:
            async with db.sessions.begin() as session:
                parent = await session.get(Run, remove)
                await session.delete(parent)
                session.add(RunSnapshot(run_id=keep, snapshot_key="paired", payload={}, attempt=1))
                await barrier.wait()
                await session.flush()
            return keep
        except IntegrityError as error:
            assert isinstance(error.orig, ValueError)
            return None

    async with asyncio.timeout(10):
        results = await asyncio.gather(swap(left, right), swap(right, left))
    assert results.count(None) == 1
    survivor = next(key for key in results if key is not None)
    async with db.sessions() as session:
        assert list(await session.scalars(select(Run.id).where(Run.id.in_([left, right])))) == [
            survivor
        ]
        children = select(RunSnapshot.run_id).where(RunSnapshot.run_id.in_([left, right]))
        assert list(await session.scalars(children)) == [survivor]


async def test_diagnostic_like_key_does_not_mask_real_duplicate(core):
    db, _, actor = core
    key = await _parent(db, actor.tenant_id)
    async with db.sessions.begin() as session:
        session.add(
            RunSnapshot(run_id=key, snapshot_key="(1205) (SQLFake) user", payload={}, attempt=1)
        )
    with pytest.raises(IntegrityError) as failure:
        async with db.sessions.begin() as session:
            session.add(
                RunSnapshot(run_id=key, snapshot_key="(1205) (SQLFake) user", payload={}, attempt=1)
            )
    assert DatabaseErrors.code(failure.value) in DatabaseErrors.DUPLICATE
    assert not DatabaseErrors.is_lock(failure.value)
