"""Agent 标准化动作层 + 二次确认编排测试。

覆盖：
- 动作目录完整性（全部动作 requires_confirmation=True、模块覆盖）；
- 参数校验边界（缺参、类型、枚举、范围、正则、额外字段）；
- 未确认不执行、确认原子一次、并发确认只执行一次、过期/取消/跨用户/权限复核；
- 各业务模块动作正常流程（工单/报修/预约/失物/公告/文档/反馈/看板/会话/问答）；
- MySQL 模式用户管理动作（新建/列表/修改/重置密码/不能改自己）。

运行：cd backend && python -m unittest tests.test_agent_actions -v
"""

from __future__ import annotations

import asyncio
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services import agent_actions  # noqa: E402
from app.services import lostfound as lf_service  # noqa: E402
from app.services import notices as notice_service  # noqa: E402
from app.services import repairs as repair_service  # noqa: E402
from app.services import reservations as reservation_service  # noqa: E402
from app.services import tickets as ticket_service  # noqa: E402
from app.services.agent_actions import (  # noqa: E402
    ACTIONS,
    ActionError,
    validate_action_params,
)
from app.services.auth import AuthUser, auth_tokens  # noqa: E402
from app.services.confirmations import confirmation_store  # noqa: E402
from app.services.container import build_services  # noqa: E402
from app.services.llm import FakeLLM  # noqa: E402
from tests.test_admin_users import (  # noqa: E402
    ADMIN_NAME,
    MYSQL_URL,
    cleanup_test_users,
    create_user,
    mysql_available,
    token_for as db_token_for,
)
from tests.test_review_fixes import make_settings  # noqa: E402

TOMORROW = (date.today() + timedelta(days=1)).isoformat()
FAKE_ANSWER = "根据《学生宿舍管理规定》第二章，学生宿舍晚上 23:00 熄灯。"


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


class ActionCatalogTests(unittest.TestCase):
    def test_registry_invariants_and_module_coverage(self) -> None:
        self.assertGreaterEqual(len(ACTIONS), 40)
        expected_modules = {
            "online_users",
            "tickets",
            "repairs",
            "reservations",
            "lostfound",
            "notices",
            "documents",
            "admin_users",
            "admin_analytics",
            "admin_feedback",
            "conversations",
            "chat",
        }
        self.assertTrue(expected_modules.issubset({a.module for a in ACTIONS.values()}))
        for name, action in ACTIONS.items():
            self.assertEqual(action.name, name)
            self.assertTrue(action.requires_confirmation, "所有动作必须强制确认")
            self.assertEqual(action.parameters.get("type"), "object")
            self.assertTrue(callable(action.handler))
            self.assertRegex(name, r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")

    def test_list_actions_reports_allowed_by_permission(self) -> None:
        settings = make_settings(auth_required=True, dev_mode=False)
        student = AuthUser(id=2, username="student", nickname="学生", role="student")
        admin = AuthUser(id=1, username="admin", nickname="管理员", role="admin")
        student_actions = {item["name"]: item for item in agent_actions.list_actions(student, settings)}
        admin_actions = {item["name"]: item for item in agent_actions.list_actions(admin, settings)}
        self.assertEqual(len(student_actions), len(ACTIONS))
        self.assertTrue(all(item["requires_confirmation"] for item in student_actions.values()))
        self.assertFalse(student_actions["online_users.list"]["allowed"])
        self.assertFalse(student_actions["online_users.kick"]["allowed"])
        self.assertTrue(student_actions["tickets.create"]["allowed"])
        self.assertTrue(admin_actions["online_users.kick"]["allowed"])
        self.assertTrue(admin_actions["admin_users.create"]["allowed"])


class ParameterValidationTests(unittest.TestCase):
    def test_missing_required_rejected(self) -> None:
        schema = ACTIONS["tickets.create"].parameters
        with self.assertRaises(ActionError) as ctx:
            validate_action_params(schema, {"title": "只有标题"})
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("description", ctx.exception.message)

    def test_type_enum_range_pattern_and_extra_checked(self) -> None:
        tickets_schema = ACTIONS["tickets.create"].parameters
        with self.assertRaises(ActionError):
            validate_action_params(tickets_schema, {"title": 123, "description": "x"})
        with self.assertRaises(ActionError):
            validate_action_params(
                tickets_schema,
                {"title": "t", "description": "d", "unexpected": 1},
            )

        res_schema = ACTIONS["reservations.create"].parameters
        with self.assertRaises(ActionError):
            validate_action_params(
                res_schema, {"location_id": 1, "res_date": "2026/01/01", "slot": "morning"}
            )
        with self.assertRaises(ActionError):
            validate_action_params(
                res_schema, {"location_id": 1, "res_date": TOMORROW, "slot": "midnight"}
            )
        with self.assertRaises(ActionError):
            validate_action_params(
                res_schema, {"location_id": 0, "res_date": TOMORROW, "slot": "morning"}
            )
        # bool 不能被当作整数接受
        update_schema = ACTIONS["admin_users.update"].parameters
        with self.assertRaises(ActionError):
            validate_action_params(update_schema, {"user_id": 1, "status": True})

    def test_defaults_and_array_item_validation(self) -> None:
        schema = ACTIONS["tickets.create"].parameters
        cleaned = validate_action_params(schema, {"title": "t", "description": "d"})
        self.assertEqual(cleaned["category"], "其他")

        lf_schema = ACTIONS["lostfound.create"].parameters
        with self.assertRaises(ActionError):
            validate_action_params(
                lf_schema,
                {
                    "kind": "lost",
                    "title": "丢失校园卡",
                    "description": "在图书馆三楼丢失校园卡一张，请拾到者联系我。",
                    "contact": "QQ 123456",
                    "image_urls": [123],
                },
            )
        good = validate_action_params(
            ACTIONS["notices.update"].parameters, {"notice_id": 1, "title": "新标题"}
        )
        self.assertNotIn("is_pinned", good, "未传的可选字段不能被默认值覆盖")
        cleared = validate_action_params(
            ACTIONS["notices.update"].parameters, {"notice_id": 1, "expires_at": None}
        )
        self.assertIn("expires_at", cleared)
        self.assertIsNone(cleared["expires_at"], "nullable 字段应保留显式 null")

    def test_unlink_upload_handles_missing_path(self) -> None:
        from app.api.v1.documents import _unlink_upload

        _unlink_upload(None)
        _unlink_upload("")


class AgentApiBase(unittest.TestCase):
    def setUp(self) -> None:
        confirmation_store.clear()
        auth_tokens.clear_sessions()
        ticket_service.clear_mock_tickets()
        repair_service.clear_mock_repairs()
        reservation_service.clear_mock_reservations()
        lf_service.clear_mock_lostfound()
        notice_service.clear_mock_notices()
        self.settings = make_settings()
        self.settings.auth_required = True
        self.settings.dev_mode = False
        self.services = build_services(self.settings)
        self.services.llm = FakeLLM(FAKE_ANSWER)
        self.client = TestClient(create_app(self.settings, services=self.services))
        self.admin = headers(token_for(1, "admin", "admin"))
        self.student = headers(token_for(2, "student", "student"))
        self.other_student = headers(token_for(3, "other", "student"))
        self.staff_ticket = headers(token_for(30, "staff_ticket", "staff", "ticket"))
        self.staff_notice = headers(token_for(31, "staff_notice", "staff", "notice"))
        self.staff_lf = headers(token_for(32, "staff_lf", "staff", "lostfound"))
        self.staff_res = headers(token_for(33, "staff_res", "staff", "reservation"))

    def invoke(self, who: dict[str, str], action: str, params: dict | None = None):
        return self.client.post(
            f"/api/v1/agent/actions/{action}/invoke",
            json={"params": params or {}},
            headers=who,
        )

    def confirm(self, who: dict[str, str], cid: str):
        return self.client.post(f"/api/v1/agent/confirmations/{cid}/confirm", headers=who)

    def cancel(self, who: dict[str, str], cid: str):
        return self.client.post(f"/api/v1/agent/confirmations/{cid}/cancel", headers=who)

    def run_ok(self, who: dict[str, str], action: str, params: dict | None = None) -> dict:
        pending = self.invoke(who, action, params)
        self.assertEqual(pending.status_code, 200, pending.text)
        body = pending.json()
        self.assertEqual(body["status"], "pending")
        self.assertTrue(body["requires_confirmation"])
        done = self.confirm(who, body["confirmation_id"])
        self.assertEqual(done.status_code, 200, done.text)
        payload = done.json()
        self.assertEqual(payload["status"], "executed", payload)
        return payload


class AgentConfirmationApiTests(AgentApiBase):
    def test_auth_required_and_unknown_resources(self) -> None:
        self.assertEqual(self.client.get("/api/v1/agent/actions").status_code, 401)
        self.assertEqual(
            self.client.post("/api/v1/agent/actions/tickets.create/invoke", json={"params": {}}).status_code,
            401,
        )
        self.assertEqual(
            self.invoke(self.student, "no.such.action").status_code, 404
        )
        self.assertEqual(
            self.client.get("/api/v1/agent/confirmations/not-exist", headers=self.student).status_code,
            404,
        )
        self.assertEqual(self.confirm(self.student, "not-exist").status_code, 404)
        self.assertEqual(self.cancel(self.student, "not-exist").status_code, 404)

    def test_sync_handler_executes_off_event_loop(self) -> None:
        """确认阶段的同步 handler 必须在线程池执行，不能阻塞事件循环。"""
        from app.services.agent_actions import register_action

        confirmation_store.clear()
        seen: dict[str, int] = {}

        def slow_handler(ctx, params):  # noqa: ARG001
            seen["handler_thread"] = threading.get_ident()
            time.sleep(0.05)
            return {"ok": True}

        action_name = "test.sync_probe"
        ACTIONS.pop(action_name, None)
        register_action(
            name=action_name,
            title="同步探针",
            description="验证同步 handler 不阻塞事件循环",
            module="test",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            handler=slow_handler,
        )
        try:
            async def scenario():
                loop_thread = threading.get_ident()
                user = AuthUser(id=2, username="student", nickname="student", role="student")
                pending = agent_actions.invoke_action(
                    self.settings, self.services, user, action_name, {}
                )
                done = await agent_actions.confirm_action(
                    self.settings, self.services, user, pending["confirmation_id"]
                )
                return loop_thread, done

            loop_thread, done = asyncio.run(scenario())
        finally:
            ACTIONS.pop(action_name, None)
        self.assertEqual(done["status"], "executed")
        self.assertNotEqual(
            seen["handler_thread"],
            loop_thread,
            "同步 handler 应在线程池执行，而非事件循环线程",
        )

    def test_cancelled_handler_marks_confirmation_failed(self) -> None:
        """执行中被取消（CancelledError 属于 BaseException）也要回收 executing 状态。"""
        from app.services.agent_actions import register_action

        confirmation_store.clear()

        async def cancel_handler(ctx, params):  # noqa: ARG001
            raise asyncio.CancelledError()

        action_name = "test.cancel_probe"
        ACTIONS.pop(action_name, None)
        register_action(
            name=action_name,
            title="取消探针",
            description="验证取消时确认状态回收",
            module="test",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            handler=cancel_handler,
        )
        try:
            user = AuthUser(id=2, username="student", nickname="student", role="student")
            pending = agent_actions.invoke_action(
                self.settings, self.services, user, action_name, {}
            )
            cid = pending["confirmation_id"]
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(
                    agent_actions.confirm_action(self.settings, self.services, user, cid)
                )
            record = confirmation_store.get(cid)
            self.assertEqual(record.status, "failed")
            self.assertIn("执行被中断", record.error or "")
        finally:
            ACTIONS.pop(action_name, None)

    def test_list_actions_and_validation_before_creating_confirmation(self) -> None:
        listed = self.client.get("/api/v1/agent/actions", headers=self.student)
        self.assertEqual(listed.status_code, 200, listed.text)
        body = listed.json()
        self.assertEqual(body["total"], len(ACTIONS))
        self.assertTrue(all(item["requires_confirmation"] for item in body["items"]))
        by_name = {item["name"]: item for item in body["items"]}
        self.assertFalse(by_name["online_users.list"]["allowed"])
        self.assertTrue(by_name["tickets.create"]["allowed"])

        bad = self.invoke(self.student, "tickets.create", {"title": "缺描述"})
        self.assertEqual(bad.status_code, 400, bad.text)
        extra = self.invoke(
            self.student,
            "tickets.create",
            {"title": "标题", "description": "描述内容", "extra": 1},
        )
        self.assertEqual(extra.status_code, 400, extra.text)
        self.assertEqual(confirmation_store.count(), 0, "校验失败不应生成确认请求")

    def test_invoke_does_not_execute_until_confirmed(self) -> None:
        before = self.client.get("/api/v1/tickets", headers=self.student).json()["total"]
        pending = self.invoke(
            self.student,
            "tickets.create",
            {"title": "宿舍夜归被锁门外", "description": "今晚十一点被锁门外，希望协调处理。", "category": "宿舍"},
        )
        self.assertEqual(pending.status_code, 200, pending.text)
        body = pending.json()
        cid = body["confirmation_id"]
        self.assertEqual(body["status"], "pending")
        self.assertIn("宿舍夜归被锁门外", body["summary"])
        self.assertIn("tickets.create", body["action"])

        # 未确认前业务状态完全不变
        self.assertEqual(
            self.client.get("/api/v1/tickets", headers=self.student).json()["total"], before
        )
        self.assertEqual(confirmation_store.count("pending"), 1)

        status = self.client.get(f"/api/v1/agent/confirmations/{cid}", headers=self.student)
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["status"], "pending")

        done = self.confirm(self.student, cid)
        self.assertEqual(done.status_code, 200, done.text)
        payload = done.json()
        self.assertEqual(payload["status"], "executed")
        self.assertTrue(payload["result"]["ticket_no"].startswith("T"))
        self.assertEqual(
            self.client.get("/api/v1/tickets", headers=self.student).json()["total"], before + 1
        )

        # 重复确认/已执行后取消都被拒绝
        self.assertEqual(self.confirm(self.student, cid).status_code, 409)
        self.assertEqual(self.cancel(self.student, cid).status_code, 409)
        final = self.client.get(f"/api/v1/agent/confirmations/{cid}", headers=self.student).json()
        self.assertEqual(final["status"], "executed")
        self.assertEqual(final["result"]["ticket_no"], payload["result"]["ticket_no"])

    def test_cancel_prevents_execution(self) -> None:
        pending = self.invoke(
            self.admin, "notices.create", {"title": "待取消公告", "content": "内容", "status": "draft"}
        ).json()
        cid = pending["confirmation_id"]
        cancelled = self.cancel(self.admin, cid)
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()["status"], "cancelled")
        denied = self.confirm(self.admin, cid)
        self.assertEqual(denied.status_code, 409, denied.text)
        # 再次取消也 409
        self.assertEqual(self.cancel(self.admin, cid).status_code, 409)
        notices = self.client.get("/api/v1/notices", headers=self.admin).json()
        self.assertFalse(any(item["title"] == "待取消公告" for item in notices))

    def test_permission_boundaries_at_invoke(self) -> None:
        cases = [
            (self.student, "online_users.list", {}),
            (self.student, "online_users.kick", {"session_id": "abc"}),
            (self.student, "admin_users.create", {"username": "hack_1", "password": "Passw0rd!23"}),
            (self.student, "lostfound.review", {"item_id": 1, "action": "approve"}),
            (self.student, "admin_analytics.overview", {}),
            (self.staff_ticket, "online_users.list", {}),
            (self.staff_ticket, "notices.create", {"title": "x", "content": "y"}),
        ]
        for who, action, params in cases:
            with self.subTest(action=action):
                resp = self.invoke(who, action, params)
                self.assertEqual(resp.status_code, 403, resp.text)
        self.assertEqual(confirmation_store.count(), 0, "越权发起不应留下确认请求")

        # 有对应业务域的 staff 可正常发起（先取消，不执行）
        allowed = self.invoke(
            self.staff_lf, "lostfound.review", {"item_id": 1, "action": "approve"}
        )
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.cancel(self.staff_lf, allowed.json()["confirmation_id"])

    def test_cross_user_cannot_read_confirm_or_cancel(self) -> None:
        cid = self.invoke(
            self.student, "tickets.create", {"title": "跨用户测试", "description": "描述内容足够长"}
        ).json()["confirmation_id"]
        for intruder in (self.other_student, self.admin):
            self.assertEqual(
                self.client.get(f"/api/v1/agent/confirmations/{cid}", headers=intruder).status_code,
                404,
            )
            self.assertEqual(self.confirm(intruder, cid).status_code, 404)
            self.assertEqual(self.cancel(intruder, cid).status_code, 404)
        self.assertEqual(confirmation_store.get(cid).status, "pending")
        self.assertEqual(self.cancel(self.student, cid).status_code, 200)

    def test_permission_rechecked_on_confirm(self) -> None:
        item = ticket_service.get_ticket(
            self.settings,
            1,
            2,
            is_admin=False,
        )
        self.assertIsNone(item)
        ticket_service.create_ticket(
            self.settings, 2, "权限复核工单", "描述内容足够长，用于测试权限复核。", "宿舍"
        )
        listed, _ = ticket_service.list_tickets(self.settings, user_id=2, is_admin=False)
        ticket_id = listed[0]["id"]
        cid = self.invoke(
            self.staff_ticket,
            "tickets.transition",
            {"ticket_id": ticket_id, "action": "accept"},
        ).json()["confirmation_id"]

        # 模拟发起后权限被收回：同一用户 ID，但不再拥有 ticket 业务域
        restricted = AuthUser(
            id=30, username="staff_ticket", nickname="staff_ticket", role="staff", staff_scope=""
        )
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(
                agent_actions.confirm_action(self.settings, self.services, restricted, cid)
            )
        self.assertEqual(ctx.exception.status_code, 403)
        record = confirmation_store.get(cid)
        self.assertEqual(record.status, "failed")
        self.assertIn("工单", record.error or "")
        # 业务状态未被改动
        detail = ticket_service.get_ticket(self.settings, ticket_id, 1, is_admin=True)
        self.assertEqual(detail["status"], "open")

    def test_expired_confirmation_returns_410(self) -> None:
        cid = self.invoke(
            self.student, "tickets.create", {"title": "过期测试", "description": "描述内容足够长"}
        ).json()["confirmation_id"]
        with confirmation_store._lock:  # noqa: SLF001 —— 测试模拟过期
            confirmation_store._records[cid].expires_at = time.time() - 1
        self.assertEqual(self.confirm(self.student, cid).status_code, 410)
        self.assertEqual(self.cancel(self.student, cid).status_code, 410)
        record = self.client.get(f"/api/v1/agent/confirmations/{cid}", headers=self.student).json()
        self.assertEqual(record["status"], "expired")

    def test_handler_failure_marks_failed(self) -> None:
        cid = self.invoke(
            self.admin, "tickets.transition", {"ticket_id": 999999, "action": "accept"}
        ).json()["confirmation_id"]
        resp = self.confirm(self.admin, cid)
        self.assertEqual(resp.status_code, 404, resp.text)
        record = self.client.get(f"/api/v1/agent/confirmations/{cid}", headers=self.admin).json()
        self.assertEqual(record["status"], "failed")
        self.assertIn("工单不存在", record["error"] or "")
        self.assertIsNone(record["result"])
        self.assertEqual(self.confirm(self.admin, cid).status_code, 409)

    def test_concurrent_confirmation_executes_only_once(self) -> None:
        cid = self.invoke(
            self.student, "tickets.create", {"title": "并发确认工单", "description": "描述内容足够长"}
        ).json()["confirmation_id"]
        student_user = AuthUser(id=2, username="student", nickname="student", role="student")
        barrier = threading.Barrier(10)
        lock = threading.Lock()
        success = 0
        conflicts = 0

        def worker(_: int) -> None:
            nonlocal success, conflicts
            barrier.wait(timeout=5)
            try:
                asyncio.run(
                    agent_actions.confirm_action(self.settings, self.services, student_user, cid)
                )
            except HTTPException as exc:
                with lock:
                    conflicts += 1 if exc.status_code == 409 else 0
                return
            with lock:
                success += 1

        with ThreadPoolExecutor(max_workers=10) as pool:
            list(pool.map(worker, range(10)))
        self.assertEqual(success, 1, "并发确认只应执行一次")
        self.assertEqual(conflicts, 9)
        _, total = ticket_service.list_tickets(self.settings, user_id=2, is_admin=False)
        self.assertEqual(total, 1, "业务副作用只能发生一次")

    def test_preview_never_exposes_passwords(self) -> None:
        pending = self.invoke(
            self.admin,
            "admin_users.create",
            {
                "username": "new_staff",
                "password": "Super-Secret-Pass-2026!",
                "role": "staff",
                "staff_scope": "ticket",
            },
        )
        self.assertEqual(pending.status_code, 200, pending.text)
        body = pending.json()
        self.assertNotIn("Super-Secret-Pass-2026!", pending.text, "响应任何位置都不应含明文密码")
        self.assertEqual(body["params"]["password"], "***")
        self.assertIn("new_staff", body["summary"])
        cid = body["confirmation_id"]
        fetched = self.client.get(f"/api/v1/agent/confirmations/{cid}", headers=self.admin)
        self.assertNotIn("Super-Secret-Pass-2026!", fetched.text)
        self.cancel(self.admin, cid)

    def test_notices_date_validation_and_nullable_clear(self) -> None:
        # 格式非法：invoke 阶段即被 schema pattern 拦截
        bad_format = self.invoke(
            self.admin,
            "notices.create",
            {"title": "非法日期", "content": "正文", "expires_at": "not-a-date"},
        )
        self.assertEqual(bad_format.status_code, 400, bad_format.text)

        # 日历非法（2026-13-99）：confirm 阶段显式校验拒绝，且不落库
        bad_calendar = self.invoke(
            self.admin,
            "notices.create",
            {"title": "非法日期2", "content": "正文", "expires_at": "2026-13-99"},
        )
        self.assertEqual(bad_calendar.status_code, 200, bad_calendar.text)
        cid = bad_calendar.json()["confirmation_id"]
        denied = self.confirm(self.admin, cid)
        self.assertEqual(denied.status_code, 400, denied.text)
        record = self.client.get(f"/api/v1/agent/confirmations/{cid}", headers=self.admin).json()
        self.assertEqual(record["status"], "failed")
        self.assertIn("时间格式", record["error"] or "")
        notices = self.client.get("/api/v1/notices", headers=self.admin).json()
        self.assertFalse(any(item["title"] == "非法日期2" for item in notices))

        # 正常创建后：非法更新 400 且原有效期保持不变
        created = self.run_ok(
            self.admin,
            "notices.create",
            {"title": "有效期公告", "content": "正文", "expires_at": "2026-12-31 23:59:59"},
        )
        notice_id = created["result"]["id"]
        self.assertEqual(created["result"]["expires_at"], "2026-12-31 23:59:59")

        bad_update = self.invoke(
            self.admin, "notices.update", {"notice_id": notice_id, "expires_at": "not-a-date"}
        )
        self.assertEqual(bad_update.status_code, 400, bad_update.text)
        bad_cal_update = self.invoke(
            self.admin, "notices.update", {"notice_id": notice_id, "expires_at": "2026-13-99"}
        )
        self.assertEqual(bad_cal_update.status_code, 200)
        self.assertEqual(
            self.confirm(self.admin, bad_cal_update.json()["confirmation_id"]).status_code, 400
        )
        kept = self.run_ok(self.admin, "notices.get", {"notice_id": notice_id})
        self.assertEqual(kept["result"]["expires_at"], "2026-12-31 23:59:59")

        # 显式 null 允许清空有效期（与 REST 语义对齐）
        cleared = self.run_ok(
            self.admin, "notices.update", {"notice_id": notice_id, "expires_at": None}
        )
        self.assertIsNone(cleared["result"]["expires_at"])

    def test_dict_error_detail_is_normalized(self) -> None:
        reservation_service.create_reservation(
            self.settings, 10, location_id=2, res_date=TOMORROW, slot="morning"
        )
        pending = self.invoke(
            self.student,
            "reservations.create",
            {"location_id": 2, "res_date": TOMORROW, "slot": "morning"},
        ).json()
        conflict = self.confirm(self.student, pending["confirmation_id"])
        self.assertEqual(conflict.status_code, 409, conflict.text)
        record = self.client.get(
            f"/api/v1/agent/confirmations/{pending['confirmation_id']}", headers=self.student
        ).json()
        self.assertEqual(record["status"], "failed")
        self.assertNotIn("{'", record["error"] or "")
        self.assertIn("已约满", record["error"] or "")

    def test_chat_ask_uses_rate_limiter_and_releases(self) -> None:
        class FakeLimiter:
            def __init__(self, allow_daily: bool = True, allow_acquire: bool = True) -> None:
                self.allow_daily = allow_daily
                self.allow_acquire = allow_acquire
                self.daily_calls = 0
                self.acquire_calls = 0
                self.release_calls = 0

            def hit_daily(self, key: str):
                self.daily_calls += 1
                return self.allow_daily, 0

            def acquire(self, key: str) -> bool:
                self.acquire_calls += 1
                return self.allow_acquire

            def release(self, key: str) -> None:
                self.release_calls += 1

        student_user = AuthUser(id=2, username="student", nickname="student", role="student")
        settings = self.settings

        def new_pending() -> str:
            resp = self.invoke(self.student, "chat.ask", {"query": "宿舍晚上几点熄灯？"})
            self.assertEqual(resp.status_code, 200, resp.text)
            return resp.json()["confirmation_id"]

        # 每日配额用尽 → 429，且未占用并发名额
        denied_daily = FakeLimiter(allow_daily=False)
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(
                agent_actions.confirm_action(
                    settings, self.services, student_user, new_pending(), limiter=denied_daily
                )
            )
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertEqual(denied_daily.acquire_calls, 0)
        self.assertEqual(denied_daily.release_calls, 0)

        # 并发名额已被占用 → 429
        denied_acquire = FakeLimiter(allow_acquire=False)
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(
                agent_actions.confirm_action(
                    settings, self.services, student_user, new_pending(), limiter=denied_acquire
                )
            )
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertEqual(denied_acquire.release_calls, 0)

        # 正常执行：获取并释放并发名额
        limiter = FakeLimiter()
        done = asyncio.run(
            agent_actions.confirm_action(
                settings, self.services, student_user, new_pending(), limiter=limiter
            )
        )
        self.assertEqual(done["status"], "executed")
        self.assertEqual((limiter.daily_calls, limiter.acquire_calls, limiter.release_calls), (1, 1, 1))


class AgentBusinessFlowTests(AgentApiBase):
    def test_tickets_flow_and_scope(self) -> None:
        created = self.run_ok(
            self.student,
            "tickets.create",
            {"title": "食堂窗口标识不清", "description": "二楼窗口标识模糊，希望更换。", "category": "食堂"},
        )
        ticket_no = created["result"]["ticket_no"]
        listed = self.run_ok(self.staff_ticket, "tickets.list", {"limit": 10})
        self.assertGreaterEqual(listed["result"]["total"], 1)
        ticket_id = next(
            item["id"] for item in listed["result"]["items"] if item["ticket_no"] == ticket_no
        )
        detail = self.run_ok(self.staff_ticket, "tickets.get", {"ticket_id": ticket_id})
        self.assertEqual(detail["result"]["status"], "open")
        accepted = self.run_ok(
            self.staff_ticket,
            "tickets.transition",
            {"ticket_id": ticket_id, "action": "accept"},
        )
        self.assertEqual(accepted["result"]["status"], "processing")
        self.assertEqual(accepted["result"]["handler_id"], 30)
        closed = self.run_ok(
            self.staff_ticket,
            "tickets.transition",
            {"ticket_id": ticket_id, "action": "close", "remark": "已联系食堂更换标识"},
        )
        self.assertEqual(closed["result"]["status"], "closed")

        # 学生不能流转：确认阶段由 service 拒绝（403）
        cid = self.invoke(
            self.student, "tickets.transition", {"ticket_id": ticket_id, "action": "accept"}
        ).json()["confirmation_id"]
        denied = self.confirm(self.student, cid)
        self.assertEqual(denied.status_code, 403, denied.text)

    def test_repairs_flow(self) -> None:
        created = self.run_ok(
            self.student,
            "repairs.create",
            {
                "title": "卫生间水龙头漏水",
                "description": "水龙头关不严，一直在滴水，地面全是水。",
                "category": "water_power",
                "building": "12栋",
                "room": "305",
                "contact": "13800000000",
            },
        )
        repair_id = created["result"]["id"]
        self.assertEqual(created["result"]["status"], "pending")
        processed = self.run_ok(
            self.admin,
            "repairs.transition",
            {"repair_id": repair_id, "action": "process", "remark": "已派后勤师傅上门处理"},
        )
        self.assertEqual(processed["result"]["status"], "processing")
        own = self.run_ok(self.student, "repairs.get", {"repair_id": repair_id})
        self.assertEqual(own["result"]["id"], repair_id)
        listed = self.run_ok(self.admin, "repairs.list", {"limit": 10})
        self.assertTrue(any(item["id"] == repair_id for item in listed["result"]))

    def test_reservations_flow_and_permission_boundary(self) -> None:
        locations = self.run_ok(self.student, "reservations.locations")
        self.assertGreaterEqual(len(locations["result"]), 1)
        location_id = locations["result"][0]["id"]
        availability = self.run_ok(
            self.student, "reservations.availability", {"location_id": location_id, "date": TOMORROW}
        )
        self.assertEqual(len(availability["result"]["slots"]), 3)

        booked = self.run_ok(
            self.student,
            "reservations.create",
            {"location_id": location_id, "res_date": TOMORROW, "slot": "morning"},
        )
        reservation_id = booked["result"]["id"]
        listed = self.run_ok(self.student, "reservations.list")
        self.assertTrue(any(item["id"] == reservation_id for item in listed["result"]))

        fulfilled = self.run_ok(
            self.staff_res,
            "reservations.transition",
            {"reservation_id": reservation_id, "action": "fulfill"},
        )
        self.assertEqual(fulfilled["result"]["status"], "fulfilled")

        # 学生无权执行 fulfill：确认阶段 403
        second = self.run_ok(
            self.student,
            "reservations.create",
            {"location_id": location_id, "res_date": TOMORROW, "slot": "evening"},
        )
        cid = self.invoke(
            self.student,
            "reservations.transition",
            {"reservation_id": second["result"]["id"], "action": "no_show"},
        ).json()["confirmation_id"]
        self.assertEqual(self.confirm(self.student, cid).status_code, 403)

        # 管理员不能通过代理预约
        cid2 = self.invoke(
            self.admin,
            "reservations.create",
            {"location_id": location_id, "res_date": TOMORROW, "slot": "afternoon"},
        ).json()["confirmation_id"]
        self.assertEqual(self.confirm(self.admin, cid2).status_code, 403)

    def test_lostfound_flow_and_scope(self) -> None:
        created = self.run_ok(
            self.student,
            "lostfound.create",
            {
                "kind": "found",
                "title": "捡到一张校园卡",
                "description": "在图书馆三楼捡到校园卡一张，姓名已打码，请失主带着证明来认领。",
                "location": "图书馆三楼",
                "contact": "QQ 123456",
            },
        )
        item_id = created["result"]["id"]
        self.assertEqual(created["result"]["status"], "pending_review")

        pending = self.run_ok(self.staff_lf, "lostfound.list", {"scope": "pending"})
        self.assertTrue(any(item["id"] == item_id for item in pending["result"]))
        approved = self.run_ok(
            self.staff_lf, "lostfound.review", {"item_id": item_id, "action": "approve"}
        )
        self.assertEqual(approved["result"]["status"], "published")
        detail = self.run_ok(self.student, "lostfound.get", {"item_id": item_id})
        self.assertEqual(detail["result"]["id"], item_id)
        resolved = self.run_ok(self.student, "lostfound.resolve", {"item_id": item_id})
        self.assertEqual(resolved["result"]["status"], "resolved")

    def test_notices_flow(self) -> None:
        created = self.run_ok(
            self.admin,
            "notices.create",
            {"title": "关于本周六停水的通知", "content": "本周六 8:00-12:00 停水检修。", "status": "draft"},
        )
        notice_id = created["result"]["id"]
        updated = self.run_ok(
            self.admin,
            "notices.update",
            {"notice_id": notice_id, "status": "published", "title": "关于本周六停水的通知（更新）"},
        )
        self.assertEqual(updated["result"]["status"], "published")
        self.assertIn("更新", updated["result"]["title"])
        got = self.run_ok(self.student, "notices.get", {"notice_id": notice_id})
        self.assertEqual(got["result"]["id"], notice_id)
        listed = self.run_ok(self.student, "notices.list", {"keyword": "停水"})
        self.assertTrue(any(item["id"] == notice_id for item in listed["result"]))
        self.assertEqual(len(self.run_ok(self.student, "notices.categories")["result"]), 6)
        self.run_ok(self.student, "notices.banner", {"limit": 3})
        deleted = self.run_ok(self.admin, "notices.delete", {"notice_id": notice_id})
        self.assertTrue(deleted["result"]["deleted"])

        # staff(notice) 也能发布
        by_staff = self.run_ok(
            self.staff_notice, "notices.create", {"title": "公告业务处理人发布", "content": "正文"}
        )
        self.assertEqual(by_staff["result"]["title"], "公告业务处理人发布")

    def test_documents_mock_mode_error_mapping(self) -> None:
        cid = self.invoke(self.admin, "documents.list").json()["confirmation_id"]
        resp = self.confirm(self.admin, cid)
        self.assertEqual(resp.status_code, 400, resp.text)
        record = self.client.get(f"/api/v1/agent/confirmations/{cid}", headers=self.admin).json()
        self.assertEqual(record["status"], "failed")
        self.assertIn("MYSQL_URL", record["error"] or "")

        # 学生无 knowledge 域，发起即 403
        self.assertEqual(self.invoke(self.student, "documents.delete", {"document_id": 1}).status_code, 403)
        cid2 = self.invoke(
            self.admin, "documents.delete", {"document_id": 1}
        ).json()["confirmation_id"]
        self.assertEqual(self.confirm(self.admin, cid2).status_code, 400)

    def test_admin_feedback_and_analytics_mock_error_mapping(self) -> None:
        for action, params in (
            ("admin_feedback.list", {}),
            ("admin_unmatched.list", {}),
            ("admin_analytics.overview", {}),
        ):
            with self.subTest(action=action):
                pending = self.invoke(self.admin, action, params)
                self.assertEqual(pending.status_code, 200, pending.text)
                resp = self.confirm(self.admin, pending.json()["confirmation_id"])
                self.assertEqual(resp.status_code, 503, resp.text)

    def test_profile_update_flow(self) -> None:
        updated = self.run_ok(
            self.student,
            "profile.update",
            {"education_level": "undergraduate", "college": "人工智能学院", "grade": "2024"},
        )
        self.assertEqual(updated["result"]["college"], "人工智能学院")
        self.assertEqual(updated["result"]["education_level"], "undergraduate")

    def test_chat_conversations_and_feedback_flow(self) -> None:
        asked = self.run_ok(self.student, "chat.ask", {"query": "宿舍晚上几点熄灯？"})
        self.assertIn("熄灯", asked["result"]["answer"])
        conversation_id = asked["result"]["conversation_id"]
        self.assertIsNotNone(conversation_id)

        listed = self.run_ok(self.student, "conversations.list", {"limit": 10})
        self.assertGreaterEqual(listed["result"]["total"], 1)
        detail = self.run_ok(
            self.student, "conversations.get", {"conversation_id": conversation_id}
        )
        self.assertEqual(detail["result"]["id"], conversation_id)

        message_id = asked["result"].get("message_id")
        if message_id:
            feedback = self.run_ok(
                self.student, "messages.feedback", {"message_id": message_id, "rating": 1, "comment": "回答准确"}
            )
            self.assertEqual(feedback["result"]["rating"], 1)

        # 他用户不能读取该会话：确认阶段 404
        cid = self.invoke(
            self.other_student, "conversations.get", {"conversation_id": conversation_id}
        ).json()["confirmation_id"]
        self.assertEqual(self.confirm(self.other_student, cid).status_code, 404)


@unittest.skipUnless(mysql_available(), "本机 MySQL / school_rules_rag 不可用，跳过集成测试")
class AgentMySqlAdminUserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cleanup_test_users()

    @classmethod
    def tearDownClass(cls) -> None:
        cleanup_test_users()

    def setUp(self) -> None:
        cleanup_test_users()
        confirmation_store.clear()
        auth_tokens.clear_sessions()
        self.admin_id = create_user(ADMIN_NAME, "admin")
        self.settings = Settings(
            llm_mode="fake",
            mysql_url=MYSQL_URL,
            auth_required=True,
            dev_mode=False,
        )
        services = build_services(self.settings)
        services.llm = FakeLLM(FAKE_ANSWER)
        self.client = TestClient(create_app(self.settings, services=services))
        self.admin = headers(db_token_for(self.admin_id, ADMIN_NAME, "admin"))

    def _run_ok(self, who: dict[str, str], action: str, params: dict) -> dict:
        pending = self.client.post(
            f"/api/v1/agent/actions/{action}/invoke", json={"params": params}, headers=who
        )
        self.assertEqual(pending.status_code, 200, pending.text)
        done = self.client.post(
            f"/api/v1/agent/confirmations/{pending.json()['confirmation_id']}/confirm",
            headers=who,
        )
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(done.json()["status"], "executed")
        return done.json()

    def test_admin_users_actions_full_flow(self) -> None:
        created = self._run_ok(
            self.admin,
            "admin_users.create",
            {
                "username": "uitest_agent_staff",
                "password": "NewStaff-Pass-2026!",
                "role": "staff",
                "staff_scope": "notice,ticket,ticket",
            },
        )
        staff = created["result"]
        self.assertEqual(staff["role"], "staff")
        self.assertEqual(staff["staff_scope"], "ticket,notice")
        self.assertNotIn("password", staff)

        listed = self._run_ok(
            self.admin, "admin_users.list", {"keyword": "uitest_agent_staff"}
        )
        self.assertEqual(listed["result"]["total"], 1)

        updated = self._run_ok(
            self.admin,
            "admin_users.update",
            {"user_id": staff["id"], "role": "staff", "staff_scope": "notice"},
        )
        self.assertEqual(updated["result"]["staff_scope"], "notice")

        reset = self._run_ok(
            self.admin,
            "admin_users.reset_password",
            {"user_id": staff["id"], "new_password": "Reset-Pass-2026!"},
        )
        self.assertTrue(reset["result"]["tokens_revoked"])

        # 边界：管理员改自己的角色/业务域 → 确认阶段 400
        pending = self.client.post(
            "/api/v1/agent/actions/admin_users.update/invoke",
            json={"params": {"user_id": self.admin_id, "role": "staff", "staff_scope": "ticket"}},
            headers=self.admin,
        )
        self.assertEqual(pending.status_code, 200, pending.text)
        denied = self.client.post(
            f"/api/v1/agent/confirmations/{pending.json()['confirmation_id']}/confirm",
            headers=self.admin,
        )
        self.assertEqual(denied.status_code, 400, denied.text)


if __name__ == "__main__":
    unittest.main()
