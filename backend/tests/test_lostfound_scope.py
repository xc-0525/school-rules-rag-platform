"""失物招领业务域（lostfound）权限回归测试。

覆盖：带域 staff 可看待审列表/详情、审批与代确认解决；无该域 staff 与学生一律 403。
运行：cd backend && python -m unittest tests.test_lostfound_scope -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402
from app.services import lostfound as lf_service  # noqa: E402
from app.services.auth import AuthUser, auth_tokens  # noqa: E402
from app.services.container import build_services  # noqa: E402
from app.services.llm import FakeLLM  # noqa: E402
from tests.test_review_fixes import make_settings  # noqa: E402

PAYLOAD = {
    "kind": "found",
    "title": "捡到一张校园卡",
    "description": "在图书馆三楼捡到校园卡一张，姓名已打码，请失主带着证明来认领。",
    "location": "图书馆三楼",
    "contact": "QQ 123456",
}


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


class LostFoundScopeApiTests(unittest.TestCase):
    def setUp(self) -> None:
        lf_service.clear_mock_lostfound()
        settings = make_settings()
        settings.auth_required = True
        settings.dev_mode = False
        services = build_services(settings)
        services.llm = FakeLLM()
        self.client = TestClient(create_app(settings, services=services))
        self.student = headers(token_for(2, "student", "student"))
        self.other_student = headers(token_for(3, "other", "student"))
        self.staff_lf = headers(token_for(20, "staff_lf", "staff", "lostfound"))
        self.staff_other = headers(token_for(21, "staff_other", "staff", "ticket"))

    def _submit(self) -> int:
        resp = self.client.post("/api/v1/lost-found", json=PAYLOAD, headers=self.student)
        self.assertEqual(resp.status_code, 201, resp.text)
        return int(resp.json()["id"])

    def test_staff_with_scope_sees_pending_and_approves(self) -> None:
        item_id = self._submit()

        pending = self.client.get("/api/v1/lost-found?scope=pending", headers=self.staff_lf)
        self.assertEqual(pending.status_code, 200, pending.text)
        self.assertIn(item_id, [item["id"] for item in pending.json()])

        detail = self.client.get(f"/api/v1/lost-found/{item_id}", headers=self.staff_lf)
        self.assertEqual(detail.status_code, 200, detail.text)

        approved = self.client.post(
            f"/api/v1/lost-found/{item_id}/review",
            json={"action": "approve"},
            headers=self.staff_lf,
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["status"], "published")

    def test_staff_with_scope_can_resolve(self) -> None:
        item_id = self._submit()
        approved = self.client.post(
            f"/api/v1/lost-found/{item_id}/review",
            json={"action": "approve"},
            headers=self.staff_lf,
        )
        self.assertEqual(approved.status_code, 200, approved.text)

        resolved = self.client.post(
            f"/api/v1/lost-found/{item_id}/resolve", headers=self.staff_lf
        )
        self.assertEqual(resolved.status_code, 200, resolved.text)
        self.assertEqual(resolved.json()["status"], "resolved")

    def test_staff_without_scope_forbidden(self) -> None:
        item_id = self._submit()
        self.assertEqual(
            self.client.get(
                "/api/v1/lost-found?scope=pending", headers=self.staff_other
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/lost-found/{item_id}/review",
                json={"action": "approve"},
                headers=self.staff_other,
            ).status_code,
            403,
        )
        # 未发布条目详情不可见（不暴露存在性）；发布后也不能代确认（非发布人）
        self.assertEqual(
            self.client.get(f"/api/v1/lost-found/{item_id}", headers=self.staff_other).status_code,
            404,
        )
        self.client.post(
            f"/api/v1/lost-found/{item_id}/review",
            json={"action": "approve"},
            headers=self.staff_lf,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/lost-found/{item_id}/resolve", headers=self.staff_other
            ).status_code,
            404,
        )

    def test_student_forbidden(self) -> None:
        item_id = self._submit()
        self.assertEqual(
            self.client.get("/api/v1/lost-found?scope=pending", headers=self.student).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/lost-found/{item_id}/review",
                json={"action": "approve"},
                headers=self.student,
            ).status_code,
            403,
        )
        # 学生不能代他人确认解决
        self.client.post(
            f"/api/v1/lost-found/{item_id}/review",
            json={"action": "approve"},
            headers=self.staff_lf,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/lost-found/{item_id}/resolve", headers=self.other_student
            ).status_code,
            404,
        )
        # 发布人本人可以确认解决
        resolved = self.client.post(
            f"/api/v1/lost-found/{item_id}/resolve", headers=self.student
        )
        self.assertEqual(resolved.status_code, 200, resolved.text)


if __name__ == "__main__":
    unittest.main()
