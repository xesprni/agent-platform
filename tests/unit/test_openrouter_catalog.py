import httpx
import pytest

from agent_platform.adapters.openrouter_catalog import OpenRouterCatalog
from agent_platform.shared.contracts import DomainError


async def test_public_models_are_text_capable_sorted_and_cached():
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        text_modes = {"input_modalities": ["text", "image"], "output_modalities": ["text"]}
        return httpx.Response(200, json={"data": [
            {"id": "vendor/z", "name": "Z", "architecture": text_modes},
            {"id": "vendor/a", "architecture": text_modes},
            {"id": "vendor/z", "name": "Z", "architecture": text_modes},
            {"id": "vendor/a:batch", "architecture": text_modes},
            {"id": "vendor/image", "architecture": {"input_modalities": ["text"], "output_modalities": ["image"]}},
        ]})

    catalog = OpenRouterCatalog(httpx.MockTransport(respond))
    first = await catalog.read()
    assert first.model_dump() == {"items": [{"id": "vendor/a", "name": "vendor/a"}, {"id": "vendor/z", "name": "Z"}], "total": 2}
    assert await catalog.read() == first
    assert len(calls) == 1
    assert str(calls[0].url) == "https://openrouter.ai/api/v1/models"
    assert "authorization" not in calls[0].headers


async def test_public_directory_failure_is_retryable():
    responses = iter([httpx.Response(503), httpx.Response(200, json={"data": []})])
    catalog = OpenRouterCatalog(httpx.MockTransport(lambda _: next(responses)))
    with pytest.raises(DomainError, match="暂时无法读取") as errors:
        await catalog.read()
    assert errors.value.status_code == 502
    assert (await catalog.read()).total == 0
