"""Agent 标准化动作与确认请求的请求 / 响应模型。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class AgentActionItem(BaseModel):
    name: str
    title: str
    description: str = ""
    module: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)
    requires_confirmation: bool = True
    allowed: bool = True


class AgentActionPage(BaseModel):
    items: list[AgentActionItem] = Field(default_factory=list)
    total: int = 0


class AgentInvokeRequest(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


class AgentConfirmation(BaseModel):
    """待确认/已处理请求的统一返回结构。"""

    confirmation_id: str
    action: str
    title: str
    summary: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    status: str
    requires_confirmation: bool = True
    created_at: str | None = None
    expires_at: str | None = None
    confirmed_at: str | None = None
    completed_at: str | None = None
    result: Any = None
    error: str | None = None
