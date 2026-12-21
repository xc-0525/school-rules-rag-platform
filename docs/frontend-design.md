# 前端设计说明（Vue3 + Vite）

> 对应代码：`frontend/`；后端：`backend/app`（FastAPI，默认 8000）。
> 启动：`scripts/start_frontend.ps1`（或 `cd frontend && npm install && npm run dev`）。

## 1. 技术选型

| 层 | 选择 | 理由 |
| --- | --- | --- |
| 框架 | Vue 3（`<script setup>`） | 课程要求 + 生态成熟、上手快 |
| 构建 | Vite 6 | 启动快，自带的 dev proxy 解决跨域 |
| UI | Element Plus | 表格、对话框、时间线等组件齐全，答辩界面体面 |
| 状态 | Pinia | 会话状态（conversation_id / messages）跨页面共享 |
| 路由 | Vue Router 4 | 四个页面 + history 模式 |
| 渲染 | markdown-it（关闭 raw HTML） | 大模型输出 Markdown 安全渲染 |
| 流式 | 原生 `fetch` + `ReadableStream` 解析 SSE | 不引入额外 SDK，事件与后端一一对应 |

## 2. 页面与能力

| 路由 | 页面 | 能力 |
| --- | --- | --- |
| `/login` | 登录 / 注册 | 学生/业务处理人/管理员登录；注册 tab 自助创建学生账号，成功后自动登录；token 存 localStorage |
| `/chat` | 智能问答 | SSE 流式回答；Agent 轨迹时间线；来源引用卡片；点赞/点踩；新对话；缓存/拒答/降级标签 |
| `/history` | 会话历史 | 会话列表、消息详情、继续对话（后端按登录用户隔离） |
| `/documents` | 文档管理 | 上传 `.md/.txt/.pdf`（文本或 base64 JSON）、列表、删除（管理员或带 knowledge 业务域的 staff） |
| `/notices` | 校园公告 | 公告列表/置顶/生效期（管理员或 notice 业务域可管理） |
| `/services` | 校园服务 | 寝室报修、图书馆预约、失物招领、转人工工单（按角色与 staff_scope 页签/操作显隐；预约支持履约/违约） |
| `/admin/users` | 用户管理（仅 admin） | 用户分页检索、新建账号、改角色/业务域/状态、重置密码 |
| `/admin/dashboard` | 运营看板（仅 admin） | 会话/工单/反馈/未命中统计 |
| `/admin/tickets` | 工单处理（admin 或 staff: ticket） | 工单列表、受理/驳回/关闭 |
| `/admin/feedback` | 反馈工作台（仅 admin） | 用户反馈处理 |
| `/admin/online-users` | 在线用户（仅 admin） | 在线会话/活跃窗口统计、强制下线（二次确认） |
| `/about` | 关于与状态 | `/health` 运行模式、Agent 图节点/控制结构、接口一览、演示要点 |

## 3. 登录鉴权

- 登录：`POST /api/v1/auth/login` → 返回 token + 用户信息（含 `role` 与 `staff_scope`）；预置账号 `admin`（管理员）、`student`（学生），
  `staff`（业务处理人）由管理员在「用户管理 → 新建账号」创建并分配业务域；初始密码见项目交付说明（不写入仓库）。
- 注册：`POST /api/v1/auth/register`（用户名 3-20 位字母/数字/下划线，密码 ≥6 位），默认 student 角色，
  注册成功直接返回 token 自动登录；`ALLOW_REGISTRATION=0` 可关闭注册（前端仍显示 tab，后端返回 403）。
- 前端：token 存 localStorage，`api/client.ts` 的所有 REST 请求和 `api/sse.ts` 的 SSE 请求都会自动带
  `Authorization: Bearer <token>`；收到 401 时清除本地会话并跳转 `/login`。
- 路由守卫：未登录访问业务页会重定向登录；已登录访问 `/login` 会按角色回到落地页（admin→用户管理/看板，staff→自己业务域的首个可用页面，student→`/chat`）；`requiresAdmin` 页面仅管理员可进，`requiresScope` 页面要求管理员或对应业务域 staff，无权限时回落到落地页。
- 后端：`AUTH_REQUIRED=1`（`start_backend.ps1` 默认开启）时所有业务接口需登录；
  文档/公告/反馈/在线用户等按角色与业务域鉴权；会话列表/详情按 token 用户隔离。
- 退出：`POST /api/v1/auth/logout` 使当前 token 失效。
- Agent 动作确认：所有代理动作必须经用户确认才执行；前端用通用原子组件 `ConfirmActionDialog.vue` + `composables/useConfirmation.ts` 统一“发起 → 确认/取消 → 回调”，自动脱敏 `password/token/secret` 等参数；在线用户强制下线、用户管理启用/禁用已复用。

## 4. SSE 事件映射

后端 `POST /api/v1/chat`（`stream=true`）返回：

| 事件 | 前端处理 |
| --- | --- |
| `meta` | 设置来源列表、缓存命中标记 |
| `trace` | 追加到当前回答的轨迹数组，驱动时间线 |
| `tool` | 工具调用事件：`tool_start/tool_end`，在轨迹面板显示“选择工具 → 参数 → 结果” |
| `delta` | 追加到回答正文（打字机效果） |
| `done` | 写入最终答案、来源、耗时、runtime（步数/检索轮数/重生成次数）；刷新 `conversation_id` 并回填消息 ID |
| `error` | 显示错误信息，结束 pending 状态 |

`frontend/src/api/sse.ts` 负责按 `\n\n` 切分事件帧、`event:`/`data:` 解析，不依赖第三方库。

## 5. Agent 轨迹面板

`AgentTrace.vue` 把 `trace` 事件还原成可读时间线：

- 节点 `start/end` → 「运行中 → 完成 + 耗时」；
- `route` → 「选择 / 循环」标签 + `from → to（原因）`；
- 顶部汇总 `steps`、`retrieval_round`、`regen_count`；
- 对 `parallel` / `selection` / `loop` 控制结构分别打标签，答辩时可直接对照图设计讲。

## 6. 文档上传（不依赖 python-multipart）

- `.md/.txt`：前端 `File.text()` → `content` 字段；
- `.pdf`：`File.arrayBuffer()` → base64 → `content_base64` 字段；
- 统一走 `POST /api/v1/documents/upload`（JSON），因此**不需要安装 python-multipart**；
- 若后端安装了 python-multipart，会额外出现 `/documents/upload-file`，但前端不依赖它；
- 上传需要后端真实模式（`VECTOR_MODE=qdrant` + Neo4j 已启动）；失败会显示后端返回的具体原因
  （如 Neo4j 不可用、扫描件需要 OCR）。

## 7. 目录结构

```text
frontend/
├── index.html
├── vite.config.ts          # /api、/health 代理到 127.0.0.1:8000
├── src/
│   ├── main.ts / App.vue
│   ├── styles.css
│   ├── types.ts
│   ├── api/client.ts       # REST 客户端（自动带 Bearer token）
│   ├── api/sse.ts          # SSE 流解析（自动带 Bearer token）
│   ├── utils/session.ts    # token / 用户信息 localStorage 存取
│   ├── utils/permissions.ts # 业务域判定、菜单/路由可见性与落地页
│   ├── stores/auth.ts      # Pinia：登录态、角色与 staff_scope
│   ├── stores/chat.ts      # Pinia：会话与消息
│   ├── components/
│   │   ├── AgentTrace.vue
│   │   ├── MessageBubble.vue
│   │   ├── SourceList.vue
│   │   └── ConfirmActionDialog.vue # 通用确认弹窗（纯展示、参数脱敏）
│   ├── composables/
│   │   └── useConfirmation.ts # 通用确认流程（发起→确认/取消→结果，业务无关）
│   └── views/
│       ├── LoginView.vue / ChatView.vue / HistoryView.vue
│       ├── DocumentsView.vue / NoticesView.vue / ServicesView.vue / AboutView.vue
│       └── UserAdminView.vue / DashboardView.vue / TicketAdminView.vue
│           / FeedbackAdminView.vue / OnlineUsersView.vue
```

## 8. 已知限制

- token 为 HMAC-SHA256 无状态签名（默认 8 小时）；配置 `AUTH_TOKEN_SECRET` 后重启/多 worker 仍有效，但登出吊销表、在线会话表与 Agent 确认请求表为进程内存储（单 worker 适用；多 worker 需共享存储）；尚未实现刷新令牌；
- 注册未做邮箱验证/验证码/审核，仅适合课程演示；管理员账号只能预置、不能自助注册；
- 权限为三角色（student/staff/admin）+ 六业务域（repair/ticket/reservation/lostfound/notice/knowledge），看板/反馈/用户管理/在线用户等仍仅管理员；
- 会话历史无删除入口（后端暂未提供删除会话接口）；
- 生产构建包较大（Element Plus 全量引入），课程演示用 dev server 即可；
- 演示前请确保后端 `/health` 的 `vector_ready=true`，否则首个问题会等待 BGE 预热。
