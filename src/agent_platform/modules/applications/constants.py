"""外部协议的固定用途、有限能力及资源预算默认值。"""

from enum import StrEnum
from typing import Final


class ApplicationScope(StrEnum):
    """历史scope枚举兼作内部固定能力标识，新请求不接受scope配置。"""

    EXECUTE = "policy:execute"
    READ = "run:read"


class ApplicationLimits:
    """协议固定约束与内部预算；不作为用户可配置授权面。"""

    AUDIENCE: Final = "agent-platform-open-api"
    TOKEN_TYPE: Final = "at+jwt"
    TOKEN_SECONDS: Final = 300
    SECRET_PREFIX: Final = "bza_"
    CREDENTIAL_SECONDS: Final = 90 * 86400
    ROTATION_SECONDS: Final = 86400
    CREDENTIAL_VIEW_LIMIT: Final = 25
    MAX_CREDENTIALS: Final = 2
    MAX_GRANTS: Final = 100
    MAX_PATHS: Final = 100
    MAX_PATH_LENGTH: Final = 1024
    MAX_DEPTH: Final = 8
    MAX_SCHEMA_FIELDS: Final = 1000
    MAX_SCHEMA_BYTES: Final = 262144
    MAX_ARRAY_ITEMS: Final = 1000
    MAX_RESULT_DEPTH: Final = 32
    MAX_RESULT_NODES: Final = 100000
    DEFAULT_REQUESTS: Final = 120
    DEFAULT_BURST: Final = 20
    DEFAULT_CONCURRENT: Final = 10
    DEFAULT_BODY_BYTES: Final = 1048576
    DEFAULT_RESULT_BYTES: Final = 262144
    DEFAULT_TOKEN_REQUESTS: Final = 30
    DEFAULT_DEADLINE_SECONDS: Final = 120
    ADMISSION_GATE: Final = "admission:commit"
    GLOBAL_BUCKET_PREFIX: Final = "global"
    GLOBAL_REQUESTS: Final = 12000
    GLOBAL_BURST: Final = 1000
    TENANT_REQUESTS: Final = 6000
    TENANT_BURST: Final = 500
    TENANT_CONCURRENT: Final = 1000
    GLOBAL_CONCURRENT: Final = 10000
    BODY_TIMEOUT_SECONDS: Final = 10
    OAUTH_BODY_BYTES: Final = 4096
    RATE_PERIOD_SECONDS: Final = 60
    RETRY_AFTER_SECONDS: Final = 3
