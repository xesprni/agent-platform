"""将固定Skill计划映射为SDK文件，并在适配层测量真实状态包络。

应用服务只读取整数预算事实；SDK FileData留在本适配器。新turn挂载保留
workspace，清理上一轮Skill；恢复路径不调用本装配，避免替换checkpoint。
"""
from collections.abc import Mapping
from dataclasses import dataclass

from deepagents.backends.protocol import FileData
from deepagents.backends.utils import create_file_data

from agent_platform.adapters.agent_runtime.file_limits import StateFileLimits
from agent_platform.modules.agents.skill_plan import SkillPresentationPlan
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


@dataclass(frozen=True, kw_only=True)
class SkillFileUsage:
    """仅固定Skill的初始化状态字节；运行时还须叠加既有会话工作区。"""

    file_count: int
    state_bytes: int

    def to_json(self) -> JsonObject:
        return {"file_count": self.file_count, "state_bytes": self.state_bytes,
                "state_limit_bytes": StateFileLimits.MAX_BYTES,
                "remaining_initial_state_bytes": max(0, StateFileLimits.MAX_BYTES - self.state_bytes)}


class SkillFileProjection:
    """SDK对象不出适配器公开接口；mount返回受控JSON delta，preview只返回预算值。"""

    @staticmethod
    def _files(plan: SkillPresentationPlan) -> dict[str, FileData]:
        return {file.path: create_file_data(file.content) for skill in plan.skills for file in skill.files}

    @staticmethod
    def _require_size(files: Mapping[str, object]) -> int:
        size = len(canonical_json({"existing": dict(files), "change": {}}).encode())
        if size > StateFileLimits.MAX_BYTES:
            raise DomainError("SKILL_RUNTIME_BUDGET_EXCEEDED", "固定技能与已有会话文件超过1MiB状态预算，请减少文件内容", 413)
        return size

    @classmethod
    def preview(cls, plan: SkillPresentationPlan) -> SkillFileUsage:
        """核验SDK真实序列化包络，不推断未来会话工作区或工具参数大小。"""
        files = cls._files(plan)
        return SkillFileUsage(file_count=len(files), state_bytes=cls._require_size(files))

    @classmethod
    def mount(cls, plan: SkillPresentationPlan, existing: Mapping[str, object]) -> JsonObject:
        """返回新轮次delta；旧Skill路径置空用于SDK reducer删除，工作区值不改。"""
        files = cls._files(plan)
        workspace = {path: value for path, value in existing.items() if not path.startswith("/skills/")}
        cls._require_size({**workspace, **files})
        return JSON_OBJECT_ADAPTER.validate_python({**{path: None for path in existing if path.startswith("/skills/")}, **files})
