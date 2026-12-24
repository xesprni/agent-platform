"""名单公开契约；独立于策略模型，支持 HTTP、Agent 与 Runner 复用。"""

from enum import StrEnum
from typing import Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, model_validator


class ListLimits:
    """固定约束集中定义；数量与大小同时限制反序列化和单次查询资源。"""

    MAX_FIELDS: Final = 32
    MAX_MATCH_FIELDS: Final = 8
    MAX_MEMBER_BYTES: Final = 16384
    MAX_TEXT_LENGTH: Final = 4096
    MAX_PAGE_SIZE: Final = 100
    DEFAULT_PAGE_SIZE: Final = 30
    MAX_PROFILE_LISTS: Final = 100
    MAX_BINDING_BATCH: Final = 100
    MAX_PAGE_BYTES: Final = 1048576
    MAX_SAFE_INTEGER: Final = 9007199254740991


class ListErrorCode(StrEnum):
    """名单业务错误统一目录，客户端据机器码定位处理。"""

    NOT_FOUND = "LIST_NOT_FOUND"
    REVISION_NOT_FOUND = "LIST_REVISION_NOT_FOUND"
    ENTRY_NOT_FOUND = "LIST_ENTRY_NOT_FOUND"
    CODE_DUPLICATE = "LIST_CODE_DUPLICATE"
    FIELD_INVALID = "LIST_FIELD_INVALID"
    KEY_INCOMPLETE = "LIST_KEY_INCOMPLETE"
    ENTRY_TOO_LARGE = "LIST_ENTRY_TOO_LARGE"
    ENTRY_DUPLICATE = "LIST_ENTRY_DUPLICATE"
    SCHEMA_IN_USE = "LIST_SCHEMA_IN_USE"
    CONTRACT_MISMATCH = "LIST_CONTRACT_MISMATCH"
    DISABLED = "LIST_DISABLED"
    KEY_INVALID = "LIST_KEY_INVALID"
    BINDING_LIMIT_EXCEEDED = "LIST_BINDING_LIMIT_EXCEEDED"
    PAGE_TOO_LARGE = "LIST_PAGE_TOO_LARGE"


class ListKind(StrEnum):
    """名单类型只表达事实，最终决策结论由策略决定。"""

    BLACK = "black"
    WHITE = "white"


class ListFieldType(StrEnum):
    """首期支持可验证的标量字段，不隐式转换字符串和数值。"""

    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    DATETIME = "datetime"


class ListModel(BaseModel):
    """拒绝未知协议字段，动态成员值另按名单字段定义校验。"""

    model_config = ConfigDict(extra="forbid")


class ListFieldDefinition(ListModel):
    """字段机器名称、中文显示名称、类型与必填约束。"""

    name: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    label: str = Field(min_length=1, max_length=120)
    type: ListFieldType
    required: bool = False


class ListDefinition(ListModel):
    """完整名单字段契约；匹配字段必须唯一、必填且有定义。"""

    fields: list[ListFieldDefinition] = Field(min_length=1, max_length=ListLimits.MAX_FIELDS)
    match_fields: list[str] = Field(min_length=1, max_length=ListLimits.MAX_MATCH_FIELDS)

    @model_validator(mode="after")
    def validate_definition(self) -> "ListDefinition":
        """不允许缺失键退化为部分字段匹配。"""
        names = {field.name: field for field in self.fields}
        if len(names) != len(self.fields) or len(set(self.match_fields)) != len(self.match_fields):
            raise ValueError("字段名和匹配字段不能重复")
        if any(name not in names or not names[name].required for name in self.match_fields):
            raise ValueError("匹配字段必须存在并设为必填")
        return self


class PolicyListBinding(ListDefinition):
    """策略冻结字段契约而非成员集合；旧运行证据不能按最新定义重写。"""

    list_id: str = Field(min_length=1, max_length=36)
    revision: int = Field(ge=1)
    kind: ListKind
    contract_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class CreateListCommand(ListDefinition):
    """创建同租户名单；身份与租户由调用方独立注入。"""

    code: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    name: str = Field(min_length=1, max_length=120)
    kind: ListKind
    description: str = Field(default="", max_length=2000)
    enabled: bool = True


class UpdateListCommand(ListModel):
    """按期望修订局部更新；未提供字段保持原值。"""

    expected_revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: ListKind | None = None
    description: str | None = Field(default=None, max_length=2000)
    enabled: bool | None = None
    fields: list[ListFieldDefinition] | None = Field(
        default=None, min_length=1, max_length=ListLimits.MAX_FIELDS
    )
    match_fields: list[str] | None = Field(
        default=None, min_length=1, max_length=ListLimits.MAX_MATCH_FIELDS
    )


class DeleteListCommand(ListModel):
    """带修订软删除，保留历史事实。"""

    expected_revision: int = Field(ge=1)


class ListQuery(ListModel):
    """名单目录分页；selected_ids 由可信授权层传入服务，不放模型参数。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=ListLimits.DEFAULT_PAGE_SIZE, ge=1, le=ListLimits.MAX_PAGE_SIZE)
    search: str | None = Field(default=None, max_length=120)
    kind: ListKind | None = None
    enabled: bool | None = None


class ListEntryQuery(ListModel):
    """成员页可按启停和到期状态过滤，不进行无界正文检索。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=ListLimits.DEFAULT_PAGE_SIZE, ge=1, le=ListLimits.MAX_PAGE_SIZE)
    enabled: bool | None = None
    expired: bool | None = None


class CreateListEntryCommand(ListModel):
    """成员字段值按当前名单 schema 严格验证。"""

    values: dict[str, JsonValue]
    reason: str = Field(default="", max_length=2000)
    source: str = Field(default="", max_length=120)
    enabled: bool = True
    expires_at: AwareDatetime | None = None


class UpdateListEntryCommand(ListModel):
    """按成员修订更新；显式 expires_at=null 清除到期时间。"""

    expected_revision: int = Field(ge=1)
    values: dict[str, JsonValue] | None = None
    reason: str | None = Field(default=None, max_length=2000)
    source: str | None = Field(default=None, max_length=120)
    enabled: bool | None = None
    expires_at: AwareDatetime | None = None


class DeleteListEntryCommand(DeleteListCommand):
    """按成员修订软删除，同一匹配值之后可重新加入。"""


class MatchListQuery(ListModel):
    """必须且只能提供全部匹配字段；绑定为空表示查询当前定义。"""

    values: dict[str, JsonValue]
    binding: PolicyListBinding | None = None


class ListView(ListDefinition):
    """名单当前或固定历史定义，不包含成员原文。"""

    id: str
    code: str
    name: str
    kind: ListKind
    description: str
    enabled: bool
    revision: int
    data_revision: int
    contract_digest: str
    binding: PolicyListBinding
    created_at: AwareDatetime
    updated_at: AwareDatetime
    deleted_at: AwareDatetime | None = None


class ListEntryView(ListModel):
    """完整成员正文，读取须具备数据读取权限。"""

    id: str
    list_id: str
    values: dict[str, JsonValue]
    revision: int
    reason: str
    source: str
    enabled: bool
    expires_at: AwareDatetime | None
    created_at: AwareDatetime
    updated_at: AwareDatetime
    deleted_at: AwareDatetime | None = None


class ListPage(ListModel):
    """稳定排序的有界名单页。"""

    items: list[ListView]
    total: int


class ListEntryPage(ListModel):
    """稳定排序的有界成员页。"""

    items: list[ListEntryView]
    total: int


class ListMatchResult(ListModel):
    """实际查询时刻和修订是证据；未命中保持正常结果。"""

    matched: bool
    list_id: str
    list_kind: ListKind
    revision: int
    data_revision: int
    contract_digest: str
    query_digest: str
    queried_at: AwareDatetime
    entry_id: str | None = None
    entry_revision: int | None = None
    values: dict[str, JsonValue] = Field(default_factory=dict)
    reason: str | None = None
    source: str | None = None
    expires_at: AwareDatetime | None = None
