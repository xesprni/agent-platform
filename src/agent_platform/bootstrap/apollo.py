"""在进程启动前读取 Apollo 已发布的 properties；不落盘、不覆盖部署环境变量。"""

import base64
import hmac
import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

import httpx


class ApolloConfigError(RuntimeError):
    """启动配置不可用；错误消息可写日志，不包含 URL、配置正文或访问密钥。"""


class ApolloLimits:
    """限制单次启动的网络请求数、等待时间和配置正文大小。"""

    MAX_NAMESPACES: Final = 8
    MAX_RESPONSE_BYTES: Final = 256 * 1024
    DEFAULT_TIMEOUT_SECONDS: Final = 5.0
    MAX_TIMEOUT_SECONDS: Final = 30.0


@dataclass(frozen=True, kw_only=True)
class ApolloSource:
    """直连一个环境的 Config Service；namespaces 按优先级从高到低排列。"""

    base_url: str
    app_id: str
    cluster: str
    namespaces: tuple[str, ...]
    timeout_seconds: float
    access_key: str = field(repr=False)

    @classmethod
    def from_environment(cls, env: Mapping[str, str]) -> "ApolloSource":
        """检查部署参数，只接受无凭据的 HTTP(S) 服务地址和单段资源名。"""
        base = env.get("APOLLO_CONFIGSERVICE", "").strip().rstrip("/")
        if not base:
            raise ApolloConfigError(
                "启用 Apollo 时必须设置 APOLLO_CONFIGSERVICE，请在部署环境中指定 Config Service 地址"
            )
        try:
            url = httpx.URL(base)
            timeout = float(
                env.get("APOLLO_TIMEOUT_SECONDS", str(ApolloLimits.DEFAULT_TIMEOUT_SECONDS))
            )
        except (ValueError, httpx.InvalidURL):
            raise ApolloConfigError("Apollo 服务地址或超时参数无效") from None
        if (
            url.scheme not in {"http", "https"}
            or not url.host
            or url.userinfo
            or url.query
            or url.fragment
        ):
            raise ApolloConfigError("APOLLO_CONFIGSERVICE 须为 Config Service 的 HTTP(S) 地址")
        if not 0 < timeout <= ApolloLimits.MAX_TIMEOUT_SECONDS:
            raise ApolloConfigError("APOLLO_TIMEOUT_SECONDS 须大于 0 且不超过 30 秒")
        app_id = env.get("APOLLO_APP_ID", "").strip()
        cluster = env.get("APOLLO_CLUSTER", "default").strip()
        names = tuple(
            name.strip() for name in env.get("APOLLO_NAMESPACES", "application").split(",")
        )
        if len(names) > ApolloLimits.MAX_NAMESPACES or not all(
            re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", name)
            for name in (app_id, cluster, *names)
        ):
            raise ApolloConfigError("请核对 APOLLO_APP_ID、APOLLO_CLUSTER 和 APOLLO_NAMESPACES")
        return cls(
            base_url=base,
            app_id=app_id,
            cluster=cluster,
            namespaces=names,
            timeout_seconds=timeout,
            access_key=env.get("APOLLO_ACCESS_KEY_SECRET", ""),
        )

    def read_namespace(self, client: httpx.Client, name: str) -> dict[str, str]:
        """读取一次发布快照，只返回 AGENT_PLATFORM_* 字符串项。任何错误均阻止启动。"""
        url = httpx.URL(f"{self.base_url}/configs/{self.app_id}/{self.cluster}/{name}")
        headers = {}
        if self.access_key:
            # Apollo 以实际请求路径（含网关前缀）和 Unix 毫秒数计算签名。
            timestamp = str(time.time_ns() // 1_000_000)
            signature = hmac.digest(
                self.access_key.encode(), timestamp.encode() + b"\n" + url.raw_path, "sha1"
            )
            headers = {
                "Timestamp": timestamp,
                "Authorization": f"Apollo {self.app_id}:{base64.b64encode(signature).decode('ascii')}",
            }
        try:
            with client.stream(
                "GET", url, headers=headers, timeout=self.timeout_seconds, follow_redirects=False
            ) as response:
                if response.status_code != 200:
                    raise ApolloConfigError(
                        f"Apollo 读取 {name} 失败（HTTP {response.status_code}）"
                    )
                body = bytearray()
                for chunk in response.iter_bytes():
                    if len(body) + len(chunk) > ApolloLimits.MAX_RESPONSE_BYTES:
                        raise ApolloConfigError(f"Apollo 命名空间 {name} 配置过大")
                    body.extend(chunk)
        except httpx.HTTPError:
            raise ApolloConfigError(f"Apollo 命名空间 {name} 连接失败或超时") from None
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            raise ApolloConfigError(f"Apollo 命名空间 {name} 返回了无效 JSON") from None
        properties = payload.get("configurations") if isinstance(payload, dict) else None
        if not isinstance(properties, dict) or "content" in properties and len(properties) == 1:
            raise ApolloConfigError(f"Apollo 命名空间 {name} 须发布为 properties 键值配置")
        result = {}
        for key, value in properties.items():
            if re.fullmatch(r"AGENT_PLATFORM_[A-Z0-9_]+", key):
                if not isinstance(value, str) or "\0" in value:
                    raise ApolloConfigError(f"Apollo 命名空间 {name} 的配置值格式无效")
                result[key] = value
        return result


def runtime_environment(environment: Mapping[str, str], client: httpx.Client) -> dict[str, str]:
    """整批成功后才返回新环境。进程环境优先，其次为先声明的 namespace。"""
    merged = dict(environment)
    enabled = environment.get("APOLLO_ENABLED", "false").strip().lower()
    if enabled == "false":
        return merged
    if enabled != "true":
        raise ApolloConfigError("APOLLO_ENABLED 只接受 true 或 false")
    source = ApolloSource.from_environment(environment)
    for name in source.namespaces:
        for key, value in source.read_namespace(client, name).items():
            merged.setdefault(key, value)
    database_address = merged.get("AGENT_PLATFORM_DATABASE_URL") or merged.get("AGENT_PLATFORM_DATABASE_DSN")
    if not database_address or not merged.get("AGENT_PLATFORM_REDIS_URL"):
        raise ApolloConfigError(
            "启用 Apollo 时须在已发布配置或进程环境中提供 AGENT_PLATFORM_DATABASE_URL 或 AGENT_PLATFORM_DATABASE_DSN，并提供 AGENT_PLATFORM_REDIS_URL"
        )
    if merged.get("AGENT_PLATFORM_LOCAL_DEV_SKIP_MFA", "false").strip().lower() not in {
        "false",
        "0",
        "off",
        "no",
    }:
        raise ApolloConfigError("Apollo 部署不能启用本地免 MFA 模式")
    # 显式传给子进程，避免工作目录中遗留的开发 .env 提供较低优先级的免验值。
    merged["AGENT_PLATFORM_LOCAL_DEV_SKIP_MFA"] = "false"
    return merged
