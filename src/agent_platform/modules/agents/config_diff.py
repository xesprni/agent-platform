"""有界原始 JSON 结构差异；只比较版本内容，不推测历史名称/启停/可见性。"""

from typing import Final

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.management_schemas import AgentDiffQuery
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.json import canonical_json, digest
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class AgentDiffLimits:
    """限制遍历工作和返回量；大叶值仅返回摘要，可通过版本详情按需读取原文。"""

    NODES: Final = 4000
    CHANGES: Final = 200
    VALUE_BYTES: Final = 4096
    RESPONSE_BYTES: Final = 131072
    ENVELOPE_BYTES: Final = 2048


class AgentConfigDiff:
    """JSON Pointer 表达路径，缺失与显式 null 通过 exists 标记区分。"""

    @staticmethod
    def _value(value: JsonValue, exists: bool) -> JsonObject:
        large = exists and len(canonical_json(value).encode()) > AgentDiffLimits.VALUE_BYTES
        return {
            "exists": exists,
            "value": None if large else value,
            "truncated": large,
            "digest": digest(value) if exists else None,
        }

    @classmethod
    def compare(cls, before: JsonObject, after: JsonObject) -> JsonObject:
        """数组按下标比较；达到任一上限返回truncated，不宣称完整差异。"""
        pending: list[tuple[str, JsonValue, JsonValue, bool, bool]] = [
            ("", before, after, True, True)
        ]
        changes: list[JsonObject] = []
        visited, size = 0, 0
        truncated = False
        while pending:
            path, old, new, old_exists, new_exists = pending.pop()
            visited += 1
            if visited > AgentDiffLimits.NODES or len(changes) >= AgentDiffLimits.CHANGES:
                truncated = True
                break
            if old_exists == new_exists and old == new and canonical_json(old) == canonical_json(new):
                continue
            children: list[tuple[str, JsonValue, JsonValue, bool, bool]] = []
            if isinstance(old, dict) and isinstance(new, dict) and old_exists and new_exists:
                for key in sorted(old.keys() | new.keys(), reverse=True):
                    escaped = key.replace("~", "~0").replace("/", "~1")
                    children.append(
                        (f"{path}/{escaped}", old.get(key), new.get(key), key in old, key in new)
                    )
            elif isinstance(old, list) and isinstance(new, list) and old_exists and new_exists:
                for index in reversed(range(max(len(old), len(new)))):
                    children.append(
                        (
                            f"{path}/{index}",
                            old[index] if index < len(old) else None,
                            new[index] if index < len(new) else None,
                            index < len(old),
                            index < len(new),
                        )
                    )
            if children:
                if len(pending) + len(children) > AgentDiffLimits.NODES:
                    truncated = True
                    break
                pending.extend(children)
                continue
            change: JsonObject = {
                "path": path,
                "operation": "add" if not old_exists else "remove" if not new_exists else "replace",
                "before": cls._value(old, old_exists),
                "after": cls._value(new, new_exists),
            }
            size += len(canonical_json(change).encode())
            if size > AgentDiffLimits.RESPONSE_BYTES - AgentDiffLimits.ENVELOPE_BYTES:
                truncated = True
                break
            changes.append(change)
        return {
            "changes": JSON_OBJECT_ADAPTER.validate_python({"items": changes})["items"],
            "truncated": truncated,
            "scope": "config_and_dependency_bindings",
            "notice": "仅比较原始配置和固定依赖；名称、启停、可见性的历史变更请查看审计。",
        }


class AgentDiffService:
    """两个明确修订读取后本地比较，不按diff节点额外访问数据库。"""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.profiles = AgentProfileService(session, settings)

    async def diff(self, profile_id: str, query: AgentDiffQuery, actor: Actor) -> JsonObject:
        profile = await self.profiles.get(profile_id, actor)
        before = await self.profiles.revision(profile, query.from_revision)
        after = await self.profiles.revision(profile, query.to_revision)
        result = AgentConfigDiff.compare(
            {"config": before.config, "dependency_bindings": before.dependency_bindings},
            {"config": after.config, "dependency_bindings": after.dependency_bindings},
        )
        return {
            **result,
            "profile_id": profile_id,
            "from_revision": before.revision,
            "to_revision": after.revision,
            "from_digest": before.digest,
            "to_digest": after.digest,
        }
