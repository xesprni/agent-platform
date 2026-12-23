"""真实 ZEN SDK 适配器，纯规则包按摘要隔离并使用有界 LRU 缓存。"""

from __future__ import annotations

import asyncio
from collections import OrderedDict

import zen
from pydantic import JsonValue, RootModel

from agent_platform.adapters.connectors.base import remaining_seconds
from agent_platform.adapters.engines.base import RuleResult as RuleResult
from agent_platform.modules.policies.compiler import PreparedPlan, canonical_json
from agent_platform.modules.policies.jdm_contract import JdmContract
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError, ExecutionContext
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class EmbeddedZenExecutor:
    """每进程装配实例；缓存淘汰仅移除索引，正在求值的引擎仍被局部引用持有。"""

    def __init__(self, max_cached_bundles: int = 32) -> None:
        if max_cached_bundles < 1:
            raise ValueError("ZEN 缓存上限必须为正数")
        self._capacity = max_cached_bundles
        self._engines: OrderedDict[str, zen.ZenEngine] = OrderedDict()

    def _engine(self, plan: PreparedPlan) -> zen.ZenEngine:
        if plan.execution_digest in self._engines:
            self._engines.move_to_end(plan.execution_digest)
            return self._engines[plan.execution_digest]
        rules = {key: canonical_json(value) for key, value in plan.bundle.rules.items()}

        def loader(key: str) -> str:
            # 锁定的 0.53 SDK 使用回调 loader；闭包只含本 bundle，不访问文件或 latest。
            if key not in rules:
                raise ValueError("规则引用不在固定 bundle 中")
            return rules[key]

        engine = zen.ZenEngine({"loader": loader})
        self._engines[plan.execution_digest] = engine
        while len(self._engines) > self._capacity:
            self._engines.popitem(last=False)
        return engine

    async def evaluate(
        self, plan: PreparedPlan, rule_ref: str, inputs: JsonObject, context: ExecutionContext
    ) -> RuleResult:
        """SDK 异步执行；超时拒绝迟到结果，不承诺 Rust 计算立即终止。"""
        engine = self._engine(plan)
        try:
            async with asyncio.timeout(remaining_seconds(context)):
                response = await engine.async_evaluate(
                    rule_ref, inputs, {"trace": True, "max_depth": JdmContract.MAX_RULE_DEPTH}
                )
            value = JSON_OBJECT_ADAPTER.validate_python(response["result"])
            trace: JsonValue = RootModel[JsonValue].model_validate(response.get("trace")).root
            return RuleResult(value=value, trace=trace)
        except DomainError:
            raise
        except TimeoutError as error:
            raise DomainError("DEADLINE_EXCEEDED", "规则计算超过截止时间", 408) from error
        except Exception as error:
            raise DomainError("RULE_EVALUATION_ERROR", "ZEN 规则求值失败") from error

    async def expressions(self, expressions: dict[str, str], inputs: JsonObject) -> JsonObject:
        """同一节点各字段只读同一输入，避免字典顺序改变业务含义。"""

        def calculate() -> JsonObject:
            result: JsonObject = {}
            for key, expression in sorted(expressions.items()):
                result[key] = (
                    RootModel[JsonValue]
                    .model_validate(zen.evaluate_expression(expression, inputs))
                    .root
                )
            return result

        try:
            return await asyncio.to_thread(calculate)
        except Exception as error:
            raise DomainError("EXPRESSION_EVALUATION_ERROR", "ZEN 表达式求值失败") from error

    async def condition(self, expression: str, inputs: JsonObject) -> bool:
        """条件必须返回布尔值，不以字符串或数值的 Python truthiness 决策。"""
        result = (await self.expressions({"condition": expression}, inputs))["condition"]
        if not isinstance(result, bool):
            raise DomainError("CONDITION_TYPE_ERROR", "分支条件必须返回布尔值")
        return result
