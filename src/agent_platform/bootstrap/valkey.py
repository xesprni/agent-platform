"""Broker 和名单缓存共用的原生分片连接配置校验。"""

from typing import Final
from urllib.parse import parse_qsl, urlsplit


class ValkeyClusterConfig:
    """集群只用 DB 0。运行预算来自类型化配置，URL 仅携带身份、地址和证书。"""

    TLS_PARAMETERS: Final = frozenset(
        {"ssl_cert_reqs", "ssl_check_hostname", "ssl_ca_certs", "ssl_certfile", "ssl_keyfile"}
    )

    @classmethod
    def validate_url(cls, url: str) -> None:
        """校验发现地址和 TLS 参数；异常不包含 URL、账号或密码。"""
        address = urlsplit(url)
        if (
            address.scheme not in {"redis", "rediss"}
            or not address.hostname
            or address.path not in {"", "/", "/0"}
            or address.fragment
            or ";" in url
        ):
            raise ValueError("Valkey Cluster 需要一个 redis/rediss 集群发现地址并使用 DB 0")
        for name, value in parse_qsl(address.query, keep_blank_values=True):
            if address.scheme != "rediss" or name not in cls.TLS_PARAMETERS:
                raise ValueError("Valkey Cluster URL 只接受 rediss 的证书和校验参数")
            if (name == "ssl_cert_reqs" and value != "required") or (
                name == "ssl_check_hostname" and value.lower() != "true"
            ):
                raise ValueError("Valkey Cluster TLS 必须校验服务端证书和主机名")
