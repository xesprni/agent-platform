"""名单应用服务；业务修改、定义修订和审计由同一短事务原子提交。"""

from datetime import UTC

from pydantic import JsonValue, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import aware, database_now, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid, revision_pairs
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.lists.contracts import (
    CreateListCommand,
    CreateListEntryCommand,
    DeleteListCommand,
    DeleteListEntryCommand,
    ListDefinition,
    ListEntryPage,
    ListEntryQuery,
    ListEntryView,
    ListErrorCode,
    ListKind,
    ListLimits,
    ListMatchResult,
    ListPage,
    ListQuery,
    ListView,
    MatchListQuery,
    PolicyListBinding,
    UpdateListCommand,
    UpdateListEntryCommand,
)
from agent_platform.modules.lists.keys import ListKeyCodec, definition_digest
from agent_platform.modules.lists.models import ManagedList, ManagedListEntry, ManagedListRevision
from agent_platform.modules.lists.repository import ListRepository
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JSON_OBJECT_LIST_ADAPTER


class ListService:
    """默认独立提交；autocommit=False 仅 flush，供 Agent 父事务连同回执提交。

    所有成员写入与一致性查询先锁名单行，READ COMMITTED 下也不会将旧修订与
    新成员内容拼成一份证据。事务内只做 ORM/本地校验，不等待 Redis 或模型。
    """

    def __init__(self, session: AsyncSession, *, autocommit: bool = True) -> None:
        self.session = session
        self.repository = ListRepository(session)
        self.autocommit = autocommit

    async def _finish(self) -> None:
        await self.session.flush()
        if self.autocommit:
            await self.session.commit()

    @staticmethod
    def _definition(row: ManagedList) -> ListDefinition:
        return ListDefinition.model_validate(
            {"fields": row.fields, "match_fields": row.match_fields}
        )

    @classmethod
    def view(cls, row: ManagedList) -> ListView:
        """在事务内构造脱离 ORM 的明确投影，不触发延迟加载。"""
        definition = cls._definition(row)
        binding = PolicyListBinding(
            **definition.model_dump(),
            list_id=row.uid,
            revision=row.revision,
            kind=ListKind(row.kind),
            contract_digest=row.contract_digest,
        )
        return ListView(
            **definition.model_dump(),
            id=row.uid,
            code=row.code,
            name=row.name,
            kind=ListKind(row.kind),
            description=row.description,
            enabled=row.enabled,
            revision=row.revision,
            data_revision=row.data_revision,
            contract_digest=row.contract_digest,
            binding=binding,
            created_at=aware(row.created_at),
            updated_at=aware(row.updated_at),
            deleted_at=aware(row.deleted_at) if row.deleted_at else None,
        )

    @staticmethod
    def entry_view(row: ManagedListEntry, list_uid: str) -> ListEntryView:
        """成员正文只由 DATA_READ 授权入口投影。"""
        return ListEntryView(
            id=row.uid,
            list_id=list_uid,
            values=row.values,
            revision=row.revision,
            reason=row.reason,
            source=row.source,
            enabled=row.enabled,
            expires_at=aware(row.expires_at) if row.expires_at else None,
            created_at=aware(row.created_at),
            updated_at=aware(row.updated_at),
            deleted_at=aware(row.deleted_at) if row.deleted_at else None,
        )

    @staticmethod
    def _require_read(actor: Actor, *, data: bool = False, edit: bool = False) -> None:
        actor.require(Permission.READ)
        if data:
            actor.require(Permission.DATA_READ)
        if edit:
            actor.require(Permission.EDIT)

    @staticmethod
    def _assert_revision(actual: int, expected: int) -> None:
        if actual != expected:
            raise DomainError("REVISION_CONFLICT", "数据已被修改，请重新读取后合并", 409)

    async def _record_definition(self, row: ManagedList, actor: Actor, action: str) -> ListView:
        await self.session.flush()
        result = self.view(row)
        document = JSON_OBJECT_ADAPTER.validate_python(result.model_dump(mode="json"))
        self.session.add(
            ManagedListRevision(
                tenant_id=actor.tenant_id,
                list_id=row.id,
                revision=row.revision,
                definition=document,
                created_by=actor.internal_id,
                created_at=row.updated_at,
            )
        )
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action=action,
                resource_id=row.uid,
                payload={
                    "revision": row.revision,
                    "data_revision": row.data_revision,
                    "definition": document,
                },
            ),
        )
        await self._finish()
        return result

    async def create(self, command: CreateListCommand, actor: Actor) -> ListView:
        """创建名单；重复业务标识拒绝，不能覆盖已存在或历史名单。"""
        self._require_read(actor, edit=True)
        existing = await self.session.scalar(
            select(ManagedList.id).where(
                ManagedList.tenant_id == actor.tenant_id, ManagedList.code == command.code
            )
        )
        if existing:
            raise InputRejectedError(ListErrorCode.CODE_DUPLICATE, "名单业务标识已存在", 409)
        now = await database_now(self.session)
        definition = ListDefinition(fields=command.fields, match_fields=command.match_fields)
        row = ManagedList(
            uid=new_id(),
            tenant_id=actor.tenant_id,
            code=command.code,
            name=command.name,
            kind=command.kind.value,
            description=command.description,
            enabled=command.enabled,
            revision=1,
            data_revision=1,
            fields=JSON_OBJECT_LIST_ADAPTER.validate_python(
                [field.model_dump(mode="json") for field in command.fields]
            ),
            match_fields=list(command.match_fields),
            contract_digest=definition_digest(command.kind, definition),
            created_by=actor.internal_id,
            updated_by=actor.internal_id,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        return await self._record_definition(row, actor, "list.create")

    async def get(self, list_id: str, actor: Actor, *, revision: int | None = None) -> ListView:
        """当前定义或精确历史修订；不存在不回退最新。"""
        self._require_read(actor)
        if revision is not None:
            row = await self.repository.get(list_id, actor.tenant_id, include_deleted=True)
            stored = await self.repository.revision(row.id, revision, actor.tenant_id)
            return ListView.model_validate(stored.definition)
        return self.view(await self.repository.get(list_id, actor.tenant_id))

    async def list(
        self, query: ListQuery, actor: Actor, *, selected_ids: tuple[str, ...] | None = None
    ) -> ListPage:
        """有界授权目录；空 selected_ids 表示没有可见名单。"""
        self._require_read(actor)
        rows, total = await self.repository.list(query, actor.tenant_id, selected_ids)
        return ListPage(items=[self.view(row) for row in rows], total=total)

    async def update(self, list_id: str, command: UpdateListCommand, actor: Actor) -> ListView:
        """CAS 修改定义；有成员时只允许兼容扩展，不做全量数据迁移。"""
        self._require_read(actor, edit=True)
        row = await self.repository.get(list_id, actor.tenant_id, lock=True)
        self._assert_revision(row.revision, command.expected_revision)
        previous = self._definition(row)
        try:
            following = ListDefinition(
                fields=command.fields if command.fields is not None else previous.fields,
                match_fields=command.match_fields
                if command.match_fields is not None
                else previous.match_fields,
            )
        except ValidationError:
            raise InputRejectedError(ListErrorCode.FIELD_INVALID, "更新后的名单字段与匹配键不一致", 422) from None
        prior_fields = {field.name: field for field in previous.fields}
        next_fields = {field.name: field for field in following.fields}
        incompatible = (
            previous.match_fields != following.match_fields
            or any(
                name not in next_fields
                or next_fields[name].type != field.type
                or (not field.required and next_fields[name].required)
                for name, field in prior_fields.items()
            )
            or any(
                field.required for name, field in next_fields.items() if name not in prior_fields
            )
        )
        if incompatible and await self.repository.has_entries(row.id, actor.tenant_id):
            raise InputRejectedError(
                ListErrorCode.SCHEMA_IN_USE, "名单已有成员，破坏性字段或匹配键变更请使用新名单", 409
            )
        for name in ("name", "kind", "description", "enabled"):
            value = getattr(command, name)
            if value is not None:
                setattr(row, name, value.value if isinstance(value, ListKind) else value)
        row.fields = JSON_OBJECT_LIST_ADAPTER.validate_python(
            [field.model_dump(mode="json") for field in following.fields]
        )
        row.match_fields = list(following.match_fields)
        row.contract_digest = definition_digest(ListKind(row.kind), following)
        row.revision += 1
        row.data_revision += 1
        row.updated_by, row.updated_at = actor.internal_id, await database_now(self.session)
        return await self._record_definition(row, actor, "list.update")

    async def delete(self, list_id: str, command: DeleteListCommand, actor: Actor) -> ListView:
        """软删除只阻止未来查询，不删除历史修订和运行证据。"""
        self._require_read(actor, edit=True)
        row = await self.repository.get(list_id, actor.tenant_id, lock=True)
        self._assert_revision(row.revision, command.expected_revision)
        row.revision += 1
        row.data_revision += 1
        row.enabled = False
        row.updated_by, row.updated_at = actor.internal_id, await database_now(self.session)
        row.deleted_at = row.updated_at
        return await self._record_definition(row, actor, "list.delete")

    async def entries(self, list_id: str, query: ListEntryQuery, actor: Actor) -> ListEntryPage:
        """成员分页先授权父名单，禁止跨租户或通过外部成员 ID 绕过。"""
        self._require_read(actor, data=True)
        parent = await self.repository.get(list_id, actor.tenant_id)
        rows, total = await self.repository.entries(
            parent.id, query, actor.tenant_id, await database_now(self.session)
        )
        result = ListEntryPage(
            items=[self.entry_view(row, parent.uid) for row in rows], total=total
        )
        if len(result.model_dump_json().encode()) > ListLimits.MAX_PAGE_BYTES:
            raise InputRejectedError(
                ListErrorCode.PAGE_TOO_LARGE, "成员页面超过响应预算，请减小每页数量", 422
            )
        return result

    async def entry(self, list_id: str, entry_id: str, actor: Actor) -> ListEntryView:
        """读取单成员正文。"""
        self._require_read(actor, data=True)
        parent = await self.repository.get(list_id, actor.tenant_id)
        return self.entry_view(
            await self.repository.entry(parent.id, entry_id, actor.tenant_id), parent.uid
        )

    async def _record_entry(
        self,
        row: ManagedList,
        entry: ManagedListEntry,
        actor: Actor,
        action: str,
        before: ListEntryView | None = None,
    ) -> ListEntryView:
        row.data_revision += 1
        row.updated_by, row.updated_at = actor.internal_id, await database_now(self.session)
        entry.updated_by, entry.updated_at = actor.internal_id, row.updated_at
        await self.session.flush()
        result = self.entry_view(entry, row.uid)
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action=action,
                resource_id=entry.uid,
                payload={
                    "list_id": row.uid,
                    "data_revision": row.data_revision,
                    "before": before.model_dump(mode="json") if before else None,
                    "after": result.model_dump(mode="json"),
                },
            ),
        )
        await self._finish()
        return result

    async def create_entry(
        self, list_id: str, command: CreateListEntryCommand, actor: Actor
    ) -> ListEntryView:
        """新增严格成员；未删除成员的匹配键由索引和名单行锁共同保护。"""
        self._require_read(actor, data=True, edit=True)
        row = await self.repository.get(list_id, actor.tenant_id, lock=True)
        definition = self._definition(row)
        values = ListKeyCodec.validate(definition, command.values)
        match_digest = ListKeyCodec.digest(definition, values)
        if await self.repository.entry_by_digest(row.id, match_digest, actor.tenant_id):
            raise InputRejectedError(ListErrorCode.ENTRY_DUPLICATE, "该匹配键的名单成员已存在", 409)
        now = await database_now(self.session)
        entry = ManagedListEntry(
            uid=new_id(),
            tenant_id=actor.tenant_id,
            list_id=row.id,
            values=values,
            match_digest=match_digest,
            active_match_digest=match_digest,
            revision=1,
            reason=command.reason,
            source=command.source,
            enabled=command.enabled,
            expires_at=command.expires_at.astimezone(UTC).replace(tzinfo=None)
            if command.expires_at
            else None,
            created_by=actor.internal_id,
            updated_by=actor.internal_id,
            created_at=now,
            updated_at=now,
        )
        self.session.add(entry)
        return await self._record_entry(row, entry, actor, "list.entry.create")

    async def update_entry(
        self, list_id: str, entry_id: str, command: UpdateListEntryCommand, actor: Actor
    ) -> ListEntryView:
        """成员 CAS 更新；显式 null 到期时间代表取消到期限制。"""
        self._require_read(actor, data=True, edit=True)
        row = await self.repository.get(list_id, actor.tenant_id, lock=True)
        entry = await self.repository.entry(row.id, entry_id, actor.tenant_id)
        self._assert_revision(entry.revision, command.expected_revision)
        before = self.entry_view(entry, row.uid)
        definition = self._definition(row)
        values = ListKeyCodec.validate(
            definition, command.values if command.values is not None else entry.values
        )
        match_digest = ListKeyCodec.digest(definition, values)
        duplicate = await self.repository.entry_by_digest(row.id, match_digest, actor.tenant_id)
        if duplicate and duplicate.id != entry.id:
            raise InputRejectedError(ListErrorCode.ENTRY_DUPLICATE, "该匹配键的名单成员已存在", 409)
        entry.values, entry.match_digest, entry.active_match_digest = (
            values,
            match_digest,
            match_digest,
        )
        for name in ("reason", "source", "enabled"):
            value = getattr(command, name)
            if value is not None:
                setattr(entry, name, value)
        if "expires_at" in command.model_fields_set:
            entry.expires_at = (
                command.expires_at.astimezone(UTC).replace(tzinfo=None)
                if command.expires_at
                else None
            )
        entry.revision += 1
        return await self._record_entry(row, entry, actor, "list.entry.update", before)

    async def delete_entry(
        self, list_id: str, entry_id: str, command: DeleteListEntryCommand, actor: Actor
    ) -> ListEntryView:
        """软删除释放唯一键，旧成员 ID 和修订仍保存在审计。"""
        self._require_read(actor, data=True, edit=True)
        row = await self.repository.get(list_id, actor.tenant_id, lock=True)
        entry = await self.repository.entry(row.id, entry_id, actor.tenant_id)
        self._assert_revision(entry.revision, command.expected_revision)
        before = self.entry_view(entry, row.uid)
        entry.revision += 1
        entry.deleted_at = await database_now(self.session)
        entry.active_match_digest = None
        entry.enabled = False
        return await self._record_entry(row, entry, actor, "list.entry.delete", before)

    @classmethod
    def require_binding(cls, row: ManagedList, binding: PolicyListBinding | None) -> ListDefinition:
        """固定字段必须仍兼容；允许名单新增未被旧策略引用的可选字段。"""
        if not row.enabled:
            raise DomainError(ListErrorCode.DISABLED, "名单已停用", 409)
        current = cls._definition(row)
        if binding is None:
            return current
        expected = definition_digest(binding.kind, binding)
        current_fields = {field.name: field for field in current.fields}
        incompatible = (
            binding.list_id != row.uid
            or binding.kind.value != row.kind
            or binding.contract_digest != expected
            or binding.match_fields != current.match_fields
            or any(
                field.name not in current_fields
                or current_fields[field.name].type != field.type
                or current_fields[field.name].required != field.required
                for field in binding.fields
            )
        )
        if incompatible:
            raise DomainError(
                ListErrorCode.CONTRACT_MISMATCH,
                "名单字段或匹配契约已变化，请重新绑定并审核策略",
                409,
            )
        return binding

    async def validate_scope(self, list_ids: tuple[str, ...], actor: Actor) -> None:
        """批量检查 Profile 明确选择的名单，不加载字段正文、不产生 N+1。"""
        self._require_read(actor)
        if len(list_ids) > ListLimits.MAX_PROFILE_LISTS:
            raise DomainError("AGENT_RESOURCE_DENIED", "名单授权数量超过预算", 403)
        visible = set(
            (
                await self.session.scalars(
                    select(ManagedList.uid).where(
                        ManagedList.tenant_id == actor.tenant_id,
                        ManagedList.uid.in_(
                            [uid for value in list_ids if (uid := parse_public_uid(value))]
                        ),
                        ManagedList.deleted_at.is_(None),
                    )
                )
            ).all()
        )
        if visible != set(list_ids):
            raise DomainError("AGENT_RESOURCE_DENIED", "Agent 配置包含不可用名单", 403)

    async def validate_binding(self, binding: PolicyListBinding, actor: Actor) -> ListView:
        """发布/检查复用同租户固定定义校验，不读取成员原文。"""
        self._require_read(actor)
        row = await self.repository.get(binding.list_id, actor.tenant_id)
        self.require_binding(row, binding)
        stored = await self.repository.revision(row.id, binding.revision, actor.tenant_id)
        historical = ListView.model_validate(stored.definition)
        if historical.binding != binding:
            raise DomainError(ListErrorCode.CONTRACT_MISMATCH, "固定名单绑定与定义修订不一致", 409)
        return self.view(row)

    async def validate_bindings(
        self, bindings: tuple[PolicyListBinding, ...], actor: Actor
    ) -> tuple[ListView, ...]:
        """一次ORM查询核验有界固定绑定，避免候选patch逐依赖查询。

        返回顺序与输入一致，重复绑定仍按原语义逐项检查。当前定义和指定历史
        修订同时投影；缺历史不回退latest，新增可选字段仍按require_binding兼容。
        本方法不读成员、不提交事务、不解析模型可信身份。
        """
        self._require_read(actor)
        if len(bindings) > ListLimits.MAX_BINDING_BATCH:
            raise DomainError(ListErrorCode.BINDING_LIMIT_EXCEEDED, "单次固定名单绑定数量超过预算")
        if not bindings:
            return ()
        pairs = {(parse_public_uid(binding.list_id), binding.revision) for binding in bindings}
        ids = {uid for binding in bindings if (uid := parse_public_uid(binding.list_id))}
        records = await self.session.execute(
            select(ManagedList, ManagedListRevision)
            .outerjoin(
                ManagedListRevision,
                (ManagedListRevision.list_id == ManagedList.id)
                & (ManagedListRevision.tenant_id == actor.tenant_id)
                & revision_pairs(ManagedList.uid, ManagedListRevision.revision, pairs),
            )
            .where(
                ManagedList.tenant_id == actor.tenant_id,
                ManagedList.deleted_at.is_(None),
                ManagedList.uid.in_(ids),
            )
        )
        current: dict[str, ManagedList] = {}
        revisions: dict[tuple[str, int], ManagedListRevision] = {}
        for row, revision in records:
            current[row.uid] = row
            if revision is not None:
                revisions[(row.uid, revision.revision)] = revision
        result: list[ListView] = []
        for binding in bindings:
            row = current.get(binding.list_id)
            if row is None:
                raise DomainError(ListErrorCode.NOT_FOUND, "名单不存在", 404)
            self.require_binding(row, binding)
            stored = revisions.get((binding.list_id, binding.revision))
            if stored is None:
                raise DomainError(ListErrorCode.REVISION_NOT_FOUND, "名单定义修订不存在", 404)
            if ListView.model_validate(stored.definition).binding != binding:
                raise DomainError(
                    ListErrorCode.CONTRACT_MISMATCH, "固定名单绑定与定义修订不一致", 409
                )
            result.append(self.view(row))
        return tuple(result)

    async def match(self, list_id: str, query: MatchListQuery, actor: Actor) -> ListMatchResult:
        """HTTP/Agent 原文查询需数据权限；仅 ORM，不等待 Redis。"""
        self._require_read(actor, data=True)
        return await self.lookup(list_id, query, actor.tenant_id)

    async def lookup(self, list_id: str, query: MatchListQuery, tenant_id: str) -> ListMatchResult:
        """仅供已授权应用适配器调用；名单锁保证修订与成员来自一致状态。"""
        row = await self.repository.get(list_id, tenant_id, lock=True)
        definition = self.require_binding(row, query.binding)
        values = ListKeyCodec.validate(definition, query.values, match_only=True)
        match_digest = ListKeyCodec.digest(definition, values)
        entry = await self.repository.entry_by_digest(row.id, match_digest, tenant_id)
        now = await database_now(self.session)
        matched = (
            entry is not None
            and entry.enabled
            and (entry.expires_at is None or entry.expires_at > now)
        )
        if entry is not None:
            entry_keys = {name: entry.values.get(name) for name in definition.match_fields}
            if ListKeyCodec.validate(definition, entry_keys, match_only=True) != values:
                raise DomainError(ListErrorCode.KEY_INVALID, "名单匹配键与正文不一致", 409)
        result_values: dict[str, JsonValue] = {
            field.name: entry.values.get(field.name) if matched and entry else None
            for field in definition.fields
        }
        return ListMatchResult(
            matched=matched,
            list_id=row.uid,
            list_kind=ListKind(row.kind),
            revision=row.revision,
            data_revision=row.data_revision,
            contract_digest=query.binding.contract_digest if query.binding else row.contract_digest,
            query_digest=match_digest,
            queried_at=aware(now),
            entry_id=entry.uid if matched and entry else None,
            entry_revision=entry.revision if matched and entry else None,
            values=result_values,
            reason=entry.reason if matched and entry else None,
            source=entry.source if matched and entry else None,
            expires_at=aware(entry.expires_at) if matched and entry and entry.expires_at else None,
        )
