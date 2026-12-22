"""模型部署硬上限：发布/接受与每次装配共用，降低部署限额不能被旧快照绕过。"""
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.shared.contracts import DomainError


class ModelRequestLimits:
    """只拒绝超额配置，不改写固定请求预算，也不对旧协议追加新默认解释。"""

    @staticmethod
    def require(config: AgentConfig, settings: Settings) -> None:
        """最新配置超出部署上限时在网络调用前拒绝，不改写固定运行快照。"""
        if (
            (config.model.request_timeout_seconds is not None
             and config.model.request_timeout_seconds > settings.agent_model_request_timeout_max_seconds)
            or config.model.retry.max_retries > settings.agent_model_retry_max_retries
        ):
            raise DomainError("AGENT_MODEL_LIMIT", "模型请求设置超过部署硬上限")
