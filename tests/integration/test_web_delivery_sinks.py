"""真实本地 WebSocket 服务验证帧、认证头与对应事件 ACK；不假装发送即接收。"""

import json

import httpx
import pytest
from websockets.asyncio.server import serve

from agent_platform.adapters.delivery.sinks import SinkRequest, SinkUncertain
from agent_platform.adapters.delivery.web_sinks import WebSocketPushSink
from agent_platform.adapters.pools.registry import PoolResource
from agent_platform.modules.policies.output_contracts import ResultOutput

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("mode", ["accepted", "wrong-event", "closed"])
async def test_websocket_push_uses_real_wire_and_requires_event_ack(mode):
    seen = []

    async def receive(socket):
        payload = json.loads(await socket.recv())
        seen.append((socket.request.path, socket.request.headers, payload))
        if mode != "closed":
            await socket.send(
                json.dumps(
                    {
                        "event_id": payload["event_id"] if mode == "accepted" else "wrong",
                        "status": "accepted",
                    }
                )
            )

    async with serve(receive, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", headers={"Authorization": "Bearer fixture-token"}
        ) as client:
            request = SinkRequest(
                delivery_id="delivery",
                tenant_id="tenant",
                event_id="risk-result:wire",
                payload={"event_id": "risk-result:wire", "run_id": "wire", "result": {"score": 9}},
                payload_digest="fixed",
                output=ResultOutput(
                    id="ws", kind="websocket", connection_ref="service", path="/results"
                ),
                redis_command=None,
                expires_at=None,
            )
            if mode == "accepted":
                receipt = await WebSocketPushSink().send(request, PoolResource(client=client))
                assert receipt == {"event_id": "risk-result:wire", "acknowledged": True}
            else:
                with pytest.raises(SinkUncertain):
                    await WebSocketPushSink().send(request, PoolResource(client=client))
    assert len(seen) == 1 and seen[0][0] == "/results"
    assert seen[0][1]["Authorization"] == "Bearer fixture-token"
    assert seen[0][1]["Idempotency-Key"] == "risk-result:wire"
    assert seen[0][2]["result"] == {"score": 9}
