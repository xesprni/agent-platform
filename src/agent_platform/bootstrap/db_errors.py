"""跨驱动错误分类。只返回数据库原生错误号，禁止将语句和参数带入日志。"""

import re
from typing import Final

from sqlalchemy.exc import DBAPIError


class DatabaseErrors:
    """ODBC 原生码在诊断文本的圆括号内，MySQL 直接给出整数。"""

    DUPLICATE: Final = frozenset({1062, 2601, 2627})
    MYSQL_LOCK: Final = frozenset({1205, 1213})
    MSSQL_LOCK: Final = frozenset({1205, 1222})
    LOCK: Final = MYSQL_LOCK | MSSQL_LOCK
    PERMISSION: Final = frozenset({1044, 1045, 1142, 1143, 1227, 229, 262, 297, 916, 4060, 18456})
    REJECTED: Final = PERMISSION | frozenset({1054, 1146, 207, 208})
    CONNECTION_LOST: Final = frozenset(
        {2002, 2003, 2006, 2013, 0, -1, -2, 64, 121, 233, 10053, 10054, 10060, 40197, 40501, 40613}
    )

    @staticmethod
    def code(error: Exception) -> int | None:
        """只解析 ODBC 诊断尾部，避免将唯一键值误认成错误号。"""
        cause = error.orig if isinstance(error, DBAPIError) else error
        args = cause.args if cause else ()
        if args and isinstance(args[0], int):
            return args[0]
        if len(args) > 1 and isinstance(args[1], str):
            match = re.search(r"\((-?\d+)\)\s*\(SQL\w+\)(?=\s*(?:;|$))", args[1]) or re.search(
                r"\((-?\d+)\)\s*$", args[1]
            )
            if match:
                return int(match.group(1))
        return None

    @staticmethod
    def sqlstate(error: Exception) -> str:
        """ODBC 第一参数为 SQLSTATE，MySQL 原生数字错误不具备这一格式。"""
        cause = error.orig if isinstance(error, DBAPIError) else error
        if cause and cause.args and isinstance(cause.args[0], str):
            return cause.args[0]
        return ""

    @classmethod
    def is_lock(cls, error: Exception) -> bool:
        """按驱动协议选择错误集合，MySQL 1222 是查询错误。"""
        return cls.code(error) in (cls.MSSQL_LOCK if cls.sqlstate(error) else cls.MYSQL_LOCK)

    @classmethod
    def connection_lost(cls, error: Exception) -> bool:
        """断线和语句超时均不能假定事务已回滚。"""
        state = cls.sqlstate(error)
        return (
            state.startswith("08")
            or state in ("HYT00", "HYT01")
            or cls.code(error) in cls.CONNECTION_LOST
        )
