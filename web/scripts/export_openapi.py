"""从当前源码导出 OpenAPI；不启动 lifespan，不连接服务，不加载本地 .env。"""

import json
import sys
from pathlib import Path

from pydantic import TypeAdapter

# 确保解析工作区源码，而非环境中可能已安装的旧包。
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agent_platform.api.app import create_app  # noqa: E402
from agent_platform.bootstrap.config import Settings  # noqa: E402
from agent_platform.modules.agents.schemas import AgentConfig, ModelCapabilities  # noqa: E402
from agent_platform.modules.agents.tool_names import PolicyToolNames  # noqa: E402
from agent_platform.modules.agents.tools.skills import SkillToolNames  # noqa: E402
from agent_platform.modules.deliveries.result_event import (  # noqa: E402
    DeliveryMetadata,
    FallbackResult,
    KafkaOutboxMetadata,
    OriginalResult,
)
from agent_platform.modules.deliveries.wallet_withdraw import legacy_wallet_mapping  # noqa: E402
from agent_platform.modules.lists.contracts import (  # noqa: E402
    ListFieldDefinition,
    ListFieldType,
    ListKind,
    ListLimits,
)
from agent_platform.modules.policies.cashier_withdraw import CashierWithdrawOrder  # noqa: E402
from agent_platform.modules.policies.compiler import CompilerLimits  # noqa: E402
from agent_platform.modules.policies.kafka_input_contracts import KafkaInputLimits  # noqa: E402
from agent_platform.modules.policies.llm.contracts import PolicyLlmConfig  # noqa: E402
from agent_platform.modules.policies.output_contracts import (  # noqa: E402
    OutputLimits,
    RedisDataType,
    RedisOutput,
    ResultOutput,
)
from agent_platform.modules.policies.schemas import BranchCase, BranchConfig, NodeKind, PolicyGraph  # noqa: E402
from agent_platform.orchestration.control_state import ControlReason  # noqa: E402


def main() -> None:
    """只使用离线导出占位设置，不创建连接或启动运行资源。"""
    if "--llm-defaults" in sys.argv:
        print(
            json.dumps(
                {
                    "defaults": PolicyLlmConfig().model_dump(mode="json"),
                    "properties": PolicyLlmConfig.model_json_schema()["properties"],
                },
                ensure_ascii=False,
            )
        )
        return
    if "--control-flow-defaults" in sys.argv:
        branch = BranchCase.model_json_schema()["properties"]
        graph = PolicyGraph.model_json_schema()["properties"]
        print(
            json.dumps(
                {
                    "nodeKinds": [kind.value for kind in NodeKind],
                    "jdmEditorLimits": {
                        "maxBundleBytes": CompilerLimits.MAX_BUNDLE_BYTES,
                        "maxRuleNodes": CompilerLimits.MAX_RULE_NODES,
                        "maxGraphEdges": graph["edges"]["maxItems"],
                    },
                    "reasons": {reason.name: reason.value for reason in ControlReason},
                    "maxCases": BranchConfig.model_json_schema()["properties"]["cases"]["maxItems"],
                    "maxLabelLength": branch["label"]["maxLength"],
                    "maxConditionLength": branch["condition"]["maxLength"],
                    "idPattern": branch["id"]["pattern"],
                    "version": next(
                        item["const"]
                        for item in graph["control_flow_version"]["anyOf"]
                        if "const" in item
                    ),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return
    if "--kafka-input-defaults" in sys.argv:
        print(
            json.dumps(
                {
                    "maxSchemaBytes": KafkaInputLimits.MAX_SCHEMA_BYTES,
                    "maxDepth": KafkaInputLimits.MAX_DEPTH,
                    "maxFields": KafkaInputLimits.MAX_FIELDS,
                    "maxPathLength": KafkaInputLimits.MAX_PATH_LENGTH,
                    "maxDataFields": KafkaInputLimits.MAX_DATA_FIELDS,
                    "maxEntries": KafkaInputLimits.MAX_ENTRIES,
                    "maxPreviewBytes": KafkaInputLimits.MAX_PREVIEW_BYTES,
                    "maxDiagnostics": KafkaInputLimits.MAX_DIAGNOSTICS,
                    "reservedFields": sorted(KafkaInputLimits.RESERVED_FIELDS),
                    "cashierWithdrawRequest": CashierWithdrawOrder.REQUEST,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return
    if "--agent-defaults" in sys.argv:
        print(
            json.dumps(
                AgentConfig.for_creation().model_dump(mode="json"),
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
            )
        )
        return
    if "--agent-creation-tools" in sys.argv:
        print(
            json.dumps(
                {
                    "policy": PolicyToolNames.CREATE,
                    "skill": SkillToolNames.CREATE,
                },
                sort_keys=True,
            )
        )
        return
    if "--resource-defaults" in sys.argv:
        print(
            json.dumps(
                {
                    "model_capabilities": ModelCapabilities.unverified().model_dump(mode="json"),
                    "historical_model_capabilities": ModelCapabilities().model_dump(mode="json"),
                },
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
            )
        )
        return
    if "--list-defaults" in sys.argv:
        fields = ListFieldDefinition.model_json_schema()["properties"]
        print(
            json.dumps(
                {
                    "kinds": [item.value for item in ListKind],
                    "field_types": [item.value for item in ListFieldType],
                    "max_fields": ListLimits.MAX_FIELDS,
                    "max_match_fields": ListLimits.MAX_MATCH_FIELDS,
                    "max_text_length": ListLimits.MAX_TEXT_LENGTH,
                    "max_profile_lists": ListLimits.MAX_PROFILE_LISTS,
                    "field_name_pattern": fields["name"]["pattern"],
                    "max_field_label_length": fields["label"]["maxLength"],
                },
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
            )
        )
        return
    if "--output-defaults" in sys.argv:
        schema = ResultOutput.model_json_schema()["properties"]
        defaults = ResultOutput(
            id="output", kind="redis", connection_ref="connection", redis=RedisOutput()
        ).model_dump(mode="json", exclude={"id", "kind", "connection_ref", "topic", "redis"})
        print(
            json.dumps(
                {
                    "event_schemas": {
                        "delivery": TypeAdapter(DeliveryMetadata).json_schema(),
                        "kafka_outbox": TypeAdapter(KafkaOutboxMetadata).json_schema(),
                        "original": TypeAdapter(OriginalResult).json_schema(),
                        "fallback": TypeAdapter(FallbackResult).json_schema(),
                    },
                    "legacy_wallet_mapping": legacy_wallet_mapping("test").model_dump(mode="json"),
                    "kinds": schema["kind"]["enum"],
                    "redis_types": [item.value for item in RedisDataType],
                    "sources": schema["sources"]["items"]["enum"],
                    "statuses": schema["statuses"]["items"]["enum"],
                    "max_targets": OutputLimits.MAX_TARGETS,
                    "max_template_bytes": OutputLimits.MAX_TEMPLATE_BYTES,
                    "max_fields": OutputLimits.MAX_FIELDS,
                    "result": defaults,
                    "redis": RedisOutput().model_dump(mode="json"),
                },
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
            )
        )
        return
    settings = Settings(
        _env_file=None,
        secret_key="openapi-export-placeholder-never-use-at-runtime",
        credential_key="openapi-export-placeholder-never-use-at-runtime",
    )
    print(json.dumps(create_app(settings).openapi(), ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
