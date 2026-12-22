"""历史角色和委派仅保留数据库事实；不再公开角色或权限目录路由。"""

from fastapi import APIRouter

router = APIRouter(prefix="/admin/riskcenter", tags=["历史角色"])
