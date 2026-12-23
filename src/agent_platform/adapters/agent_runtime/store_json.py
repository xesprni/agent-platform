"""运行时和结构探针共用的 LangGraph MySQL Store 读取边界。"""

import json


def deserialize_store_value(content: object) -> dict[str, object]:
    """只解码 asyncmy 返回的 JSON 字节串或文本，异常直接交给调用方处理。

    SDK 3.0.0 的回调注解包含 Fragment，却遗漏驱动实际返回的 str。
    已解码的字典由 SDK 直接使用，其他类型和非对象正文一律拒绝，
    避免回退到 SDK 默认的 orjson.loads。
    """
    if not isinstance(content, (bytes, str)):
        raise TypeError("Store 值必须是 JSON 字节串或文本")
    value: object = json.loads(content)
    if not isinstance(value, dict):
        raise ValueError("Store 值必须是 JSON 对象")
    return value
