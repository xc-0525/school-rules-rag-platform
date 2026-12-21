"""在线用户模块测试：会话跟踪、权限边界、极值用户数、并发查询与强制下线。

运行：cd backend && python -m unittest tests.test_online_users -v
"""

from __future__ import annotations

import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402
from app.services import online_users as online_service  # noqa: E402
from app.services.auth import AuthTokenStore, AuthUser, auth_tokens  # noqa: E402
from app.services.container import build_services  # noqa: E402
from app.services.llm import FakeLLM  # noqa: E402
from tests.test_review_fixes import make_settings  # noqa: E402
from tests.test_admin_users import MYSQL_URL, mysql_available  # noqa: E402


def token_for(user_id: int, username: str, role: str, staff_scope: str = "") -> str:
    token, _ = auth_tokens.issue(
        AuthUser(
            id=user_id,
            username=username,
            nickname=username,
            role=role,
            staff_scope=staff_scope,
        )
    )
    return token


def headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class SessionTrackingStoreTests(unittest.TestCase):
    """AuthTokenStore 会话表本身的行为（用独立 store 避免污染全局）。"""

    def setUp(self) -> None:
        self.store = AuthTokenStore(secret=b"online-users-test-secret", ttl=3600)
        self.alice = AuthUser(id=1, username="alice", nickname="Alice", role="student")
        self.bob = AuthUser(id=2, username="bob", nickname="Bob", role="staff", staff_scope="ticket")

    def test_issue_registers_session_and_resolve_touches_last_seen(self) -> None:
        token, _ = self.store.issue(self.alice)
        sessions = self.store.list_sessions()
        self.assertEqual(len(sessions), 1)
        item = sessions[0]
        self.assertEqual(item["user_id"], 1)
        self.assertEqual(item["username"], "alice")
        self.assertNotIn("_jti", item, "对外会话快照不能泄露内部 jti")
        before = item["last_seen_at"]
        time.sleep(0.02)
        self.assertIsNotNone(self.store.resolve(token))
        after = self.store.list_sessions()[0]["last_seen_at"]
        self.assertGreater(after, before, "每次带 token 的请求应刷新活跃时间")

    def test_logout_and_revoke_all_remove_sessions(self) -> None:
        token_a1, _ = self.store.issue(self.alice)
        token_a2, _ = self.store.issue(self.alice)
        token_b, _ = self.store.issue(self.bob)
        self.assertEqual(len(self.store.list_sessions()), 3)

        self.store.revoke(token_a1)
        self.assertIsNone(self.store.resolve(token_a1))
        self.assertEqual(len([s for s in self.store.list_sessions() if s["user_id"] == 1]), 1)
        self.assertEqual(len(self.store.list_sessions()), 2)

        self.store.revoke_all_for_user(1)
        remaining = self.store.list_sessions()
        self.assertEqual([s["user_id"] for s in remaining], [2])
        self.assertIsNone(self.store.resolve(token_a2))
        self.assertIsNotNone(self.store.resolve(token_b))

    def test_revoke_session_invalidates_token_once(self) -> None:
        token, _ = self.store.issue(self.alice)
        session_id = self.store.list_sessions()[0]["session_id"]
        removed = self.store.revoke_session(session_id)
        self.assertIsNotNone(removed)
        self.assertEqual(removed["user_id"], 1)
        self.assertIsNone(self.store.resolve(token))
        self.assertIsNone(self.store.revoke_session(session_id), "重复强制下线应返回 None")
        self.assertIsNone(self.store.revoke_session(""))
        self.assertTrue(self.store.list_sessions() == [])

    def test_expired_sessions_are_purged(self) -> None:
        self.store.issue(self.alice)
        future = time.time() + 7200
        self.assertEqual(self.store.list_sessions(now=future), [])

    def test_valid_token_re_registers_after_restart_simulated(self) -> None:
        token, _ = self.store.issue(self.alice)
        fresh_store = AuthTokenStore(secret=b"online-users-test-secret", ttl=3600)
        self.assertEqual(fresh_store.list_sessions(), [])
        self.assertIsNotNone(fresh_store.resolve(token))
        sessions = fresh_store.list_sessions()
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["user_id"], 1)


class OnlineUsersServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        auth_tokens.clear_sessions()
        self.settings = make_settings()  # 无 MySQL：走 token 快照

    def _issue(self, user_id: int, username: str, role: str = "student", scope: str = "") -> str:
        token, _ = auth_tokens.issue(
            AuthUser(id=user_id, username=username, nickname=username, role=role, staff_scope=scope)
        )
        return token

    def test_zero_online_users_returns_empty_structure(self) -> None:
        result = online_service.list_online_users(self.settings)
        self.assertEqual(result["items"], [])
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["unique_users"], 0)
        self.assertEqual(result["active_within_minutes"], 30)
        self.assertIsNotNone(result["generated_at"])

    def test_idle_window_filtering(self) -> None:
        self._issue(1, "alice")
        now = time.time()
        # 1 分钟窗口：120 秒后查询应判定已超出活跃窗口
        result = online_service.list_online_users(
            self.settings, active_within_minutes=1, now=now + 120
        )
        self.assertEqual(result["total"], 0)
        # 30 分钟内仍算在线
        recent = online_service.list_online_users(
            self.settings, active_within_minutes=1, now=now + 10
        )
        self.assertEqual(recent["total"], 1)
        self.assertEqual(recent["items"][0]["idle_seconds"], 10)

    def test_multiple_sessions_same_user(self) -> None:
        self._issue(1, "alice")
        self._issue(1, "alice")
        self._issue(1, "alice")
        self._issue(2, "bob")
        result = online_service.list_online_users(self.settings)
        self.assertEqual(result["total"], 4)
        self.assertEqual(result["unique_users"], 2)
        self.assertEqual(len({item["session_id"] for item in result["items"]}), 4)

    def test_extreme_user_and_session_counts(self) -> None:
        """极值场景：300 个不同用户 + 单用户 50 个并发会话都能稳定返回。"""
        for uid in range(1, 301):
            self._issue(uid, f"user{uid}")
        for _ in range(50):
            self._issue(999, "multi_session_user")
        started = time.perf_counter()
        result = online_service.list_online_users(self.settings)
        elapsed = time.perf_counter() - started
        self.assertEqual(result["total"], 350)
        self.assertEqual(result["unique_users"], 301)
        self.assertLess(elapsed, 2.0, "在线列表查询不应因会话数增多而明显劣化")

    def test_active_within_minutes_clamped(self) -> None:
        self.assertEqual(
            online_service.list_online_users(self.settings, active_within_minutes=-5)[
                "active_within_minutes"
            ],
            1,
        )
        self.assertEqual(
            online_service.list_online_users(self.settings, active_within_minutes=99999)[
                "active_within_minutes"
            ],
            1440,
        )

    def test_kick_unknown_session_returns_none(self) -> None:
        self.assertIsNone(online_service.kick_online_session(self.settings, "not-exist"))

    def test_db_failure_marks_degraded_and_falls_back_to_snapshot(self) -> None:
        self._issue(1, "alice")
        bad_settings = make_settings(
            mysql_url="mysql+pymysql://root:@127.0.0.1:1/nope?connect_timeout=1"
        )
        result = online_service.list_online_users(bad_settings)
        self.assertTrue(result["degraded"], "DB 回查失败必须显式标注降级")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["username"], "alice")

    def test_concurrent_queries_are_consistent(self) -> None:
        """并发查询：8 个线程同时读取同一在线快照，结果一致且无异常。"""
        for uid in range(1, 21):
            self._issue(uid, f"user{uid}")
        barrier = threading.Barrier(8)

        def query(_: int) -> tuple[int, int]:
            barrier.wait(timeout=5)
            result = online_service.list_online_users(self.settings)
            return result["total"], result["unique_users"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(query, range(8)))
        self.assertEqual(results, [(20, 20)] * 8)

    def test_concurrent_kick_same_session_only_one_wins(self) -> None:
        self._issue(1, "alice")
        session_id = auth_tokens.list_sessions()[0]["session_id"]
        barrier = threading.Barrier(8)
        lock = threading.Lock()
        winners: list[bool] = []

        def attempt(_: int) -> None:
            barrier.wait(timeout=5)
            kicked = online_service.kick_online_session(self.settings, session_id)
            with lock:
                winners.append(kicked is not None)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(attempt, range(8)))
        self.assertEqual(sum(winners), 1, "同一会话并发强制下线只能成功一次")


@unittest.skipUnless(mysql_available(), "本机 MySQL / school_rules_rag 不可用，跳过集成测试")
class OnlineUsersMySqlEnrichmentTests(unittest.TestCase):
    def setUp(self) -> None:
        auth_tokens.clear_sessions()
        self.settings = make_settings(mysql_url=MYSQL_URL)

    @staticmethod
    def _mysql_user(username: str) -> tuple[int, str, str]:
        import pymysql

        conn = pymysql.connect(
            host="127.0.0.1", port=3306, user="root", password="",
            charset="utf8mb4", database="school_rules_rag",
        )
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT id, role, staff_scope FROM users WHERE username = %s", (username,))
                row = cur.fetchone()
                return int(row[0]), str(row[1]), str(row[2] or "")
        finally:
            conn.close()

    def test_db_refreshes_account_info_and_filters_missing_users(self) -> None:
        admin_id, _, _ = self._mysql_user("admin")
        student_id, _, _ = self._mysql_user("student")
        # token 里故意写旧/错的角色，列表应以数据库为准
        auth_tokens.issue(
            AuthUser(id=student_id, username="stale", nickname="旧昵称", role="admin")
        )
        auth_tokens.issue(AuthUser(id=admin_id, username="admin", nickname="管理员", role="admin"))
        auth_tokens.issue(AuthUser(id=987654321, username="ghost", nickname="幽灵", role="staff"))

        result = online_service.list_online_users(self.settings)
        self.assertFalse(result["degraded"])
        usernames = {item["username"] for item in result["items"]}
        self.assertEqual(usernames, {"admin", "student"})
        self.assertEqual(result["unique_users"], 2)
        student_row = next(item for item in result["items"] if item["username"] == "student")
        self.assertEqual(student_row["role"], "student", "角色应以数据库为准")
        self.assertNotIn("ghost", usernames, "数据库中不存在的用户不应出现在在线列表")


class OnlineUsersApiTests(unittest.TestCase):
    def setUp(self) -> None:
        auth_tokens.clear_sessions()
        self.settings = make_settings()
        self.settings.auth_required = True
        self.settings.dev_mode = False
        services = build_services(self.settings)
        services.llm = FakeLLM()
        self.client = TestClient(create_app(self.settings, services=services))
        self.admin_token = token_for(1, "admin", "admin")
        self.student_token = token_for(2, "student", "student")
        self.staff_token = token_for(3, "staff_ticket", "staff", "ticket")
        self.admin = headers(self.admin_token)
        self.student = headers(self.student_token)
        self.staff = headers(self.staff_token)

    def test_anonymous_401(self) -> None:
        self.assertEqual(self.client.get("/api/v1/admin/online-users").status_code, 401)
        self.assertEqual(
            self.client.post("/api/v1/admin/online-users/abc/kick").status_code, 401
        )

    def test_student_and_staff_forbidden(self) -> None:
        for who in (self.student, self.staff):
            self.assertEqual(
                self.client.get("/api/v1/admin/online-users", headers=who).status_code, 403
            )
            self.assertEqual(
                self.client.post("/api/v1/admin/online-users/abc/kick", headers=who).status_code,
                403,
            )

    def test_admin_lists_online_sessions(self) -> None:
        resp = self.client.get(
            "/api/v1/admin/online-users", headers=self.admin, params={"active_within_minutes": 15}
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["active_within_minutes"], 15)
        self.assertFalse(body["degraded"])
        self.assertEqual(body["total"], 3)
        self.assertEqual(body["unique_users"], 3)
        usernames = {item["username"] for item in body["items"]}
        self.assertTrue({"admin", "student", "staff_ticket"} <= usernames)
        first = body["items"][0]
        for key in (
            "session_id",
            "user_id",
            "username",
            "nickname",
            "role",
            "staff_scope",
            "login_at",
            "last_seen_at",
            "expires_at",
            "idle_seconds",
            "online",
        ):
            self.assertIn(key, first)
        self.assertNotIn("jti", first)
        self.assertNotIn("token", first)

    def test_query_param_validation(self) -> None:
        self.assertEqual(
            self.client.get(
                "/api/v1/admin/online-users", headers=self.admin, params={"active_within_minutes": 0}
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/admin/online-users",
                headers=self.admin,
                params={"active_within_minutes": 1441},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/admin/online-users",
                headers=self.admin,
                params={"active_within_minutes": 1440},
            ).status_code,
            200,
        )

    def test_kick_invalidates_only_target_session(self) -> None:
        second_student_token = token_for(2, "student", "student")
        listed = self.client.get("/api/v1/admin/online-users", headers=self.admin).json()
        student_sessions = [item for item in listed["items"] if item["user_id"] == 2]
        self.assertEqual(len(student_sessions), 2)

        target = student_sessions[0]["session_id"]
        kicked = self.client.post(
            f"/api/v1/admin/online-users/{target}/kick", headers=self.admin
        )
        self.assertEqual(kicked.status_code, 200, kicked.text)
        self.assertTrue(kicked.json()["kicked"])
        self.assertEqual(kicked.json()["user_id"], 2)

        # 被踢会话的 token 立即可被判失效
        tokens = [self.student_token, second_student_token]
        statuses = sorted(
            self.client.get("/api/v1/auth/me", headers=headers(token)).status_code
            for token in tokens
        )
        self.assertEqual(statuses, [200, 401], "只应让被踢的那一个会话失效")

        # 重复踢同一会话 → 404
        again = self.client.post(
            f"/api/v1/admin/online-users/{target}/kick", headers=self.admin
        )
        self.assertEqual(again.status_code, 404)

    def test_kick_unknown_session_404(self) -> None:
        resp = self.client.post(
            "/api/v1/admin/online-users/not-a-session/kick", headers=self.admin
        )
        self.assertEqual(resp.status_code, 404)

    def test_logout_removes_session_from_online_list(self) -> None:
        before = self.client.get("/api/v1/admin/online-users", headers=self.admin).json()
        self.assertEqual(before["unique_users"], 3)
        logout = self.client.post("/api/v1/auth/logout", headers=self.staff)
        self.assertEqual(logout.status_code, 200, logout.text)
        after = self.client.get("/api/v1/admin/online-users", headers=self.admin).json()
        self.assertFalse(any(item["username"] == "staff_ticket" for item in after["items"]))

    def test_concurrent_api_queries(self) -> None:
        """并发 API 查询：8 个线程同时请求，均 200 且总数一致。"""
        barrier = threading.Barrier(8)

        def query(_: int) -> tuple[int, int]:
            barrier.wait(timeout=5)
            resp = self.client.get("/api/v1/admin/online-users", headers=self.admin)
            body = resp.json()
            return resp.status_code, body["total"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(query, range(8)))
        self.assertEqual(results, [(200, 3)] * 8)


if __name__ == "__main__":
    unittest.main()
