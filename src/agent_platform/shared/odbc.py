"""应用库与外部连接器共用的 ODBC 参数转义，不参与地址选择及凭据管理。"""


def odbc_value(value: str) -> str:
    """对完整 ODBC 值加括号并转义右括号，保留密码两端空白。"""
    if any(c in value for c in "\x00\r\n"):
        raise ValueError("ODBC 参数不能含控制字符")
    return "{" + value.replace("}", "}}") + "}"
