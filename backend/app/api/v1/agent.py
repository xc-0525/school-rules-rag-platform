"""Agent 标准化动作接口：能力发现 → 发起调用（待确认）→ 用户确认/取消 → 查询结果。

所有用户可操作功能都通过同一套动作协议暴露；任何 Agent 触发的调用
都只会先返回一个待确认请求，必须由同一登录用户显式确认后才执行。
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends

from app.core.config import Settings
from app.schemas.agent import (
    AgentActionPage,
    AgentConfirmation,
    AgentInvokeRequest,
)
from app.services import agent_actions
from app.services.auth import AuthUser, build_current_user_dependency


def build_router(settings: Settings, services: Any, limiter: Any = None) -> APIRouter:
    router = APIRouter(prefix="/api/v1/agent", tags=["Agent 动作"])
    current_user = build_current_user_dependency(settings)

    @router.get(
        "/actions",
        response_model=AgentActionPage,
        summary="列出可代理调用的标准化动作（含当前用户是否有权调用）",
    )
    async def list_actions_api(user: AuthUser = Depends(current_user)) -> AgentActionPage:
        items = agent_actions.list_actions(user, settings)
        return AgentActionPage(items=items, total=len(items))

    @router.post(
        "/actions/{action_name}/invoke",
        response_model=AgentConfirmation,
        summary="发起动作调用（只生成待确认请求，不直接执行）",
    )
    async def invoke_action_api(
        action_name: str,
        payload: AgentInvokeRequest,
        user: AuthUser = Depends(current_user),
    ) -> AgentConfirmation:
        result = await asyncio.to_thread(
            agent_actions.invoke_action,
            settings,
            services,
            user,
            action_name,
            payload.params,
        )
        return AgentConfirmation(**result)

    @router.get(
        "/confirmations/{confirmation_id}",
        response_model=AgentConfirmation,
        summary="查看确认请求状态（仅发起用户本人）",
    )
    async def get_confirmation_api(
        confirmation_id: str,
        user: AuthUser = Depends(current_user),
    ) -> AgentConfirmation:
        result = agent_actions.get_confirmation(user, confirmation_id)
        return AgentConfirmation(**result)

    @router.post(
        "/confirmations/{confirmation_id}/confirm",
        response_model=AgentConfirmation,
        summary="用户确认并执行（原子一次，重复/并发确认只执行一次）",
    )
    async def confirm_action_api(
        confirmation_id: str,
        user: AuthUser = Depends(current_user),
    ) -> AgentConfirmation:
        result = await agent_actions.confirm_action(
            settings, services, user, confirmation_id, limiter=limiter
        )
        return AgentConfirmation(**result)

    @router.post(
        "/confirmations/{confirmation_id}/cancel",
        response_model=AgentConfirmation,
        summary="用户取消待确认请求",
    )
    async def cancel_action_api(
        confirmation_id: str,
        user: AuthUser = Depends(current_user),
    ) -> AgentConfirmation:
        result = agent_actions.cancel_action(user, confirmation_id)
        return AgentConfirmation(**result)

    return router
