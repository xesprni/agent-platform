"""区分数据库行身份与公开 UUID；SDK 和外部协议只使用公开身份。"""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import ColumnElement, and_, false, or_
from sqlalchemy.dialects.mysql import BIGINT, BINARY
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.types import TypeDecorator

type InternalId = int


def internal_id_type() -> BIGINT:
    """为主键及同库关联生成完全一致的无符号 64 位类型。"""
    return BIGINT(unsigned=True)


def parse_public_uid(value: str) -> str | None:
    """规范化外部 UUID；非法输入返回空值供资源查询安全返回不存在。"""
    try:
        return str(UUID(value))
    except (ValueError, AttributeError, TypeError):
        return None


class PublicUUID(TypeDecorator[str]):
    """数据库保存 16 字节，应用始终读写标准 UUID 字符串。

    业务入口必须先调用 parse_public_uid；适配器拒绝错误的内部写入，
    不承担资源授权或把任意数字解释为 UUID 的职责。
    """

    impl = BINARY(16)
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Dialect) -> bytes | None:
        """仅转换合法 UUID，空值保留其 SQL NULL 含义。"""
        return UUID(value).bytes if value is not None else None

    def process_result_value(self, value: bytes | None, dialect: Dialect) -> str | None:
        """读取时恢复稳定公开字符串，绝不暴露数据库二进制格式。"""
        return str(UUID(bytes=value)) if value is not None else None


def revision_pairs(
    identity: InstrumentedAttribute[str] | InstrumentedAttribute[int],
    revision: InstrumentedAttribute[int],
    pairs: Iterable[tuple[str | int | None, int]],
) -> ColumnElement[bool]:
    """对有界修订列表进行逐对匹配。SQL Server 不支持行值 IN，拆成两个 IN 会误授权。"""
    return or_(
        false(),
        *(and_(identity == key, revision == version) for key, version in pairs if key is not None),
    )
