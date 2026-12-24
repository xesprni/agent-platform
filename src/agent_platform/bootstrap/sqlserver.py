"""平台池专用 SQL Server 编译器。只翻译 ORM 表达式，不改写用户提交的外部 SQL。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from sqlalchemy import JSON, Boolean, Integer, String, Text, func, literal_column
from sqlalchemy.dialects.mssql.base import MSSQLCompiler
from sqlalchemy.sql import Select, operators

if TYPE_CHECKING:
    from sqlalchemy.sql.compiler import _ResultMapAppender
from sqlalchemy.sql.elements import BinaryExpression, Cast, False_, True_
from sqlalchemy.sql.functions import Function
from sqlalchemy.sql.selectable import FromClause, Join, Lateral
from sqlalchemy.sql.visitors import Visitable


class LockHints:
    """RCSI 下 READPAST 必须配 READCOMMITTEDLOCK，不能再混用同组的 ROWLOCK。"""

    UPDATE: Final = "WITH (XLOCK, ROWLOCK)"
    SHARED: Final = "WITH (HOLDLOCK, ROWLOCK)"
    SKIP_READ: Final = "WITH (READPAST, READCOMMITTEDLOCK)"
    SKIP: Final = "WITH (UPDLOCK, READPAST, READCOMMITTEDLOCK)"
    UPSERT: Final = "WITH (UPDLOCK, HOLDLOCK)"


def _targets(source: FromClause) -> list[FromClause]:
    if isinstance(source, Join):
        return _targets(source.left) + _targets(source.right)
    return [source]


class PlatformCompiler(MSSQLCompiler):
    """按语句局部编译锁和 JSON，所有用户值仍由方言通过绑定参数传递。"""

    def visit_select(self, select_stmt: Select, *args: object, **kw: object) -> str:
        """SQLAlchemy 的 MSSQL 方言默认丢弃 FOR UPDATE，包含 Session.get 路径。"""
        lock = select_stmt._for_update_arg
        if lock is not None:
            hint = LockHints.SHARED if lock.read else LockHints.UPDATE
            if lock.skip_locked:
                hint = LockHints.SKIP
            for source in select_stmt.get_final_froms():
                for target in _targets(source):
                    # U 锁兼容共享锁。父键删除和状态转换要求在真正写入前排斥共享读。
                    select_stmt = select_stmt.with_hint(target, hint, "mssql")
        return super().visit_select(select_stmt, *args, **kw)

    def visit_binary(self, binary: BinaryExpression, *args: object, **kw: object) -> str:
        """BIT 使用等值比较，IS NULL 保持原义。"""
        if isinstance(binary.right, (True_, False_)) and binary.operator in (
            operators.is_,
            operators.is_not,
        ):
            comparison = "=" if binary.operator is operators.is_ else "<>"
            return (
                f"{self.process(binary.left, **kw)} {comparison} {self.process(binary.right, **kw)}"
            )
        if (
            binary.operator
            in (
                operators.contains_op,
                operators.startswith_op,
                operators.endswith_op,
                operators.not_contains_op,
                operators.not_startswith_op,
                operators.not_endswith_op,
            )
            and binary.modifiers.get("escape") == "/"
        ):
            # 在数据库中额外转义左方括号，不能在编译时改写绑定值，否则语句缓存会复用旧参数。
            binary = binary._clone()
            binary.right = func.replace(
                binary.right, literal_column("N'['"), literal_column("N'/['")
            )
        return super().visit_binary(binary, *args, **kw)

    def visit_collation(self, element: object, **kw: object) -> str:
        """历史 Kafka 主题的二进制比较在两库使用各自的排序规则。"""
        if getattr(element, "collation", None) == "utf8mb4_bin":
            return "Latin1_General_100_BIN2_UTF8"
        return super().visit_collation(element, **kw)

    def visit_cast(self, cast: Cast, **kw: object) -> str:
        """正文检索必须保留 Unicode，避免 SQL Server 默认 VARCHAR(30) 截断。"""
        if isinstance(cast.type, (String, Text)) and not cast.type.length:
            field = cast.clause
            if isinstance(field, BinaryExpression) and field.operator is operators.json_getitem_op:
                # OPENJSON 的 value 同时支持标量及对象、数组，也能保留超过 4000 字符的预览源。
                return self._json_value(field, **kw)
            return f"CAST({self.process(cast.clause, **kw)} AS NVARCHAR(MAX))"
        return super().visit_cast(cast, **kw)

    def visit_join(self, join: Join, *args: object, **kw: object) -> str:
        """仅转换平台的无条件相关内连接，用于有界读取消息增量。"""
        if isinstance(join.right, Lateral) and not join.isouter and str(join.onclause) == "true":
            return (
                super()
                .visit_join(join, *args, **kw)
                .replace("JOIN LATERAL", "CROSS APPLY")
                .removesuffix(" ON 1 = 1")
            )
        return super().visit_join(join, *args, **kw)

    def visit_regexp_match_op_binary(
        self, binary: BinaryExpression, operator: object, **kw: object
    ) -> str:
        """本项目唯一正则条件是消息含非空白字符，避免需要正则扩展。"""
        if getattr(binary.right, "value", None) != "[^[:space:]]":
            raise ValueError("SQL Server 不支持此正则表达式")
        return f"{self.process(binary.left, **kw)} LIKE (N'%[^ ' + NCHAR(9) + NCHAR(10) + NCHAR(11) + NCHAR(12) + NCHAR(13) + N']%')"

    @staticmethod
    def _safe_json(expr: str) -> str:
        """JSON null、标量、损坏文本都不交给仅接受对象或数组的解析器。"""
        return f"CASE WHEN ISJSON({expr})=1 THEN {expr} END"

    def _json_source(self, expression: Visitable, **kw: object) -> str:
        """仅在解析原始值时校验。JSON_QUERY 的中间结果只能是容器或 SQL NULL。

        重复嵌套 CASE 会在位置绑定方言按层复制路径参数；已转换为标量的下标仍需校验。
        """
        source = self.process(expression, **kw)
        if (
            isinstance(expression, BinaryExpression)
            and expression.operator is operators.json_getitem_op
            and isinstance(expression.type, JSON)
        ):
            return source
        return self._safe_json(source)

    def _json_value(self, field: BinaryExpression, **kw: object) -> str:
        source = self._json_source(field.left, **kw)
        path = self.process(field.right, **kw)
        return f"(SELECT [value] FROM OPENJSON({source}) WHERE [key]=SUBSTRING({path},4,LEN({path})-4))"

    def _render_json_extract_from_binary(
        self, binary: BinaryExpression, operator: object, **kw: object
    ) -> str:
        """嵌套路径的每一层都可能是 JSON null，先确保父值为有效容器。"""
        if isinstance(binary.type, String):
            return self._json_value(binary, **kw)
        source = self._json_source(binary.left, **kw)
        path = self.process(binary.right, **kw)
        if isinstance(binary.type, (Integer, Boolean)):
            target = "BIT" if isinstance(binary.type, Boolean) else "INT"
            return f"TRY_CONVERT({target}, JSON_VALUE({source}, {path}))"
        return f"JSON_QUERY({source}, {path})"

    def visit_function(
        self, func: Function, add_to_result_map: _ResultMapAppender | None = None, **kw: object
    ) -> str:
        """仅处理平台实际使用的函数和 JSON 结构，方言原生函数交由父类。"""
        name = func.name.lower()
        if name == "utc_timestamp":
            return "CAST(SYSUTCDATETIME() AS DATETIME2(6))"
        if name not in {
            "hex",
            "bin_to_uuid",
            "octet_length",
            "char_length",
            "json_type",
            "json_length",
            "json_contains",
            "json_keys",
            "json_object",
            "json_overlaps",
        }:
            return super().visit_function(func, add_to_result_map, **kw)
        args = list(func.clauses)
        if name == "json_overlaps":
            return self._overlap(args[0], args[1], **kw)
        if name == "json_object":
            pairs = [
                f"{self.process(k, **kw)}:JSON_QUERY({self.process(v, **kw)})"
                for k, v in zip(args[::2], args[1::2], strict=True)
            ]
            return "JSON_OBJECT(" + ",".join(pairs) + ")"
        if name == "json_type" and isinstance(args[0], BinaryExpression):
            field = args[0]
            source = self._json_source(field.left, **kw)
            path = self.process(field.right, **kw)
            return f"(SELECT CASE [type] WHEN 0 THEN 'NULL' WHEN 1 THEN 'STRING' WHEN 2 THEN CASE WHEN [value] NOT LIKE '%[.eE]%' THEN 'INTEGER' ELSE 'DOUBLE' END WHEN 3 THEN 'BOOLEAN' WHEN 5 THEN 'OBJECT' WHEN 4 THEN 'ARRAY' END FROM OPENJSON({source}) WHERE [key]=SUBSTRING({path},4,LEN({path})-4))"
        source = (
            self._json_source(args[0], **kw)
            if name in ("json_length", "json_keys", "json_contains")
            else self.process(args[0], **kw)
        )
        if name == "hex":
            return f"CONVERT(VARCHAR(32), {source}, 2)"
        if name == "bin_to_uuid":
            return f"LOWER(STUFF(STUFF(STUFF(STUFF(CONVERT(VARCHAR(32),{source},2),9,0,'-'),14,0,'-'),19,0,'-'),24,0,'-'))"
        if name == "octet_length":
            return (
                f"DATALENGTH(CONVERT(VARCHAR(MAX), {source} COLLATE Latin1_General_100_BIN2_UTF8))"
            )
        if name == "char_length":
            return f"(LEN({source} + N'.') - 1)"
        if name == "json_type":
            return f"CASE LEFT(LTRIM({source}),1) WHEN '{{' THEN 'OBJECT' WHEN '[' THEN 'ARRAY' END"
        if name in ("json_length", "json_keys"):
            if len(args) > 1:
                path = self.process(args[1], **kw)
                source = f"JSON_QUERY({source}, {path})"
            # 路径不存在时保持 SQL NULL，空数组和空对象仍有长度 0。
            aggregate = (
                "COUNT(*)"
                if name == "json_length"
                else (
                    """CONCAT('[',STRING_AGG(CONVERT(NVARCHAR(MAX),'"'+STRING_ESCAPE([key],'json')+'"'),','),']')"""
                )
            )
            return (
                f"(SELECT CASE WHEN v.doc IS NOT NULL THEN (SELECT {aggregate} "
                f"FROM OPENJSON(v.doc)) END FROM (VALUES ({source})) v(doc))"
            )
        candidate = args[1]
        if isinstance(candidate, Function) and candidate.name == "json_quote":
            predicate = "[value]=" + self.process(list(candidate.clauses)[0], **kw)
        else:
            # 平台只查询标量数组或含 kind 的输出对象数组。
            value = self.process(candidate, **kw)
            requested = self._safe_json(f"CONCAT('[',{value},']')")
            predicate = f"""EXISTS (SELECT 1 FROM OPENJSON({requested}) requested WHERE
                (requested.[type]=1 AND element.[type]=1 AND element.[value]=requested.[value]) OR
                (requested.[type]=5 AND element.[type]=5 AND JSON_VALUE(CASE WHEN element.[type]=5 THEN element.[value] END,'$.kind')=JSON_VALUE(CASE WHEN requested.[type]=5 THEN requested.[value] END,'$.kind')))"""
        return f"CASE WHEN EXISTS (SELECT 1 FROM OPENJSON({source}) element WHERE {predicate}) THEN 1 ELSE 0 END"

    def _overlap(self, extract: object, identifiers: Visitable, **kw: object) -> str:
        """旧会话清理只允许固定证据路径，对数组逐层展开，保留租户过滤和存在性判定。"""
        if not isinstance(extract, Function) or extract.name != "json_extract":
            raise ValueError("不支持的证据引用表达式")
        column, pattern = extract.clauses
        path = getattr(pattern, "value", "")
        source = self._safe_json(self.process(column, **kw))
        if path == "$.evidence.fixed_sample_runs.*":
            rows = f"OPENJSON({source},'$.evidence.fixed_sample_runs') evidence"
            ref = "evidence.[value]"
        elif path == "$.evidence.replay_run_ids":
            rows = f"OPENJSON({source},'$.evidence.replay_run_ids') evidence"
            ref = "evidence.[value]"
        else:
            if path.startswith("$.checks[*].samples[*]."):
                rows = f"OPENJSON({source},'$.checks') checks CROSS APPLY OPENJSON({self._safe_json('checks.[value]')},'$.samples') evidence"
            elif path.startswith("$.evidence[*]."):
                rows = f"OPENJSON({source},'$.evidence') evidence"
            else:
                raise ValueError("不支持的证据引用路径")
            key = path.rsplit(".", 1)[1]
            if key not in ("run_id", "source_run_id", "replay_run_id"):
                raise ValueError("不支持的证据引用键")
            ref = f"JSON_VALUE({self._safe_json('evidence.[value]')},'$.{key}')"
        return f"CASE WHEN EXISTS (SELECT 1 FROM {rows} JOIN OPENJSON({self._safe_json(self.process(identifiers, **kw))}) ids ON {ref}=ids.[value]) THEN 1 ELSE 0 END"
