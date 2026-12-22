"""跨协议只读投影的基础类型；无HTTP装配或业务写入。"""
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict

from agent_platform.bootstrap.database import aware

# 响应可能来自ORM datetime，也可能是已JSON序列化的投影；先解析再规范时区，
# 避免HTTP二次校验时把ISO字符串直接交给只接收datetime的aware。
UtcDatetime = Annotated[datetime, AfterValidator(aware)]

class OrmResponse(BaseModel):
    """仅读取此模型显式定义的字段。"""

    model_config = ConfigDict(from_attributes=True)

