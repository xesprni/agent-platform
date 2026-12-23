"""固定 Skill 文本只读视图；复用 SDK 分页读取，不建立主机文件系统。"""

from typing import Final

from deepagents.backends.utils import create_file_data, file_data_to_string, slice_read_response
from pydantic import Field

from agent_platform.adapters.agent_runtime.skill_files import SkillFileProjection
from agent_platform.modules.agents.skill_plan import SkillPresentationPlan
from agent_platform.modules.policies.llm.contracts import LlmLimits
from agent_platform.shared.contracts import InputRejectedError
from agent_platform.shared.json import check_size
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JsonObject, StrictModel


class SkillReadCommand(StrictModel):
    """只读确切绑定文件，offset 为零起点，limit 为行数。"""

    path: str = Field(min_length=1, max_length=1024)
    offset: int = Field(default=0, ge=0, le=1000000)
    limit: int = Field(default=200, ge=1, le=2000)


class FixedSkillReader:
    """按节点固定文件名查找；只有本视图的受管文件可读取。"""

    TOOL_NAME: Final = "skill_read_file"

    def __init__(self, plan: SkillPresentationPlan) -> None:
        SkillFileProjection.preview(plan)
        self.plan = plan
        self.files = {file.path: create_file_data(file.content) for skill in plan.skills for file in skill.files}

    def catalog(self) -> list[JsonObject]:
        """目录包含固定文件路径，正文通过工具按需读取并计入调用预算。"""
        return [{"name": skill.runtime_name, "entry": skill.path,
            "files": [file.path for file in skill.files]} for skill in self.plan.skills]

    def tool_schema(self) -> JsonObject:
        """仅注册一个只读操作；不接受shell、任意文件写入或资产管理。"""
        return {"type": "function", "function": {"name": self.TOOL_NAME,
            "description": "读取本节点已绑定 Skill 的正文或文本附件；路径必须来自固定 Skill 目录，支持分页。",
            "parameters": JSON_OBJECT_ADAPTER.validate_python(SkillReadCommand.model_json_schema())}}

    def read(self, command: SkillReadCommand) -> JsonObject:
        """缺文件及错误行号均为未执行副作用的输入拒绝；响应不泄漏其他文件。"""
        file = self.files.get(command.path)
        if file is None:
            raise InputRejectedError("LLM_SKILL_PATH_DENIED", "路径不在本节点固定 Skill 包内")
        result = slice_read_response(file, command.offset, command.limit)
        if result.error or result.file_data is None:
            raise InputRejectedError("LLM_SKILL_READ_INVALID", "Skill 读取行号超过文件范围")
        output: JsonObject = {"path": command.path, "content": file_data_to_string(result.file_data),
            "total_lines": result.total_lines, "start_line": result.start_line,
            "end_line": result.end_line, "next_offset": result.next_offset}
        check_size(output, LlmLimits.MAX_BYTES)
        return output
