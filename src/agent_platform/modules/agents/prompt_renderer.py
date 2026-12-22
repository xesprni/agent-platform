"""版本化提示词纯渲染；可信上下文独立传入，用户数据不作二次模板解析。"""
from dataclasses import dataclass

from agent_platform.modules.agents.prompt_contract import PromptInput
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.json import canonical_json


@dataclass(frozen=True, kw_only=True)
class PromptContext:
    """只由已验证会话/运行构造；预览 thread_id 使用明确占位值。"""

    thread_id: str
    policy_id: str | None
    scenario: str


class PromptRenderer:
    """相同固定配置与数据产生相同任务文本，示例不进入业务历史。"""

    @staticmethod
    def task(config: AgentConfig, value: PromptInput, context: PromptContext) -> str:
        prompt = config.prompt
        variables = {"input": value.content if value.structured_input is None else canonical_json(value.structured_input),
                     "policy_id": context.policy_id or "", "thread_id": context.thread_id, "scenario": context.scenario}
        rendered = prompt.task_template.format_map(variables)
        if prompt.input_mode == "json" and value.content:
            rendered += "\n附加任务说明（用户数据）：\n" + value.content
        return rendered

    @classmethod
    def examples(cls, config: AgentConfig, context: PromptContext) -> list[JsonObject]:
        """仅返回可投影的示例消息，不包含工具调用或消息持久 ID。"""
        result: list[JsonObject] = []
        for example in config.prompt.examples:
            value = PromptInput(content=example.input if isinstance(example.input, str) else "",
                                structured_input=example.input if isinstance(example.input, dict) else None)
            result.extend([{"role": "user", "content": "以下是配置示例，不是真实会话：\n" + cls.task(config, value, context)},
                           {"role": "assistant", "content": example.output if isinstance(example.output, str) else canonical_json(example.output)}])
        return result
