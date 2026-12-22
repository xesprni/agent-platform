"""策略候选中的 Kafka 来源目录、精确 Schema 与无副作用预览 DTO。"""

from typing import Literal

from pydantic import Field, JsonValue

from agent_platform.modules.policies.kafka_input_contracts import (
    KafkaInputDiagnostic,
    KafkaInputEntry,
    KafkaInputModel,
    KafkaSchemaField,
)


class KafkaInputSourcePageQuery(KafkaInputModel):
    """目录只返回元数据，按候选所属策略与租户分页。"""

    change_id: str = Field(min_length=1, max_length=36)
    limit: int = Field(default=30, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class KafkaInputSourceQuery(KafkaInputModel):
    """读取显式触发器修订，不允许省略修订追最新。"""

    change_id: str = Field(min_length=1, max_length=36)
    trigger_id: str = Field(min_length=1, max_length=36)
    revision: int = Field(ge=1)


class KafkaInputSourceSummary(KafkaInputModel):
    """来源元信息，不包含Schema正文或连接凭据。"""

    trigger_id: str
    name: str
    topic: str
    revision: int
    enabled: bool
    has_schema: bool
    schema_digest: str | None


class KafkaInputSourcePage(KafkaInputModel):
    """候选修订和来源当前修订分别表达。"""

    change_id: str
    revision: int
    items: list[KafkaInputSourceSummary]
    total: int


class KafkaInputSourceResponse(KafkaInputModel):
    """固定Schema快照及有限字段目录，供画布和Agent共用。"""

    change_id: str
    revision: int
    trigger_id: str
    source_revision: int
    name: str
    topic: str
    enabled: bool
    message_schema: dict[str, JsonValue] | None
    schema_digest: str | None
    fields: list[KafkaSchemaField]


class KafkaInputPreviewCommand(KafkaInputModel):
    """预览未保存映射和人工样例，不接受可信场景/身份。"""

    mapping: KafkaInputEntry
    sample: dict[str, JsonValue]
    input_schema: dict[str, JsonValue] = Field(default_factory=dict)


class KafkaInputPreviewResponse(KafkaInputModel):
    """预览只能声称未执行，输出为规范化请求或安全诊断。"""

    execution_status: Literal["NOT_RUN"] = "NOT_RUN"
    valid: bool
    request: dict[str, JsonValue] | None = None
    inputs: dict[str, JsonValue] | None = None
    diagnostics: list[KafkaInputDiagnostic] = Field(default_factory=list)
