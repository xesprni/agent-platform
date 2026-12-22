"""规则与表达式执行的独立窄接口，不暴露 SDK 实例或持久化会话。"""

from dataclasses import dataclass
from typing import Protocol

from pydantic import JsonValue

from agent_platform.modules.policies.compiler import PreparedPlan
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import ExecutionContext


@dataclass(frozen=True, kw_only=True)
class RuleResult:
    """平台结果与受数据权限保护的引擎证据，错误须抛脱敏 DomainError。"""

    value: JsonObject
    trace: JsonValue


class RuleExecutor(Protocol):
    """只求值固定包中的规则；实现负责 deadline，不能读取 latest 或产生业务副作用。"""

    async def evaluate(
        self, plan: PreparedPlan, rule_ref: str, inputs: JsonObject, context: ExecutionContext
    ) -> RuleResult:
        """引用须在 plan 内，输入已绑定；返回 JSON 结果或明确求值失败。"""
        ...


class ExpressionEvaluator(Protocol):
    """特征与条件计算能力，与可替换的规则执行服务分离。"""

    async def expressions(self, expressions: dict[str, str], inputs: JsonObject) -> JsonObject:
        """各字段读同一输入，不允许字段声明顺序改变含义。"""
        ...

    async def condition(self, expression: str, inputs: JsonObject) -> bool:
        """返回严格布尔值，禁止以其他类型 truthiness 作为条件。"""
        ...
