"""用户账号管理接口（仅管理员）。

为什么单独一个模块而不是塞进 auth.py：auth 只负责"自己是谁"（登录/注册/me/登出），
这里是"管理员管别人"，鉴权口径、审计与护栏都不同，混在一起会让 auth 变成上帝对象。

沿用项目既有口径：DEV_MODE 下放行（与公告、文档模块一致，便于本地调试）。
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.config import Settings
from app.core.permissions import ensure_admin
from app.schemas.user import (
    ResetPasswordRequest,
    UserCreateRequest,
    UserPage,
    UserUpdateRequest,
)
from app.services import users as user_service
from app.services.auth import AuthUser, build_current_user_dependency

logger = logging.getLogger("app.users")


def build_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/admin", tags=["用户管理"])
    current_user = build_current_user_dependency(settings)

    def _ensure_admin(user: AuthUser) -> None:
        # DEV_MODE 放行沿用改造前口径，便于本地联调
        ensure_admin(user, settings, dev_bypass=True)

    def _translate(exc: user_service.UserAdminError) -> HTTPException:
        return HTTPException(status_code=exc.status_code, detail=exc.message)

    @router.get("/users", response_model=UserPage, summary="用户列表（仅管理员）")
    async def list_users_api(
        keyword: str = Query(default="", description="用户名/昵称关键词"),
        role: str = Query(default="", description="角色过滤：student / admin"),
        status: int | None = Query(default=None, description="状态过滤：1 启用 / 0 禁用"),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        user: AuthUser = Depends(current_user),
    ):
        _ensure_admin(user)
        try:
            return await asyncio.to_thread(
                lambda: user_service.list_users(
                    settings,
                    keyword=keyword,
                    role=role,
                    status=status,
                    limit=limit,
                    offset=offset,
                )
            )
        except user_service.UserAdminError as exc:
            raise _translate(exc) from exc

    @router.post("/users", status_code=201, summary="新建用户账号（仅管理员）")
    async def create_user_api(
        payload: UserCreateRequest,
        user: AuthUser = Depends(current_user),
    ):
        _ensure_admin(user)
        try:
            result = await asyncio.to_thread(
                lambda: user_service.create_user(
                    settings,
                    username=payload.username,
                    password=payload.password,
                    nickname=payload.nickname,
                    role=payload.role,
                    staff_scope=payload.staff_scope,
                    education_level=payload.education_level,
                    college=payload.college,
                    grade=payload.grade,
                )
            )
        except user_service.UserAdminError as exc:
            raise _translate(exc) from exc
        logger.info(
            "管理员新建用户 actor=%s username=%s role=%s scope=%s",
            user.id,
            result.get("username"),
            result.get("role"),
            result.get("staff_scope"),
        )
        return result

    @router.patch("/users/{user_id}", summary="修改用户昵称/角色/状态/身份画像（仅管理员）")
    async def update_user_api(
        user_id: int,
        payload: UserUpdateRequest,
        user: AuthUser = Depends(current_user),
    ):
        _ensure_admin(user)
        try:
            result = await asyncio.to_thread(
                lambda: user_service.update_user(
                    settings,
                    actor_id=user.id,
                    user_id=user_id,
                    nickname=payload.nickname,
                    role=payload.role,
                    staff_scope=payload.staff_scope,
                    status=payload.status,
                    education_level=payload.education_level,
                    college=payload.college,
                    grade=payload.grade,
                )
            )
        except user_service.UserAdminError as exc:
            raise _translate(exc) from exc
        logger.info(
            "管理员改用户 actor=%s target=%s nickname=%s role=%s scope=%s status=%s edu=%s",
            user.id,
            user_id,
            payload.nickname,
            payload.role,
            payload.staff_scope,
            payload.status,
            payload.education_level,
        )
        return result

    @router.post("/users/{user_id}/reset-password", summary="重置用户密码（仅管理员）")
    async def reset_password_api(
        user_id: int,
        payload: ResetPasswordRequest,
        user: AuthUser = Depends(current_user),
    ):
        _ensure_admin(user)
        try:
            result = await asyncio.to_thread(
                lambda: user_service.reset_password(
                    settings,
                    actor_id=user.id,
                    user_id=user_id,
                    new_password=payload.new_password,
                )
            )
        except user_service.UserAdminError as exc:
            raise _translate(exc) from exc
        logger.info("管理员重置密码 actor=%s target=%s", user.id, user_id)
        return result

    return router
