"""跨驱动错误分类。只返回数据库原生错误号，禁止将语句和参数带入日志。"""

import re
from typing import Final

from sqlalchemy.exc import DBAPIError


class DatabaseErrors:
    """ODBC 原生码在诊断文本的圆括号内，MySQL 直接给出整数。"""

    DUPLICATE: Final = frozenset({1062, 2601, 2627})
    LOCK: Final = frozenset({1205, 1213, 1222})
    PERMISSION: Final = frozenset({1044, 1045, 1142, 1143, 1227, 229, 262, 18456})
    REJECTED: Final = PERMISSION | frozenset({1054, 1146, 207, 208})
    CONNECTION_LOST: Final = frozenset({2002, 2003, 2006, 2013})

    @staticmethod
    def code(error: Exception) -> int | None:
        """只解析 ODBC 诊断尾部，避免将唯一键值误认成错误号。"""
        cause = error.orig if isinstance(error, DBAPIError) else error
        args = cause.args if cause else ()
        if args and isinstance(args[0], int):
            return args[0]
        if len(args) > 1 and isinstance(args[1], str):
            match = re.search(r"\((\d+)\)(?=\s*(?:\(SQL\w+\)|;|$))", args[1])
            if match:
                return int(match.group(1))
        return None
