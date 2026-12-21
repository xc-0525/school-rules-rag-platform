"""在线用户查询与强制下线（管理员）。

数据来源分两层：
- 会话层：`auth_tokens` 维护当前有效会话（签发/活跃刷新/登出/吊销/过期自动清理）；
- 账号层：MySQL 模式按 user_id 批量回查 users 表，确保展示的角色、业务域与账号状态
  是最新的；账号已禁用或已删除的会话直接剔除。
- Mock 模式（无 MYSQL_URL）直接用 token 快照展示，便于本地演示与单测。
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

from app.core.config import Settings
from app.services.auth import auth_tokens

logger = logging.getLogger("app.online_users")

DEFAULT_ACTIVE_WITHIN_MINUTES = 30
MIN_ACTIVE_WITHIN_MINUTES = 1
MAX_ACTIVE_WITHIN_MINUTES = 1440


def _fmt_ts(value: Any) -> str | None:
    if value in (None, ""):
        return None
    try:
        return datetime.fromtimestamp(float(value)).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return None


def _user_rows(
    settings: Settings, user_ids: list[int]
) -> tuple[dict[int, dict[str, Any]], bool]:
    """批量回查账号信息。

    返回 (user_map, degraded)：DB 异常时 degraded=True，调用方回退到 token 快照
    并在响应里标注降级，避免把过期角色/已禁用账号当成最新状态却不自知。
    """
    if not user_ids:
        return {}, False
    if not settings.mysql_url:
        return {}, False
    try:
        from sqlalchemy import select

        from app.db.models import User
        from app.db.session import new_session

        with new_session(settings.mysql_url) as session:
            rows = session.execute(
                select(
                    User.id,
                    User.username,
                    User.nickname,
                    User.role,
                    User.staff_scope,
                    User.status,
                ).where(User.id.in_(user_ids))
            ).all()
        return (
            {
                int(row.id): {
                    "username": str(row.username or ""),
                    "nickname": row.nickname or "",
                    "role": str(row.role or "student"),
                    "staff_scope": str(getattr(row, "staff_scope", "") or ""),
                    "status": int(row.status or 0),
                }
                for row in rows
            },
            False,
        )
    except Exception:  # noqa: BLE001 —— 在线列表可用性优先
        logger.exception("在线用户：回查 users 表失败，降级使用 token 快照")
        return {}, True


def list_online_users(
    settings: Settings,
    *,
    active_within_minutes: int = DEFAULT_ACTIVE_WITHIN_MINUTES,
    now: float | None = None,
) -> dict[str, Any]:
    """列出最近活跃的在线会话（按 last_seen_at 倒序）。

    `active_within_minutes` 取值 1..1440；越界自动夹紧，不抛异常。
    同一用户允许存在多条会话（多端登录），每行一个 session_id，可单独强制下线。
    """
    now_ts = time.time() if now is None else float(now)
    minutes = max(
        MIN_ACTIVE_WITHIN_MINUTES,
        min(int(active_within_minutes or DEFAULT_ACTIVE_WITHIN_MINUTES), MAX_ACTIVE_WITHIN_MINUTES),
    )
    window_seconds = minutes * 60
    sessions = auth_tokens.list_sessions(now=now_ts)

    user_map, degraded = _user_rows(settings, sorted({int(item["user_id"]) for item in sessions}))
    items: list[dict[str, Any]] = []
    for session in sessions:
        last_seen = float(session.get("last_seen_at") or 0.0)
        idle_seconds = max(0, int(now_ts - last_seen))
        if idle_seconds > window_seconds:
            continue
        user_id = int(session["user_id"])
        if user_map:
            info = user_map.get(user_id)
            if info is None or info["status"] != 1:
                # 账号已删除/禁用：不应再出现在在线列表
                continue
            username = info["username"]
            nickname = info["nickname"]
            role = info["role"]
            staff_scope = info["staff_scope"]
        else:
            username = str(session.get("username") or "")
            nickname = str(session.get("nickname") or "")
            role = str(session.get("role") or "student")
            staff_scope = str(session.get("staff_scope") or "")
        items.append(
            {
                "session_id": str(session["session_id"]),
                "user_id": user_id,
                "username": username,
                "nickname": nickname,
                "role": role,
                "staff_scope": staff_scope,
                "login_at": _fmt_ts(session.get("issued_at")),
                "last_seen_at": _fmt_ts(last_seen),
                "expires_at": _fmt_ts(session.get("expires_at")),
                "idle_seconds": idle_seconds,
                "online": True,
            }
        )

    items.sort(key=lambda item: (item["idle_seconds"], item["user_id"], item["session_id"]))
    return {
        "items": items,
        "total": len(items),
        "unique_users": len({item["user_id"] for item in items}),
        "active_within_minutes": minutes,
        "generated_at": _fmt_ts(now_ts),
        "degraded": degraded,
    }


def kick_online_session(settings: Settings, session_id: str) -> dict[str, Any] | None:  # noqa: ARG001
    """强制下线指定会话：其 token 立刻失效；会话不存在/已离线返回 None。"""
    session = auth_tokens.revoke_session(session_id)
    if session is None:
        return None
    return {
        "kicked": True,
        "session_id": session["session_id"],
        "user_id": int(session["user_id"]),
        "username": str(session.get("username") or ""),
    }
