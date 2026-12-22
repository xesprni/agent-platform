"""统一枚举普通输入与分支汇合候选，供静态引用、类型和特征检查使用。"""

from agent_platform.modules.policies.schemas import PolicyNode


def binding_variants(node: PolicyNode) -> tuple[dict[str, str], ...]:
    """静态检查所有候选；运行时只绑定已选映射，不复用本枚举作调度输入。"""
    if node.config.merge is not None:
        return tuple(case.bindings for case in node.config.merge.cases)
    return ({},) if node.config.inherit_input_from is not None else (node.bindings,)
