"""SQL交付词法边界：有界分句、结构属性整理与依赖排序，不解析或重写业务数据。"""

from __future__ import annotations

import heapq
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import BinaryIO, Final

from sqlglot import Dialect, exp
from sqlglot.dialects.mysql import MySQL
from sqlglot.errors import ParseError, TokenError
from sqlglot.parsers.mysql import MySQLParser
from sqlglot.tokens import Token, TokenType

from tools.schema_export_mysql import ExportError


class SqlDeliveryLimits:
    """逐语句缓冲上限，避免为历史大备份构造全量AST或token集合。"""

    MAX_STATEMENT_BYTES: Final = 16 * 1024 * 1024


@dataclass(frozen=True, kw_only=True)
class SqlStatement:
    """成熟词法器定位的完整语句；raw保留首token至终止分号的原始UTF-8字节。"""

    raw: bytes
    sql: str
    tokens: tuple[Token, ...]
    comments: tuple[str, ...] = ()

    @property
    def keyword(self) -> str:
        """返回首个实际语法token；注释和字符串不能成为语句类型。"""
        return self.tokens[0].text.upper()


@dataclass(frozen=True, kw_only=True)
class CreateDefinition:
    """单表原始结构及已解析依赖；不维护第二套CREATE定义。"""

    name: str
    dependencies: frozenset[str]
    sql: bytes


def iter_statements(stream: BinaryIO) -> Iterator[SqlStatement]:
    """使用sqlglot的MySQL词法器定位顶层分号，按行有界缓冲。

    不自行扫描引号、反斜线或注释。未闭合字面量由词法器报告并继续读下一行；
    到达EOF仍不完整、缺终止分号或超过16MiB时失败，错误不附带任何SQL正文。
    """
    buffer = b""
    dialect = Dialect.get_or_raise("mysql")
    while True:
        line = stream.readline(SqlDeliveryLimits.MAX_STATEMENT_BYTES + 1)
        if not line:
            if buffer.strip():
                try:
                    tokens = dialect.tokenize(buffer.decode("utf-8"))
                except (TokenError, UnicodeDecodeError):
                    raise ExportError("SQL文件末尾包含未闭合词法结构") from None
                if tokens:
                    raise ExportError("SQL语句缺少终止分号")
                tail_tokens = tuple(dialect.tokenize(buffer.decode("utf-8") + ";"))
                is_redundant_control(
                    SqlStatement(
                        raw=b";",
                        sql=";",
                        tokens=tail_tokens,
                        comments=tuple(
                            comment for token in tail_tokens for comment in token.comments
                        ),
                    )
                )
            return
        buffer += line
        if len(buffer) > SqlDeliveryLimits.MAX_STATEMENT_BYTES:
            raise ExportError("SQL单语句超过16MiB交付上限")
        try:
            text = buffer.decode("utf-8")
            tokens = dialect.tokenize(text)
        except (TokenError, UnicodeDecodeError):
            continue
        terminators = [
            index for index, token in enumerate(tokens) if token.token_type == TokenType.SEMICOLON
        ]
        if not terminators:
            continue
        first = 0
        consumed = 0
        for last in terminators:
            selected = tokens[first : last + 1]
            start = selected[0].start
            end = selected[-1].end + 1
            sql = text[start:end]
            # token中的位置相对当前片段，后续结构属性修改仍使用该片段重新tokenize。
            yield SqlStatement(
                raw=sql.encode("utf-8"),
                sql=sql,
                tokens=tuple(dialect.tokenize(sql)),
                comments=tuple(comment for token in selected for comment in token.comments),
            )
            consumed = end
            first = last + 1
        buffer = text[consumed:].encode("utf-8")


class DeliveryMySQL(MySQL):
    """沿用成熟MySQL语法，只将带原文的fallback日志改为受控失败。"""

    class Parser(MySQLParser):
        """不接受回退Command，以免库日志输出待处理SQL。"""

        def _warn_unsupported(self) -> None:
            raise ExportError("SQL包含解析器尚未支持的命令")


def parse_structure(sql: str) -> exp.Expr:
    """严格解析结构；未知或不支持语法失败关闭，不暴露解析器附带的输入片段。"""
    try:
        expressions = DeliveryMySQL().parse(sql)
        if len(expressions) != 1 or expressions[0] is None:
            raise ExportError("结构语句必须是单个完整语法单元")
        expression = expressions[0]
    except (ParseError, TokenError, ValueError):
        raise ExportError("SQL结构语句不能由受控MySQL解析器识别") from None
    if isinstance(expression, exp.Command):
        raise ExportError("SQL结构包含尚未支持的命令")
    return expression


def is_redundant_control(statement: SqlStatement) -> bool:
    """只跳过dump会话保存/恢复、表锁和索引启停包装；未知可执行注释拒绝。"""
    for comment in statement.comments:
        if not comment.startswith("!"):
            continue
        body = re.sub(r"^!\d*\s*", "", comment)
        try:
            inner = tuple(Dialect.get_or_raise("mysql").tokenize(body))
        except TokenError:
            raise ExportError("SQL可执行注释词法结构无效") from None
        if not inner:
            continue
        keyword = inner[0].text.upper()
        if keyword == "SET" and all(token.token_type != TokenType.SEMICOLON for token in inner):
            continue
        if (
            len(inner) == 5
            and keyword == "ALTER"
            and inner[1].token_type == TokenType.TABLE
            and inner[3].text.upper() in {"ENABLE", "DISABLE"}
            and inner[4].text.upper() == "KEYS"
        ):
            continue
        raise ExportError("SQL含未知可执行版本注释，拒绝丢弃或隐式执行")
    return statement.keyword in {";", "SET", "LOCK TABLES", "UNLOCK TABLES"}


def _property_end(tokens: Sequence[Token], start: int) -> int:
    """属性值必须为单个名字/字面量，复合未知选项不能静默删除。"""
    index = start + 1
    if index < len(tokens) and tokens[index].token_type == TokenType.EQ:
        index += 1
    if index >= len(tokens) or tokens[index].token_type not in {
        TokenType.VAR,
        TokenType.IDENTIFIER,
        TokenType.STRING,
        TokenType.NUMBER,
    }:
        raise ExportError("SQL环境属性的值格式不受支持")
    return index


def tighten_removed_properties(
    statement: SqlStatement, removals: Sequence[tuple[int, int, str]]
) -> list[tuple[int, int, str]]:
    """只收紧已确认删除属性两侧的词法间隙；不处理任何字符串或列注释正文。"""
    merged: list[tuple[int, int]] = []
    for begin, end, _ in sorted(removals):
        if merged and statement.sql[merged[-1][1] : begin].isspace():
            previous_begin, _ = merged.pop()
            merged.append((previous_begin, end))
        else:
            merged.append((begin, end))
    changes = []
    for begin, end in merged:
        previous_end = max(
            (token.end + 1 for token in statement.tokens if token.end < begin), default=begin
        )
        following = next((token for token in statement.tokens if token.start >= end), None)
        following_start = following.start if following is not None else end
        before, after = statement.sql[previous_end:begin], statement.sql[end:following_start]
        if (before and not before.isspace()) or (after and not after.isspace()):
            raise ExportError("环境属性旁存在非空白词法间隙，拒绝整理")
        whitespace = after if "\n" in after else before if "\n" in before else " "
        if (
            following is not None
            and following.token_type in {TokenType.SEMICOLON, TokenType.COMMA, TokenType.R_PAREN}
            and "\n" not in whitespace
        ):
            whitespace = ""
        changes.append((previous_end, following_start, whitespace))
    return changes


def format_create(statement: SqlStatement, comments: Mapping[str, str]) -> CreateDefinition:
    """仅删除词法器确认的环境属性范围，列定义/默认/索引/FK原文本保留。

    表简介使用sqlglot标准字符串生成器转义。业务字符串中的ENGINE/COLLATE、
    分号及SQL片段从不做正则替换；原始数据语句完全不进入此函数。
    """
    expression = parse_structure(statement.sql)
    if not isinstance(expression, exp.Create) or expression.args.get("kind") != "TABLE":
        raise ExportError("DDL交付只允许CREATE TABLE")
    if expression.find(exp.Collate) is not None:
        raise ExportError("DDL包含表达式COLLATE，不能在保留约束语义时删除")
    schema = expression.this
    if (
        not isinstance(schema, exp.Schema)
        or not isinstance(schema.this, exp.Table)
        or schema.this.db
    ):
        raise ExportError("CREATE必须是未指定数据库的明确表定义")
    name = schema.this.name
    dependencies = set()
    for reference in expression.find_all(exp.Reference):
        target = reference.this
        if (
            not isinstance(target, exp.Schema)
            or not isinstance(target.this, exp.Table)
            or target.this.db
        ):
            raise ExportError("外键引用必须是同库明确表")
        dependencies.add(target.this.name)
    tokens = statement.tokens
    schema_end = max((node.meta.get("end", -1) for node in schema.walk()), default=-1)
    has_engine = expression.find(exp.EngineProperty) is not None
    changes: list[tuple[int, int, str]] = []
    for index, token in enumerate(tokens):
        character_pair = (
            token.token_type == TokenType.CHAR
            and token.text.upper() == "CHARACTER"
            and index + 1 < len(tokens)
            and tokens[index + 1].token_type == TokenType.SET
        )
        environment_property = character_pair or token.token_type in {
            TokenType.CHARACTER_SET,
            TokenType.COLLATE,
        }
        engine_property = (
            has_engine
            and token.start > schema_end
            and token.token_type == TokenType.VAR
            and token.text.upper() == "ENGINE"
            and index + 1 < len(tokens)
            and tokens[index + 1].token_type == TokenType.EQ
        )
        if not environment_property and not engine_property:
            continue
        end = _property_end(tokens, index + 1 if character_pair else index)
        first = (
            index - 1
            if environment_property
            and index > 0
            and tokens[index - 1].token_type == TokenType.DEFAULT
            else index
        )
        changes.append((tokens[first].start, tokens[end].end + 1, ""))
    changes = tighten_removed_properties(statement, changes)
    brief = comments.get(name)
    if brief is not None:
        comment = expression.find(exp.SchemaCommentProperty)
        literal = exp.Literal.string(brief).sql(dialect="mysql")
        if comment is not None and isinstance(comment.this, exp.Literal):
            comment_begin, comment_end = (
                comment.this.meta.get("start"),
                comment.this.meta.get("end"),
            )
            if not isinstance(comment_begin, int) or not isinstance(comment_end, int):
                raise ExportError("表简介缺少可靠的词法位置")
            changes.append((comment_begin, comment_end + 1, literal))
        else:
            changes.append((tokens[-1].start, tokens[-1].start, f" COMMENT={literal}"))
    output = statement.sql
    previous = len(output) + 1
    for begin, end, value in sorted(changes, reverse=True):
        if end > previous:
            raise ExportError("SQL属性修改范围重叠")
        output = output[:begin] + value + output[end:]
        previous = begin
    return CreateDefinition(
        name=name, dependencies=frozenset(dependencies), sql=output.encode("utf-8")
    )


def ordered_creates(definitions: Sequence[CreateDefinition]) -> tuple[CreateDefinition, ...]:
    """按FK依赖稳定拓扑排序；未知父表、重复表和环必须显式拒绝。"""
    by_name = {definition.name: definition for definition in definitions}
    if len(by_name) != len(definitions):
        raise ExportError("DDL包含重复建表定义")
    missing = {
        parent
        for definition in definitions
        for parent in definition.dependencies
        if parent not in by_name
    }
    if missing:
        raise ExportError("DDL缺少外键父表，拒绝关闭外键检查绕过")
    pending = {name: set(definition.dependencies) for name, definition in by_name.items()}
    ready = [name for name, parents in pending.items() if not parents]
    heapq.heapify(ready)
    ordered: list[CreateDefinition] = []
    while ready:
        name = heapq.heappop(ready)
        ordered.append(by_name[name])
        for child in sorted(pending):
            if name in pending[child]:
                pending[child].remove(name)
                if not pending[child]:
                    heapq.heappush(ready, child)
    if len(ordered) != len(definitions):
        raise ExportError("DDL存在外键依赖环，无法直接按依赖安装")
    return tuple(ordered)
