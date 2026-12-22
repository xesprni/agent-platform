"""当前策略与采集证据的原始版本边界；历史JSON只读不通过此执行入口。"""

from typing import Final

from agent_platform.shared.contracts import DomainError


class PolicyContractVersion:
    """策略格式与证据格式独立于策略发布序号及其他模块的schema版本。"""

    CURRENT: Final = 2


def require_current_policy(value: object) -> None:
    """新保存和执行必须显式声明当前格式，拒绝缺省、布尔及可转换数值。"""
    version = value.get("schema_version") if isinstance(value, dict) else None
    if type(version) is not int or version != PolicyContractVersion.CURRENT:
        raise DomainError("POLICY_CONTRACT_UNSUPPORTED", "仅支持最新特征契约 schema_version=2", 409)


def require_current_evidence(value: object) -> None:
    """旧证据缺少逐字段来源事实，不能用默认值提升，也不能重新取数补造。"""
    version = value.get("evidence_schema_version") if isinstance(value, dict) else None
    if type(version) is not int or version != PolicyContractVersion.CURRENT:
        raise DomainError(
            "FEATURE_EVIDENCE_VERSION_UNSUPPORTED",
            "采集证据不符合最新特征契约，禁止复用或补采",
            409,
        )
