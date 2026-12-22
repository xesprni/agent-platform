"""读取 OpenRouter 公开对话模型目录，供管理员登记模型连接。"""

import asyncio
import json
import time

import httpx
from pydantic import BaseModel

from agent_platform.shared.contracts import DomainError


class PublicModelOption(BaseModel):
    id: str
    name: str


class PublicModelDirectory(BaseModel):
    items: list[PublicModelOption]
    total: int


class OpenRouterCatalog:
    """仅缓存公开模型元数据，各租户的密钥与推理请求均不参与。"""

    url = "https://openrouter.ai/api/v1/models"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._lock = asyncio.Lock()
        self._directory: PublicModelDirectory | None = None
        self._expires_at = 0.0

    async def read(self) -> PublicModelDirectory:
        async with self._lock:
            if self._directory is not None and time.monotonic() < self._expires_at:
                return self._directory
            try:
                async with asyncio.timeout(12), httpx.AsyncClient(
                    timeout=8, transport=self._transport, follow_redirects=False, trust_env=False
                ) as client, client.stream("GET", self.url) as response:
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > 8 * 1024 * 1024:
                            raise ValueError("oversized model directory")
                        body.extend(chunk)
                payload = json.loads(body)
                if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                    raise ValueError("invalid model directory")
                models = {}
                for entry in payload["data"]:
                    if not isinstance(entry, dict):
                        continue
                    model_id = entry.get("id")
                    modes = entry.get("architecture")
                    if not isinstance(model_id, str) or not model_id or model_id.endswith(":batch"):
                        continue
                    if not isinstance(modes, dict):
                        continue
                    inputs = modes.get("input_modalities")
                    outputs = modes.get("output_modalities")
                    if not isinstance(inputs, list) or not isinstance(outputs, list):
                        continue
                    if "text" not in inputs or "text" not in outputs:
                        continue
                    name = entry.get("name")
                    models[model_id] = PublicModelOption(id=model_id, name=name if isinstance(name, str) and name else model_id)
            except (TimeoutError, httpx.HTTPError, ValueError, TypeError) as exc:
                raise DomainError("MODEL_DIRECTORY_UNAVAILABLE", "暂时无法读取 OpenRouter 官方目录，可以手动填写模型 ID。", 502) from exc
            items = sorted(models.values(), key=lambda item: item.id)
            self._directory = PublicModelDirectory(items=items, total=len(items))
            self._expires_at = time.monotonic() + 300
            return self._directory
