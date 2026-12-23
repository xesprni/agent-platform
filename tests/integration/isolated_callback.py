"""本机容器内测试回调。只绑定选定的私网接口，沿用业务连接器的完整出站校验。"""

import os
from ipaddress import IPv4Address, IPv4Network


def callback_host() -> str:
    """隔离容器显式给出本地 RFC 1918 地址，未指定时保持原来的回环监听。"""
    value = os.environ.get("AGENT_PLATFORM_TEST_CALLBACK_IP")
    if not value:
        return "127.0.0.1"
    address = IPv4Address(value)
    if not any(
        address in IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ):
        raise ValueError("测试回调必须使用隔离私网地址")
    return str(address)
