"""名单 HTTP 入口已整体移除，旧路径不能再读取或修改资源。"""
import httpx
import pytest

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("method,path", [
    ("GET", "/lists"), ("POST", "/lists"),
    ("GET", "/lists/old"), ("PATCH", "/lists/old"), ("DELETE", "/lists/old"),
    ("GET", "/lists/old/entries"), ("POST", "/lists/old/entries"),
    ("PATCH", "/lists/old/entries/old"), ("DELETE", "/lists/old/entries/old"),
    ("POST", "/lists/old/match"),
])
async def test_removed_list_http_returns_not_found(method: str, path: str) -> None:
    app = create_app(Settings())
    # 未注册路由不依赖数据库或运行资源，因此不启动 lifespan。
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.request(method, f"/admin/riskcenter{path}")
    assert response.status_code == 404
    assert not any(path.startswith("/admin/riskcenter/lists") for path in app.openapi()["paths"])
