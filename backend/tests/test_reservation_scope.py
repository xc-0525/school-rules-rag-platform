"""图书馆预约业务域（reservation）权限回归测试。

覆盖：带域 staff 可查看全部并执行履约/违约；无该域 staff 与学生一律 403。
运行：cd backend && python -m unittest tests.test_reservation_scope -v
"""

from __future__ import annotations

import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402
from app.services import reservations as res_service  # noqa: E402
from app.services.auth import AuthUser, auth_tokens  # noqa: E402
from app.services.container import build_services  # noqa: E402
from app.services.llm import FakeLLM  # noqa: E402
from tests.test_review_fixes import make_settings  # noqa: E402

TOMORROW = (date.today() + timedelta(days=1)).isoformat()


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


class ReservationScopeApiTests(unittest.TestCase):
    def setUp(self) -> None:
        res_service.clear_mock_reservations()
        settings = make_settings()
        settings.auth_required = True
        settings.dev_mode = False
        services = build_services(settings)
        services.llm = FakeLLM()
        self.client = TestClient(create_app(settings, services=services))
        self.student = headers(token_for(2, "student", "student"))
        self.staff_res = headers(token_for(10, "staff_res", "staff", "reservation"))
        self.staff_other = headers(token_for(11, "staff_other", "staff", "ticket"))

    def _book(self, slot: str) -> int:
        resp = self.client.post(
            "/api/v1/reservations",
            json={"location_id": 1, "res_date": TOMORROW, "slot": slot},
            headers=self.student,
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        return int(resp.json()["id"])

    def test_staff_with_scope_lists_all_and_fulfills(self) -> None:
        reservation_id = self._book("morning")

        listed = self.client.get("/api/v1/reservations", headers=self.staff_res)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertIn(reservation_id, [item["id"] for item in listed.json()])

        fulfilled = self.client.post(
            f"/api/v1/reservations/{reservation_id}/fulfill", headers=self.staff_res
        )
        self.assertEqual(fulfilled.status_code, 200, fulfilled.text)
        self.assertEqual(fulfilled.json()["status"], "fulfilled")

    def test_staff_with_scope_no_show(self) -> None:
        reservation_id = self._book("afternoon")
        resp = self.client.post(
            f"/api/v1/reservations/{reservation_id}/no_show", headers=self.staff_res
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json()["status"], "no_show")

    def test_staff_without_scope_forbidden(self) -> None:
        reservation_id = self._book("evening")
        for action in ("fulfill", "no_show"):
            resp = self.client.post(
                f"/api/v1/reservations/{reservation_id}/{action}", headers=self.staff_other
            )
            self.assertEqual(resp.status_code, 403, resp.text)

    def test_student_forbidden(self) -> None:
        reservation_id = self._book("evening")
        for action in ("fulfill", "no_show"):
            resp = self.client.post(
                f"/api/v1/reservations/{reservation_id}/{action}", headers=self.student
            )
            self.assertEqual(resp.status_code, 403, resp.text)


if __name__ == "__main__":
    unittest.main()
