"""通用确认模块（原子组件）单元测试：状态机、并发领取、过期、容量上限。

运行：cd backend && python -m unittest tests.test_confirmations -v
"""

from __future__ import annotations

import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.confirmations import (  # noqa: E402
    ConfirmationError,
    ConfirmationStore,
)


class ConfirmationStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = ConfirmationStore(ttl_seconds=300, max_records=100)

    def _create(self, **overrides):
        payload = dict(
            user_id=1,
            action="tickets.create",
            title="提交工单",
            summary="提交工单「宿舍噪音」",
            params={"title": "宿舍噪音"},
        )
        payload.update(overrides)
        return self.store.create(**payload)

    def test_create_returns_pending_with_stable_id(self) -> None:
        record = self._create()
        self.assertTrue(record.id)
        self.assertEqual(record.status, "pending")
        data = record.to_dict()
        self.assertEqual(data["confirmation_id"], record.id)
        self.assertEqual(data["status"], "pending")
        self.assertTrue(data["requires_confirmation"])
        self.assertEqual(data["params"], {"title": "宿舍噪音"})
        self.assertIsNotNone(data["created_at"])
        self.assertIsNotNone(data["expires_at"])

    def test_claim_is_atomic_single_use(self) -> None:
        record = self._create()
        claimed = self.store.claim(record.id, 1)
        self.assertEqual(claimed.status, "executing")
        self.assertIsNotNone(claimed.confirmed_at)
        with self.assertRaises(ConfirmationError) as ctx:
            self.store.claim(record.id, 1)
        self.assertEqual(ctx.exception.status_code, 409)

        finished = self.store.finish(record.id, result={"ok": True})
        self.assertEqual(finished.status, "executed")
        self.assertEqual(finished.result, {"ok": True})
        self.assertIsNone(finished.error)
        with self.assertRaises(ConfirmationError):
            self.store.finish(record.id, result="again")

    def test_claim_and_get_require_owner(self) -> None:
        record = self._create(user_id=1)
        with self.assertRaises(ConfirmationError) as ctx:
            self.store.claim(record.id, 2)
        self.assertEqual(ctx.exception.status_code, 404)
        with self.assertRaises(ConfirmationError) as ctx:
            self.store.get_for_user(record.id, 2)
        self.assertEqual(ctx.exception.status_code, 404)
        with self.assertRaises(ConfirmationError):
            self.store.cancel(record.id, 2)
        # 跨用户失败不影响原所有者继续确认
        self.assertEqual(self.store.claim(record.id, 1).status, "executing")

    def test_cancel_then_confirm_rejected(self) -> None:
        record = self._create()
        cancelled = self.store.cancel(record.id, 1)
        self.assertEqual(cancelled.status, "cancelled")
        with self.assertRaises(ConfirmationError) as ctx:
            self.store.claim(record.id, 1)
        self.assertEqual(ctx.exception.status_code, 409)
        with self.assertRaises(ConfirmationError):
            self.store.cancel(record.id, 1)

    def test_expired_confirmation_returns_410(self) -> None:
        record = self._create()
        later = record.expires_at + 10
        self.assertEqual(self.store.get(record.id, now=later).status, "expired")
        with self.assertRaises(ConfirmationError) as ctx:
            self.store.claim(record.id, 1, now=later)
        self.assertEqual(ctx.exception.status_code, 410)
        # 过期后也不允许取消
        with self.assertRaises(ConfirmationError) as ctx:
            self.store.cancel(record.id, 1, now=later)
        self.assertEqual(ctx.exception.status_code, 410)

    def test_failure_records_error_and_no_result(self) -> None:
        record = self._create()
        self.store.claim(record.id, 1)
        failed = self.store.finish(record.id, result={"x": 1}, error="工单不存在")
        self.assertEqual(failed.status, "failed")
        self.assertIsNone(failed.result)
        self.assertEqual(failed.error, "工单不存在")

    def test_concurrent_claim_only_one_winner(self) -> None:
        record = self._create()
        barrier = threading.Barrier(10)
        successes: list[str] = []
        conflicts: list[int] = []
        lock = threading.Lock()

        def attempt() -> None:
            barrier.wait(timeout=5)
            try:
                claimed = self.store.claim(record.id, 1)
            except ConfirmationError as exc:
                with lock:
                    conflicts.append(exc.status_code)
                return
            with lock:
                successes.append(claimed.status)

        with ThreadPoolExecutor(max_workers=10) as pool:
            list(pool.map(lambda _: attempt(), range(10)))
        self.assertEqual(successes, ["executing"], "并发确认只能有一个成功领取执行权")
        self.assertEqual(len(conflicts), 9)
        self.assertTrue(all(code == 409 for code in conflicts))

    def test_capacity_limit_and_terminal_eviction(self) -> None:
        store = ConfirmationStore(ttl_seconds=60, max_records=3)
        first = store.create(
            user_id=1, action="a.b", title="a", summary="a", params={}, now=1000.0
        )
        second = store.create(
            user_id=1, action="a.b", title="a", summary="a", params={}, now=1000.0
        )
        store.create(user_id=1, action="a.b", title="a", summary="a", params={}, now=1000.0)
        with self.assertRaises(ConfirmationError) as ctx:
            store.create(user_id=1, action="a.b", title="a", summary="a", params={}, now=1000.0)
        self.assertEqual(ctx.exception.status_code, 429)

        # 终态记录可被淘汰，给新请求腾位置
        store.claim(first.id, 1, now=1001.0)
        store.finish(first.id, result="ok", now=1001.0)
        store.claim(second.id, 1, now=1001.0)
        store.finish(second.id, error="bad", now=1001.0)
        created = store.create(
            user_id=1, action="a.b", title="a", summary="a", params={}, now=1002.0
        )
        self.assertEqual(created.status, "pending")
        self.assertLessEqual(store.count(), 3)

    def test_terminal_records_purged_after_retention(self) -> None:
        record = self._create()
        self.store.claim(record.id, 1, now=1000.0)
        self.store.finish(record.id, result="ok", now=1000.0)
        # retention = max(ttl*4, 3600)
        self.assertIsNotNone(self.store.get(record.id, now=1000.0 + 3599))
        self.assertIsNone(self.store.get(record.id, now=1000.0 + 3601))

    def test_expired_pending_records_are_reclaimed_for_capacity(self) -> None:
        """过期但从未被访问的 pending 记录也必须被回收，不能把容量锁死在 429。"""
        store = ConfirmationStore(ttl_seconds=60, max_records=2)
        first = store.create(
            user_id=1, action="a.b", title="a", summary="a", params={}, now=1000.0
        )
        store.create(user_id=2, action="a.b", title="a", summary="a", params={}, now=1000.0)
        # now=2000 时两条旧 pending 均已过期，新请求必须仍可创建
        created = store.create(
            user_id=3, action="a.b", title="a", summary="a", params={}, now=2000.0
        )
        self.assertEqual(created.status, "pending")
        self.assertLessEqual(store.count(), 2)
        # 被淘汰或标记过期的旧记录不应再可用
        old = store.get(first.id, now=2000.0)
        self.assertTrue(old is None or old.status == "expired")

    def test_clear_drops_all_records(self) -> None:
        self._create()
        self._create()
        self.assertTrue(self.store.count() >= 2)
        self.store.clear()
        self.assertEqual(self.store.count(), 0)


if __name__ == "__main__":
    unittest.main()
