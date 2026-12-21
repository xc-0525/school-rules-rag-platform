"""登录鉴权。

P0-1 / P0-2 改造要点：

1. **默认安全**：`Settings.auth_required` 默认 True；只有显式 `DEV_MODE=1` 才放匿名。
2. **匿名不再冒充管理员**：匿名请求使用独立的 `anonymous` 账号（MySQL 模式下自动
   seed 到 users 表，满足 documents.user_id 外键），不再回落 `user_id=1`。
3. **token 改为无状态签名令牌**（HMAC-SHA256，标准库实现，不引入新依赖）：
   配置 `AUTH_TOKEN_SECRET` 后多 worker / 重启均可用；未配置则退化为进程内随机密钥。
   登出通过吊销 jti 实现（吊销表在进程内，多 worker 下按实例生效，已在 README 说明）。

账号来源：MySQL `users` 表；未配置 MySQL（Mock 模式）时用环境变量
DEMO_ADMIN_PASSWORD / DEMO_STUDENT_PASSWORD 配置演示账号。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import Header, HTTPException

from app.core.config import Settings
from app.core.security import hash_password, verify_password

logger = logging.getLogger("app.auth")

TOKEN_TTL_SECONDS = int(os.getenv("AUTH_TOKEN_TTL", str(8 * 60 * 60)))
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{3,20}$")

# 保留用户名：管理员/学生演示账号不开放自助注册（密码不在仓库中出现）
_RESERVED_USERNAMES = {"admin", "student"}

# 匿名身份在 Mock 模式下的固定 id（MockPersistence 不做外键校验，取值只需稳定不冲突）
MOCK_ANONYMOUS_ID = 9001

# P0-1：占位符/弱密钥防呆——部署者原样复制 .env.docker.example 时直接拒绝启动。
# 占位符是公开模板内容，等于密钥公开，可伪造任意 sub/role 的签名 token。
_TOKEN_SECRET_PLACEHOLDERS = {
    "CHANGE_ME_RANDOM_32_BYTES",
    "CHANGE_ME",
    "REPLACE_ME",
    "your-secret-here",
}
_raw_token_secret = os.getenv("AUTH_TOKEN_SECRET", "").strip()
if _raw_token_secret and (
    _raw_token_secret in _TOKEN_SECRET_PLACEHOLDERS or len(_raw_token_secret) < 32
):
    raise SystemExit(
        "AUTH_TOKEN_SECRET 配置不安全：不得使用模板占位符，且长度不得少于 32 字节。"
        '生成：python -c "import secrets;print(secrets.token_urlsafe(32))"'
    )

# token 签名密钥：进程启动时确定一次，保证同一进程内多次建 app 的 token 互相有效。
# 配置了 AUTH_TOKEN_SECRET 时多 worker 共享；未配置时退化为进程内随机值（重启失效）。
_SECRET: bytes = (_raw_token_secret or secrets.token_urlsafe(32)).encode("utf-8")


def _demo_users() -> dict[str, tuple[str, str, int, str]]:
    """Mock 模式下的演示账号（密码从环境变量读取；未配置则不可用）。"""
    users: dict[str, tuple[str, str, int, str]] = {}
    admin_password = os.getenv("DEMO_ADMIN_PASSWORD", "").strip()
    student_password = os.getenv("DEMO_STUDENT_PASSWORD", "").strip()
    if admin_password:
        users["admin"] = (admin_password, "管理员", 1, "admin")
    if student_password:
        users["student"] = (student_password, "演示学生", 2, "student")
    return users


# Mock 模式下注册的用户（仅进程内有效；真实 MySQL 模式会写 users 表）
_registered_users: dict[str, dict[str, object]] = {}
_registered_lock = threading.Lock()
_registered_seq = 1000


class RegistrationError(ValueError):
    """注册失败（用户名重复 / 格式不合法 / 未开放注册）。"""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass
class AuthUser:
    id: int
    username: str
    nickname: str | None
    role: str
    # N-20 身份画像：随 token 下发，避免 /auth/me 每次查库；
    # 本人改资料时会重新签发 token，管理员代改在对方下次登录生效。
    education_level: str = "unset"
    college: str | None = None
    grade: str | None = None
    # 业务域（仅 staff 生效，逗号分隔）：repair/ticket/reservation/lostfound/notice/knowledge
    staff_scope: str = ""

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def is_staff(self) -> bool:
        return self.role == "staff"

    def has_scope(self, scope: str) -> bool:
        """是否拥有某个业务域。admin 视为拥有全部业务域，student 恒为空。"""
        if self.role == "admin":
            return True
        if self.role != "staff":
            return False
        return scope in {item.strip() for item in (self.staff_scope or "").split(",") if item.strip()}


# ---------------------------------------------------------------------------
# 无状态签名 token（HMAC-SHA256 + base64url，标准库实现）
# ---------------------------------------------------------------------------
def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _sign(body: str, secret: bytes) -> str:
    return _b64e(hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest())


class AuthTokenStore:
    """签名令牌：`base64url(payload).base64url(hmac)`。

    - 校验不依赖进程内存（多 worker 可用，前提是配置 AUTH_TOKEN_SECRET）；
    - 登出通过吊销 jti 实现，吊销表在进程内（多 worker 下按实例生效）。
    """

    def __init__(self, secret: bytes | None = None, ttl: int = TOKEN_TTL_SECONDS) -> None:
        self._secret = secret or _SECRET
        self._ttl = ttl
        self._revoked: dict[str, float] = {}
        # P0-3：用户级吊销截止（int 秒）。禁用/改密/降权后调用 revoke_all_for_user，
        # 该用户所有 iat <= 截止值的 token 一并失效——不再依赖"等 token 自然过期"。
        self._user_cutoffs: dict[int, int] = {}
        # 在线会话表：session_id -> 会话快照。token 仍是无状态签名校验，
        # 这里只记录"已签发且未过期/未吊销"的会话，供管理员查看在线用户与强制下线。
        self._sessions: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _session_id(jti: str) -> str:
        """对外暴露的会话标识：由 jti 单向派生，不泄露 token 内部字段。"""
        return hashlib.sha256(jti.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _public_session(session: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in session.items() if not key.startswith("_")}

    def _register_or_touch_locked(
        self,
        *,
        jti: str,
        payload: dict[str, Any],
        user_id: int,
        issued_at: int,
        expires_at: float,
        now_ts: float,
    ) -> None:
        """写入/刷新会话活跃时间（调用方必须已持有 _lock）。"""
        if not jti:
            return
        session_id = self._session_id(jti)
        session = self._sessions.get(session_id)
        if session is None:
            self._sessions[session_id] = {
                "session_id": session_id,
                "user_id": user_id,
                "username": str(payload.get("u") or ""),
                "nickname": str(payload.get("n") or ""),
                "role": str(payload.get("r") or "student"),
                "staff_scope": str(payload.get("sc") or ""),
                "issued_at": float(issued_at),
                "expires_at": float(expires_at),
                "last_seen_at": now_ts,
                "_jti": jti,
            }
        else:
            session["last_seen_at"] = max(float(session.get("last_seen_at") or 0.0), now_ts)

    def issue(self, user: AuthUser) -> tuple[str, int]:
        now = int(time.time())
        with self._lock:
            cutoff = self._user_cutoffs.get(int(user.id))
        # 吊销判定是 `iat <= cutoff`（同秒签发的也拒，换取"禁用即生效"的确定性）。
        # 代价是：改密/降权后同一秒内重新登录，新 token 的 iat 正好等于 cutoff 会被自己拒掉。
        # 这里把 iat 抬到 cutoff 之后，既不放松吊销，又保证"拿到新 token 立即可用"。
        issued_at = now if cutoff is None or now > cutoff else cutoff + 1
        payload = {
            "sub": user.id,
            "u": user.username,
            "n": user.nickname or "",
            "r": user.role,
            "edu": user.education_level or "unset",
            "col": user.college or "",
            "gr": user.grade or "",
            "sc": user.staff_scope or "",
            "iat": issued_at,
            "exp": issued_at + self._ttl,
            "jti": secrets.token_hex(8),
        }
        body = _b64e(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        now_ts = time.time()
        with self._lock:
            self._purge_locked(now_ts)
            self._register_or_touch_locked(
                jti=str(payload["jti"]),
                payload=payload,
                user_id=int(user.id),
                issued_at=issued_at,
                expires_at=float(payload["exp"]),
                now_ts=now_ts,
            )
        return f"{body}.{_sign(body, self._secret)}", self._ttl

    def resolve(self, token: str | None) -> AuthUser | None:
        if not token or "." not in token:
            return None
        body, _, signature = token.partition(".")
        if not body or not signature:
            return None
        # 先验签再解析内容，避免对不可信数据做 JSON 解析
        if not hmac.compare_digest(signature, _sign(body, self._secret)):
            return None
        try:
            payload = json.loads(_b64d(body))
        except (ValueError, TypeError):  # 非法 base64 / 非 JSON
            return None
        try:
            expires_at = float(payload["exp"])
            user_id = int(payload["sub"])
        except (KeyError, TypeError, ValueError):
            return None
        now_ts = time.time()
        if expires_at < now_ts:
            return None
        issued_at = int(payload.get("iat") or 0)
        jti = str(payload.get("jti") or "")
        with self._lock:
            self._purge_locked(now_ts)
            if jti and jti in self._revoked:
                return None
            # P0-3：iat <= 用户吊销截止的 token 一律拒绝（同秒签发的也拒绝，
            # 最坏情况是用户重新登录一次，换取"禁用即生效"的确定性）
            cutoff = self._user_cutoffs.get(user_id)
            if cutoff is not None and issued_at <= cutoff:
                return None
            # 每次带 token 的请求刷新活跃时间；进程重启后首次使用有效 token 也会补登记
            self._register_or_touch_locked(
                jti=jti,
                payload=payload,
                user_id=user_id,
                issued_at=issued_at,
                expires_at=expires_at,
                now_ts=now_ts,
            )
        return AuthUser(
            id=user_id,
            username=str(payload.get("u") or ""),
            nickname=str(payload.get("n") or "") or None,
            role=str(payload.get("r") or "student"),
            # 老 token 没有这三个字段时回落 unset，不影响已签发凭证
            education_level=str(payload.get("edu") or "unset"),
            college=str(payload.get("col") or "") or None,
            grade=str(payload.get("gr") or "") or None,
            # 老 token 没有 sc 字段时为空，等价于改造前的 student/admin 行为
            staff_scope=str(payload.get("sc") or ""),
        )

    def revoke(self, token: str | None) -> None:
        """登出：把 jti 加入吊销表并移除会话（按 token 自身 exp 过期清理）。"""
        if not token or "." not in token:
            return
        body = token.partition(".")[0]
        try:
            payload = json.loads(_b64d(body))
        except (ValueError, TypeError):
            return
        jti = str(payload.get("jti") or "")
        if not jti:
            return
        with self._lock:
            self._revoked[jti] = float(payload.get("exp") or (time.time() + self._ttl))
            self._sessions.pop(self._session_id(jti), None)

    def revoke_all_for_user(self, user_id: int) -> None:
        """P0-3：禁用/改密/降权后调用，该用户所有更早签发的 token 整批失效。

        多 worker 场景仍按实例生效（与 jti 吊销表同 limitation）；跨实例
        精确失效需把 _user_cutoffs 换成 Redis（接口不变可直接替换）。
        """
        target = int(user_id)
        with self._lock:
            self._user_cutoffs[target] = int(time.time())
            for session_id in [
                sid for sid, item in self._sessions.items() if int(item["user_id"]) == target
            ]:
                self._sessions.pop(session_id, None)

    def list_sessions(self, now: float | None = None) -> list[dict[str, Any]]:
        """当前仍在有效期内的会话快照（拷贝，不含内部 jti）。"""
        now_ts = time.time() if now is None else float(now)
        with self._lock:
            self._purge_locked(now_ts)
            sessions = [self._public_session(item) for item in self._sessions.values()]
        sessions.sort(key=lambda item: (-float(item["last_seen_at"]), int(item["user_id"])))
        return sessions

    def revoke_session(self, session_id: str) -> dict[str, Any] | None:
        """按会话标识强制下线：吊销对应 jti 并移除会话；不存在返回 None。"""
        key = (session_id or "").strip()
        if not key:
            return None
        with self._lock:
            self._purge_locked()
            session = self._sessions.pop(key, None)
            if session is None:
                return None
            jti = str(session.get("_jti") or "")
            if jti:
                self._revoked[jti] = float(session["expires_at"])
            return self._public_session(session)

    def clear_sessions(self) -> None:
        """清空在线会话表（测试隔离用，不影响 token 验签与吊销表）。"""
        with self._lock:
            self._sessions.clear()

    def _purge_locked(self, now: float | None = None) -> None:
        now_ts = time.time() if now is None else float(now)
        expired = [jti for jti, exp in self._revoked.items() if exp < now_ts]
        for jti in expired:
            self._revoked.pop(jti, None)
        stale = [
            sid
            for sid, item in self._sessions.items()
            if float(item.get("expires_at") or 0) < now_ts
        ]
        for sid in stale:
            self._sessions.pop(sid, None)


auth_tokens = AuthTokenStore()


# ---------------------------------------------------------------------------
# 匿名身份
# ---------------------------------------------------------------------------
_anonymous_lock = threading.Lock()
# 缓存键必须带上 mysql_url：否则测试/多实例场景下，先连 A 库拿到的 id
# 会被后续连 B 库的调用复用，导致匿名流量记到别的库/别的用户身上。
_anonymous_cache: dict[tuple[str, str], AuthUser] = {}


def anonymous_user(settings: Settings) -> AuthUser:
    """获取（必要时创建）匿名账号。

    绝不复用 user_id=1：那是 admin，会把匿名流量写进管理员会话，
    也会让 documents.user_id 归属错人。
    """
    username = settings.anonymous_username or "anonymous"
    cache_key = (settings.mysql_url or "", username)
    with _anonymous_lock:
        cached = _anonymous_cache.get(cache_key)
        if cached is not None:
            return cached

        resolved: AuthUser | None = None
        if settings.mysql_url:
            try:
                from sqlalchemy import select
                from sqlalchemy.exc import IntegrityError

                from app.db.models import User
                from app.db.session import new_session

                with new_session(settings.mysql_url) as session:
                    row = session.execute(
                        select(User).where(User.username == username)
                    ).scalar_one_or_none()
                    if row is None:
                        row = User(
                            username=username,
                            # 随机密码哈希：该账号无法用密码登录，只能由 dev_mode 以匿名身份使用
                            password=hash_password(secrets.token_urlsafe(24)),
                            nickname="匿名访客",
                            role="student",
                            status=1,
                            updated_at=datetime.now(),
                        )
                        session.add(row)
                        try:
                            session.commit()
                        except IntegrityError:  # 并发创建，回读已有记录
                            session.rollback()
                            row = session.execute(
                                select(User).where(User.username == username)
                            ).scalar_one()
                        else:
                            session.refresh(row)
                    resolved = AuthUser(
                        id=row.id,
                        username=row.username,
                        nickname=row.nickname,
                        role=str(row.role or "student"),
                        education_level=str(getattr(row, "education_level", "unset") or "unset"),
                        college=getattr(row, "college", None),
                        grade=getattr(row, "grade", None),
                        staff_scope=str(getattr(row, "staff_scope", "") or ""),
                    )
            except Exception:  # noqa: BLE001 —— 建号失败时降级为内存身份，不阻断问答
                logger.exception("匿名账号初始化失败，降级为内存身份")

        _anonymous_cache[cache_key] = resolved or AuthUser(
            id=MOCK_ANONYMOUS_ID, username=username, nickname="匿名访客", role="student"
        )
        return _anonymous_cache[cache_key]


# ---------------------------------------------------------------------------
# 账号校验 / 注册
# ---------------------------------------------------------------------------
def authenticate(settings: Settings, username: str, password: str) -> AuthUser | None:
    """校验账号密码；MySQL 未配置时使用内置演示账号。"""
    username = (username or "").strip()
    if not username or not password:
        return None
    # 匿名账号不允许用密码登录
    if username == (settings.anonymous_username or "anonymous"):
        return None

    if settings.mysql_url:
        from sqlalchemy import select

        from app.db.models import User
        from app.db.session import new_session

        with new_session(settings.mysql_url) as session:
            user = session.execute(select(User).where(User.username == username)).scalar_one_or_none()
        if user is None or int(user.status or 0) != 1:
            return None
        if not verify_password(password, user.password or ""):
            return None
        return AuthUser(
            id=user.id,
            username=user.username,
            nickname=user.nickname,
            role=str(user.role or "student"),
            education_level=str(getattr(user, "education_level", "unset") or "unset"),
            college=getattr(user, "college", None),
            grade=getattr(user, "grade", None),
            staff_scope=str(getattr(user, "staff_scope", "") or ""),
        )

    demo = _demo_users().get(username)
    if demo is not None:
        demo_password, nickname, user_id, role = demo
        if not secrets.compare_digest(demo_password, password):
            return None
        return AuthUser(id=user_id, username=username, nickname=nickname, role=role)

    with _registered_lock:
        registered = dict(_registered_users.get(username) or {})
    if registered and verify_password(password, str(registered["password_hash"])):
        return AuthUser(
            id=int(registered["id"]),
            username=username,
            nickname=str(registered.get("nickname") or "") or None,
            role=str(registered.get("role") or "student"),
        )
    return None


def register_user(
    settings: Settings,
    username: str,
    password: str,
    nickname: str | None = None,
    education_level: str | None = None,
) -> AuthUser:
    """学生自助注册（默认 student 角色；管理员只预置，不开放注册）。"""
    username = (username or "").strip()
    password = password or ""
    nickname = (nickname or "").strip() or username

    from app.services.profile import ProfileError, normalize_education

    try:
        education_level = normalize_education(education_level) if education_level else "unset"
    except ProfileError as exc:
        raise RegistrationError(400, str(exc)) from exc

    if not settings.allow_registration:
        raise RegistrationError(403, "当前未开放注册")
    if not USERNAME_PATTERN.match(username):
        raise RegistrationError(400, "用户名需为 3-20 位字母、数字或下划线")
    # M-19：统一密码策略（8 位起 + 至少两类字符 + 弱口令黑名单）
    from app.core.password_policy import PasswordPolicyError, validate_password

    try:
        validate_password(password)
    except PasswordPolicyError as exc:
        raise RegistrationError(400, str(exc)) from exc
    if len(nickname) > 50:
        raise RegistrationError(400, "昵称不能超过 50 个字符")
    if username == (settings.anonymous_username or "anonymous"):
        raise RegistrationError(409, "该用户名不可用")

    if settings.mysql_url:
        from sqlalchemy import select
        from sqlalchemy.exc import IntegrityError

        from app.db.models import User
        from app.db.session import new_session

        try:
            with new_session(settings.mysql_url) as session:
                exists = session.execute(
                    select(User.id).where(User.username == username)
                ).scalar_one_or_none()
                if exists is not None:
                    raise RegistrationError(409, "用户名已被注册")
                user = User(
                    username=username,
                    password=hash_password(password),
                    nickname=nickname,
                    role="student",
                    status=1,
                    education_level=education_level,
                    updated_at=datetime.now(),
                )
                session.add(user)
                session.commit()
                session.refresh(user)
                return AuthUser(
                    id=user.id,
                    username=user.username,
                    nickname=user.nickname,
                    role=str(user.role or "student"),
                    education_level=str(getattr(user, "education_level", "unset") or "unset"),
                    college=getattr(user, "college", None),
                    grade=getattr(user, "grade", None),
                    staff_scope=str(getattr(user, "staff_scope", "") or ""),
                )
        except RegistrationError:
            raise
        except IntegrityError as exc:  # 并发注册同名
            raise RegistrationError(409, "用户名已被注册") from exc

    global _registered_seq
    with _registered_lock:
        if username in _RESERVED_USERNAMES or username in _registered_users:
            raise RegistrationError(409, "用户名已被注册")
        _registered_seq += 1
        user_id = _registered_seq
        _registered_users[username] = {
            "id": user_id,
            "password_hash": hash_password(password),
            "nickname": nickname,
            "role": "student",
        }
    if education_level and education_level != "unset":
        # 内存模式：注册时填的学历落到 profile 的进程内存储
        from app.services import profile as profile_service

        profile_service.update_profile(settings, user_id, education_level=education_level)
    return AuthUser(
        id=user_id,
        username=username,
        nickname=nickname,
        role="student",
        education_level=education_level or "unset",
    )


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    value = authorization.strip()
    if not value.lower().startswith("bearer "):
        return None
    token = value[7:].strip()
    return token or None


def resolve_token(authorization: str | None) -> AuthUser | None:
    token = _extract_bearer(authorization)
    if token is None:
        return None
    return auth_tokens.resolve(token)


def require_user(authorization: str | None = Header(default=None, alias="Authorization")) -> AuthUser:
    """必须登录（用于 /auth/me 等）。"""
    user = resolve_token(authorization)
    if user is None:
        raise HTTPException(status_code=401, detail="未登录或登录已过期，请重新登录")
    return user


# ---------------------------------------------------------------------------
# 用户状态活性检查（P0-3）：token 签名有效 ≠ 账号仍可用
# ---------------------------------------------------------------------------
# 60s 缓存的 users.status 查询：被禁用账号最迟 1 分钟被 401。
# DB 抖动时按可用处理（不放大成全员掉线），异常只进日志。
_ACTIVE_CHECK_TTL_SECONDS = 60.0
_active_cache: dict[int, tuple[float, bool]] = {}


def _user_active(settings: Settings, user_id: int) -> bool:
    if not settings.mysql_url:
        return True  # Mock 模式无用户表，跳过
    now = time.time()
    cached = _active_cache.get(user_id)
    if cached and now - cached[0] < _ACTIVE_CHECK_TTL_SECONDS:
        return cached[1]
    try:
        from sqlalchemy import select

        from app.db.models import User
        from app.db.session import new_session

        with new_session(settings.mysql_url) as session:
            status = session.execute(
                select(User.status).where(User.id == user_id)
            ).scalar_one_or_none()
        active = status is not None and int(status) == 1
    except Exception:  # noqa: BLE001
        logger.exception("用户状态检查失败 user_id=%s，按可用处理", user_id)
        active = True
    _active_cache[user_id] = (now, active)
    return active


def build_current_user_dependency(settings: Settings):
    """按配置生成"当前用户"依赖。

    返回值**永远**是 AuthUser（不会返回 None）：
    - 带有效 token → 该用户；
    - 无 token 且 DEV_MODE=1 → 独立的 anonymous 账号；
    - 其它情况 → 401。
    """

    def current_user(
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> AuthUser:
        token = _extract_bearer(authorization)
        user = auth_tokens.resolve(token) if token else None
        if token and user is None:
            raise HTTPException(status_code=401, detail="登录已过期，请重新登录")
        if user is not None:
            if not _user_active(settings, user.id):
                raise HTTPException(status_code=401, detail="账号已被禁用，请联系管理员")
            return user
        if settings.dev_mode:
            return anonymous_user(settings)
        raise HTTPException(status_code=401, detail="请先登录")

    return current_user
