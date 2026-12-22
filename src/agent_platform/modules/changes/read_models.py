"""候选与发布的跨协议只读投影；不依赖HTTP路由。"""

from typing import Any

from agent_platform.modules.changes.models import ConfigurationStorage
from agent_platform.shared.read_models import OrmResponse


class ChangeResponse(OrmResponse):
    """候选编辑、校验与审核事实。"""

    id: str
    policy_id: str
    revision: int
    origin: str
    status: str
    bundle: dict[str, Any]
    base_version: int | None
    check_report: dict[str, Any] | None
    content_digest: str


class PublicationResponse(OrmResponse):
    """MySQL权威发布结果；不再输出已退役的Git导出状态。"""

    id: str
    policy_id: str
    change_id: str | None
    version: int
    previous_version: int | None
    content_digest: str
    storage: ConfigurationStorage = ConfigurationStorage.MYSQL
