"""新增策略维护工具的稳定协议名；入口、注册与模式限制共享同一来源。"""

from typing import Final


class PolicyToolNames:
    """策略生命周期工具名称，不包含人工批准能力。"""

    CREATE: Final = "rules.create_policy"
    VERSIONS: Final = "rules.list_versions"
    DRAFTS: Final = "rules.list_drafts"
    ROLLBACK: Final = "rules.rollback"
    DELETE: Final = "rules.delete_policy"


class ComponentToolNames:
    """候选组件工具名称，数据操作始终归属精确策略候选。"""

    PATCH: Final = "rules.patch_draft"
    RULESETS_LIST: Final = "rules.rulesets.list"
    RULESETS_GET: Final = "rules.rulesets.get"
    RULESETS_UPSERT: Final = "rules.rulesets.upsert"
    RULESETS_DELETE: Final = "rules.rulesets.delete"
    OPERATIONS_LIST: Final = "data_operations.list"
    OPERATIONS_GET: Final = "data_operations.get"
    OPERATIONS_UPSERT: Final = "data_operations.upsert"
    OPERATIONS_DELETE: Final = "data_operations.delete"
    OPERATIONS_VALIDATE: Final = "data_operations.validate"
    KAFKA_SOURCES_LIST: Final = "rules.kafka_input_sources.list"
    KAFKA_SOURCES_GET: Final = "rules.kafka_input_sources.get"
    KAFKA_INPUT_PREVIEW: Final = "rules.kafka_inputs.preview"
