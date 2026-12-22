"""历史OAuth入口已退出；应用凭据直接用于受限开放API，不再登记换票路由。"""

from fastapi import APIRouter

router = APIRouter(tags=["历史OAuth"])
