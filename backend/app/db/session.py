"""SQLAlchemy 引擎与会话工厂。

本项目接口是异步的，但 MySQL 驱动用同步 pymysql（异步接口下放线程池），
所以数据库调用统一在线程池里执行。

并发修复：
- 连接池参数可配置（pool_size / max_overflow / pool_timeout / pool_recycle），
  默认从 Settings 注入，避免默认 5+10/30s 在并发下过早排队或长时间等待；
- 提供 `lock_user_row` 统一用户级行锁（写路径串行化），以及死锁/锁超时判定；
- 引擎按 (URL, 连接池参数) 缓存；`configure_pool` 变化时重建，避免测试/多实例串库。
"""

from __future__ import annotations

import random
import threading
import time
from typing import Any, Callable, TypeVar

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

T = TypeVar("T")

_DEFAULT_POOL: dict[str, Any] = {
    "pool_size": 10,
    "max_overflow": 20,
    "pool_timeout": 10.0,
    "pool_recycle": 1800,
}
_pool_cfg: dict[str, Any] = dict(_DEFAULT_POOL)
_engines: dict[tuple[Any, ...], Engine] = {}
_factories: dict[tuple[Any, ...], sessionmaker[Session]] = {}
_lock = threading.Lock()


def _cache_key(url: str, cfg: dict[str, Any]) -> tuple[Any, ...]:
    return (
        url,
        int(cfg["pool_size"]),
        int(cfg["max_overflow"]),
        float(cfg["pool_timeout"]),
        int(cfg["pool_recycle"]),
    )


def configure_pool(
    *,
    pool_size: int = 10,
    max_overflow: int = 20,
    pool_timeout: float = 10.0,
    pool_recycle: int = 1800,
) -> None:
    """由 create_app 按 Settings 配置连接池；参数变化时释放旧连接池。"""
    global _pool_cfg
    new_cfg = {
        "pool_size": max(1, int(pool_size)),
        "max_overflow": max(0, int(max_overflow)),
        "pool_timeout": max(1.0, float(pool_timeout)),
        "pool_recycle": max(60, int(pool_recycle)),
    }
    with _lock:
        if new_cfg == _pool_cfg:
            return
        _pool_cfg = new_cfg
        _dispose_all_locked()


def get_engine(url: str) -> Engine:
    with _lock:
        key = _cache_key(url, _pool_cfg)
        engine = _engines.get(key)
        if engine is None:
            cfg = dict(_pool_cfg)
            engine = create_engine(
                url,
                pool_pre_ping=True,
                pool_size=cfg["pool_size"],
                max_overflow=cfg["max_overflow"],
                pool_timeout=cfg["pool_timeout"],
                pool_recycle=cfg["pool_recycle"],
                future=True,
            )
            _engines[key] = engine
            _factories[key] = sessionmaker(bind=engine, expire_on_commit=False)
        return engine


def new_session(url: str) -> Session:
    key = _cache_key(url, _pool_cfg)
    get_engine(url)
    with _lock:
        factory = _factories[key]
    return factory()


def _dispose_all_locked() -> None:
    for engine in _engines.values():
        try:
            engine.dispose()
        except Exception:  # noqa: BLE001 —— 清理失败不阻塞重建/退出
            pass
    _engines.clear()
    _factories.clear()


def dispose_all() -> None:
    """应用退出 / 测试收尾时释放连接池。"""
    with _lock:
        _dispose_all_locked()


def lock_user_row(session: Session, user_id: int) -> None:
    """对用户行加排他锁（写事务内第一条 SQL 使用，串行化同一用户的写操作）。"""
    from app.db.models import User

    session.execute(
        select(User.id).where(User.id == int(user_id)).with_for_update()
    ).scalar_one_or_none()


def is_deadlock_or_lock_timeout(exc: BaseException) -> bool:
    """判断是否为 MySQL 死锁(1213)/锁等待超时(1205)。"""
    orig = getattr(exc, "orig", None)
    args = getattr(orig, "args", ()) if orig is not None else getattr(exc, "args", ())
    return bool(args) and args[0] in (1213, 1205)


def retry_on_deadlock(
    operation: Callable[[], T], *, retries: int = 2, base_delay: float = 0.03
) -> T:
    """对 MySQL 死锁/锁等待超时做有界重试（指数退避 + 抖动）。"""
    last_exc: OperationalError | None = None
    for attempt in range(retries + 1):
        try:
            return operation()
        except OperationalError as exc:
            if not is_deadlock_or_lock_timeout(exc):
                raise
            last_exc = exc
            if attempt >= retries:
                raise
            time.sleep(base_delay * (2**attempt) + random.random() * base_delay)
    assert last_exc is not None
    raise last_exc
