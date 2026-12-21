"""MySQL 并发一致性回归测试（资源不超发、幂等不重复、状态只推进一次）。

需要本机 MySQL / school_rules_rag；不可用时整组跳过。
运行：cd backend && python -m unittest tests.test_concurrency_mysql -v
"""

from __future__ import annotations

import sys
import threading
import unittest
from datetime import date, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import pymysql  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.services import lostfound as lf_service  # noqa: E402
from app.services import repairs as repair_service  # noqa: E402
from app.services import reservations as res_service  # noqa: E402
from app.services import tickets as ticket_service  # noqa: E402
from tests.test_admin_users import MYSQL_URL, mysql_available  # noqa: E402

PREFIX = "ct_stress_"
N_USERS = 60


def _conn():
    return pymysql.connect(
        host="127.0.0.1", port=3306, user="root", password="",
        charset="utf8mb4", database="school_rules_rag", autocommit=True,
    )


def _cleanup_rows(conn, ids: list[int]) -> None:
    if not ids:
        return
    ph = ",".join(["%s"] * len(ids))
    with conn.cursor() as cur:
        for table in (
            "tickets",
            "repair_requests",
            "location_reservations",
            "lost_found_items",
        ):
            cur.execute(f"DELETE FROM {table} WHERE user_id IN ({ph})", ids)


def _cleanup_all() -> None:
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE username LIKE %s", (PREFIX + "%",))
            ids = [r[0] for r in cur.fetchall()]
            _cleanup_rows(conn, ids)
            if ids:
                ph = ",".join(["%s"] * len(ids))
                cur.execute(f"DELETE FROM users WHERE id IN ({ph})", ids)
    finally:
        conn.close()


def _create_users() -> list[int]:
    conn = _conn()
    pw = hash_password("StressPass-2026!")
    try:
        with conn.cursor() as cur:
            for i in range(1, N_USERS + 1):
                cur.execute(
                    "INSERT INTO users (username,password,nickname,role,staff_scope,status,updated_at) "
                    "VALUES (%s,%s,%s,'student','',1,NOW())",
                    (f"{PREFIX}{i:02d}", pw, f"并发测试{i:02d}"),
                )
            cur.execute(
                "SELECT id FROM users WHERE username LIKE %s ORDER BY id",
                (PREFIX + "%",),
            )
            return [int(r[0]) for r in cur.fetchall()]
    finally:
        conn.close()


def _free_slot(location_id: int, exclude: set[tuple[int, str, str]]) -> tuple[str, str]:
    conn = _conn()
    try:
        with conn.cursor() as cur:
            for delta in range(1, 7):
                day = (date.today() + timedelta(days=delta)).isoformat()
                for slot in ("morning", "afternoon", "evening"):
                    if (location_id, day, slot) in exclude:
                        continue
                    cur.execute(
                        "SELECT COUNT(*) FROM location_reservations "
                        "WHERE location_id=%s AND res_date=%s AND slot=%s AND status='reserved'",
                        (location_id, day, slot),
                    )
                    if cur.fetchone()[0] == 0:
                        exclude.add((location_id, day, slot))
                        return day, slot
    finally:
        conn.close()
    raise RuntimeError("no free reservation slot in next 6 days")


def _scalar(sql: str, args=()):
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchone()[0]
    finally:
        conn.close()


def _mysql_status(name: str) -> int:
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW GLOBAL STATUS LIKE %s", (name,))
            row = cur.fetchone()
            return int(row[1]) if row else 0
    finally:
        conn.close()


def _parallel(n: int, fn):
    """n 个线程用 Barrier 同时执行 fn(i)，返回 (results, errors)。"""
    results: list = [None] * n
    errors: list = [None] * n
    barrier = threading.Barrier(n)

    def worker(idx: int) -> None:
        try:
            barrier.wait(timeout=20)
            results[idx] = fn(idx)
        except Exception as exc:  # noqa: BLE001
            errors[idx] = exc

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return results, errors


@unittest.skipUnless(mysql_available(), "本机 MySQL / school_rules_rag 不可用，跳过并发集成测试")
class ConcurrencyMysqlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _cleanup_all()
        cls.user_ids = _create_users()
        cls.prefix_ph = ",".join(["%s"] * len(cls.user_ids))

    @classmethod
    def tearDownClass(cls) -> None:
        _cleanup_all()

    def setUp(self) -> None:
        conn = _conn()
        try:
            _cleanup_rows(conn, self.user_ids)
        finally:
            conn.close()
        self.settings = Settings(
            llm_mode="fake",
            mysql_url=MYSQL_URL,
            auth_required=True,
            dev_mode=False,
        )
        self._exclude: set[tuple[int, str, str]] = set()

    # ---------------- 预约容量不超卖 ----------------
    def test_reservation_capacity_one_no_overbooking(self) -> None:
        day, slot = _free_slot(2, self._exclude)
        results, errors = _parallel(
            N_USERS,
            lambda i: res_service.create_reservation(
                self.settings, self.user_ids[i], location_id=2, res_date=day, slot=slot
            ),
        )
        successes = [r for r in results if r is not None]
        conflict_errors = [e for e in errors if isinstance(e, res_service.SlotConflictError)]
        self.assertEqual(len(successes), 1, "cap=1 时段只能有 1 个成功")
        self.assertEqual(len(conflict_errors), N_USERS - 1)
        rows = _scalar(
            "SELECT COUNT(*) FROM location_reservations "
            f"WHERE location_id=2 AND res_date=%s AND slot=%s AND status='reserved' AND user_id IN ({self.prefix_ph})",
            (day, slot, *self.user_ids),
        )
        self.assertEqual(rows, 1, "数据库有效预约数不得超过容量 1")

    def test_reservation_capacity_forty_no_overbooking(self) -> None:
        day, slot = _free_slot(1, self._exclude)
        results, errors = _parallel(
            N_USERS,
            lambda i: res_service.create_reservation(
                self.settings, self.user_ids[i], location_id=1, res_date=day, slot=slot
            ),
        )
        successes = [r for r in results if r is not None]
        conflict_errors = [e for e in errors if isinstance(e, res_service.SlotConflictError)]
        self.assertEqual(len(successes), 40, "cap=40 时段应有且仅有 40 个成功")
        self.assertEqual(len(conflict_errors), N_USERS - 40)
        rows = _scalar(
            "SELECT COUNT(*) FROM location_reservations "
            f"WHERE location_id=1 AND res_date=%s AND slot=%s AND status='reserved' AND user_id IN ({self.prefix_ph})",
            (day, slot, *self.user_ids),
        )
        self.assertEqual(rows, 40, "数据库有效预约数应严格等于容量 40")

    # ---------------- 工单幂等 ----------------
    def test_ticket_idempotency_concurrent(self) -> None:
        uid = self.user_ids[0]
        title = "并发测试幂等工单"
        desc = "同一用户并发提交相同标题描述，应复用同一张工单。"
        receipts, errors = _parallel(
            30,
            lambda i: ticket_service.create_ticket(self.settings, uid, title, desc, "宿舍"),
        )
        self.assertTrue(all(e is None for e in errors), f"出现异常：{errors[:3]}")
        ticket_nos = {r.ticket_no for r in receipts if r is not None}
        self.assertEqual(len(ticket_nos), 1, "30 个并发请求只能返回同一个工单号")
        rows = _scalar(
            "SELECT COUNT(*) FROM tickets WHERE user_id=%s AND title=%s", (uid, title)
        )
        self.assertEqual(rows, 1, "数据库只能落库 1 张工单")

    # ---------------- 报修日限额 ----------------
    def test_repair_daily_limit_concurrent(self) -> None:
        uid = self.user_ids[0]

        def submit(i: int):
            return repair_service.create_repair(
                self.settings,
                uid,
                {
                    "title": f"并发限流报修-{i}",
                    "description": f"并发报修日限额测试描述，第 {i} 条，房间互不相同。",
                    "category": "network",
                    "building": "12栋",
                    "room": f"C{i + 1:03d}",
                    "contact": "13800000000",
                },
            )

        results, errors = _parallel(10, submit)
        successes = [r for r in results if r is not None]
        rule_errors = [e for e in errors if isinstance(e, repair_service.RepairRuleError)]
        limit_errors = [e for e in rule_errors if "每日最多" in str(e)]
        self.assertEqual(len(successes), 3, "每日最多只能成功 3 条报修")
        self.assertEqual(len(limit_errors), 7, "其余 7 条应被日限额拒绝")
        rows = _scalar(
            "SELECT COUNT(*) FROM repair_requests WHERE user_id=%s AND title LIKE '并发限流报修-%%'",
            (uid,),
        )
        self.assertEqual(rows, 3, "数据库报修记录不得超过日限额 3")

    # ---------------- 状态流转不重复 ----------------
    def test_reservation_fulfill_concurrent(self) -> None:
        day, slot = _free_slot(4, self._exclude)
        created = res_service.create_reservation(
            self.settings, self.user_ids[1], location_id=4, res_date=day, slot=slot
        )
        rid = created["id"]
        results, errors = _parallel(
            20,
            lambda i: res_service.transition_reservation(
                self.settings, rid, actor_id=1, is_admin=True, action="fulfill"
            ),
        )
        successes = [r for r in results if r is not None]
        rule_errors = [e for e in errors if isinstance(e, res_service.ReservationRuleError)]
        self.assertEqual(len(successes), 1, "同一预约只能被履约一次")
        self.assertEqual(len(rule_errors), 19)
        self.assertEqual(
            _scalar("SELECT status FROM location_reservations WHERE id=%s", (rid,)),
            "fulfilled",
        )

    def test_lostfound_review_concurrent(self) -> None:
        created = lf_service.create_item(
            self.settings,
            self.user_ids[2],
            {
                "kind": "found",
                "title": "并发审核失物测试",
                "description": "在图书馆三楼捡到校园卡一张，请失主携带证明认领。",
                "location": "图书馆",
                "contact": "QQ 10001",
            },
        )
        item_id = created["id"]
        results, errors = _parallel(
            20,
            lambda i: lf_service.review_item(
                self.settings, item_id, 1, action="approve"
            ),
        )
        successes = [r for r in results if r is not None]
        rule_errors = [e for e in errors if isinstance(e, lf_service.LostFoundRuleError)]
        self.assertEqual(len(successes), 1, "同一条目只能审核通过一次")
        self.assertEqual(len(rule_errors), 19)
        self.assertEqual(
            _scalar("SELECT status FROM lost_found_items WHERE id=%s", (item_id,)),
            "published",
        )

    def test_ticket_transition_concurrent(self) -> None:
        uid = self.user_ids[3]
        ticket_service.create_ticket(
            self.settings, uid, "并发工单流转测试", "用于测试同一工单并发受理只成功一次。", "宿舍"
        )
        items, _ = ticket_service.list_tickets(self.settings, user_id=uid, is_admin=False)
        tid = items[0]["id"]
        results, errors = _parallel(
            20,
            lambda i: ticket_service.transition_ticket(
                self.settings, tid, actor_id=1, is_admin=True, action="accept"
            ),
        )
        successes = [r for r in results if r is not None]
        rule_errors = [e for e in errors if isinstance(e, ticket_service.TicketRuleError)]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(rule_errors), 19)
        status = _scalar("SELECT status FROM tickets WHERE id=%s", (tid,))
        self.assertEqual(status, "processing")

    def test_repair_transition_concurrent(self) -> None:
        uid = self.user_ids[4]
        created = repair_service.create_repair(
            self.settings,
            uid,
            {
                "title": "并发报修流转测试",
                "description": "用于测试同一报修单并发受理只成功一次，描述足够长。",
                "category": "water_power",
                "building": "12栋",
                "room": "T401",
                "contact": "13800000000",
            },
        )
        rid = created["id"]
        results, errors = _parallel(
            20,
            lambda i: repair_service.transition_repair(
                self.settings,
                rid,
                actor_id=1,
                is_admin=True,
                action="process",
                remark="已派后勤师傅上门处理",
            ),
        )
        successes = [r for r in results if r is not None]
        rule_errors = [e for e in errors if isinstance(e, repair_service.RepairRuleError)]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(rule_errors), 19)
        self.assertEqual(
            _scalar("SELECT status FROM repair_requests WHERE id=%s", (rid,)), "processing"
        )

    def test_lostfound_resolve_concurrent(self) -> None:
        created = lf_service.create_item(
            self.settings,
            self.user_ids[5],
            {
                "kind": "found",
                "title": "并发结案失物测试",
                "description": "在图书馆捡到钥匙一串，请失主描述特征后认领。",
                "location": "图书馆",
                "contact": "QQ 10002",
            },
        )
        item_id = created["id"]
        lf_service.review_item(self.settings, item_id, 1, action="approve")
        results, errors = _parallel(
            20,
            lambda i: lf_service.resolve_item(
                self.settings, item_id, actor_id=1, is_admin=True
            ),
        )
        successes = [r for r in results if r is not None]
        rule_errors = [e for e in errors if isinstance(e, lf_service.LostFoundRuleError)]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(rule_errors), 19)
        self.assertEqual(
            _scalar("SELECT status FROM lost_found_items WHERE id=%s", (item_id,)),
            "resolved",
        )

    # ---------------- 连接池回收 ----------------
    def test_db_pool_connections_released(self) -> None:
        uid = self.user_ids[0]
        _parallel(
            40,
            lambda i: ticket_service.list_tickets(self.settings, user_id=uid, is_admin=False),
        )
        import time

        time.sleep(0.5)
        threads_connected = _mysql_status("Threads_connected")
        # 连接池上限 30 + 探活/管理连接余量；超过说明连接未归还/泄漏
        self.assertLessEqual(threads_connected, 45, f"连接数异常偏高：{threads_connected}")


if __name__ == "__main__":
    unittest.main()
