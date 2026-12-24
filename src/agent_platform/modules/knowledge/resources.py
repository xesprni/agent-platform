"""知识空间的资源边界、操作契约及分层读取结果。"""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal, Protocol

from pydantic import Field, field_validator

from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import StrictModel


class KnowledgeLimits:
    """本地导入、目录遍历与工具结果的硬边界。"""

    DOCUMENT_BYTES: Final = 256 * 1024
    SEGMENT_BYTES: Final = 200
    PATH_CHARS: Final = 1024
    MAX_DEPTH: Final = 16
    PAGE: Final = 50
    HITS: Final = 10
    TOOL_BYTES: Final = 16 * 1024
    SUMMARY: Final = 2048
    SNIPPET: Final = 300
    SUFFIXES: Final = (".md", ".txt", ".markdown")


class KnowledgeTool(StrEnum):
    """SDK 目录名称也用于脱敏事件识别。"""

    BROWSE = "knowledge_browse"
    SEARCH = "knowledge_search"
    READ = "knowledge_read"

    @staticmethod
    def recoverable_codes() -> frozenset[str]:
        """只读资源查找中，模型可以安全修正的输入或目标错误。"""
        return frozenset({"KNOWLEDGE_PATH", "OPENVIKING_MISSING", "OPENVIKING_INVALID"})


class Layer(StrEnum):
    """摘要、概览与文件内容。"""

    ABSTRACT = "L0"
    OVERVIEW = "L1"
    DETAILS = "L2"


def account_for(tenant_id: str) -> str:
    """固定 ASCII 账号名，避免租户标识经大小写折叠或转义后重合。"""
    if not tenant_id:
        raise DomainError("KNOWLEDGE_IDENTITY", "缺少租户身份", 403)
    return "t" + hashlib.sha256(tenant_id.encode()).hexdigest()[:32]


def valid_segment(name: str) -> bool:
    """不进行 URL 解码，拒绝占位符、隐藏索引、保留域、兼容字符及不可见分隔。"""
    normalized = unicodedata.normalize("NFKC", name)
    for segment in (name, normalized):
        if (
            not segment
            or len(segment.encode()) > KnowledgeLimits.SEGMENT_BYTES
            or segment != segment.strip(" .")
            or ".." in segment
            or segment.casefold() in {"user", "agent", "session", "resources", "temp"}
            or not re.fullmatch(r"[\w .()（）-]+", segment)
        ):
            return False
    return True


@dataclass(frozen=True, kw_only=True)
class Library:
    """可信调用者与已授权库。绝对 URI 必须逐段落在当前根内。"""

    tenant_id: str
    actor_id: str
    base_id: str

    @property
    def root(self) -> str:
        """库 ID 来自平台生成的 UUID。"""
        if not valid_segment(self.base_id):
            raise DomainError("KNOWLEDGE_PATH", "非法库标识", 403)
        return f"viking://resources/{account_for(self.tenant_id)}/{self.base_id}"

    def resolve(self, path: str, *, absolute: bool = False) -> str:
        """仅空相对路径代表根。上游返回值必须是完整 URI，禁止前缀碰撞。"""
        if path == self.root or (not path and not absolute):
            return self.root
        prefix = self.root + "/"
        relative = path.removeprefix(prefix)
        parts = relative.split("/")
        if (
            (absolute and relative == path)
            or len(path) > KnowledgeLimits.PATH_CHARS
            or len(parts) > KnowledgeLimits.MAX_DEPTH
            or not all(valid_segment(part) for part in parts)
        ):
            raise DomainError("KNOWLEDGE_PATH", "资源路径无效或超出当前知识库", 403)
        return prefix + relative


class Browse(StrictModel):
    """分页列出一层或树状目录。"""

    path: str = Field(default="", max_length=KnowledgeLimits.PATH_CHARS)
    tree: bool = False
    offset: int = Field(default=0, ge=0, le=100000)
    limit: int = Field(default=KnowledgeLimits.PAGE, ge=1, le=KnowledgeLimits.PAGE)


class Document(StrictModel):
    """只接收本地 UTF-8 文本。路径只用于库内目标，不能传地址或服务端文件。"""

    path: str = Field(default="", max_length=KnowledgeLimits.PATH_CHARS)
    filename: str
    content: str = Field(min_length=1, max_length=KnowledgeLimits.DOCUMENT_BYTES)

    @field_validator("filename")
    @classmethod
    def filename_only(cls, value: str) -> str:
        """拒绝多段路径、隐藏文件和非文本扩展名。"""
        if not valid_segment(value) or not value.lower().endswith(KnowledgeLimits.SUFFIXES):
            raise ValueError("仅支持安全文件名的 Markdown 或文本文件")
        return value

    @field_validator("content")
    @classmethod
    def text_only(cls, value: str) -> str:
        """限制编码后的字节数，禁止二进制、图片和本地附件引用。"""
        if (
            not value.strip()
            or len(value.encode()) > KnowledgeLimits.DOCUMENT_BYTES
            or re.search(
                r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|!\[|<\s*(?:img|svg|iframe|picture|object|embed)\b|\bdata\s*:",
                value,
                re.I,
            )
        ):
            raise ValueError("请提供 256 KiB 内的纯文本，不支持内嵌资源或 data URI")
        return value


class ReadLayer(StrictModel):
    """按需读取一层，目录不提供全文。"""

    path: str = Field(max_length=KnowledgeLimits.PATH_CHARS)
    layer: Layer


class Find(StrictModel):
    """语义检索或按名称查找，路径模式不接受用户通配符。"""

    query: str = Field(min_length=1, max_length=1000)
    mode: Literal["semantic", "path"] = "semantic"
    limit: int = Field(default=KnowledgeLimits.HITS, ge=1, le=KnowledgeLimits.HITS)

    @field_validator("query")
    @classmethod
    def non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("请输入问题或文件名")
        return value.strip()


class Entry(StrictModel):
    """目录成员，名称从通过校验的 URI 提取。"""

    uri: str
    directory: bool
    abstract: str = ""


class Listing(StrictModel):
    """目录顺序与下一页信息由上游确定。"""

    items: list[Entry]
    has_more: bool


class Preview(StrictModel):
    """source_uri 标明文件 L1 来自父目录。"""

    uri: str
    layer: Layer
    source_uri: str
    state: Literal["available", "missing", "directory"]
    text: str = ""


class Hit(StrictModel):
    """匹配度与片段只取真实返回值，路径查找没有分数。"""

    uri: str
    score: float | None = Field(default=None, allow_inf_nan=False)
    abstract: str = ""
    overview: str = ""
    snippet: str = ""
    layer: Layer | None = None


class Imported(StrictModel):
    """只在语义处理与向量队列均确认后报告完成。"""

    uri: str
    state: Literal["indexed", "pending", "failed"]


class ResourceStore(Protocol):
    """内容仓库端口，调用前须已校验当前身份和目录权限。"""

    def configured(self, tenant_id: str) -> bool: ...
    async def health(self, tenant_id: str, actor_id: str) -> None: ...
    async def create(self, library: Library) -> None: ...
    async def browse(self, library: Library, query: Browse) -> Listing: ...
    async def read(self, library: Library, query: ReadLayer) -> Preview: ...
    async def search(
        self, library: Library, query: Find, *, summaries: bool = False
    ) -> list[Hit]: ...
    async def upload(self, library: Library, command: Document) -> Imported: ...
    async def remove(self, library: Library, path: str, *, whole: bool = False) -> None: ...
