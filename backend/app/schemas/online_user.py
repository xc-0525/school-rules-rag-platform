"""在线用户模块的请求 / 响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class OnlineUserItem(BaseModel):
    """一个在线登录会话（同一用户多端登录会出现多行）。"""

    session_id: str
    user_id: int
    username: str = ""
    nickname: str = ""
    role: str = "student"
    staff_scope: str = ""
    login_at: str | None = None
    last_seen_at: str | None = None
    expires_at: str | None = None
    idle_seconds: int = 0
    online: bool = True


class OnlineUserPage(BaseModel):
    items: list[OnlineUserItem] = Field(default_factory=list)
    total: int = 0
    unique_users: int = 0
    active_within_minutes: int = 30
    generated_at: str | None = None
    # true=MySQL 回查失败，当前展示的是 token 快照（角色/状态可能不是最新）
    degraded: bool = False


class KickOnlineResponse(BaseModel):
    kicked: bool = True
    session_id: str
    user_id: int
    username: str = ""
