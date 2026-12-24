"""知识库目录与旧版 Workflow 问答修订的兼容契约。"""

from enum import StrEnum
from typing import Annotated

from pydantic import Field, StringConstraints

from agent_platform.shared.schemas import StrictModel

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Answer = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
Source = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Aliases = Annotated[list[Question], Field(max_length=32)]


class CreateBase(StrictModel):
    """创建知识库的名称、简介和启用状态。"""

    name: Name
    description: Description = ""
    enabled: bool = True


class ExpectedRevision(StrictModel):
    """调用方上次读取的资源或条目修订，用于乐观并发控制。"""

    expected_revision: int = Field(ge=1)


class UpdateBase(ExpectedRevision):
    """在相同修订下修改知识库基本信息。"""

    name: Name | None = None
    description: Description | None = None
    enabled: bool | None = None


class CreateArticle(StrictModel):
    """一条核准答复及其问题、其他问法和来源。"""

    question: Question
    answer: Answer
    aliases: Aliases = Field(default_factory=list)
    source: Source = ""
    enabled: bool = True


class UpdateArticle(ExpectedRevision):
    """按问答条目的修订更新指定字段。"""

    question: Question | None = None
    answer: Answer | None = None
    aliases: Aliases | None = None
    source: Source | None = None
    enabled: bool | None = None


class Article(CreateArticle):
    """版本内可溯源的问答条目，ID 独立于排列顺序。"""

    id: str
    revision: int = Field(ge=1)


class KnowledgeSnapshot(CreateBase):
    """名称和条目均随修订冻结，引用中的名称不取目录当前值。"""

    articles: list[Article] = Field(default_factory=list)


class Search(StrictModel):
    """检索文本与可选的固定知识库修订。"""

    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    revision: int | None = Field(default=None, ge=1)


class CleanupState(StrEnum):
    """只对已撤权且不可恢复的空间记录远端清理进度。"""

    PENDING = "pending"
    FAILED = "failed"
    CLEANED = "cleaned"


class Space(CreateBase):
    """平台授权目录项，根 URI 永远由平台推导。"""

    id: str
    revision: int
    root: str
    cleanup_state: CleanupState | None = None


class Spaces(StrictModel):
    """租户范围内的空间分页。"""

    items: list[Space]
    total: int
