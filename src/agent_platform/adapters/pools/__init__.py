"""连接池的公开生命周期接口。"""

from agent_platform.adapters.pools.registry import (
    Credential,
    CredentialResolver,
    PoolOptions,
    PoolRegistry,
)

__all__ = ["Credential", "CredentialResolver", "PoolOptions", "PoolRegistry"]
