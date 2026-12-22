"""Workflow 的目录业务域。执行场景独立维护，业务域可供多个流程共用。"""

from enum import StrEnum

from agent_platform.shared.schemas import StrictModel


class WorkflowBusinessDomain(StrEnum):
    """通用业务域分类，API 与前端共用这份枚举。"""

    ACCOUNT = "account"
    CRM = "crm"
    PROMOTION = "promotion"
    ORDER = "order"
    TRANSACTION = "transaction"
    WALLET = "wallet"
    SUPPORT = "support"
    AFFILIATE = "affiliate"
    CREDIT = "credit"


class SetWorkflowDomainCommand(StrictModel):
    """比较界面读到的原业务域，首轮归类已有流程时显式传空值。"""

    business_domain: WorkflowBusinessDomain
    expected_business_domain: WorkflowBusinessDomain | None
