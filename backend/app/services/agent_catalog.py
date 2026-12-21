"""内置 Agent 动作目录：把现有用户可操作功能封装为标准化动作。

约定：
- 每个动作只调用既有 service（不重复写业务规则），并按与该业务 REST 接口一致的
  权限口径做校验（admin / staff 业务域 / 本人资源）；
- 所有动作一律 requires_confirmation=True：由 `agent_actions.invoke_action` 生成
  待确认请求，用户确认后才真正执行；
- preview 文案用于确认弹窗展示，绝不包含密码等敏感参数。

动作覆盖模块：在线用户、工单、寝室报修、图书馆预约、失物招领、校园公告、知识库文档、
用户管理、运营看板、反馈工作台、会话历史、智能问答。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from fastapi import HTTPException

from app.core.config import Settings
from app.core.permissions import ensure_admin, ensure_scope
from app.services import (
    analytics as analytics_service,
)
from app.services import (
    feedback_admin as fb_service,
)
from app.services import (
    lostfound as lostfound_service,
)
from app.services import (
    notices as notice_service,
)
from app.services import (
    online_users as online_users_service,
)
from app.services import (
    profile as profile_service,
)
from app.services import (
    repairs as repair_service,
)
from app.services import (
    reservations as reservation_service,
)
from app.services import (
    tickets as ticket_service,
)
from app.services import (
    users as user_service,
)
from app.services.agent_actions import ActionContext, register_action

logger = logging.getLogger("app.agent_catalog")


# ---------------------------------------------------------------------------
# 通用校验器 & schema 辅助
# ---------------------------------------------------------------------------
def _scope_check(scope: str, *, dev_bypass: bool = False):
    def check(user, settings: Settings) -> None:
        ensure_scope(user, scope, settings, dev_bypass=dev_bypass)

    return check


def _admin_check(*, dev_bypass: bool = False):
    def check(user, settings: Settings) -> None:
        ensure_admin(user, settings, dev_bypass=dev_bypass)

    return check


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required or []),
        "additionalProperties": False,
    }


def _s(description: str, **extra: Any) -> dict[str, Any]:
    return {"type": "string", "description": description, **extra}


def _i(description: str, **extra: Any) -> dict[str, Any]:
    return {"type": "integer", "description": description, **extra}


def _b(description: str, default: bool = False) -> dict[str, Any]:
    return {"type": "boolean", "description": description, "default": default}


def _optional_bool(description: str) -> dict[str, Any]:
    """可选布尔参数：不传时保持"不修改"，不能被默认值覆盖。"""
    return {"type": "boolean", "description": description}


def _page_limit() -> dict[str, Any]:
    return _i("每页条数，1-200", minimum=1, maximum=200, default=50)


def _page_offset() -> dict[str, Any]:
    return _i("分页偏移", minimum=0, default=0)


# ---------------------------------------------------------------------------
# 在线用户
# ---------------------------------------------------------------------------
def _online_list_handler(ctx: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
    return online_users_service.list_online_users(
        ctx.settings, active_within_minutes=params["active_within_minutes"]
    )


def _online_kick_handler(ctx: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
    result = online_users_service.kick_online_session(ctx.settings, params["session_id"])
    if result is None:
        raise HTTPException(status_code=404, detail="会话不存在或已离线")
    return result


register_action(
    name="online_users.list",
    title="查看在线用户",
    description="查看指定活跃窗口内的在线登录会话（仅管理员）。",
    module="online_users",
    parameters=_schema(
        {
            "active_within_minutes": _i(
                "最近活跃窗口（分钟），1-1440", minimum=1, maximum=1440, default=30
            )
        }
    ),
    handler=_online_list_handler,
    check=_admin_check(dev_bypass=True),
    preview=lambda user, p: f"查看最近 {p['active_within_minutes']} 分钟内的在线用户",
)

register_action(
    name="online_users.kick",
    title="强制下线",
    description="强制下线指定在线会话，使其登录凭证立即失效（仅管理员）。",
    module="online_users",
    parameters=_schema(
        {"session_id": _s("会话标识（在线用户列表返回）", minLength=1, maxLength=64)},
        ["session_id"],
    ),
    handler=_online_kick_handler,
    check=_admin_check(dev_bypass=True),
    preview=lambda user, p: f"强制下线会话 {p['session_id']}（该会话登录凭证将立即失效）",
)

# ---------------------------------------------------------------------------
# 工单
# ---------------------------------------------------------------------------
def _tickets_create_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        receipt = ticket_service.create_ticket(
            ctx.settings,
            ctx.user.id,
            p["title"],
            p["description"],
            p.get("category") or "其他",
        )
    except ticket_service.TicketRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ticket_no": receipt.ticket_no, "status": receipt.status, "reused": receipt.reused}


def _tickets_list_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        items, total = ticket_service.list_tickets(
            ctx.settings,
            user_id=ctx.user.id,
            is_admin=ctx.user.is_admin,
            can_manage=ctx.user.has_scope("ticket"),
            status=p.get("status") or "",
            keyword=p.get("keyword") or "",
            limit=p.get("limit", 50),
            offset=p.get("offset", 0),
        )
    except ticket_service.TicketRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"items": items, "total": total}


def _tickets_get_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    item = ticket_service.get_ticket(
        ctx.settings,
        p["ticket_id"],
        ctx.user.id,
        ctx.user.is_admin,
        ctx.user.has_scope("ticket"),
    )
    if item is None:
        raise HTTPException(status_code=404, detail="工单不存在")
    return item


def _tickets_transition_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        item = ticket_service.transition_ticket(
            ctx.settings,
            p["ticket_id"],
            ctx.user.id,
            is_admin=ctx.user.is_admin,
            can_manage=ctx.user.has_scope("ticket"),
            action=p["action"],
            remark=p.get("remark") or "",
        )
    except ticket_service.TicketRuleError as exc:
        code = 403 if isinstance(exc, ticket_service.TicketPermissionError) else 400
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="工单不存在")
    return item


register_action(
    name="tickets.create",
    title="提交转人工工单",
    description="提交投诉/举报/服务建议工单（幂等）。",
    module="tickets",
    parameters=_schema(
        {
            "title": _s("工单标题", minLength=1, maxLength=200),
            "description": _s("问题详情", minLength=1, maxLength=2000),
            "category": _s("分类：宿舍/食堂/图书馆/网络/其他", maxLength=50, default="其他"),
        },
        ["title", "description"],
    ),
    handler=_tickets_create_handler,
    preview=lambda user, p: f"提交转人工工单「{p['title']}」",
)
register_action(
    name="tickets.list",
    title="查看工单列表",
    description="学生查看本人提交的工单；管理员或带 ticket 业务域的 staff 查看全部。",
    module="tickets",
    parameters=_schema(
        {
            "status": _s("状态过滤：open/processing/closed"),
            "keyword": _s("工单号/标题/描述关键词", maxLength=100),
            "limit": _page_limit(),
            "offset": _page_offset(),
        }
    ),
    handler=_tickets_list_handler,
    preview=lambda user, p: "查看工单列表",
)
register_action(
    name="tickets.get",
    title="查看工单详情",
    description="查看指定工单详情（仅本人/管理员/带 ticket 业务域的 staff 可见）。",
    module="tickets",
    parameters=_schema({"ticket_id": _i("工单 ID", minimum=1)}, ["ticket_id"]),
    handler=_tickets_get_handler,
    preview=lambda user, p: f"查看工单 #{p['ticket_id']} 详情",
)
register_action(
    name="tickets.transition",
    title="流转工单",
    description="受理/记录进展/关闭工单（需管理员或 ticket 业务域）。",
    module="tickets",
    parameters=_schema(
        {
            "ticket_id": _i("工单 ID", minimum=1),
            "action": _s("操作：accept/process/close", enum=["accept", "process", "close"]),
            "remark": _s("处理意见，关闭时必须填写", maxLength=4000, default=""),
        },
        ["ticket_id", "action"],
    ),
    handler=_tickets_transition_handler,
    preview=lambda user, p: f"对工单 #{p['ticket_id']} 执行 {p['action']}",
)

# ---------------------------------------------------------------------------
# 寝室报修
# ---------------------------------------------------------------------------
def _repair_error(exc: repair_service.RepairRuleError) -> HTTPException:
    text = str(exc)
    if "每日最多" in text:
        return HTTPException(status_code=429, detail=text)
    if "重复提交" in text or "已提交过" in text:
        return HTTPException(status_code=409, detail=text)
    return HTTPException(status_code=400, detail=text)


def _repairs_create_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        return repair_service.create_repair(
            ctx.settings,
            ctx.user.id,
            {
                "title": p["title"],
                "description": p["description"],
                "category": p.get("category") or "other",
                "building": p["building"],
                "room": p["room"],
                "contact": p["contact"],
            },
        )
    except repair_service.RepairRuleError as exc:
        raise _repair_error(exc) from exc


def _repairs_list_handler(ctx: ActionContext, p: dict[str, Any]) -> list[dict[str, Any]]:
    return repair_service.list_repairs(
        ctx.settings,
        user_id=ctx.user.id,
        is_admin=ctx.user.is_admin,
        can_manage=ctx.user.has_scope("repair"),
        status=p.get("status") or "",
        limit=p.get("limit", 50),
        offset=p.get("offset", 0),
        keyword=p.get("keyword") or "",
        building=p.get("building") or "",
    )


def _repairs_get_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    item = repair_service.get_repair(
        ctx.settings,
        p["repair_id"],
        ctx.user.id,
        ctx.user.is_admin,
        ctx.user.has_scope("repair"),
    )
    if item is None:
        raise HTTPException(status_code=404, detail="报修单不存在")
    return item


def _repairs_transition_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        item = repair_service.transition_repair(
            ctx.settings,
            p["repair_id"],
            ctx.user.id,
            is_admin=ctx.user.is_admin,
            can_manage=ctx.user.has_scope("repair"),
            action=p["action"],
            remark=p.get("remark") or "",
        )
    except repair_service.RepairRuleError as exc:
        raise _repair_error(exc) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="报修单不存在")
    return item


register_action(
    name="repairs.create",
    title="提交报修申请",
    description="提交寝室水电/网络/家具/门窗等报修申请（受每日限流与判重约束）。",
    module="repairs",
    parameters=_schema(
        {
            "title": _s("问题标题", minLength=1, maxLength=200),
            "description": _s("故障描述，至少 5 个字", minLength=5, maxLength=4000),
            "category": _s(
                "分类：water_power/network/furniture/door_window/other",
                enum=["water_power", "network", "furniture", "door_window", "other"],
                default="other",
            ),
            "building": _s("楼栋", minLength=1, maxLength=100),
            "room": _s("房间号", minLength=1, maxLength=50),
            "contact": _s("联系方式", minLength=1, maxLength=100),
        },
        ["title", "description", "building", "room", "contact"],
    ),
    handler=_repairs_create_handler,
    preview=lambda user, p: f"提交报修「{p['title']}」（{p['building']} {p['room']}）",
)
register_action(
    name="repairs.list",
    title="查看报修列表",
    description="学生查看本人报修；管理员或带 repair 业务域的 staff 查看全部。",
    module="repairs",
    parameters=_schema(
        {
            "status": _s("状态过滤：pending/processing/completed/closed"),
            "keyword": _s("标题/描述关键词", maxLength=100),
            "building": _s("楼栋筛选", maxLength=100),
            "limit": _page_limit(),
            "offset": _page_offset(),
        }
    ),
    handler=_repairs_list_handler,
    preview=lambda user, p: "查看报修列表",
)
register_action(
    name="repairs.get",
    title="查看报修详情",
    description="查看指定报修单详情（仅本人/管理员/带 repair 业务域的 staff 可见）。",
    module="repairs",
    parameters=_schema({"repair_id": _i("报修单 ID", minimum=1)}, ["repair_id"]),
    handler=_repairs_get_handler,
    preview=lambda user, p: f"查看报修单 #{p['repair_id']} 详情",
)
register_action(
    name="repairs.transition",
    title="流转报修单",
    description="受理/完成/关闭/取消报修单（管理动作需管理员或 repair 业务域）。",
    module="repairs",
    parameters=_schema(
        {
            "repair_id": _i("报修单 ID", minimum=1),
            "action": _s(
                "操作：process/complete/close/cancel",
                enum=["process", "complete", "close", "cancel"],
            ),
            "remark": _s("处理意见，管理动作至少 5 个字", maxLength=4000, default=""),
        },
        ["repair_id", "action"],
    ),
    handler=_repairs_transition_handler,
    preview=lambda user, p: f"对报修单 #{p['repair_id']} 执行 {p['action']}",
)

# ---------------------------------------------------------------------------
# 图书馆预约
# ---------------------------------------------------------------------------
def _reservations_locations_handler(ctx: ActionContext, p: dict[str, Any]) -> list[dict[str, Any]]:
    return reservation_service.list_locations(ctx.settings)


def _reservations_availability_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        return reservation_service.availability(
            ctx.settings, location_id=p["location_id"], res_date=p["date"]
        )
    except reservation_service.ReservationRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _reservations_list_handler(ctx: ActionContext, p: dict[str, Any]) -> list[dict[str, Any]]:
    return reservation_service.list_reservations(
        ctx.settings,
        user_id=ctx.user.id,
        is_admin=ctx.user.is_admin,
        can_manage=ctx.user.has_scope("reservation"),
        status=p.get("status") or "",
        limit=p.get("limit", 50),
        offset=p.get("offset", 0),
        date_from=p.get("date_from") or "",
        date_to=p.get("date_to") or "",
    )


def _reservations_create_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    if ctx.user.is_admin:
        raise HTTPException(
            status_code=403, detail="管理员账号不参与座位预约，仅可用于管理与代学生取消"
        )
    try:
        return reservation_service.create_reservation(
            ctx.settings,
            ctx.user.id,
            location_id=p["location_id"],
            res_date=p["res_date"],
            slot=p["slot"],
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
        code = 429 if "最多同时保留" in str(exc) else 400
        raise HTTPException(status_code=code, detail=str(exc)) from exc


def _reservations_transition_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    can_manage = ctx.user.has_scope("reservation")
    if p["action"] in ("fulfill", "no_show") and not can_manage:
        raise HTTPException(status_code=403, detail="仅管理员或图书馆预约业务处理人可执行该操作")
    try:
        item = reservation_service.transition_reservation(
            ctx.settings,
            p["reservation_id"],
            ctx.user.id,
            is_admin=ctx.user.is_admin,
            can_manage=can_manage,
            action=p["action"],
            remark=p.get("remark") or "",
        )
    except reservation_service.ReservationRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="预约不存在")
    return item


register_action(
    name="reservations.locations",
    title="查看可预约位置",
    description="列出图书馆可预约位置。",
    module="reservations",
    parameters=_schema({}),
    handler=_reservations_locations_handler,
    preview=lambda user, p: "查看可预约位置列表",
)
register_action(
    name="reservations.availability",
    title="查询预约余量",
    description="查询某位置某天各时段的占用与余量。",
    module="reservations",
    parameters=_schema(
        {
            "location_id": _i("位置 ID", minimum=1),
            "date": _s("日期 YYYY-MM-DD", pattern=r"^\d{4}-\d{2}-\d{2}$"),
        },
        ["location_id", "date"],
    ),
    handler=_reservations_availability_handler,
    preview=lambda user, p: f"查询位置 #{p['location_id']} 在 {p['date']} 的预约余量",
)
register_action(
    name="reservations.list",
    title="查看预约列表",
    description="学生查看本人预约；管理员或带 reservation 业务域的 staff 查看全部。",
    module="reservations",
    parameters=_schema(
        {
            "status": _s("状态：reserved/cancelled/fulfilled/no_show"),
            "date_from": _s("起始日期 YYYY-MM-DD", pattern=r"^$|^\d{4}-\d{2}-\d{2}$", default=""),
            "date_to": _s("结束日期 YYYY-MM-DD", pattern=r"^$|^\d{4}-\d{2}-\d{2}$", default=""),
            "limit": _page_limit(),
            "offset": _page_offset(),
        }
    ),
    handler=_reservations_list_handler,
    preview=lambda user, p: "查看预约列表",
)
register_action(
    name="reservations.create",
    title="创建图书馆预约",
    description="预约图书馆位置时段（管理员账号不可预约）。",
    module="reservations",
    parameters=_schema(
        {
            "location_id": _i("位置 ID", minimum=1),
            "res_date": _s("预约日期 YYYY-MM-DD", pattern=r"^\d{4}-\d{2}-\d{2}$"),
            "slot": _s("时段：morning/afternoon/evening", enum=["morning", "afternoon", "evening"]),
        },
        ["location_id", "res_date", "slot"],
    ),
    handler=_reservations_create_handler,
    preview=lambda user, p: f"预约位置 #{p['location_id']} {p['res_date']} {p['slot']}",
)
register_action(
    name="reservations.transition",
    title="流转预约状态",
    description="取消（本人/管理）/履约/违约（管理动作需管理员或 reservation 业务域）。",
    module="reservations",
    parameters=_schema(
        {
            "reservation_id": _i("预约 ID", minimum=1),
            "action": _s(
                "操作：cancel/fulfill/no_show", enum=["cancel", "fulfill", "no_show"]
            ),
            "remark": _s("取消原因（可选）", maxLength=200, default=""),
        },
        ["reservation_id", "action"],
    ),
    handler=_reservations_transition_handler,
    preview=lambda user, p: f"对预约 #{p['reservation_id']} 执行 {p['action']}",
)

# ---------------------------------------------------------------------------
# 失物招领
# ---------------------------------------------------------------------------
def _lf_list_handler(ctx: ActionContext, p: dict[str, Any]) -> list[dict[str, Any]]:
    scope = p.get("scope") or "public"
    if scope == "pending" and not ctx.user.has_scope("lostfound"):
        raise HTTPException(status_code=403, detail="仅管理员或失物招领业务处理人可查看待审列表")
    return lostfound_service.list_items(
        ctx.settings,
        user_id=ctx.user.id,
        is_admin=ctx.user.is_admin,
        can_manage=ctx.user.has_scope("lostfound"),
        kind=p.get("kind") or "",
        scope=scope,
        older_than_hours=p.get("older_than_hours", 0),
        limit=p.get("limit", 50),
        offset=p.get("offset", 0),
        keyword=p.get("keyword") or "",
    )


def _lf_get_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    item = lostfound_service.get_item(
        ctx.settings,
        p["item_id"],
        ctx.user.id,
        ctx.user.is_admin,
        ctx.user.has_scope("lostfound"),
    )
    if item is None:
        raise HTTPException(status_code=404, detail="条目不存在")
    return item


def _lf_create_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        return lostfound_service.create_item(ctx.settings, ctx.user.id, p)
    except lostfound_service.LostFoundRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _lf_review_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        item = lostfound_service.review_item(
            ctx.settings,
            p["item_id"],
            ctx.user.id,
            action=p["action"],
            remark=p.get("remark") or "",
        )
    except lostfound_service.LostFoundRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="条目不存在")
    return item


def _lf_resolve_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        item = lostfound_service.resolve_item(
            ctx.settings,
            p["item_id"],
            ctx.user.id,
            is_admin=ctx.user.is_admin,
            can_manage=ctx.user.has_scope("lostfound"),
        )
    except lostfound_service.LostFoundRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="条目不存在")
    return item


register_action(
    name="lostfound.list",
    title="查看失物招领列表",
    description="查看公示栏 / 我的发布 / 待审列表（待审需管理员或 lostfound 业务域）。",
    module="lostfound",
    parameters=_schema(
        {
            "kind": _s("类型：lost/found，留空全部", enum=["", "lost", "found"], default=""),
            "scope": _s(
                "范围：public/mine/pending", enum=["public", "mine", "pending"], default="public"
            ),
            "older_than_hours": _i("待审超过 N 小时", minimum=0, maximum=8760, default=0),
            "keyword": _s("标题/描述/地点关键词", maxLength=100),
            "limit": _page_limit(),
            "offset": _page_offset(),
        }
    ),
    handler=_lf_list_handler,
    preview=lambda user, p: f"查看失物招领列表（范围：{p.get('scope', 'public')}）",
)
register_action(
    name="lostfound.get",
    title="查看失物招领详情",
    description="查看指定失物招领条目详情。",
    module="lostfound",
    parameters=_schema({"item_id": _i("条目 ID", minimum=1)}, ["item_id"]),
    handler=_lf_get_handler,
    preview=lambda user, p: f"查看失物招领条目 #{p['item_id']} 详情",
)
register_action(
    name="lostfound.create",
    title="发布失物招领",
    description="提交失物/招领发布申请（进入待审核）。",
    module="lostfound",
    parameters=_schema(
        {
            "kind": _s("类型：lost/found", enum=["lost", "found"]),
            "title": _s("标题，至少 3 字", minLength=3, maxLength=200),
            "description": _s("描述，至少 10 字", minLength=10, maxLength=4000),
            "location": _s("丢失/拾获地点", maxLength=200, default=""),
            "contact": _s("联系方式", minLength=1, maxLength=100),
            "image_urls": {
                "type": "array",
                "description": "上传接口返回的图片地址列表",
                "items": {"type": "string", "maxLength": 200},
                "default": [],
            },
        },
        ["kind", "title", "description", "contact"],
    ),
    handler=_lf_create_handler,
    preview=lambda user, p: f"发布失物招领「{p['title']}」（{p['kind']}）",
)
register_action(
    name="lostfound.review",
    title="审核失物招领",
    description="通过/驳回/下架失物招领条目（需管理员或 lostfound 业务域）。",
    module="lostfound",
    parameters=_schema(
        {
            "item_id": _i("条目 ID", minimum=1),
            "action": _s("操作：approve/reject/remove", enum=["approve", "reject", "remove"]),
            "remark": _s("审核意见，驳回时必填", maxLength=4000, default=""),
        },
        ["item_id", "action"],
    ),
    handler=_lf_review_handler,
    check=_scope_check("lostfound"),
    preview=lambda user, p: f"对失物招领 #{p['item_id']} 执行 {p['action']}",
)
register_action(
    name="lostfound.resolve",
    title="确认失物已解决",
    description="发布人确认找回/归还；管理员或带 lostfound 业务域的 staff 可代操作。",
    module="lostfound",
    parameters=_schema({"item_id": _i("条目 ID", minimum=1)}, ["item_id"]),
    handler=_lf_resolve_handler,
    preview=lambda user, p: f"将失物招领 #{p['item_id']} 标记为已解决",
)

# ---------------------------------------------------------------------------
# 校园公告
# ---------------------------------------------------------------------------
_NOTICE_DT_PATTERN = r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$"
_NOTICE_DT = _s(
    "时间 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS",
    maxLength=32,
    pattern=_NOTICE_DT_PATTERN,
)
_NOTICE_DT_NULLABLE = {
    **_NOTICE_DT,
    "nullable": True,
    "description": "时间 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS；显式传 null 表示清空",
}


def _validate_notice_time(value: Any, field: str) -> str:
    """公告日期字段显式校验：格式非法/日期不存在一律 400，不再静默返回 None。"""
    text = str(value or "").strip()
    normalized = text.replace("T", " ").replace("Z", "")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            datetime.strptime(normalized, fmt)
            return text
        except ValueError:
            continue
    raise HTTPException(
        status_code=400,
        detail=f"参数 {field} 时间格式不正确，应为 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS",
    )


def _notices_list_handler(ctx: ActionContext, p: dict[str, Any]) -> list[dict[str, Any]]:
    return notice_service.list_notices(
        ctx.settings,
        category=p.get("category") or "",
        keyword=p.get("keyword") or "",
        include_expired=p.get("include_expired", False),
        include_draft=ctx.user.has_scope("notice"),
        limit=p.get("limit", 50),
    )


def _notices_banner_handler(ctx: ActionContext, p: dict[str, Any]) -> list[dict[str, Any]]:
    return notice_service.list_banner_notices(ctx.settings, limit=p.get("limit", 3))


def _notices_categories_handler(ctx: ActionContext, p: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"code": code, "label": label}
        for code, label in notice_service.NOTICE_CATEGORIES.items()
    ]


def _notices_get_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    notice = notice_service.get_notice(ctx.settings, p["notice_id"])
    if notice is None:
        raise HTTPException(status_code=404, detail="公告不存在")
    if notice.get("status") != "published" and not ctx.user.has_scope("notice"):
        raise HTTPException(status_code=404, detail="公告不存在")
    return notice


def _notices_create_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    payload = dict(p)
    for field in ("effective_at", "expires_at"):
        if payload.get(field) is not None:
            payload[field] = _validate_notice_time(payload[field], field)
    try:
        return notice_service.create_notice(ctx.settings, ctx.user.id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _notices_update_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    notice_id = p["notice_id"]
    updates = {key: value for key, value in p.items() if key != "notice_id"}
    for field in ("effective_at", "expires_at"):
        if updates.get(field) is not None:
            updates[field] = _validate_notice_time(updates[field], field)
    if not updates:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    try:
        notice = notice_service.update_notice(ctx.settings, notice_id, updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if notice is None:
        raise HTTPException(status_code=404, detail="公告不存在")
    return notice


def _notices_delete_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    ok = notice_service.delete_notice(ctx.settings, p["notice_id"])
    if not ok:
        raise HTTPException(status_code=404, detail="公告不存在")
    return {"deleted": True, "notice_id": p["notice_id"]}


register_action(
    name="notices.list",
    title="查看公告列表",
    description="查看校园公告；管理员或带 notice 业务域的 staff 可看到草稿。",
    module="notices",
    parameters=_schema(
        {
            "category": _s("分类过滤，留空全部", maxLength=32, default=""),
            "keyword": _s("标题/正文关键词", maxLength=100, default=""),
            "include_expired": _b("是否包含已过期公告", False),
            "limit": _i("返回条数，1-200", minimum=1, maximum=200, default=50),
        }
    ),
    handler=_notices_list_handler,
    preview=lambda user, p: "查看校园公告列表",
)
register_action(
    name="notices.banner",
    title="查看紧急公告横幅",
    description="查看顶部紧急公告横幅（最多 5 条）。",
    module="notices",
    parameters=_schema({"limit": _i("返回条数，1-5", minimum=1, maximum=5, default=3)}),
    handler=_notices_banner_handler,
    preview=lambda user, p: "查看紧急公告横幅",
)
register_action(
    name="notices.categories",
    title="查看公告分类",
    description="查看校园公告分类字典。",
    module="notices",
    parameters=_schema({}),
    handler=_notices_categories_handler,
    preview=lambda user, p: "查看公告分类字典",
)
register_action(
    name="notices.get",
    title="查看公告详情",
    description="查看指定公告详情（未发布公告仅管理员或 notice 业务域可见）。",
    module="notices",
    parameters=_schema({"notice_id": _i("公告 ID", minimum=1)}, ["notice_id"]),
    handler=_notices_get_handler,
    preview=lambda user, p: f"查看公告 #{p['notice_id']} 详情",
)
register_action(
    name="notices.create",
    title="发布校园公告",
    description="发布公告（需管理员或 notice 业务域）。",
    module="notices",
    parameters=_schema(
        {
            "title": _s("公告标题", minLength=1, maxLength=200),
            "content": _s("公告正文", minLength=1, maxLength=10000),
            "category": _s(
                "分类：water/power/network/teaching/life/other",
                enum=["water", "power", "network", "teaching", "life", "other"],
                default="other",
            ),
            "is_pinned": _b("是否置顶", False),
            "priority": _s("优先级：normal/urgent", enum=["normal", "urgent"], default="normal"),
            "status": _s("状态：draft/published", enum=["draft", "published"], default="published"),
            "effective_at": _NOTICE_DT,
            "expires_at": _NOTICE_DT,
        },
        ["title", "content"],
    ),
    handler=_notices_create_handler,
    check=_scope_check("notice", dev_bypass=True),
    preview=lambda user, p: f"发布校园公告「{p['title']}」",
)
register_action(
    name="notices.update",
    title="编辑校园公告",
    description="编辑公告或上下架（需管理员或 notice 业务域）。",
    module="notices",
    parameters=_schema(
        {
            "notice_id": _i("公告 ID", minimum=1),
            "title": _s("公告标题", minLength=1, maxLength=200),
            "content": _s("公告正文", minLength=1, maxLength=10000),
            "category": _s(
                "分类：water/power/network/teaching/life/other",
                enum=["water", "power", "network", "teaching", "life", "other"],
            ),
            "is_pinned": _optional_bool("是否置顶"),
            "priority": _s("优先级：normal/urgent", enum=["normal", "urgent"]),
            "status": _s("状态：draft/published", enum=["draft", "published"]),
            "effective_at": _NOTICE_DT_NULLABLE,
            "expires_at": _NOTICE_DT_NULLABLE,
        },
        ["notice_id"],
    ),
    handler=_notices_update_handler,
    check=_scope_check("notice", dev_bypass=True),
    preview=lambda user, p: f"编辑公告 #{p['notice_id']}",
)
register_action(
    name="notices.delete",
    title="删除校园公告",
    description="删除公告（需管理员或 notice 业务域）。",
    module="notices",
    parameters=_schema({"notice_id": _i("公告 ID", minimum=1)}, ["notice_id"]),
    handler=_notices_delete_handler,
    check=_scope_check("notice", dev_bypass=True),
    preview=lambda user, p: f"删除公告 #{p['notice_id']}",
)

# ---------------------------------------------------------------------------
# 知识库文档
# ---------------------------------------------------------------------------
def _documents_require_mysql(settings: Settings) -> None:
    if not settings.mysql_url:
        raise HTTPException(status_code=400, detail="未配置 MYSQL_URL，文档管理不可用")


def _documents_list_handler(ctx: ActionContext, p: dict[str, Any]) -> list[dict[str, Any]]:
    _documents_require_mysql(ctx.settings)
    from app.api.v1.documents import _list_documents_sync

    return _list_documents_sync(ctx.settings.mysql_url)


def _documents_get_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    _documents_require_mysql(ctx.settings)
    from app.api.v1.documents import _get_document_sync

    data = _get_document_sync(ctx.settings.mysql_url, p["document_id"])
    if data is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    # 不向代理暴露服务器文件路径
    data.pop("file_path", None)
    chunks = data.get("chunks") or []
    data["chunks"] = [
        chunk.model_dump() if hasattr(chunk, "model_dump") else dict(chunk) for chunk in chunks
    ]
    return data


async def _documents_delete_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    settings = ctx.settings
    _documents_require_mysql(settings)
    if settings.vector_mode != "qdrant":
        raise HTTPException(
            status_code=400,
            detail="当前为 mock 向量模式，无法删除；请设置 VECTOR_MODE=qdrant 并重启后端",
        )
    from app.api.v1.documents import _get_document_sync, _unlink_upload
    from app.core.executors import run_in_ingest_pool
    from app.services.ingestion import RulesIngestor

    data = _get_document_sync(settings.mysql_url, p["document_id"])
    if data is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    ingestor = RulesIngestor(settings, vector_store=ctx.services.vector)
    deleted = await run_in_ingest_pool(ingestor.delete_document, p["document_id"])
    if not deleted:
        raise HTTPException(status_code=404, detail="文档不存在")
    _unlink_upload(data.get("file_path"))
    if ctx.services is not None and hasattr(ctx.services.cache, "clear"):
        ctx.services.cache.clear()
    return {"deleted": True, "document_id": p["document_id"]}


register_action(
    name="documents.list",
    title="查看文档列表",
    description="查看知识库文档列表（需 MySQL）。",
    module="documents",
    parameters=_schema({}),
    handler=_documents_list_handler,
    preview=lambda user, p: "查看知识库文档列表",
)
register_action(
    name="documents.get",
    title="查看文档详情",
    description="查看指定文档详情与条款分块（不返回服务器文件路径）。",
    module="documents",
    parameters=_schema({"document_id": _i("文档 ID", minimum=1)}, ["document_id"]),
    handler=_documents_get_handler,
    preview=lambda user, p: f"查看文档 #{p['document_id']} 详情",
)
register_action(
    name="documents.delete",
    title="删除知识库文档",
    description="删除文档并清理向量/图谱（需管理员或 knowledge 业务域，且真实向量模式）。",
    module="documents",
    parameters=_schema({"document_id": _i("文档 ID", minimum=1)}, ["document_id"]),
    handler=_documents_delete_handler,
    check=_scope_check("knowledge", dev_bypass=True),
    preview=lambda user, p: f"删除知识库文档 #{p['document_id']}（同时清理向量与图谱）",
)

# ---------------------------------------------------------------------------
# 用户账号管理
# ---------------------------------------------------------------------------
def _map_user_admin_error(exc: user_service.UserAdminError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


def _admin_users_list_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        return user_service.list_users(
            ctx.settings,
            keyword=p.get("keyword") or "",
            role=p.get("role") or "",
            status=p.get("status"),
            limit=p.get("limit", 20),
            offset=p.get("offset", 0),
        )
    except user_service.UserAdminError as exc:
        raise _map_user_admin_error(exc) from exc


def _admin_users_create_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        return user_service.create_user(
            ctx.settings,
            username=p["username"],
            password=p["password"],
            nickname=p.get("nickname") or "",
            role=p.get("role") or "student",
            staff_scope=p.get("staff_scope") or "",
            education_level=p.get("education_level"),
            college=p.get("college"),
            grade=p.get("grade"),
        )
    except user_service.UserAdminError as exc:
        raise _map_user_admin_error(exc) from exc


def _admin_users_update_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        return user_service.update_user(
            ctx.settings,
            actor_id=ctx.user.id,
            user_id=p["user_id"],
            nickname=p.get("nickname"),
            role=p.get("role"),
            staff_scope=p.get("staff_scope"),
            status=p.get("status"),
            education_level=p.get("education_level"),
            college=p.get("college"),
            grade=p.get("grade"),
        )
    except user_service.UserAdminError as exc:
        raise _map_user_admin_error(exc) from exc


def _admin_users_reset_password_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        return user_service.reset_password(
            ctx.settings,
            actor_id=ctx.user.id,
            user_id=p["user_id"],
            new_password=p["new_password"],
        )
    except user_service.UserAdminError as exc:
        raise _map_user_admin_error(exc) from exc


_ADMIN_USER_CHECK = _admin_check(dev_bypass=True)

register_action(
    name="admin_users.list",
    title="查看用户列表",
    description="分页查看用户账号（仅管理员）。",
    module="admin_users",
    parameters=_schema(
        {
            "keyword": _s("用户名/昵称关键词", maxLength=100, default=""),
            "role": _s("角色过滤：student/staff/admin", enum=["", "student", "staff", "admin"], default=""),
            "status": {"type": "integer", "description": "状态过滤：1 启用 / 0 禁用", "enum": [0, 1]},
            "limit": _i("每页条数，1-100", minimum=1, maximum=100, default=20),
            "offset": _page_offset(),
        }
    ),
    handler=_admin_users_list_handler,
    check=_ADMIN_USER_CHECK,
    preview=lambda user, p: "查看用户账号列表",
)
register_action(
    name="admin_users.create",
    title="新建用户账号",
    description="新建学生/业务处理人/管理员账号（仅管理员；staff 必须至少分配一个业务域）。",
    module="admin_users",
    parameters=_schema(
        {
            "username": _s(
                "用户名，3-20 位字母/数字/下划线", minLength=3, maxLength=20, pattern=r"^[A-Za-z0-9_]{3,20}$"
            ),
            "password": _s("初始密码（至少 8 位且含两类字符）", minLength=8, maxLength=128),
            "nickname": _s("昵称，留空同用户名", maxLength=50, default=""),
            "role": _s("角色：student/staff/admin", enum=["student", "staff", "admin"], default="student"),
            "staff_scope": _s(
                "业务域，逗号分隔（仅 staff）：repair/ticket/reservation/lostfound/notice/knowledge",
                maxLength=128,
                default="",
            ),
            "education_level": _s(
                "学历：unset/undergraduate/junior/general",
                enum=["unset", "undergraduate", "junior", "general"],
            ),
            "college": _s("学院", maxLength=64),
            "grade": _s("年级", maxLength=16),
        },
        ["username", "password"],
    ),
    handler=_admin_users_create_handler,
    check=_ADMIN_USER_CHECK,
    preview=lambda user, p: f"新建账号 {p['username']}（角色：{p.get('role', 'student')}）",
)
register_action(
    name="admin_users.update",
    title="修改用户资料",
    description="修改昵称/角色/业务域/状态/身份画像（仅管理员）。",
    module="admin_users",
    parameters=_schema(
        {
            "user_id": _i("目标用户 ID", minimum=1),
            "nickname": _s("昵称", maxLength=50),
            "role": _s("角色：student/staff/admin", enum=["student", "staff", "admin"]),
            "staff_scope": _s("业务域，逗号分隔（仅 staff）", maxLength=128),
            "status": {"type": "integer", "description": "状态：1 启用 / 0 禁用", "enum": [0, 1]},
            "education_level": _s(
                "学历：unset/undergraduate/junior/general",
                enum=["unset", "undergraduate", "junior", "general"],
            ),
            "college": _s("学院", maxLength=64),
            "grade": _s("年级", maxLength=16),
        },
        ["user_id"],
    ),
    handler=_admin_users_update_handler,
    check=_ADMIN_USER_CHECK,
    preview=lambda user, p: f"修改用户 #{p['user_id']} 的资料/角色/状态",
)
register_action(
    name="admin_users.reset_password",
    title="重置用户密码",
    description="管理员重置指定用户密码，该用户所有登录凭证立即失效。",
    module="admin_users",
    parameters=_schema(
        {
            "user_id": _i("目标用户 ID", minimum=1),
            "new_password": _s("新密码（至少 8 位且含两类字符）", minLength=8, maxLength=128),
        },
        ["user_id", "new_password"],
    ),
    handler=_admin_users_reset_password_handler,
    check=_ADMIN_USER_CHECK,
    preview=lambda user, p: f"重置用户 #{p['user_id']} 的密码（该用户将立即掉线）",
)

# ---------------------------------------------------------------------------
# 运营看板 / 反馈工作台
# ---------------------------------------------------------------------------
def _analytics_overview_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        return analytics_service.overview(ctx.settings, days=p.get("days", 7))
    except analytics_service.AnalyticsError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _feedback_error(exc: fb_service.FeedbackRuleError) -> HTTPException:
    code = 503 if "MySQL" in str(exc) else 400
    return HTTPException(status_code=code, detail=str(exc))


def _fb_list_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        items, total = fb_service.list_feedback(
            ctx.settings,
            rating=p.get("rating", 0),
            status=p.get("status") or "",
            keyword=p.get("keyword") or "",
            limit=p.get("limit", 50),
            offset=p.get("offset", 0),
        )
    except fb_service.FeedbackRuleError as exc:
        raise _feedback_error(exc) from exc
    return {"items": items, "total": total}


def _fb_transition_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        result = fb_service.transition_feedback(
            ctx.settings,
            p["feedback_id"],
            ctx.user.id,
            action=p["action"],
            attribution=p.get("attribution") or "",
            remark=p.get("remark") or "",
        )
    except fb_service.FeedbackRuleError as exc:
        raise _feedback_error(exc) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="反馈不存在")
    return result


def _unmatched_list_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        items, total = fb_service.list_unmatched(
            ctx.settings,
            days=p.get("days", 30),
            status=p.get("status") or "",
            keyword=p.get("keyword") or "",
            limit=p.get("limit", 50),
            offset=p.get("offset", 0),
        )
    except fb_service.FeedbackRuleError as exc:
        raise _feedback_error(exc) from exc
    return {"items": items, "total": total}


def _unmatched_mark_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        return fb_service.mark_unmatched(
            ctx.settings,
            digest=p["query_hash"],
            query_text=p.get("query_text") or "",
            status=p["status"],
            remark=p.get("remark") or "",
            actor_id=ctx.user.id,
        )
    except fb_service.FeedbackRuleError as exc:
        raise _feedback_error(exc) from exc


_STRICT_ADMIN_CHECK = _admin_check(dev_bypass=False)

register_action(
    name="admin_analytics.overview",
    title="查看运营看板",
    description="查看运营看板总览数据（仅管理员，需 MySQL）。",
    module="admin_analytics",
    parameters=_schema({"days": _i("统计窗口（天），1-90", minimum=1, maximum=90, default=7)}),
    handler=_analytics_overview_handler,
    check=_STRICT_ADMIN_CHECK,
    preview=lambda user, p: f"查看最近 {p.get('days', 7)} 天运营看板",
)
register_action(
    name="admin_feedback.list",
    title="查看反馈列表",
    description="查看反馈与归因状态（仅管理员，需 MySQL）。",
    module="admin_feedback",
    parameters=_schema(
        {
            "rating": _i("1=点赞 -1=点踩 0=全部", enum=[-1, 0, 1], default=0),
            "status": _s(
                "状态：pending/attributed/resolved/verified",
                enum=["", "pending", "attributed", "resolved", "verified"],
                default="",
            ),
            "keyword": _s("关键词", maxLength=100, default=""),
            "limit": _page_limit(),
            "offset": _page_offset(),
        }
    ),
    handler=_fb_list_handler,
    check=_STRICT_ADMIN_CHECK,
    preview=lambda user, p: "查看反馈列表",
)
register_action(
    name="admin_feedback.transition",
    title="流转反馈状态",
    description="反馈流转：归因/已补语料/已复核（仅管理员）。",
    module="admin_feedback",
    parameters=_schema(
        {
            "feedback_id": _i("反馈 ID", minimum=1),
            "action": _s("操作：attribute/resolve/verify", enum=["attribute", "resolve", "verify"]),
            "attribution": _s("归因类别（attribute 时必填）", maxLength=100, default=""),
            "remark": _s("处理备注", maxLength=4000, default=""),
        },
        ["feedback_id", "action"],
    ),
    handler=_fb_transition_handler,
    check=_STRICT_ADMIN_CHECK,
    preview=lambda user, p: f"对反馈 #{p['feedback_id']} 执行 {p['action']}",
)
register_action(
    name="admin_unmatched.list",
    title="查看未命中问题",
    description="查看未命中问题聚合（仅管理员，需 MySQL）。",
    module="admin_feedback",
    parameters=_schema(
        {
            "days": _i("统计天数，1-365", minimum=1, maximum=365, default=30),
            "status": _s(
                "状态：pending/ignored/resolved",
                enum=["", "pending", "ignored", "resolved"],
                default="",
            ),
            "keyword": _s("关键词", maxLength=100, default=""),
            "limit": _page_limit(),
            "offset": _page_offset(),
        }
    ),
    handler=_unmatched_list_handler,
    check=_STRICT_ADMIN_CHECK,
    preview=lambda user, p: "查看未命中问题聚合",
)
register_action(
    name="admin_unmatched.mark",
    title="标记未命中问题",
    description="将未命中问题标记为已忽略/已补语料/待处理（仅管理员）。",
    module="admin_feedback",
    parameters=_schema(
        {
            "query_hash": _s("问题哈希（40 位）", minLength=40, maxLength=40),
            "query_text": _s("问题原文", maxLength=2000, default=""),
            "status": _s("状态：pending/ignored/resolved", enum=["pending", "ignored", "resolved"]),
            "remark": _s("备注", maxLength=4000, default=""),
        },
        ["query_hash", "status"],
    ),
    handler=_unmatched_mark_handler,
    check=_STRICT_ADMIN_CHECK,
    preview=lambda user, p: f"标记未命中问题 {p['query_hash'][:8]}… 为 {p['status']}",
)

# ---------------------------------------------------------------------------
# 会话历史 / 消息反馈 / 智能问答
# ---------------------------------------------------------------------------
async def _conversations_list_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    limit = max(1, min(int(p.get("limit", 10)), 50))
    offset = max(0, int(p.get("offset", 0)))
    keyword = (p.get("keyword") or "").strip()[:50]
    items, total = await ctx.services.persistence.list_conversations(
        ctx.user.id, limit=limit, offset=offset, keyword=keyword
    )
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(items) < total,
    }


async def _conversations_get_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    data = await ctx.services.persistence.get_conversation(p["conversation_id"], ctx.user.id)
    if data is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return data


async def _message_feedback_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    data = await ctx.services.persistence.add_feedback(
        p["message_id"], ctx.user.id, p["rating"], p.get("comment") or ""
    )
    if data is None:
        raise HTTPException(status_code=404, detail="消息不存在")
    return data


async def _chat_ask_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    import uuid

    from app.agents.graph import build_graph
    from app.agents.runtime import WorkflowEngine, WorkflowError
    from app.agents.state import AgentState
    from app.services.llm import LLMError

    settings = ctx.settings
    limiter = ctx.limiter
    rate_key = f"u:{ctx.user.id}"
    acquired = False
    if limiter is not None and settings.rate_limit_enabled:
        allowed, _ = limiter.hit_daily(rate_key)
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail=f"今日问答次数已达上限（{settings.rate_limit_per_day} 次），请明天再试",
            )
        if not limiter.acquire(rate_key):
            raise HTTPException(
                status_code=429,
                detail="已有问答正在进行，请等上一条回答结束后再提问",
                headers={"Retry-After": "1"},
            )
        acquired = True

    nodes, entry = build_graph(settings)
    engine = WorkflowEngine(nodes, entry, ctx.services, settings)
    state = AgentState(
        query=p["query"],
        conversation_id=p.get("conversation_id"),
        user_id=ctx.user.id,
        run_id=uuid.uuid4().hex[:12],
        user_education=ctx.user.education_level or "unset",
    )
    try:
        try:
            final = await engine.run(state)
        except Exception as exc:  # noqa: BLE001
            # 与 /chat 一致：失败也要留一条降级记录，避免会话历史丢失
            try:
                failed_state = getattr(engine, "state", None) or state
                if not failed_state.conversation_id:
                    from app.api.v1.chat import FALLBACK_ERROR_ANSWER

                    snapshot = failed_state.model_copy(
                        update={
                            "answer": FALLBACK_ERROR_ANSWER,
                            "degraded": True,
                            "grounding_status": "skipped",
                            "sources": [],
                        }
                    )
                    await ctx.services.persistence.save_qa(snapshot)
            except Exception:  # noqa: BLE001
                logger.exception("Agent chat.ask 失败落库失败 user_id=%s", ctx.user.id)
            if isinstance(exc, (LLMError, WorkflowError)):
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            raise
    finally:
        if acquired:
            limiter.release(rate_key)
    return {
        "query": final.query,
        "answer": final.answer,
        "sources": [source.model_dump() for source in final.sources],
        "refused": final.refused,
        "degraded": final.degraded,
        "cached": final.cached,
        "grounding_status": final.grounding_status,
        "conversation_id": final.conversation_id,
        "message_id": final.message_id,
        "runtime": engine.runtime_info(final),
    }


register_action(
    name="conversations.list",
    title="查看会话列表",
    description="查看本人会话历史（支持标题关键词与分页）。",
    module="conversations",
    parameters=_schema(
        {
            "keyword": _s("标题关键词", maxLength=50, default=""),
            "limit": _i("每页条数，1-50", minimum=1, maximum=50, default=10),
            "offset": _i("分页偏移", minimum=0, default=0),
        }
    ),
    handler=_conversations_list_handler,
    preview=lambda user, p: "查看我的会话历史",
)
register_action(
    name="conversations.get",
    title="查看会话详情",
    description="查看指定会话完整消息与来源引用（仅本人）。",
    module="conversations",
    parameters=_schema({"conversation_id": _i("会话 ID", minimum=1)}, ["conversation_id"]),
    handler=_conversations_get_handler,
    preview=lambda user, p: f"查看会话 #{p['conversation_id']} 详情",
)
register_action(
    name="messages.feedback",
    title="提交回答反馈",
    description="对指定回答点赞/点踩（仅本人消息）。",
    module="conversations",
    parameters=_schema(
        {
            "message_id": _i("消息 ID", minimum=1),
            "rating": _i("评分：1=点赞 -1=点踩", enum=[-1, 1]),
            "comment": _s("反馈说明（可选）", maxLength=500, default=""),
        },
        ["message_id", "rating"],
    ),
    handler=_message_feedback_handler,
    preview=lambda user, p: f"对消息 #{p['message_id']} 提交{'点赞' if p['rating'] == 1 else '点踩'}反馈",
)
register_action(
    name="chat.ask",
    title="向知识库提问",
    description="通过多智能体图引擎回答校纪校规/校园服务问题（会写入会话历史）。",
    module="chat",
    parameters=_schema(
        {
            "query": _s("提问内容", minLength=1, maxLength=500),
            "conversation_id": _i("继续已有会话的会话 ID（可选）", minimum=1),
        },
        ["query"],
    ),
    handler=_chat_ask_handler,
    preview=lambda user, p: f"向知识库提问：{p['query'][:40]}",
)

# ---------------------------------------------------------------------------
# 本人身份画像
# ---------------------------------------------------------------------------
def _profile_update_handler(ctx: ActionContext, p: dict[str, Any]) -> dict[str, Any]:
    try:
        return profile_service.update_profile(
            ctx.settings,
            ctx.user.id,
            education_level=p.get("education_level"),
            college=p.get("college"),
            grade=p.get("grade"),
        )
    except profile_service.ProfileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


register_action(
    name="profile.update",
    title="更新本人身份画像",
    description="补全/修改本人学历、学院与年级（画像随下次登录签发的 token 生效）。",
    module="profile",
    parameters=_schema(
        {
            "education_level": _s(
                "学历：unset/undergraduate/junior/general",
                enum=["unset", "undergraduate", "junior", "general"],
            ),
            "college": _s("学院（空串清空）", maxLength=64),
            "grade": _s("年级（空串清空）", maxLength=16),
        }
    ),
    handler=_profile_update_handler,
    preview=lambda user, p: "更新本人身份画像（学历/学院/年级）",
)
