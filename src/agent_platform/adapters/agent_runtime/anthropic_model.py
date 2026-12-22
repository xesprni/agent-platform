"""将 Anthropic 原生 SDK 的流式、工具调用和结构化输出接入 Worker 的受托管 HTTP 池。"""

from typing import Any

import anthropic
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import LanguageModelInput
from pydantic import PrivateAttr


class ManagedAnthropicEndpoint(ChatAnthropic):
    """固定 SDK 的客户端和地址来源；实际凭据由每次调用前的资产权限检查提供。"""

    _endpoint: anthropic.AsyncAnthropic = PrivateAttr()

    def use_endpoint(self, endpoint: anthropic.AsyncAnthropic) -> None:
        self._endpoint = endpoint

    @property
    def _async_client(self) -> anthropic.AsyncAnthropic:
        return self._endpoint

    def _get_request_payload(
        self, input_: LanguageModelInput, *, stop: list[str] | None = None, **kwargs: Any
    ) -> dict[str, Any]:
        # LangChain ProviderStrategy 的协议字段以 Chat Completions 命名。
        schema = kwargs.pop("response_format", None)
        if schema is not None:
            kwargs["output_config"] = {
                "format": {"type": "json_schema", "schema": schema["json_schema"]["schema"]}
            }
        return super()._get_request_payload(input_, stop=stop, **kwargs)
