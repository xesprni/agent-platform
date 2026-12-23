"""用无物理外键的 SQLite 验证平台工作单元；行锁由隔离 MySQL 用例验证。"""

import pytest
from sqlalchemy import create_engine, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError, PendingRollbackError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from agent_platform.bootstrap.references import ApplicationSession


class ReferenceFixture(DeclarativeBase):
    """独立的测试结构，不注册到平台 metadata。"""


class Parent(ReferenceFixture):
    __tablename__ = "parent"
    id: Mapped[int] = mapped_column(primary_key=True)


class Child(ReferenceFixture):
    __tablename__ = "child"
    id: Mapped[int] = mapped_column(primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(info={"reference": "parent.id"})
    label: Mapped[str] = mapped_column(default="")


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    ReferenceFixture.metadata.create_all(engine)
    try:
        with ApplicationSession(engine) as session:
            yield session
    finally:
        engine.dispose()


def test_same_flush_and_nullable_references_then_reject_dangling_update(session):
    child = Child(id=1, parent_id=10)
    session.add_all([child, Child(id=2), Parent(id=10)])
    session.commit()
    child.parent_id = 20
    session.add(Child(id=3))
    with pytest.raises(IntegrityError):
        session.flush()
    with pytest.raises(PendingRollbackError):
        session.commit()
    session.rollback()
    assert child.parent_id == 10 and session.get(Child, 3) is None
    child.parent_id = None
    session.execute(delete(Parent).where(Parent.id == 10))
    session.commit()
    assert session.get(Parent, 10) is None


def test_entity_delete_and_primary_key_change_restrict_and_rollback(session):
    parent = Parent(id=1)
    session.add_all([parent, Child(id=1, parent_id=1)])
    session.commit()
    parent.id = 2
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
    session.delete(parent)
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
    assert session.get(Parent, 1) is parent


def test_bulk_delete_sees_pending_children_and_only_deletes_its_locked_targets(session):
    session.add_all([Parent(id=1), Parent(id=2)])
    session.commit()
    session.add(Child(id=1, parent_id=1))
    with pytest.raises(IntegrityError):
        session.execute(delete(Parent))
    session.rollback()
    session.execute(delete(Parent).where(Parent.id == 2))
    session.commit()
    assert session.scalars(select(Parent.id)).all() == [1]


def test_bulk_writes_cannot_bypass_references_and_status_updates_still_work(session):
    session.add_all([Parent(id=1), Child(id=1, parent_id=1)])
    session.commit()
    for statement in (
        update(Child).values(parent_id=99),
        update(Parent).values(id=99),
        insert(Child).values(parent_id=99),
    ):
        with pytest.raises(IntegrityError):
            session.execute(statement)
    session.execute(update(Child).values(label="有效"))
    session.commit()
    assert session.scalar(select(func.count()).select_from(Child)) == 1
    assert session.get(Child, 1).label == "有效"


def test_flush_prelocks_deleted_new_and_dirty_parent_keys_together(session):
    """混合 flush 的第一次父键查询必须覆盖删除和两类引用，按键升序先取排他锁。"""
    from sqlalchemy import event

    child = Child(id=1, parent_id=1)
    session.add_all([Parent(id=key) for key in range(1, 5)] + [child])
    session.commit()
    parent = session.get(Parent, 3)
    child.parent_id = 4
    session.delete(parent)
    session.add(Child(id=2, parent_id=2))
    queries = []

    def capture(conn, cursor, statement, parameters, context, many):
        queries.append((statement, parameters, context.compiled.statement))

    event.listen(session.get_bind(), "before_cursor_execute", capture)
    session.flush()
    sql, parameters, query = queries[0]
    assert "ORDER BY parent.id" in sql and parameters == (2, 3, 4)
    assert query._for_update_arg is not None and not query._for_update_arg.read
