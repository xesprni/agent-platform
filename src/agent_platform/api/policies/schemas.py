"""策略HTTP响应；跨协议对象复用领域只读投影。"""
from typing import Any

from agent_platform.modules.changes.read_models import ChangeResponse as ChangeResponse
from agent_platform.modules.changes.read_models import PublicationResponse as PublicationResponse
from agent_platform.modules.policies.read_models import PolicyResponse as PolicyResponse
from agent_platform.shared.read_models import OrmResponse, UtcDatetime


class VersionResponse(OrmResponse):
    """已审核的不可变版本，不包含凭据。"""

    id: str
    policy_id: str
    version: int
    bundle: dict[str, Any]
    content_digest: str
    created_at: UtcDatetime

