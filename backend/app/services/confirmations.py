"""通用用户确认模块（原子组件，与业务逻辑完全解耦）。

职责只有一件事：管理"敏感/代理操作必须先经用户确认"的请求生命周期。
任何功能模块（Agent 动作、批量任务、后台脚本）都可以复用同一套状态机，
避免各处重复实现二次确认、防重复提交、过期与并发竞争。

状态机：
    pending ──claim(确认)──▶ executing ──▶ executed / failed
    pending ──cancel──────▶ cancelled
    pending ──超时────────▶ expired

原子性保证：
- `claim()` 在同一把锁内完成 "校验归属 + 校验状态 + 校验过期 + pending→executing"，
  并发确认同一请求时只有一个线程能领取到执行权；
- 确认/取消请求按 user_id 归属校验，跨用户一律按不存在处理（不暴露存在性）。
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

DEFAULT_TTL_SECONDS = 300
DEFAULT_MAX_RECORDS = 2000

# 确认响应中需要脱敏的参数键（密码/令牌等绝不回传给调用方）
_SENSITIVE_KEY_RE = re.compile(r"(password|passwd|token|secret|credential)", re.IGNORECASE)


def _mask_params(params: dict[str, Any]) -> dict[str, Any]:
    masked: dict[str, Any] = {}
    for key, value in params.items():
        if _SENSITIVE_KEY_RE.search(str(key)):
            masked[key] = "***"
        elif isinstance(value, dict):
            masked[key] = _mask_params(value)
        else:
            masked[key] = value
    return masked


class ConfirmationError(ValueError):
    """确认请求状态不满足（带 HTTP 状态码，供接口层直接映射）。"""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.message = message


def _fmt(value: float | None) -> str | None:
    if value is None:
        return None
    return datetime.fromtimestamp(float(value)).strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class ConfirmationRecord:
    id: str
    user_id: int
    action: str
    title: str
    summary: str
    params: dict[str, Any] = field(default_factory=dict)
    status: str = "pending"  # pending / executing / executed / failed / cancelled / expired
    created_at: float = 0.0
    expires_at: float = 0.0
    confirmed_at: float | None = None
    completed_at: float | None = None
    result: Any = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "confirmation_id": self.id,
            "action": self.action,
            "title": self.title,
            "summary": self.summary,
            "params": _mask_params(self.params),
            "status": self.status,
            "requires_confirmation": True,
            "created_at": _fmt(self.created_at),
            "expires_at": _fmt(self.expires_at),
            "confirmed_at": _fmt(self.confirmed_at),
            "completed_at": _fmt(self.completed_at),
            "result": self.result,
            "error": self.error,
        }

    def copy(self) -> "ConfirmationRecord":
        return ConfirmationRecord(
            id=self.id,
            user_id=self.user_id,
            action=self.action,
            title=self.title,
            summary=self.summary,
            params=dict(self.params),
            status=self.status,
            created_at=self.created_at,
            expires_at=self.expires_at,
            confirmed_at=self.confirmed_at,
            completed_at=self.completed_at,
            result=self.result,
            error=self.error,
        )


class ConfirmationStore:
    """线程安全的进程内确认请求存储（TTL + 容量上限）。"""

    def __init__(
        self,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        max_records: int = DEFAULT_MAX_RECORDS,
    ) -> None:
        self._ttl = max(1, int(ttl_seconds))
        self._max_records = max(1, int(max_records))
        self._records: dict[str, ConfirmationRecord] = {}
        self._lock = threading.Lock()

    # ---------------- 内部工具（调用方必须持有锁） ----------------
    def _mark_expired_if_needed_locked(self, record: ConfirmationRecord, now_ts: float) -> None:
        if record.status == "pending" and record.expires_at <= now_ts:
            record.status = "expired"
            record.completed_at = now_ts

    def _purge_locked(self, now_ts: float) -> None:
        # 1) 过期但仍处于 pending 的记录先转 expired：否则既不回收也无法在容量淘汰时清理
        for record in self._records.values():
            if record.status == "pending" and record.expires_at <= now_ts:
                record.status = "expired"
                record.completed_at = now_ts
        # 2) 终态记录保留一段时间便于客户端查询结果，过期后清理避免内存无限增长
        retention = max(self._ttl * 4, 3600)
        stale = [
            rid
            for rid, record in self._records.items()
            if record.status in ("executed", "failed", "cancelled", "expired")
            and (record.completed_at or record.created_at) + retention < now_ts
        ]
        for rid in stale:
            self._records.pop(rid, None)

    def _trim_for_capacity_locked(self) -> None:
        """容量满时优先淘汰最旧的终态记录；全是待确认则拒绝新增。"""
        if len(self._records) < self._max_records:
            return
        terminal = sorted(
            (
                record
                for record in self._records.values()
                if record.status in ("executed", "failed", "cancelled", "expired")
            ),
            key=lambda record: record.created_at,
        )
        for record in terminal:
            if len(self._records) < self._max_records:
                break
            self._records.pop(record.id, None)
        if len(self._records) >= self._max_records:
            raise ConfirmationError(429, "待确认的操作过多，请先处理后再试")

    # ---------------- 对外接口 ----------------
    def create(
        self,
        *,
        user_id: int,
        action: str,
        title: str,
        summary: str,
        params: dict[str, Any] | None = None,
        now: float | None = None,
    ) -> ConfirmationRecord:
        now_ts = time.time() if now is None else float(now)
        record = ConfirmationRecord(
            id=secrets.token_urlsafe(16),
            user_id=int(user_id),
            action=str(action),
            title=str(title),
            summary=str(summary),
            params=dict(params or {}),
            status="pending",
            created_at=now_ts,
            expires_at=now_ts + self._ttl,
        )
        with self._lock:
            self._purge_locked(now_ts)
            self._trim_for_capacity_locked()
            self._records[record.id] = record
            return record.copy()

    def get(self, confirmation_id: str, *, now: float | None = None) -> ConfirmationRecord | None:
        now_ts = time.time() if now is None else float(now)
        with self._lock:
            self._purge_locked(now_ts)
            record = self._records.get(str(confirmation_id or ""))
            if record is None:
                return None
            self._mark_expired_if_needed_locked(record, now_ts)
            return record.copy()

    def get_for_user(
        self, confirmation_id: str, user_id: int, *, now: float | None = None
    ) -> ConfirmationRecord:
        record = self.get(confirmation_id, now=now)
        if record is None or int(record.user_id) != int(user_id):
            raise ConfirmationError(404, "确认请求不存在")
        return record

    def claim(
        self, confirmation_id: str, user_id: int, *, now: float | None = None
    ) -> ConfirmationRecord:
        """原子领取执行权：pending → executing。并发下只有一个调用者成功。"""
        now_ts = time.time() if now is None else float(now)
        key = str(confirmation_id or "")
        with self._lock:
            self._purge_locked(now_ts)
            record = self._records.get(key)
            if record is None or int(record.user_id) != int(user_id):
                raise ConfirmationError(404, "确认请求不存在")
            self._mark_expired_if_needed_locked(record, now_ts)
            if record.status == "pending":
                record.status = "executing"
                record.confirmed_at = now_ts
                return record.copy()
            if record.status == "expired":
                raise ConfirmationError(410, "确认请求已过期，请重新发起")
            if record.status == "cancelled":
                raise ConfirmationError(409, "该操作已取消，不可再确认")
            if record.status == "executing":
                raise ConfirmationError(409, "该确认请求正在执行中，请勿重复提交")
            raise ConfirmationError(409, "该确认请求已处理，不可重复执行")

    def finish(
        self,
        confirmation_id: str,
        *,
        result: Any = None,
        error: str | None = None,
        now: float | None = None,
    ) -> ConfirmationRecord:
        now_ts = time.time() if now is None else float(now)
        with self._lock:
            record = self._records.get(str(confirmation_id or ""))
            if record is None:
                raise ConfirmationError(404, "确认请求不存在")
            if record.status != "executing":
                raise ConfirmationError(409, "确认请求当前不处于执行中状态")
            record.status = "failed" if error else "executed"
            record.result = None if error else result
            record.error = error
            record.completed_at = now_ts
            return record.copy()

    def cancel(
        self, confirmation_id: str, user_id: int, *, now: float | None = None
    ) -> ConfirmationRecord:
        now_ts = time.time() if now is None else float(now)
        key = str(confirmation_id or "")
        with self._lock:
            self._purge_locked(now_ts)
            record = self._records.get(key)
            if record is None or int(record.user_id) != int(user_id):
                raise ConfirmationError(404, "确认请求不存在")
            self._mark_expired_if_needed_locked(record, now_ts)
            if record.status == "pending":
                record.status = "cancelled"
                record.completed_at = now_ts
                return record.copy()
            if record.status == "expired":
                raise ConfirmationError(410, "确认请求已过期")
            raise ConfirmationError(409, "该确认请求已处理，无法取消")

    def clear(self) -> None:
        """清空全部记录（测试隔离用）。"""
        with self._lock:
            self._records.clear()

    def count(self, status: str | None = None) -> int:
        with self._lock:
            if status is None:
                return len(self._records)
            return sum(1 for item in self._records.values() if item.status == status)


# 全局默认实例：所有模块无差别复用同一套确认能力
confirmation_store = ConfirmationStore()
