"""单测和集成测试共用的离线解析夹具，仅显式请求它的用例生效。"""

import socket

import pytest

type _AddressInfo = tuple[
    socket.AddressFamily,
    socket.SocketKind,
    int,
    str,
    tuple[str, int] | tuple[str, int, int, int] | tuple[int, bytes],
]


@pytest.fixture
def offline_endpoint_ip(monkeypatch: pytest.MonkeyPatch) -> str:
    """仅为合成端点提供测试网段地址，保留真实地址校验和固定 IP 逻辑。"""
    address = "198.18.0.10"
    resolve = socket.getaddrinfo

    def getaddrinfo(
        host: str | bytes | None,
        port: int | str | bytes | None,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> list[_AddressInfo]:
        if host in ("source.test", "model.invalid"):
            host = address
            flags |= socket.AI_NUMERICHOST
        return resolve(host, port, family, type, proto, flags)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return address
