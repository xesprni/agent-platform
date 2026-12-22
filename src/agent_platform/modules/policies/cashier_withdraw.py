"""钱包提现订单 v1 的接入协议，将 Java PO 转为风控请求所需的最小订单快照。"""

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from typing import Final

from pydantic import JsonValue


class InvalidOrderField(ValueError):
    """只携带字段名，诊断不能带出订单值。"""


class CashierWithdrawOrder:
    """处理 Java Long、Instant、BigDecimal 的传输表示，业务身份受固定站点约束。"""

    REQUEST: Final = {
        "request_id": "/orderId",
        "business_id": "/orderId",
        "subject_id": "/userId",
        "event_time": "/createTime",
    }
    TEXT_FIELDS: Final = {
        "account_order_id": "accountOrderId",
        "third_order_id": "thirdOrderId",
        "currency": "currency",
        "withdraw_channel": "withdrawChannel",
        "chain": "chain",
        "token_id": "tokenId",
    }
    LONG_MAX: Final = 2**63 - 1
    MAX_DECIMAL_DIGITS: Final = 128
    EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)

    @classmethod
    def subject(cls, sample: dict[str, JsonValue], site: str) -> str:
        """在选版和幂等查找前校验站点，把正 Long 精确转换为十进制字符串。"""
        if sample.get("siteId") != site:
            raise InvalidOrderField("siteId")
        user_id = sample.get("userId")
        if type(user_id) not in (str, int) or not re.fullmatch(r"[1-9][0-9]{0,18}", str(user_id)):
            raise InvalidOrderField("userId")
        if int(str(user_id)) > cls.LONG_MAX:
            raise InvalidOrderField("userId")
        return str(user_id)

    @classmethod
    def _decimal(cls, value: JsonValue, field: str) -> Decimal:
        if type(value) not in (str, int, float) or len(str(value)) > cls.MAX_DECIMAL_DIGITS:
            raise InvalidOrderField(field)
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            raise InvalidOrderField(field) from None
        if not number.is_finite() or abs(number.adjusted()) > cls.MAX_DECIMAL_DIGITS:
            raise InvalidOrderField(field)
        return number

    @classmethod
    def _amount_usdt(cls, sample: dict[str, JsonValue]) -> str:
        amount, rate = sample.get("amount"), sample.get("usdtRate")
        if amount is None or (rate is None and sample.get("currency") != "USDT"):
            return ""
        original = cls._decimal(amount, "amount")
        multiplier = Decimal(1) if rate is None else cls._decimal(rate, "usdtRate")
        if original < 0 or multiplier <= 0:
            raise InvalidOrderField("amount" if original < 0 else "usdtRate")
        with localcontext() as context:
            context.prec = cls.MAX_DECIMAL_DIGITS * 2
            plain = format(original * multiplier, "f")
        return plain.rstrip("0").rstrip(".") if "." in plain else plain

    @classmethod
    def event_time(cls, sample: dict[str, JsonValue]) -> str:
        """优先读取带时区的 ISO 或 Jackson 的秒级 Instant，缺失时读取毫秒时间戳。"""
        value = sample.get("createTime")
        if isinstance(value, str) and "T" in value:
            try:
                when = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if when.tzinfo is None:
                    raise ValueError
                return when.astimezone(UTC).isoformat()
            except (ValueError, OverflowError):
                raise InvalidOrderField("createTime") from None
        field = "createTimeStamp" if value is None else "createTime"
        number = cls._decimal(sample.get(field), field)
        if field == "createTimeStamp" and number != number.to_integral_value():
            raise InvalidOrderField(field)
        try:
            micros = int(number.scaleb(3 if field == "createTimeStamp" else 6))
            return (cls.EPOCH + timedelta(microseconds=micros)).isoformat()
        except (ValueError, OverflowError):
            raise InvalidOrderField(field) from None

    @classmethod
    def context(cls, sample: dict[str, JsonValue]) -> dict[str, JsonValue]:
        """只保留钱包回执字段；账户详情、环境上下文及其他 PO 字段不进入策略。"""
        result: dict[str, JsonValue] = {"amount_usdt": cls._amount_usdt(sample)}
        for name, source in cls.TEXT_FIELDS.items():
            value = sample.get(source)
            if value is not None and not isinstance(value, str):
                raise InvalidOrderField(source)
            result[name] = value or ""
        return result
