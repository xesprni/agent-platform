"""读取已发布钱包 v1.0 的冻结映射，仅供历史版本执行、展示及复制到新草稿。"""

import json
from functools import lru_cache
from importlib.resources import files

from agent_platform.modules.deliveries.models import DeliveryErrors
from agent_platform.modules.policies.kafka_output_contracts import KafkaOutputMapping
from agent_platform.shared.contracts import DomainError


@lru_cache(maxsize=1)
def _frozen_mapping() -> KafkaOutputMapping:
    resources = files(__package__)
    mapping = json.loads(resources.joinpath("wallet_withdraw_v1.json").read_bytes())
    schema = json.loads(resources.joinpath("wallet_withdraw_v1.schema.json").read_bytes())
    return KafkaOutputMapping.model_validate({**mapping, "body_schema": schema})


def legacy_wallet_mapping(environment: str) -> KafkaOutputMapping:
    """旧版本只存了环境名；展开其历史协议，同时隔离不同版本的环境值。"""
    mapping = _frozen_mapping().model_copy(deep=True)
    metadata = mapping.body["metadata"]
    if not isinstance(metadata, dict):
        raise ValueError("历史钱包映射缺少 metadata")
    metadata["environment"] = environment
    return mapping


def validate_legacy_score(result: object) -> None:
    """历史钱包拒绝浮点形式的评分，JSON Schema 的 integer 则允许 10.0。"""
    if not isinstance(result, dict) or type(result.get("score")) is not int:
        raise DomainError(DeliveryErrors.WALLET_CONTRACT, "历史钱包协议要求整数评分")
