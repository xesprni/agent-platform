"""历史SQL备份的安全拆分；不输出或执行数据，DML原始字节逐条校验。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Final

from sqlglot import Dialect, exp
from sqlglot.errors import TokenError

from tools.schema_export_mysql import ExportError
from tools.sql_delivery import (
    CreateDefinition,
    SqlStatement,
    format_create,
    is_redundant_control,
    iter_statements,
    ordered_creates,
    parse_structure,
)


@dataclass(frozen=True, kw_only=True)
class BackupSplitOptions:
    """三个输出必须处于原备份目录；不允许替换成其他恢复目标。"""

    source: Path
    data: Path
    manifest: Path


@dataclass(frozen=True, kw_only=True)
class BackupSplitReport:
    """可安全显示的计数/验证结果，无SQL、数据、表内容或秘密。"""

    tables: int
    data_statements: int
    hashes_match: bool
    reused_data: bool


class RestoreControls:
    """历史dump数据原顺序恢复所必需的普通会话设置；不含版本包装。"""

    SQL_MODE: Final = "NO_AUTO_VALUE_ON_ZERO"
    PREFIX: Final = (
        "SET @ap_restore_time_zone = @@SESSION.time_zone;",
        "SET @ap_restore_sql_mode = @@SESSION.sql_mode;",
        "SET @ap_restore_fk_checks = @@SESSION.foreign_key_checks;",
        "SET SESSION time_zone = '+00:00';",
        "SET SESSION sql_mode = 'NO_AUTO_VALUE_ON_ZERO';",
        "SET SESSION foreign_key_checks = 0;",
    )
    SUFFIX: Final = (
        "SET SESSION foreign_key_checks = @ap_restore_fk_checks;",
        "SET SESSION sql_mode = @ap_restore_sql_mode;",
        "SET SESSION time_zone = @ap_restore_time_zone;",
    )

    @classmethod
    def prefix(cls) -> bytes:
        """固定UTC及原dump解析模式，临时允许保留原先子后父的数据顺序。"""
        return (
            "-- 以下普通设置用于历史数据恢复；不改变数据库的引擎/字符集/排序配置。\n"
            + "\n".join(cls.PREFIX)
            + "\n\n"
        ).encode()

    @classmethod
    def suffix(cls) -> bytes:
        """恢复调用会话原有设置；恢复后仍需独立外键数据完整性检查。"""
        return ("\n-- 恢复当前会话原有设置。\n" + "\n".join(cls.SUFFIX) + "\n").encode()


@dataclass(frozen=True, kw_only=True)
class DataProof:
    """数据原始语句摘要与受控恢复包装状态。"""

    hashes: tuple[str, ...]
    controls_present: bool


def inspect_data(stream: BinaryIO) -> DataProof:
    """DML不进入AST；仅普通SET用成熟语法核对固定前后缀，不允许其他控制混入。"""
    hashes = []
    prefix: list[str] = []
    suffix: list[str] = []
    saw_data = False
    for statement in iter_statements(stream):
        if statement.keyword == "SET":
            if any(comment.startswith("!") for comment in statement.comments):
                raise ExportError("历史恢复设置不能使用版本包装")
            normalized = parse_structure(statement.sql).sql(dialect="mysql")
            (suffix if saw_data else prefix).append(normalized)
            continue
        if statement.keyword not in {"INSERT", "REPLACE", "UPDATE", "DELETE"}:
            raise ExportError("历史数据文件包含非DML，拒绝覆盖")
        if suffix or any(comment.startswith("!") for comment in statement.comments):
            raise ExportError("历史DML顺序或可执行包装不受支持")
        saw_data = True
        hashes.append(hashlib.sha256(statement.raw).hexdigest())
    controls = bool(prefix or suffix)
    if controls and (
        prefix != [parse_structure(value).sql(dialect="mysql") for value in RestoreControls.PREFIX]
        or suffix
        != [parse_structure(value).sql(dialect="mysql") for value in RestoreControls.SUFFIX]
    ):
        raise ExportError("历史恢复会话设置不完整或不是已审核固定配置")
    return DataProof(hashes=tuple(hashes), controls_present=controls)


def data_hashes(stream: BinaryIO) -> list[str]:
    """只返回原DML逐条摘要，恢复SET不作为业务数据语句参与比较。"""
    return list(inspect_data(stream).hashes)


def validate_dump_session(statement: SqlStatement, *, allow_restore: bool = False) -> bool:
    """仅允许已审核字面量，标准旧值恢复只能出现在全部数据之后。

    返回是否开始恢复旧解析环境；调用方禁止随后再处理DDL/DML。动态表达式、
    数字、DEFAULT或未知变量无法证明原数据语义，必须在发布前受控失败。
    """
    fragments = [statement.sql] if statement.keyword == "SET" else []
    fragments.extend(
        re.sub(r"^!\d*\s*", "", comment)
        for comment in statement.comments
        if comment.startswith("!")
    )
    restoring = False
    for fragment in fragments:
        try:
            tokens = Dialect.get_or_raise("mysql").tokenize(fragment)
        except TokenError:
            raise ExportError("dump会话设置词法结构无效") from None
        if not tokens or tokens[0].text.upper() != "SET":
            # ENABLE/DISABLE KEYS等已由前一层限定，不影响字面量解释。
            continue
        expression = parse_structure(fragment)
        if not isinstance(expression, exp.Set):
            raise ExportError("dump会话设置不符合受控SET语法")
        for item in expression.expressions:
            assignment = item.this
            if not isinstance(assignment, exp.EQ):
                continue
            target = assignment.this
            if not isinstance(target, (exp.Column, exp.SessionParameter)):
                continue
            name = target.name.upper()
            if name not in {"SQL_MODE", "TIME_ZONE"}:
                continue
            scope = str(item.args.get("kind") or target.args.get("kind") or "").upper()
            if scope not in {"", "SESSION", "LOCAL"} or (
                isinstance(target, exp.Column)
                and target.table.upper() not in {"", "SESSION", "LOCAL"}
            ):
                raise ExportError("原dump的解析环境作用域不在已验证恢复合同中")
            expected = RestoreControls.SQL_MODE if name == "SQL_MODE" else "+00:00"
            value = assignment.expression
            if isinstance(value, exp.Literal) and value.is_string and value.this == expected:
                continue
            if (
                allow_restore
                and isinstance(value, exp.Parameter)
                and value.name.upper() == f"OLD_{name}"
            ):
                restoring = True
                continue
            raise ExportError("原dump的SQL_MODE或时区不在已验证恢复合同中，未修改原文件")
    return restoring


def _temporary(directory: Path) -> tuple[Path, BinaryIO]:
    """临时文件0600，完整验证后才发布；不会提前截断已有交付文件。"""
    descriptor, name = tempfile.mkstemp(prefix=".sql-split-", dir=directory)
    return Path(name), os.fdopen(descriptor, "w+b")


def _sync(stream: BinaryIO) -> None:
    """确认文件内容落盘后才允许将其作为原备份的替代。"""
    stream.flush()
    os.fsync(stream.fileno())


def _sync_directory(directory: Path) -> None:
    """持久化发布顺序，保证原mixed文件替换前数据文件目录项已落盘。"""
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def split_backup(options: BackupSplitOptions, comments: Mapping[str, str]) -> BackupSplitReport:
    """先临时拆分/逐条验证，再发布数据、证明清单，最后原子替换DDL。

    既有DML正文不能覆盖为空或不同数据；原mixed中的DML须逐条摘要相同，已拆分
    文件须匹配先前证明清单。仅完整核验后可原子补充必要恢复设置，正文不变。
    发布中断保留原mixed或已验证的数据，重跑可续作。
    """
    directory = options.source.resolve().parent
    if (
        any(path.resolve().parent != directory for path in (options.data, options.manifest))
        or len({path.resolve() for path in (options.source, options.data, options.manifest)}) != 3
    ):
        raise ExportError("拆分路径必须是同目录三个不同文件")
    staged: list[Path] = []
    data_stream: BinaryIO | None = None
    try:
        data_path, data_stream = _temporary(directory)
        staged.append(data_path)
        definitions: list[CreateDefinition] = []
        original_hashes: list[str] = []
        restoration_started = False
        source_hash = hashlib.sha256()
        with options.source.open("rb") as source_stream:
            initial_stat = os.fstat(source_stream.fileno())
            # 全文件摘要独立流式计算，只用于恢复证明，不显示内容。
            while block := source_stream.read(1024 * 1024):
                source_hash.update(block)
            source_stream.seek(0)
            with data_stream:
                data_stream.write(
                    "-- 历史备份数据；仅在匹配的DDL成功导入隔离空库后恢复。\n\n".encode()
                )
                data_stream.write(RestoreControls.prefix())
                for statement in iter_statements(source_stream):
                    if is_redundant_control(statement):
                        restoration_started = (
                            validate_dump_session(statement, allow_restore=bool(original_hashes))
                            or restoration_started
                        )
                        continue
                    if restoration_started:
                        raise ExportError("原dump恢复旧解析环境后仍有结构或数据语句，未修改原文件")
                    if statement.keyword == "CREATE":
                        definitions.append(format_create(statement, comments))
                    elif statement.keyword in {"INSERT", "REPLACE", "UPDATE", "DELETE"}:
                        if any(comment.startswith("!") for comment in statement.comments):
                            raise ExportError("历史DML含可执行包装，不能在字节保留条件下转换")
                        original_hashes.append(hashlib.sha256(statement.raw).hexdigest())
                        data_stream.write(statement.raw)
                        data_stream.write(b"\n")
                    elif statement.keyword == "DROP":
                        expression = parse_structure(statement.sql)
                        if (
                            not isinstance(expression, exp.Drop)
                            or expression.args.get("kind") != "TABLE"
                            or not expression.args.get("exists")
                        ):
                            raise ExportError("历史结构含非受控删除语句")
                    else:
                        raise ExportError("历史备份含未知语句类型，未修改原文件")
                if original_hashes:
                    data_stream.write(RestoreControls.suffix())
                _sync(data_stream)
            final_stat = os.fstat(source_stream.fileno())
            if (initial_stat.st_size, initial_stat.st_mtime_ns) != (
                final_stat.st_size,
                final_stat.st_mtime_ns,
            ):
                raise ExportError("原备份在读取期间发生变更，未发布拆分文件")
        if original_hashes:
            with data_path.open("rb") as stream:
                if data_hashes(stream) != original_hashes:
                    raise ExportError("历史数据临时文件逐条摘要不一致")
        previous: dict[str, object] = {}
        if options.manifest.exists():
            try:
                parsed_manifest = json.loads(options.manifest.read_text())
            except (ValueError, OSError):
                raise ExportError("既有拆分证明清单无效，拒绝覆盖") from None
            if not isinstance(parsed_manifest, dict):
                raise ExportError("既有拆分证明清单必须是JSON对象，拒绝覆盖")
            previous = parsed_manifest
        reused = options.data.exists()
        upgrade_controls = False
        existing_stat = None
        if reused:
            existing_stat = options.data.stat()
            with options.data.open("rb") as stream:
                existing_proof = inspect_data(stream)
                existing_hashes = list(existing_proof.hashes)
            upgrade_controls = not existing_proof.controls_present
            expected = original_hashes or previous.get("data_statement_sha256")
            if not isinstance(expected, list) or not existing_hashes or existing_hashes != expected:
                raise ExportError("已有数据文件与原始备份或证明清单不一致，未覆盖")
            hashes = existing_hashes
        else:
            if not original_hashes:
                raise ExportError("原文件不含数据且无已验证数据文件，拒绝发布空DML")
            hashes = original_hashes
        if reused and upgrade_controls and not original_hashes:
            # 只在验证完整同一DML后升级旧交付包装，不覆盖成空文件或重写原始数据。
            with data_path.open("wb") as staged_data, options.data.open("rb") as existing:
                staged_data.write("-- 历史备份数据；原数据语句字节及顺序保持不变。\n\n".encode())
                staged_data.write(RestoreControls.prefix())
                for statement in iter_statements(existing):
                    staged_data.write(statement.raw)
                    staged_data.write(b"\n")
                staged_data.write(RestoreControls.suffix())
                _sync(staged_data)
            with data_path.open("rb") as staged_data:
                if data_hashes(staged_data) != hashes:
                    raise ExportError("历史恢复包装升级的数据摘要不一致")
        definitions_ordered = ordered_creates(definitions)
        if not definitions_ordered:
            raise ExportError("历史备份缺少表定义")
        ddl = (
            "-- 历史备份结构；仅用于匹配版本的隔离空库，先结构后数据。\n-- 引擎、字符集和排序规则继承经确认的目标环境默认值。\n\n".encode()
            + b"\n\n".join(item.sql for item in definitions_ordered)
            + b"\n"
        )
        ddl_path, ddl_stream = _temporary(directory)
        staged.append(ddl_path)
        with ddl_stream:
            ddl_stream.write(ddl)
            _sync(ddl_stream)
        original_sha = (
            previous.get("original_mixed_sha256")
            if not original_hashes
            else source_hash.hexdigest()
        )
        proof = {
            "format_version": 2,
            "source": options.source.name,
            "data": options.data.name,
            "original_mixed_sha256": original_sha,
            "ddl_sha256": hashlib.sha256(ddl).hexdigest(),
            "data_statement_count": len(hashes),
            "data_statement_sha256": hashes,
            "tables": len(definitions_ordered),
            "data_bytes_unchanged": True,
            "restore_controls": {
                "time_zone": "+00:00",
                "sql_mode": RestoreControls.SQL_MODE,
                "foreign_key_checks": "temporary_disabled_then_restored",
            },
        }
        proof_path, proof_stream = _temporary(directory)
        staged.append(proof_path)
        proof_bytes = (json.dumps(proof, ensure_ascii=False, indent=2) + "\n").encode()
        proof_unchanged = options.manifest.exists() and options.manifest.read_bytes() == proof_bytes
        source_unchanged = source_hash.hexdigest() == hashlib.sha256(ddl).hexdigest()
        with proof_stream:
            proof_stream.write(proof_bytes)
            _sync(proof_stream)
        current_source_stat = options.source.stat()
        if (initial_stat.st_ino, initial_stat.st_mtime_ns, initial_stat.st_size) != (
            current_source_stat.st_ino,
            current_source_stat.st_mtime_ns,
            current_source_stat.st_size,
        ):
            raise ExportError("原备份在核验后改变，未发布")
        if reused and existing_stat is not None:
            current_stat = options.data.stat()
            if (existing_stat.st_mtime_ns, existing_stat.st_size) != (
                current_stat.st_mtime_ns,
                current_stat.st_size,
            ):
                raise ExportError("已有数据文件在核验后改变，未发布")
        if reused and upgrade_controls:
            os.replace(data_path, options.data)
            _sync_directory(directory)
        elif not reused:
            # link为不覆盖发布；并发创建同名文件将失败，原mixed备份仍完整。
            os.link(data_path, options.data)
            _sync_directory(directory)
        if not proof_unchanged:
            os.replace(proof_path, options.manifest)
            _sync_directory(directory)
        if not source_unchanged:
            os.replace(ddl_path, options.source)
            _sync_directory(directory)
        return BackupSplitReport(
            tables=len(definitions_ordered),
            data_statements=len(hashes),
            hashes_match=True,
            reused_data=reused,
        )
    except OSError:
        raise ExportError("拆分文件写入或发布失败；保留原备份/已有数据供核验重跑") from None
    finally:
        if data_stream is not None and not data_stream.closed:
            data_stream.close()
        for path in staged:
            path.unlink(missing_ok=True)


def main() -> int:
    """CLI只输出安全计数，解析失败不打印异常原文或SQL。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    options = parser.parse_args()
    from agent_platform.bootstrap.database import Base
    from agent_platform.bootstrap.models import load_models

    load_models()
    comments = {
        name: table.comment for name, table in Base.metadata.tables.items() if table.comment
    }
    comments.update(
        {
            "alembic_version": "平台结构版本标记",
            "checkpoint_migrations": "检查点结构版本",
            "checkpoints": "Agent检查点",
            "checkpoint_blobs": "检查点二进制块",
            "checkpoint_writes": "检查点待定写入",
            "store": "Agent长期记忆",
            "store_migrations": "长期记忆结构版本",
        }
    )
    try:
        report = split_backup(
            BackupSplitOptions(
                source=options.source,
                data=options.source.with_name("database-data.sql"),
                manifest=options.source.with_name("database-split-manifest.json"),
            ),
            comments,
        )
    except ExportError as error:
        print(str(error))
        return 1
    print(
        f"拆分完成：表={report.tables}；数据语句={report.data_statements}；逐条摘要一致={report.hashes_match}；保留已有数据={report.reused_data}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
