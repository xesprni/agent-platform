"""显式目标确认与固定资源上限；任何网络资源创建前完成校验。"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.engine import URL, make_url


class Limits:
    """工具固定安全预算；业务配置不受此工具修改。"""

    MAX_MEASURED = 200
    MAX_MATRIX_MEASURED = 600
    MAX_MATRIX_SECONDS = 300
    CLEANUP_SECONDS = 20
    REQUEST_BYTES = 4096
    REPORT_BYTES = 4 * 1024 * 1024
    CONSECUTIVE_ERRORS = 3
    SOURCE_POOL_SIZE = 2
    HTTP_SAMPLE = 3
    HEALTH_CHECK_SECONDS: Final = 0.05
    SOURCE_TIMEOUT_CODES: Final = frozenset({"POOL_TIMEOUT", "QUERY_TIMEOUT"})
    SYNTHETIC_BUSINESS_ID_PREFIX: Final = "load-validation:"


class LoadOptions(BaseModel):
    """单场景参数，秒为超时单位；端口和库名必须由操作员显式确认。"""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    platform_port: int = Field(ge=1, le=65535)
    platform_database: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_]+$")
    warmup: int = Field(default=5, ge=0, le=20)
    measured: int = Field(default=30, ge=1, le=Limits.MAX_MEASURED)
    concurrency: int = Field(default=2, ge=1, le=8)
    delay_ms: int = Field(default=25, ge=0, le=250)
    rulesets: int = Field(default=8, ge=1, le=32)
    run_deadline_seconds: int = Field(default=10, ge=1, le=30)
    wall_seconds: int = Field(default=60, ge=1, le=180)
    seed: int = Field(default=20261023, ge=0, le=2**32 - 1)
    mode: Literal["embedded"] = "embedded"


def checked_database_url(raw: str, options: LoadOptions) -> URL:
    """仅允许无额外驱动选项的 asyncmy loopback；错误不包含原 URL/秘密。"""
    try:
        url = make_url(raw)
    except Exception:
        raise ValueError("数据库地址格式无效") from None
    if (
        url.drivername != "mysql+asyncmy"
        or url.host not in {"127.0.0.1", "::1"}
        or url.port != options.platform_port
        or url.database != options.platform_database
        or url.query
        or not url.username
    ):
        raise ValueError("仅允许与显式端口/库名一致、无额外选项的 loopback asyncmy 地址")
    return url


def scenarios(options: LoadOptions, matrix: Literal["delay", "rules"] | None) -> list[LoadOptions]:
    """仅开放两组三点单因素比较，不生成笛卡尔积。"""
    if matrix is None:
        return [options]
    field, values = ("delay_ms", (0, 25, 100)) if matrix == "delay" else ("rulesets", (1, 8, 32))
    result = [LoadOptions.model_validate(options.model_dump() | {field: value}) for value in values]
    if sum(item.measured for item in result) > Limits.MAX_MATRIX_MEASURED:
        raise ValueError("矩阵样本超过总上限")
    if (
        sum(item.wall_seconds + Limits.CLEANUP_SECONDS for item in result)
        > Limits.MAX_MATRIX_SECONDS
    ):
        raise ValueError("矩阵执行与清理预算超过300秒")
    return result
