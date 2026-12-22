"""静态压测样本的来源时间契约；仅用于合成源，不用于平台历史数据补证。

SQL 与 HTTP 源显式返回同一个固定样本时刻，消费者声明一年有界新鲜度。
这只证明该合成样本在声明的时间预算内可消费，不代表实时业务数据。
超过预算应更新整个合成样本及其验证时钟，不能在运行时用采集时刻回填。
"""

from typing import Final

from pydantic import JsonValue


class SyntheticSourceContract:
    """来源字段、固定样本时刻和消费预算的唯一目录。"""

    SAMPLE_TIME: Final = "2026-10-23T00:00:00Z"
    SOURCE_LABEL: Final = "synthetic-mysql-protocol-v2"
    MAX_AGE_SECONDS: Final = 31536000

    @classmethod
    def feature(cls, value_type: str, unit: str, prefix: str) -> dict[str, JsonValue]:
        """为原始响应实际返回的合成字段声明类型、单位与时间路径。"""
        return {
            "value_schema": {"type": value_type},
            "unit": unit,
            "window": {"kind": "none"},
            "missing": "fail",
            "freshness": {"kind": "bounded", "max_age_seconds": cls.MAX_AGE_SECONDS},
            "temporal": {
                "kind": "source",
                "event_time_path": prefix + "event_time",
                "available_at_path": prefix + "available_at",
                "watermark_path": prefix + "watermark",
            },
        }

    @classmethod
    def metadata(cls) -> dict[str, JsonValue]:
        """合成源原样返回固定时间，避免由平台 captured_at 推断来源事实。"""
        return {
            "event_time": cls.SAMPLE_TIME,
            "available_at": cls.SAMPLE_TIME,
            "watermark": cls.SAMPLE_TIME,
        }
