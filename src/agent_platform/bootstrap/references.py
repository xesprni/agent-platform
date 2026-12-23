"""平台 ORM 的数字引用约束。外部连接、SDK 和独立 SQL 客户端不经过此会话。

引用写入与父行共享锁、父行删除与排他锁均在原事务完成。直接更改关联须通过
实体 flush，批量删除按已锁定的准确主键执行，避免并发时谓词命中新的父行。
"""

from collections import defaultdict
from collections.abc import Mapping
from functools import lru_cache
from itertools import batched
from typing import Final

from sqlalchemy import Column, MetaData, Table, event, inspect, select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import ORMExecuteState, Session, UOWTransaction
from sqlalchemy.sql.dml import Delete, Insert, Update


class ApplicationSession(Session):
    """平台专用会话，AsyncSession 通过同一事务的同步事件执行引用检查。"""


class ReferenceLimits:
    """控制父键查询和单次受限批删规模，与有界维护作业相容。"""

    LOOKUP_BATCH: Final = 256
    DELETE_BATCH: Final = 1000
    LOCKED_PARENTS: Final = "agent_platform.locked_parent_keys"


class References:
    """按表登记出向和入向数字引用，供不可变的 SQLAlchemy 模型复用。"""

    def __init__(self, metadata: MetaData) -> None:
        self.outgoing: dict[Table, dict[Column[int], Column[int]]] = defaultdict(dict)
        self.incoming: dict[Table, list[Column[int]]] = defaultdict(list)
        for table in metadata.sorted_tables:
            for column in table.columns:
                target = column.info.get("reference")
                if target is None:
                    continue
                parent_name, key = target.rsplit(".", 1)
                parent = metadata.tables[parent_name]
                parent_key = parent.c[key]
                if list(parent.primary_key.columns) != [parent_key]:
                    raise ValueError(f"逻辑引用目标须为单列主键：{target}")
                self.outgoing[table][column] = parent_key
                self.incoming[parent].append(column)


@lru_cache(maxsize=4)
def _references(metadata: MetaData) -> References:
    return References(metadata)


def _violation(detail: str) -> IntegrityError:
    # 延续原 ORM 调用方处理 IntegrityError 的事务契约，错误不含行值或业务正文。
    return IntegrityError(None, None, ValueError(detail))


def _restrict_removal(connection: Connection, parent: Table, keys: set[int]) -> None:
    """调用者已持有父键排他锁，用锁定读取检查最新的已提交子记录。"""
    for batch in batched(sorted(keys), ReferenceLimits.LOOKUP_BATCH):
        for column in _references(parent.metadata).incoming[parent]:
            exists = select(column).where(column.in_(batch)).limit(1).with_for_update(read=True)
            if connection.scalar(exists) is not None:
                raise _violation(f"{parent.name} 仍被 {column} 引用")


@event.listens_for(ApplicationSession, "before_flush")
def _lock_parents_before_write(session: Session, flush: UOWTransaction, instances: object) -> None:
    """先锁已知父键再写子行，避免删除者持有父 X 锁等新子行、插入者反向等父锁。

    新父子同批或关系在 flush 中才赋值时仍由 after_flush 做最终核验。
    """
    needed: dict[Column[int], set[int]] = defaultdict(set)
    for entity in (*session.new, *session.dirty):
        state = inspect(entity)
        table = state.mapper.local_table
        if not isinstance(table, Table):
            continue
        for column, parent_key in _references(table.metadata).outgoing.get(table, {}).items():
            key = state.mapper.get_property_by_column(column).key
            if state.pending or state.attrs[key].history.has_changes():
                value = state.dict.get(key)
                if value is not None:
                    needed[parent_key].add(value)
    # 先删除甲再引用乙与先删除乙再引用甲必须看到同一父键顺序。含删除键的
    # 一批直接申请排他锁，避免共享锁升级；纯引用批次仍允许其他引用并发。
    removed: dict[Column[int], set[int]] = defaultdict(set)
    for entity in session.deleted:
        state = inspect(entity)
        table = state.mapper.local_table
        if (
            isinstance(table, Table)
            and state.identity is not None
            and table in _references(table.metadata).incoming
        ):
            parent_key = next(iter(table.primary_key.columns))
            removed[parent_key].add(state.identity[0])
            needed[parent_key].add(state.identity[0])
    locked: dict[Column[int], set[int]] = defaultdict(set)
    flush.attributes[ReferenceLimits.LOCKED_PARENTS] = locked
    for parent_key in sorted(needed, key=str):
        for batch in batched(sorted(needed[parent_key]), ReferenceLimits.LOOKUP_BATCH):
            query = (
                select(parent_key)
                .where(parent_key.in_(batch))
                .order_by(parent_key)
                .with_for_update(read=removed[parent_key].isdisjoint(batch))
            )
            locked[parent_key].update(session.connection().scalars(query))


@event.listens_for(ApplicationSession, "after_flush")
def _check_flushed_references(session: Session, flush: UOWTransaction) -> None:
    """SQL 已发送且事务未提交。同一 flush 的父子行可见，失败由工作单元回滚。"""
    needed: dict[Column[int], set[int]] = defaultdict(set)
    removed: dict[Table, set[int]] = defaultdict(set)
    for state, (deleted, list_only) in flush.states.items():
        table = state.mapper.local_table
        if list_only or not isinstance(table, Table):
            continue
        references = _references(table.metadata)
        if table in references.incoming and state.identity is not None:
            key = state.mapper.get_property_by_column(next(iter(table.primary_key.columns))).key
            if deleted or state.attrs[key].history.has_changes():
                removed[table].add(state.identity[0])
        if deleted:
            continue
        for column, parent_key in references.outgoing.get(table, {}).items():
            key = state.mapper.get_property_by_column(column).key
            if state.pending or state.attrs[key].history.has_changes():
                value = state.dict.get(key)
                if value is not None:
                    needed[parent_key].add(value)

    if not needed and not removed:
        return
    connection = session.connection()
    # 已在同一事务锁定的键无需再次查询，补查只覆盖 flush 后才确定的父键。
    locked = flush.attributes.pop(ReferenceLimits.LOCKED_PARENTS, {})
    for parent_key in sorted(needed, key=str):
        for batch in batched(
            sorted(needed[parent_key] - locked.get(parent_key, set())), ReferenceLimits.LOOKUP_BATCH
        ):
            query = (
                select(parent_key)
                .where(parent_key.in_(batch))
                .order_by(parent_key)
                .with_for_update(read=True)
            )
            if set(connection.scalars(query)) != set(batch):
                raise _violation(f"引用的 {parent_key} 不存在")
    for table in sorted(removed, key=lambda item: item.name):
        _restrict_removal(connection, table, removed[table])


def _guard_delete(state: ORMExecuteState, statement: Delete, table: Table) -> None:
    """先刷出待写引用，再锁定父行及检查子记录；原删除仅可命中已检查的键。"""
    state.session.flush()
    connection = state.session.connection()
    key = next(iter(table.primary_key.columns))
    query = select(key).order_by(key).limit(ReferenceLimits.DELETE_BATCH + 1).with_for_update()
    if statement.whereclause is not None:
        query = query.where(statement.whereclause)
    parameters = state.parameters
    if parameters is not None and not isinstance(parameters, Mapping):
        raise _violation("受引用父表的批删需逐批提供一个限定条件")
    keys = set(connection.scalars(query, parameters))
    if len(keys) > ReferenceLimits.DELETE_BATCH:
        raise _violation("受引用父表的单次删除超过批量上限")
    _restrict_removal(connection, table, keys)
    state.statement = statement.where(key.in_(sorted(keys)))


def _guard_update(statement: Update, references: References, table: Table) -> None:
    """只允许具名赋值的普通字段批改。引用和受引用的主键须由实体工作单元写入。"""
    protected = {column.key for column in references.outgoing.get(table, {})}
    if table in references.incoming:
        protected.update(table.primary_key.columns.keys())
    # SQLAlchemy 2.0 的 Update 同时支持 values 与 ordered_values；公开的 whereclause
    # 不能区分 SET 字段，故在适配层读取方言共有的两种赋值集合。
    assigned = list(statement._values or ()) + [
        column for column, _ in statement._ordered_values or ()
    ]
    if protected and (
        not assigned or any(getattr(column, "key", column) in protected for column in assigned)
    ):
        raise _violation("批量修改引用或受引用主键须改用 ORM 实体")


@event.listens_for(ApplicationSession, "do_orm_execute")
def _check_bulk_write(state: ORMExecuteState) -> None:
    """覆盖绕过实体 flush 的 Session.execute 写入，包括现有运维及会话清理。"""
    statement = state.statement
    if not isinstance(statement, (Delete, Insert, Update)):
        return
    target = statement.table
    if not isinstance(target, Table):
        raise _violation("批量写入须以明确的项目表为目标")
    table = target.metadata.tables[target.key]
    references = _references(table.metadata)
    if isinstance(statement, Delete) and table in references.incoming:
        _guard_delete(state, statement, table)
    elif isinstance(statement, Insert) and table in references.outgoing:
        raise _violation("写入带引用的行须改用 ORM 实体")
    elif isinstance(statement, Update):
        if state.parameters and (table in references.incoming or table in references.outgoing):
            raise _violation("具有关联的表须在批量 UPDATE 中显式指定赋值")
        _guard_update(statement, references, table)
