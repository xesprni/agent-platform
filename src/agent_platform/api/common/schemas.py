"""HTTP有界分页响应。"""
from pydantic import BaseModel


class PageResponse[T](BaseModel):
    """有界分页契约。"""

    items: list[T]
    total: int

