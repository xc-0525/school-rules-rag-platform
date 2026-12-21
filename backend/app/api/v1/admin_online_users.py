"""在线用户接口（仅管理员）：查看在线会话 / 强制下线。

会话来源见 `services/online_users.py`；QPS 很低的管理端接口，直接复用
`auth_tokens` 的进程内会话表，不新增数据库表。
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.config import Settings
from app.core.permissions import ensure_admin
from app.schemas.online_user import KickOnlineResponse, OnlineUserPage
from app.services import online_users as online_users_service
from app.services.auth import AuthUser, build_current_user_dependency


def build_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/admin", tags=["在线用户"])
    current_user = build_current_user_dependency(settings)

    def ensure_online_admin(user: AuthUser) -> None:
        # 与用户管理保持同一口径：本地 DEV_MODE 放行，正式模式仅管理员
        ensure_admin(user, settings, dev_bypass=True)

    @router.get("/online-users", response_model=OnlineUserPage, summary="在线用户列表（仅管理员）")
    async def list_online_users_api(
        active_within_minutes: int = Query(
            default=30, ge=1, le=1440, description="最近活跃窗口（分钟），默认 30"
        ),
        user: AuthUser = Depends(current_user),
    ):
        ensure_online_admin(user)
        return await asyncio.to_thread(
            online_users_service.list_online_users,
            settings,
            active_within_minutes=active_within_minutes,
        )

    @router.post(
        "/online-users/{session_id}/kick",
        response_model=KickOnlineResponse,
        summary="强制下线指定会话（仅管理员）",
    )
    async def kick_online_user_api(
        session_id: str,
        user: AuthUser = Depends(current_user),
    ):
        ensure_online_admin(user)
        result = await asyncio.to_thread(
            online_users_service.kick_online_session, settings, session_id
        )
        if result is None:
            raise HTTPException(status_code=404, detail="会话不存在或已离线")
        return result

    return router
