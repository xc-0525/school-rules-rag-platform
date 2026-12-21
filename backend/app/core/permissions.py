"""集中式权限判定（角色 + 业务域）。

为什么单独一个模块：改造前 `ensure_admin` 在文档/公告/用户/反馈/看板五个接口文件里
各写一遍，且 DEV_MODE 口径不一致（前三处放行、后两处不放行）。权限判定散落时，
新增角色只需要漏改一处就会形成垂直越权；集中后所有入口共用同一套判断。

模型（与 docs/需求规格说明书.md 角色表一致）：
- `admin`  ：系统管理员，视为拥有全部业务域；
- `staff`  ：业务处理人，按其 `staff_scope`（逗号分隔）获得一个或多个业务域；
- `student`：学生，业务域恒为空。
"""

from __future__ import annotations

from fastapi import HTTPException

from app.core.config import Settings
from app.services.auth import AuthUser

# 业务域白名单：新增业务域时只改这里 + users 迁移注释
STAFF_SCOPES: tuple[str, ...] = (
    "repair",
    "ticket",
    "reservation",
    "lostfound",
    "notice",
    "knowledge",
)

SCOPE_LABELS: dict[str, str] = {
    "repair": "寝室报修",
    "ticket": "转人工工单",
    "reservation": "图书馆预约",
    "lostfound": "失物招领审核",
    "notice": "校园公告",
    "knowledge": "知识库文档",
}


def scopes_of(user: AuthUser) -> tuple[str, ...]:
    """当前用户实际可用的业务域（admin 返回全部，便于前端/日志使用）。"""
    if user.is_admin:
        return STAFF_SCOPES
    if not user.is_staff:
        return ()
    owned = {item.strip() for item in (user.staff_scope or "").split(",") if item.strip()}
    return tuple(scope for scope in STAFF_SCOPES if scope in owned)


def ensure_admin(
    user: AuthUser,
    settings: Settings | None = None,
    *,
    dev_bypass: bool = False,
) -> None:
    """仅系统管理员。

    `dev_bypass=True` 保留改造前文档/公告/用户管理的本地联调口径（DEV_MODE 放行）；
    反馈工作台与运营看板原先不放行，传 False 保持行为不变。
    """
    if dev_bypass and settings is not None and settings.dev_mode:
        return
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="仅管理员可访问")


def ensure_scope(
    user: AuthUser,
    scope: str,
    settings: Settings | None = None,
    *,
    dev_bypass: bool = False,
) -> None:
    """要求某个业务域（admin 恒通过）。"""
    if dev_bypass and settings is not None and settings.dev_mode:
        return
    if not user.has_scope(scope):
        label = SCOPE_LABELS.get(scope, scope)
        raise HTTPException(status_code=403, detail=f"仅{label}业务处理人或管理员可操作")
