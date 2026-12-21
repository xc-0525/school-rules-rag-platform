"""图书馆位置预约接口。

并发冲突：create 时 SlotConflictError → 409（detail 带冲突说明），其余规则 → 400。
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.config import Settings
from app.schemas.campus import (
    AvailabilityResponse,
    LocationItem,
    ReservationCreate,
    ReservationItem,
    ReservationTransition,
)
from app.services import reservations as reservation_service
from app.services.auth import AuthUser, build_current_user_dependency


def build_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/reservations", tags=["图书馆预约"])
    current_user = build_current_user_dependency(settings)

    @router.get("/locations", response_model=list[LocationItem], summary="可预约位置列表")
    async def list_locations_api(user: AuthUser = Depends(current_user)):  # noqa: ARG001
        return await asyncio.to_thread(reservation_service.list_locations, settings)

    @router.get("/availability", response_model=AvailabilityResponse, summary="某位置某天时段占用")
    async def availability_api(
        location_id: int = Query(..., ge=1),
        date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$", alias="date"),
        user: AuthUser = Depends(current_user),  # noqa: ARG001
    ):
        try:
            return await asyncio.to_thread(
                reservation_service.availability,
                settings,
                location_id=location_id,
                res_date=date,
            )
        except reservation_service.ReservationRuleError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("", response_model=list[ReservationItem], summary="我的预约")
    async def list_my_api(
        status: str = Query(default="", description="reserved/cancelled/fulfilled/no_show"),
        date_from: str = Query(default="", pattern=r"^$|^\d{4}-\d{2}-\d{2}$", description="起始日期（M-12）"),
        date_to: str = Query(default="", pattern=r"^$|^\d{4}-\d{2}-\d{2}$", description="结束日期（M-12）"),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0, description="分页偏移（M-12）"),
        user: AuthUser = Depends(current_user),
    ):
        return await asyncio.to_thread(
            reservation_service.list_reservations,
            settings,
            user_id=user.id,
            is_admin=user.is_admin,
            can_manage=user.has_scope("reservation"),
            status=status,
            limit=limit,
            offset=offset,
            date_from=date_from,
            date_to=date_to,
        )

    @router.post(
        "", response_model=ReservationItem, status_code=201, summary="创建预约（并发安全）"
    )
    async def create_api(payload: ReservationCreate, user: AuthUser = Depends(current_user)):
        # 管理员不占学生座位：账号只用于管理与代取消
        if user.is_admin:
            raise HTTPException(
                status_code=403, detail="管理员账号不参与座位预约，仅可用于管理与代学生取消"
            )
        try:
            return await asyncio.to_thread(
                reservation_service.create_reservation,
                settings,
                user.id,
                location_id=payload.location_id,
                res_date=payload.res_date,
                slot=payload.slot,
            )
        except reservation_service.SlotConflictError as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": str(exc) or "手慢了，该时段刚被别人约满，请换一个时段或位置",
                    "conflict_reservation_id": exc.reservation_id,
                },
            ) from exc
        except reservation_service.ReservationRuleError as exc:
            text = str(exc)
            status_code = 429 if "最多同时保留" in text else 400
            raise HTTPException(status_code=status_code, detail=text) from exc

    @router.post(
        "/{reservation_id}/{action}",
        response_model=ReservationItem,
        summary="预约流转（cancel=本人/管理员/业务处理人，fulfill、no_show=管理员或业务处理人）",
    )
    async def transition_api(
        reservation_id: int,
        action: str,
        payload: ReservationTransition | None = None,
        user: AuthUser = Depends(current_user),
    ):
        can_manage = user.has_scope("reservation")
        # 处理人动作（履约/违约）按业务域判定；学生/无该域 staff 一律 403
        if action in ("fulfill", "no_show") and not can_manage:
            raise HTTPException(
                status_code=403, detail="仅管理员或图书馆预约业务处理人可执行该操作"
            )
        try:
            item = await asyncio.to_thread(
                reservation_service.transition_reservation,
                settings,
                reservation_id,
                user.id,
                is_admin=user.is_admin,
                can_manage=can_manage,
                action=action,
                remark=(payload.remark if payload else ""),
            )
        except reservation_service.ReservationRuleError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if item is None:
            raise HTTPException(status_code=404, detail="预约不存在")
        return item

    return router
