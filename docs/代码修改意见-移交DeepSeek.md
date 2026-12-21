# 代码修改意见（移交 DeepSeek 执行）

> 基线：`main`（feat/staff-rbac 合并后，2026-12-21）。三角色分权改造已入库但**未收尾**，合并时已知 5 个红测试。
> 配套背景：[`市场对标与功能差距分析.md`](市场对标与功能差距分析.md)（§4 缺口清单 G1–G14、§5 代码级缺陷 D1–D10）。

---

## 0. 执行环境与硬约束

- 解释器：`G:\DevEnv\Python\Python314\python.exe`（全局）。仓库根的 `.venv` 是空壳（只有标准库），**不要用它**。
- 跑全量测试（项目用 unittest，没有 pytest）：

  ```powershell
  cd backend; & 'G:\DevEnv\Python\Python314\python.exe' -m unittest discover -s tests
  ```

  当前基线：351 项，**5 红（见 §1）+ 4 跳过**（Neo4j/OCR/dist 等环境跳过，属正常）。
- MySQL 迁移（幂等；改动 users 表结构相关代码后必须跑）：

  ```powershell
  cd backend; & 'G:\DevEnv\Python\Python314\python.exe' scripts/apply_extension_migration.py
  ```

- 约束：
  1. 不新增第三方依赖；
  2. 不改 `app/core/config.py` 既有默认值语义（`ENABLE_DOCS` 收紧是有意为之，见 §1.2）；
  3. **修一项跑一次全量测试，保持「修一项绿一项」**；
  4. 前端改动后 `cd frontend; npm run build`，并人工过一遍 登录 → 菜单 → 对应页面。

---

## 1. P0-A：先清 5 个红测试（合并时已知）

### 1.1 反馈工作台无限递归（2 红：ERROR）

- 位置：`backend/app/api/v1/admin_feedback.py:26-28`
- 现状：`ensure_feedback_admin` 函数体调用了自己（本轮重命名时漏改函数体），任何请求 → RecursionError → 500，DEV_MODE 也救不了（递归发生在任何判断之前）。
- 修法：函数体改为调用集中权限模块的 `ensure_admin(user)`——文件顶部已 `from app.core.permissions import ensure_admin`，直接用导入名即可。

  ```python
  def ensure_feedback_admin(user: AuthUser) -> None:
      # 反馈工作台保持"仅系统管理员"，本轮不开放给 knowledge 业务域
      ensure_admin(user)
  ```

- 验收：`tests/test_feedback_workbench.py` 的 `test_admin_only`（期望 403）、`test_mock_mode_reports_mysql_missing`（期望 503）转绿。

### 1.2 docs 开关语义变更后 3 个旧测试未对齐（3 红：FAIL）

- 背景：`backend/app/main.py` 的 `/docs` `/redoc` `/openapi.json` 改由 `settings.docs_enabled` 控制（环境变量 `ENABLE_DOCS`，`from_env` 默认跟随 `not AUTH_REQUIRED`）——这是有意的安全收紧，**不要改回**。
- 根因：三个测试直接构造 `Settings(...)`（不经过 `from_env`），`docs_enabled` 拿到 dataclass 默认值 `False`，于是 dev 场景 `/docs` 也 404。
- 涉及用例：
  - `backend/tests/security/test_static_guards.py:256` `test_dev_still_has_docs`（`self._client(auth_required=False)` 构造链）
  - `backend/tests/test_workflow.py:239` `test_serve_frontend_single_port_mode`
  - `backend/tests/test_workflow.py:273` `test_openapi_contains_multipart_route_when_installed`
- 修法（推荐）：在测试构造 Settings 的位置显式补 `docs_enabled=not auth_required`（或该场景直接 `docs_enabled=True`），与 `from_env` 的默认规则对齐；**不改生产默认值**。
- 验收：3 个用例转绿，全量回到 351 全绿（4 个环境跳过除外）。

---

## 2. P0-B：三角色分权收尾（本轮完成约 60%）

已落地：`student/staff/admin` 三角色 + `staff_scope` 业务域（repair/ticket/reservation/lostfound/notice/knowledge）；集中判定在 `backend/app/core/permissions.py`（`ensure_scope` / `has_scope`）；token 已带 `sc` 字段；迁移已入库（`sql/migrations/011_staff_scope.sql` + `apply_extension_migration.py` 的 `ENUM_MODIFIES`）。剩余四件事：

### 2.1 reservation 业务域未接线（后端）

- 现状：`backend/app/api/v1/reservations.py` 的流转（`:117`，fulfill/no_show 只传 `is_admin`）与列表（`:61`）都不认 staff；`services/reservations.py` 无 `can_manage` 参数。staff 分了 reservation 域也办不了活。
- 修法：**照抄 repairs.py 的范式**——路由层传 `can_manage=user.has_scope("reservation")`；service 层 list/get/transition 加 `can_manage: bool = False`，`full_access = is_admin or can_manage`，替换全部判权点（含 `handler_id` 记账）。fulfill / no_show 属「处理人动作」，放行 full_access。
- 验收：新增 API 级用例：staff(带 reservation 域) fulfill 成功；staff(无该域) 403；student 403。

### 2.2 lostfound 业务域未接线（后端）

- 现状：`backend/app/api/v1/lostfound.py:60` pending 列表仅 admin；`:99-100` 审批硬编码 `if not user.is_admin: raise 403`；`:126` resolve 只传 is_admin。
- 修法：同样接 `has_scope("lostfound")`——审批与 pending 列表放行 admin 或带域 staff；resolve 维持「发布人或管理员或带域 staff」。service 层照 repairs 范式加 `can_manage`。
- 验收：同 2.1 三态用例。

### 2.3 前端完全不认识 staff（演示断链，感知最重）

- 现状：`frontend/src/router/index.ts:87` 守卫只认 `role==='admin'`，staff 被当学生挡在所有管理页外；全前端 grep `staff|staff_scope` 零匹配；`UserAdminView.vue` 没有业务域编辑（后端 `/api/v1/admin/users` 的 `staff_scope` 字段已就绪，登录与 `/me` 响应也已返回）。
- 修法：
  1. 路由守卫：给路由 meta 加 `requiresScope`（对应 permissions.py 六域），守卫判定「admin 或 staff_scope 含该域」；现有 `requiresAdmin` 页面逐个映射（工单处理→ticket、看板/反馈→暂保持 admin）；
  2. 菜单按 role + staff_scope 显隐：staff 只见自己域的页面；
  3. `frontend/src/views/UserAdminView.vue`：角色下拉增加 staff，选中时出现业务域多选（中文标签：寝室报修/转人工工单/图书馆预约/失物招领审核/校园公告/知识库文档），提交拼逗号串进 `staff_scope`；列表展示已有域；空域提交会被后端 400（「业务处理人必须至少分配一个业务域」），前端也要先拦；
  4. staff 登录后落地页：默认进自己域的第一个可用页面，而不是被守卫踢回。
- 验收：staff(域=ticket) 登录 → 能进工单处理页并流转工单；staff(域=notice) 看不到工单处理入口；UserAdminView 能建 staff 并分配域。

### 2.4 权限回归测试补齐（当前零覆盖）

- 必补用例（`backend/tests/`，风格照 `test_admin_users.py`）：
  1. staff 带 ticket 域：list 看全部、transition 成功、`handler_id` 记为该 staff；
  2. staff 无域 / student：transition 抛 403（`TicketPermissionError` 路径）；
  3. 管理员改 staff 业务域 → 旧 token 请求被拒（吊销生效；`services/users.py` 已把域变化计入 `changing_privilege`）;
  4. admin 对自己改角色/域被 400 拦截（现有「不能改自己」用例扩展 staff_scope 维度）；
  5. `normalize_staff_scope`：非法值 400、去重、按白名单顺序输出。
- 验收：以上全绿且全量无回归。

---

## 3. P1：市场对标缺口（P0 清完再做）

完整对标见对标文档 §4。建议执行顺序与落点：

| 序 | 缺口 | 落点 |
|---|---|---|
| 1 | G5/D8 审计日志 | 中间件记录管理侧写操作 → `audit_logs` 表 + `/api/v1/admin/audit`；documents/notices/admin_users/admin_feedback 写入口全过一遍；可与 2.4 一起验收 |
| 2 | G2/D4 解析任务状态机 | `ingest_tasks` 表 + 后台线程消费 + 前端轮询；拆 `backend/app/api/v1/documents.py:162` 的 `_ingest_upload` 同步解析 |
| 3 | G1 分段管理 | `GET/PATCH /api/v1/documents/{id}/chunks`（编辑/禁用/重建），chunks 表已有 |
| 4 | G3 检索调试 | `POST /api/v1/admin/retrieval-test`，复用现有检索节点返回各阶段召回与分数 |
| 5 | G6/D10 会话删除/改名 | conversations 加 PATCH/DELETE（软删） |
| 6 | G4 评测留存 | `backend/scripts/evaluate.py` 加 `--save` 写 `eval_runs`，看板留一次对比 |

---

## 4. P2：已知工程缺陷（有余力再说）

D1 localStorage 存 token、D2 限流/吊销/缓存在进程内存（多副本失效）、D3 LLM 无重试无备用模型、D5 文档列表无分页、D6 无 CI、D7 迁移无版本表、D9 服务状态变更不触达——逐项见对标文档 §5 的编号与修法，按编号执行即可。

---

*执行完成后请回报：修改文件清单、全量测试结果（应 351 全绿）、迁移是否新增版本。*
