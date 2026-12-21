"""Agent 标准化动作层：统一能力注册 + 强制二次确认编排。

设计目标：
1. **标准化**：所有用户可操作能力都注册为 `AgentAction`（名称、中文标题、描述、
   参数 JSON Schema、权限校验、预览文案、执行函数），Agent 通过统一 REST 接口
   发现与调用，不再为每个模块单独写代理适配；
2. **原子性**：`invoke` 永远只创建待确认请求，不直接执行任何业务写入；真正执行
   必须经过 `confirmation_store.claim()` 原子领取执行权，重复/并发确认只执行一次；
3. **解耦**：确认状态机在 `confirmations.py`，本模块只做动作编排；业务处理器在
   `agent_catalog.py`，只依赖既有 service，不感知确认细节。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable

from fastapi import HTTPException

from app.core.config import Settings
from app.services.auth import AuthUser
from app.services.confirmations import (
    ConfirmationError,
    ConfirmationRecord,
    confirmation_store,
)

logger = logging.getLogger("app.agent_actions")

ACTION_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")


class ActionError(ValueError):
    """动作参数/权限/状态不满足（带 HTTP 状态码）。"""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.message = message


@dataclass(frozen=True)
class ActionContext:
    """动作执行上下文：只提供当前用户、配置、外部服务容器与限流器。"""

    user: AuthUser
    settings: Settings
    services: Any = None
    limiter: Any = None


ActionHandler = Callable[[ActionContext, dict[str, Any]], Any]
ActionCheck = Callable[[AuthUser, Settings], None]
ActionPreview = Callable[[AuthUser, dict[str, Any]], str]


@dataclass(frozen=True)
class AgentAction:
    name: str
    title: str
    description: str
    module: str
    parameters: dict[str, Any]
    handler: ActionHandler
    check: ActionCheck | None = None
    preview: ActionPreview | None = None
    # 硬约定：所有 Agent 触发的动作都必须经过用户确认，注册时不允许设 False
    requires_confirmation: bool = True


# 全局动作注册表（进程内只读；重复注册视为开发期错误）
ACTIONS: dict[str, AgentAction] = {}


def register_action(
    *,
    name: str,
    title: str,
    description: str,
    module: str,
    parameters: dict[str, Any] | None = None,
    handler: ActionHandler,
    check: ActionCheck | None = None,
    preview: ActionPreview | None = None,
) -> AgentAction:
    """注册一个可供 Agent 调用的标准化动作。"""
    if not ACTION_NAME_PATTERN.match(name):
        raise ValueError(f"动作名称不合法：{name}（应形如 module.action）")
    if name in ACTIONS:
        raise ValueError(f"动作重复注册：{name}")
    action = AgentAction(
        name=name,
        title=title,
        description=description,
        module=module,
        parameters=dict(parameters or {"type": "object", "properties": {}}),
        handler=handler,
        check=check,
        preview=preview,
        requires_confirmation=True,
    )
    ACTIONS[name] = action
    return action


# ---------------------------------------------------------------------------
# 参数校验（JSON Schema 轻量实现，够用且不引入第三方依赖）
# ---------------------------------------------------------------------------
_TYPE_CHECKS: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


def _validate_value(name: str, value: Any, spec: dict[str, Any]) -> Any:
    type_name = spec.get("type")
    if type_name:
        if type_name == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ActionError(400, f"参数 {name} 必须是整数")
        elif type_name == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ActionError(400, f"参数 {name} 必须是数字")
        elif type_name == "boolean":
            if not isinstance(value, bool):
                raise ActionError(400, f"参数 {name} 必须是布尔值")
        else:
            expected = _TYPE_CHECKS.get(type_name)
            if expected and not isinstance(value, expected):
                raise ActionError(400, f"参数 {name} 类型错误，应为 {type_name}")
    if "enum" in spec and value not in spec["enum"]:
        raise ActionError(400, f"参数 {name} 只能是 {spec['enum']} 之一")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in spec and value < spec["minimum"]:
            raise ActionError(400, f"参数 {name} 不能小于 {spec['minimum']}")
        if "maximum" in spec and value > spec["maximum"]:
            raise ActionError(400, f"参数 {name} 不能大于 {spec['maximum']}")
    if isinstance(value, str):
        if "minLength" in spec and len(value) < spec["minLength"]:
            raise ActionError(400, f"参数 {name} 长度不能少于 {spec['minLength']}")
        if "maxLength" in spec and len(value) > spec["maxLength"]:
            raise ActionError(400, f"参数 {name} 长度不能超过 {spec['maxLength']}")
        if "pattern" in spec and not re.match(spec["pattern"], value):
            raise ActionError(400, f"参数 {name} 格式不正确")
    if isinstance(value, list) and isinstance(spec.get("items"), dict):
        return [
            _validate_value(f"{name}[{index}]", item, spec["items"])
            for index, item in enumerate(value)
        ]
    if isinstance(value, dict) and spec.get("properties"):
        return validate_action_params(spec, value)
    return value


def validate_action_params(schema: dict[str, Any], raw_params: Any) -> dict[str, Any]:
    """校验并清洗参数（补齐默认值）；不通过抛 ActionError(400)。"""
    params = {} if raw_params is None else raw_params
    if not isinstance(params, dict):
        raise ActionError(400, "params 必须是对象")
    properties: dict[str, Any] = schema.get("properties") or {}
    required: list[str] = list(schema.get("required") or [])
    if schema.get("additionalProperties") is False:
        extra = sorted(key for key in params if key not in properties)
        if extra:
            raise ActionError(400, f"不支持的参数：{', '.join(extra)}")
    for key in required:
        if key not in params or params[key] is None:
            raise ActionError(400, f"缺少必填参数：{key}")
    cleaned: dict[str, Any] = {}
    for key, spec in properties.items():
        if key in params and params[key] is None:
            if spec.get("nullable"):
                # 显式 null：保留下来供处理器清空可空字段（如公告有效期）
                cleaned[key] = None
            elif "default" in spec:
                cleaned[key] = _validate_value(key, spec["default"], spec)
            continue
        if key in params:
            value = params[key]
        elif "default" in spec:
            value = spec["default"]
        else:
            continue
        cleaned[key] = _validate_value(key, value, spec)
    return cleaned


# ---------------------------------------------------------------------------
# 对外编排
# ---------------------------------------------------------------------------
def _action_summary(action: AgentAction) -> dict[str, Any]:
    return {
        "name": action.name,
        "title": action.title,
        "description": action.description,
        "module": action.module,
        "parameters": action.parameters,
        "requires_confirmation": True,
    }


def _check_allowed(action: AgentAction, user: AuthUser, settings: Settings) -> None:
    if action.check is None:
        return
    try:
        action.check(user, settings)
    except ActionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except HTTPException:
        raise


def _error_detail_message(detail: Any) -> str:
    """把 HTTPException.detail（可能是 dict）统一成可读字符串。"""
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("detail") or detail)
    return str(detail)


def list_actions(user: AuthUser, settings: Settings) -> list[dict[str, Any]]:
    """列出全部动作；`allowed` 表示当前用户是否有权发起。"""
    items: list[dict[str, Any]] = []
    for action in ACTIONS.values():
        allowed = True
        if action.check is not None:
            try:
                action.check(user, settings)
            except (HTTPException, ActionError):
                allowed = False
        items.append({**_action_summary(action), "allowed": allowed})
    items.sort(key=lambda item: (item["module"], item["name"]))
    return items


def invoke_action(
    settings: Settings,
    services: Any,
    user: AuthUser,
    action_name: str,
    raw_params: Any,
) -> dict[str, Any]:
    """发起动作：校验权限与参数后只生成待确认请求，绝不直接执行业务处理器。"""
    action = ACTIONS.get(action_name)
    if action is None:
        raise HTTPException(status_code=404, detail=f"未知动作：{action_name}")
    _check_allowed(action, user, settings)
    try:
        params = validate_action_params(action.parameters, raw_params)
    except ActionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    if action.preview is not None:
        summary = action.preview(user, params)
    else:
        summary = f"执行「{action.title}」"
    try:
        record = confirmation_store.create(
            user_id=user.id,
            action=action.name,
            title=action.title,
            summary=summary,
            params=params,
        )
    except ConfirmationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return record.to_dict()


async def confirm_action(
    settings: Settings,
    services: Any,
    user: AuthUser,
    confirmation_id: str,
    *,
    limiter: Any = None,
) -> dict[str, Any]:
    """用户确认后执行：原子领取执行权 → 复核权限 → 执行处理器 → 记录结果。

    同步处理器统一放到线程池执行（asyncio.to_thread），避免 MySQL/密码哈希等
    阻塞事件循环；协程处理器直接 await。
    """
    try:
        record: ConfirmationRecord = confirmation_store.claim(confirmation_id, user.id)
    except ConfirmationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    action = ACTIONS.get(record.action)
    if action is None:
        confirmation_store.finish(record.id, error="动作已下线")
        raise HTTPException(status_code=404, detail=f"未知动作：{record.action}")

    try:
        # 确认时复核权限：发起后角色/业务域被改，旧动作也不能继续执行
        _check_allowed(action, user, settings)
    except HTTPException as exc:
        confirmation_store.finish(record.id, error=_error_detail_message(exc.detail))
        raise

    try:
        ctx = ActionContext(user=user, settings=settings, services=services, limiter=limiter)
        if inspect.iscoroutinefunction(action.handler):
            result = await action.handler(ctx, record.params)
        else:
            result = await asyncio.to_thread(action.handler, ctx, record.params)
            if inspect.isawaitable(result):
                result = await result
    except HTTPException as exc:
        confirmation_store.finish(record.id, error=_error_detail_message(exc.detail))
        raise
    except ActionError as exc:
        confirmation_store.finish(record.id, error=exc.message)
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except ConfirmationError as exc:
        confirmation_store.finish(record.id, error=exc.message)
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception as exc:  # noqa: BLE001 —— 未预期异常只进日志，不向客户端泄露堆栈
        logger.exception("Agent 动作执行失败 action=%s user=%s", record.action, user.id)
        confirmation_store.finish(record.id, error=f"服务内部错误：{type(exc).__name__}")
        raise HTTPException(status_code=500, detail="动作执行失败，请稍后重试") from exc
    except BaseException as exc:  # 取消/中断也必须回收 executing 状态，避免记录永久卡死
        try:
            confirmation_store.finish(record.id, error=f"执行被中断：{type(exc).__name__}")
        except ConfirmationError:
            pass
        raise

    final = confirmation_store.finish(record.id, result=result)
    return final.to_dict()


def cancel_action(user: AuthUser, confirmation_id: str) -> dict[str, Any]:
    try:
        record = confirmation_store.cancel(confirmation_id, user.id)
    except ConfirmationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return record.to_dict()


def get_confirmation(user: AuthUser, confirmation_id: str) -> dict[str, Any]:
    try:
        record = confirmation_store.get_for_user(confirmation_id, user.id)
    except ConfirmationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return record.to_dict()


# 注册内置动作（放在末尾避免循环导入；模块只导入一次，注册不会重复）
from app.services import agent_catalog  # noqa: E402,F401
