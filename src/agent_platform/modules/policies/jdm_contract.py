"""原生ZEN JDM的模型可见格式契约，不生成或替用户决定业务规则。

Compiler与候选组件API/Agent schema共同引用这里的允许类型、字段说明和最小
示例。完整结构及表达式仍由锁定ZEN引擎验证；decisionNode只可引用同包固定文件。
测试test_jdm_contract验证真实执行与工具说明；前端jdmContract.test读取同一包内
示例并经锁定编辑器schema验证，防止ZEN接受而可视编辑器拒绝。
"""

import json
from importlib.resources import files
from typing import Final


class JdmContract:
    """集中维护原生JDM纯节点边界；添加类型必须同时审计执行能力。"""

    # ZEN max_depth 计算包含根文件的调用深度；编译与执行共用，避免发布后才报深度错误。
    MAX_RULE_DEPTH: Final = 32
    NODE_TYPES: Final = (
        "inputNode", "outputNode", "decisionTableNode", "expressionNode", "switchNode", "decisionNode",
    )
    ALLOWED_NODE_TYPES: Final = frozenset(NODE_TYPES)
    NODE_TYPE_GUIDANCE: Final = (
        "节点必须使用 type 字段，允许值：" + "、".join(NODE_TYPES)
        + "；不能使用 kind 或 type=rule。禁止脚本、网络和自定义回调。"
    )
    STRUCTURE_GUIDANCE: Final = (
        "content 必须是原生ZEN JDM对象，顶层使用 nodes 和 edges 数组，不是 rules 数组或外层策略图。"
        "每个节点包含唯一 id、name、type；" + NODE_TYPE_GUIDANCE
        + "expressionNode.content.expressions 是 {id,key,value} 对象数组，value 是ZEN表达式。"
        'edges 使用 {id,type:"edge",sourceId,targetId}，type 固定为 edge 以兼容可视编辑器，引用本JDM节点id；decisionNode.content.key 只能引用同一策略包的固定规则文件。'
        f"嵌套引用最长链包含根文件最多 {MAX_RULE_DEPTH} 个文件，不允许循环引用。"
    )
    # 包内资源同时被前端schema回归读取，避免ZEN与编辑器各维护一份不同示例。
    EXAMPLE_JSON: Final = json.dumps(
        json.loads(files(__package__).joinpath("jdm-example.json").read_text(encoding="utf-8")),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    CONTENT_DESCRIPTION: Final = (
        STRUCTURE_GUIDANCE + "仅格式示例，将输入value原样映射为copy，不包含业务阈值或发布授权：" + EXAMPLE_JSON
    )
