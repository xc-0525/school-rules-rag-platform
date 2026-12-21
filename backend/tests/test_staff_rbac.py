"""三角色分权（staff 业务域）回归测试：权限判定、业务域规范化、工单域流转。

运行：cd backend && python -m unittest tests.test_staff_rbac -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.permissions import STAFF_SCOPES, scopes_of  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services import tickets as ticket_service  # noqa: E402
from app.services.auth import AuthUser, auth_tokens  # noqa: E402
from app.services.container import build_services  # noqa: E402
from app.services.llm import FakeLLM  # noqa: E402
from app.services.users import UserAdminError, normalize_staff_scope  # noqa: E402
from tests.test_review_fixes import make_settings  # noqa: E402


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


class NormalizeStaffScopeTests(unittest.TestCase):
    def test_invalid_scope_rejected_with_400(self) -> None:
        with self.assertRaises(UserAdminError) as ctx:
            normalize_staff_scope("ticket,root")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("非法值", ctx.exception.message)

    def test_deduplicates_and_trims(self) -> None:
        self.assertEqual(normalize_staff_scope(" ticket , ticket , repair "), "repair,ticket")

    def test_output_follows_whitelist_order(self) -> None:
        reversed_input = ",".join(reversed(STAFF_SCOPES))
        self.assertEqual(normalize_staff_scope(reversed_input), ",".join(STAFF_SCOPES))

    def test_empty_scope_normalizes_to_empty(self) -> None:
        self.assertEqual(normalize_staff_scope("  , "), "")


class ScopeJudgementTests(unittest.TestCase):
    def test_admin_owns_all_scopes(self) -> None:
        admin = AuthUser(id=1, username="admin", nickname="管理员", role="admin")
        self.assertTrue(all(admin.has_scope(scope) for scope in STAFF_SCOPES))
        self.assertEqual(scopes_of(admin), STAFF_SCOPES)

    def test_staff_only_owns_assigned_scopes(self) -> None:
        staff = AuthUser(
            id=2,
            username="staff",
            nickname="业务处理人",
            role="staff",
            staff_scope="ticket,notice",
        )
        self.assertTrue(staff.has_scope("ticket"))
        self.assertTrue(staff.has_scope("notice"))
        self.assertFalse(staff.has_scope("repair"))
        self.assertEqual(scopes_of(staff), ("ticket", "notice"))

    def test_student_owns_no_scope(self) -> None:
        student = AuthUser(id=3, username="stu", nickname="学生", role="student")
        self.assertFalse(any(student.has_scope(scope) for scope in STAFF_SCOPES))
        self.assertEqual(scopes_of(student), ())


class StaffTicketScopeApiTests(unittest.TestCase):
    def setUp(self) -> None:
        ticket_service.clear_mock_tickets()
        settings = make_settings()
        settings.auth_required = True
        settings.dev_mode = False
        services = build_services(settings)
        services.llm = FakeLLM()
        self.client = TestClient(create_app(settings, services=services))
        self.student = headers(token_for(2, "student", "student"))
        self.other_student = headers(token_for(3, "other", "student"))
        self.staff_ticket = headers(token_for(30, "staff_ticket", "staff", "ticket"))
        self.staff_none = headers(token_for(31, "staff_none", "staff", "reservation"))

    def _submit(self, who: dict[str, str], title: str) -> None:
        resp = self.client.post(
            "/api/v1/tickets",
            json={
                "title": title,
                "description": "今晚十一点被锁门外，值班室无人应答，希望尽快协调。",
                "category": "宿舍",
            },
            headers=who,
        )
        self.assertEqual(resp.status_code, 201, resp.text)

    def test_staff_with_ticket_scope_lists_all_and_transitions(self) -> None:
        self._submit(self.student, "宿舍夜归被锁门外")
        self._submit(self.other_student, "食堂窗口标识不清")

        listed = self.client.get("/api/v1/tickets", headers=self.staff_ticket)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["total"], 2, "带域 staff 应看到全部学生工单")
        ticket_id = listed.json()["items"][0]["id"]

        accepted = self.client.post(
            f"/api/v1/tickets/{ticket_id}/transition",
            json={"action": "accept"},
            headers=self.staff_ticket,
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["status"], "processing")
        self.assertEqual(accepted.json()["handler_id"], 30, "处理人应记为操作的 staff")

        closed = self.client.post(
            f"/api/v1/tickets/{ticket_id}/transition",
            json={"action": "close", "remark": "已联系宿管并协调延长锁门时间"},
            headers=self.staff_ticket,
        )
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(closed.json()["status"], "closed")
        self.assertEqual(closed.json()["handler_id"], 30)

    def test_staff_without_scope_and_student_forbidden(self) -> None:
        self._submit(self.student, "宿舍夜归被锁门外")
        ticket_id = self.client.get("/api/v1/tickets", headers=self.student).json()["items"][0]["id"]

        denied_staff = self.client.post(
            f"/api/v1/tickets/{ticket_id}/transition",
            json={"action": "accept"},
            headers=self.staff_none,
        )
        self.assertEqual(denied_staff.status_code, 403, denied_staff.text)

        denied_student = self.client.post(
            f"/api/v1/tickets/{ticket_id}/transition",
            json={"action": "accept"},
            headers=self.student,
        )
        self.assertEqual(denied_student.status_code, 403, denied_student.text)

        detail = self.client.get(f"/api/v1/tickets/{ticket_id}", headers=self.student).json()
        self.assertEqual(detail["status"], "open", "被拒请求不应改动工单状态")


if __name__ == "__main__":
    unittest.main()
