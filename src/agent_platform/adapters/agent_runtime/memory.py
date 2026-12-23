"""受限跨会话记忆：SDK Store 为权威，命名空间由可信身份构造。"""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from langgraph.store.base import BaseStore

from agent_platform.adapters.agent_runtime.sqlserver_store import SqlServerStore
from agent_platform.modules.agents.prompt_contract import PromptContractService, PromptInput
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.json import canonical_json, digest
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


def memory_expired(value: JsonObject, now: datetime) -> bool:
    """无有效带时区截止时间的记录不进入上下文，按过期处理。"""
    try:
        expiry = datetime.fromisoformat(str(value["expires_at"]))
    except (ValueError, KeyError):
        return True
    return expiry.tzinfo is None or expiry <= now


@dataclass(frozen=True, kw_only=True)
class CleanupMemoryCommand:
    """维护游标仅用于有界遍历，不构成租户授权或业务事实。"""

    offset: int = 0
    limit: int = 100

    def __post_init__(self) -> None:
        if self.offset < 0 or not 1 <= self.limit <= 1000:
            raise ValueError("记忆清理分页必须有界且偏移非负")


@dataclass(frozen=True, kw_only=True)
class MemoryCleanupResult:
    """删除使结果集前移，因此下一页偏移扣除本页已删除数量。"""

    scanned: int
    deleted: int
    next_offset: int


class AgentMemoryCleaner:
    """控制进程主动回收过期记忆，只操作 SDK Store 的 agent_memory 命名空间。

    清理与读取都经社区 Store 公共 API，平台不复制其内部 SQL。游标丢失只造成
    重复扫描；与运行写入并发时可能跳过本轮新增记录，下一轮从零继续覆盖。
    """

    def __init__(self, store: BaseStore, *, scope: tuple[str, ...] = ()) -> None:
        self.store = store
        self.namespace = ("agent_memory", *scope)

    async def sweep(self, command: CleanupMemoryCommand) -> MemoryCleanupResult:
        """每次最多处理 limit 条；不清理对话 checkpoint 或其他命名空间。"""
        items = await self.store.asearch(self.namespace, limit=command.limit, offset=command.offset)
        deleted = 0
        now = datetime.now(UTC)
        for item in items:
            value = JSON_OBJECT_ADAPTER.validate_python(item.value)
            if memory_expired(value, now):
                await self.store.adelete(item.namespace, item.key)
                deleted += 1
        next_offset = command.offset + len(items) - deleted if len(items) == command.limit else 0
        return MemoryCleanupResult(scanned=len(items), deleted=deleted, next_offset=next_offset)


class ScopedAgentMemory:
    """只记住已成功运行的输入/结论，不额外调用模型，不保存秘密工具输出。"""

    MAX_ENTRIES: Final = 5
    MAX_TEXT_BYTES: Final = 12000
    MAX_SCAN_ENTRIES: Final = 50
    PAGE_SIZE: Final = 10
    FIELD_BYTES: Final = 3000

    def __init__(self, store: BaseStore, claim: RunClaim, config: AgentConfig) -> None:
        self.store, self.claim, self.config = store, claim, config
        self.namespace: tuple[str, ...] = ("agent_memory", claim.context.tenant_id,
                          str(claim.bundle["profile_id"]), claim.context.actor_id)
        self.namespace = (*self.namespace, "v4")

    async def read(self) -> str:
        """只读取本协议的有界经验视图，不导入旧命名空间。"""
        if not self.config.memory.enabled or not self.config.memory.cross_thread:
            return ""
        return await self._read_governed()

    async def remember(self, content: str) -> None:
        """成功运行后记入当前身份经验，不读取或转换旧正文。"""
        if not self.config.memory.enabled or not self.config.memory.cross_thread:
            return
        await self._remember_governed(content)

    async def _read_governed(self) -> str:
        """扫描上限内先过滤再排序；只按完整条目计量，不截断序列化 JSON。"""
        now = datetime.now(UTC)
        values: list[JsonObject] = []
        scan_truncated = True
        for offset in range(0, self.MAX_SCAN_ENTRIES, self.PAGE_SIZE):
            if isinstance(self.store, SqlServerStore):
                items = await self.store.search_exact(
                    self.namespace, limit=self.PAGE_SIZE, offset=offset
                )
            else:
                items = await self.store.asearch(
                    self.namespace, limit=self.PAGE_SIZE, offset=offset
                )
            for item in items:
                # SDK 的查询是 prefix，不能将子 namespace 当作本协议的数据。
                if item.namespace != self.namespace:
                    continue
                value = JSON_OBJECT_ADAPTER.validate_python(item.value)
                if memory_expired(value, now) or value.get("thread_id") == self.claim.inputs["thread_id"]:
                    continue
                if not self._valid_source(value, item.key):
                    continue
                values.append(value)
            if len(items) < self.PAGE_SIZE:
                scan_truncated = False
                break
        values.sort(key=lambda value: (str(value["created_at"]), str(value["run_id"])), reverse=True)
        result: JsonObject = {"entries": [], "scan_truncated": scan_truncated, "budget_truncated": False}
        selected: list[JsonObject] = []
        for value in values[:self.MAX_ENTRIES]:
            candidate: JsonObject = {**result, "entries": [*selected, value]}
            if len(canonical_json(candidate).encode()) > self.MAX_TEXT_BYTES:
                result["budget_truncated"] = True
                continue
            selected.append(value)
        result["entries"] = JSON_OBJECT_ADAPTER.validate_python({"entries": selected})["entries"]
        return canonical_json(result) if selected or scan_truncated or result["budget_truncated"] else ""

    def _valid_source(self, value: JsonObject, key: str) -> bool:
        """记录必须能回指同身份、Profile、具体 run 和固定配置；未知旧正文不冒充证据。"""
        if (value.get("run_id") != key or value.get("tenant_id") != self.claim.context.tenant_id
                or value.get("actor_id") != self.claim.context.actor_id
                or value.get("profile_id") != self.claim.bundle["profile_id"]
                or not isinstance(value.get("profile_revision"), int)
                or not isinstance(value.get("config_digest"), str)
                or not isinstance(value.get("thread_id"), str)
                or not isinstance(value.get("input"), str) or not isinstance(value.get("response"), str)):
            return False
        try:
            created = datetime.fromisoformat(str(value["created_at"]))
            return created.tzinfo is not None
        except (ValueError, KeyError):
            return False

    @classmethod
    def _excerpt(cls, value: str) -> tuple[str, bool]:
        encoded = value.encode()
        return encoded[:cls.FIELD_BYTES].decode("utf-8", errors="ignore"), len(encoded) > cls.FIELD_BYTES

    async def _remember_governed(self, content: str) -> None:
        """固定原始用户值投影并标明摘录；不把可信调度范围或工具秘密写成用户输入。"""
        structured = self.claim.inputs.get("structured_input")
        projection = PromptContractService.projection(PromptInput(content=str(self.claim.inputs.get("input", "")),
            structured_input=JSON_OBJECT_ADAPTER.validate_python(structured) if structured is not None else None))
        user_input, input_truncated = self._excerpt(projection)
        response, response_truncated = self._excerpt(content)
        now = datetime.now(UTC)
        value: JsonObject = {"input": user_input, "response": response,
            "input_truncated": input_truncated, "response_truncated": response_truncated,
            "thread_id": self.claim.inputs["thread_id"], "run_id": self.claim.run_id,
            "tenant_id": self.claim.context.tenant_id, "actor_id": self.claim.context.actor_id,
            "profile_id": self.claim.bundle["profile_id"], "profile_revision": self.claim.bundle["profile_revision"],
            "config_digest": digest(self.claim.bundle["config"]), "created_at": now.isoformat(),
            "expires_at": (now + timedelta(days=self.config.memory.retention_days)).isoformat()}
        await self.store.aput(self.namespace, self.claim.run_id, value)
