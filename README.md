# 基于 FastAPI 和 Vue 的校园服务智能问答系统的设计与实现

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Vue](https://img.shields.io/badge/Vue3-4FC08D?logo=vue.js&logoColor=white)
![MySQL](https://img.shields.io/badge/MySQL-8.0-4479A1?logo=mysql&logoColor=white)
![Neo4j](https://img.shields.io/badge/Neo4j-5.x-4581C3?logo=neo4j&logoColor=white)
![Qdrant](https://img.shields.io/badge/Qdrant-1.x-FF9900?logo=qdrant&logoColor=white)
![License](https://img.shields.io/badge/License-Apache%202.0-blue)

> 毕业设计（2026.09 - 至今）· 独立开发
> **题目定稿：《基于 FastAPI 和 Vue 的校园服务智能问答系统的设计与实现》**（原题目《基于 RAG 与多智能体协作的校纪校规问答平台》，变更记录见 [`docs/选题与名称记录.md`](docs/选题与名称记录.md)）。
> 面向高校学生的校园服务垂直领域问答系统（以校纪校规为核心语料，覆盖图书馆、食堂、校园卡、医疗、心理、就业、场馆等校园服务事项）：以 **GraphRAG + 多智能体协作** 为核心，融合向量语义召回与知识图谱主题关联扩展（条款→主题→相邻条款，1 跳），并通过证据约束机制抑制大模型幻觉。

🔗 项目地址：<https://github.com/xc-0525/school-rules-rag-platform>

---

## 📌 当前进度（2026-12-21 更新）

> **两套可运行版本**：
> 1. **极简版** [`backend/main.py`](backend/main.py)：单文件 MVP，Mock 双 Agent + DeepSeek 流式，40 项冒烟检查通过；
> 2. **v2 正式工程** [`backend/app/`](backend/app/)：自研 Agent 图引擎（15 节点 / 并行·选择·循环 / SSE 轨迹 / Tool Calling + 多轮记忆）+ 真实 MySQL 落库 + 会话历史 + 真实 Qdrant（本地嵌入式 + 本地 BGE）+ 真实 Neo4j 图谱 + 真实 DeepSeek，**全链路已端到端跑通**。

| 模块 | 当前状态 | 代码位置 |
| --- | --- | --- |
| 极简版主循环 `POST /chat` | ✅ 可直接运行 | [`backend/main.py`](backend/main.py) |
| v2 Agent 图引擎（15 节点，并行/选择/循环） | ✅ 已完成，SSE 实时输出轨迹 | [`backend/app/agents/`](backend/app/agents/) |
| Tool Calling + 多轮记忆 | ✅ 13 个工具（7 只读 + 6 写操作草稿）+ LLM 自主选工具 + 追问改写 | [`backend/app/agents/tools.py`](backend/app/agents/tools.py) |
| v2 真实向量检索（Qdrant 本地嵌入式 + BGE-small-zh） | ✅ 已实测（512 维，检索约 0.05s/次） | [`backend/app/services/stores.py`](backend/app/services/stores.py) |
| v2 MySQL 落库 / 会话历史 / 点赞点踩 | ✅ 16 张表 + 真实 DeepSeek 全链路通过 | [`backend/app/services/persistence.py`](backend/app/services/persistence.py) |
| v2 真实 Neo4j 图谱 | ✅ 已灌入真实语料（21 篇校规 / 498 条条款），双路召回已验证 | [`backend/app/services/stores.py`](backend/app/services/stores.py) |
| 校规文档入库流水线 | ✅ 解析 → MySQL → BGE → Qdrant → Neo4j（命令行 + 上传接口） | [`backend/scripts/ingest_rules.py`](backend/scripts/ingest_rules.py) |
| 文档上传 / 列表 / 详情 / 删除 API | ✅ `.md/.txt` + 文字版 PDF（base64）；扫描件自动 OCR（已实测，单页约 8s） | [`backend/app/api/v1/documents.py`](backend/app/api/v1/documents.py) |
| 校规真实语料 | ✅ 21 篇（武昌理工学院官网公开制度，含违纪处分/学籍/宿舍/奖助/图书馆/一卡通），由 `fetch_rules.py` 抓取清洗 | [`rules/wut/`](rules/README.md) |
| 语料抓取清洗脚本 | ✅ 三种页面模板抽取 → 去页面元信息 → 章节/条款结构化 → 输出可入库 Markdown | [`backend/scripts/fetch_rules.py`](backend/scripts/fetch_rules.py) |
| Vue3 前端（问答 / 轨迹 / 历史 / 文档 / 校园服务 / 管理端） | ✅ 已完成：SSE 流式问答 + Agent 轨迹 + 来源引用 + 会话历史 + 文档管理 + 校园服务/公告/工单处理/反馈工作台/运营看板/用户管理/在线用户 | [`frontend/`](frontend/) |
| 登录鉴权（student / staff / admin） | ✅ 登录页 + 学生自助注册 + Bearer token + 按用户隔离会话 + 三角色与 staff_scope 六业务域；文档/公告/反馈/在线用户等按角色与业务域鉴权 | [`backend/app/services/auth.py`](backend/app/services/auth.py) · [`backend/app/core/permissions.py`](backend/app/core/permissions.py) |
| 工单闭环（N-01） | ✅ 提交 → 受理 → 记录进展 → 关闭；关闭必填处理意见、学生端可见；越权 404 | [`backend/app/services/tickets.py`](backend/app/services/tickets.py) |
| 反馈与未命中工作台（N-25） | ✅ 点踩归因 → 已补语料 → 已复核；未命中问题按归一化聚合 | [`backend/app/services/feedback_admin.py`](backend/app/services/feedback_admin.py) |
| 运营看板（N-24） | ✅ 提问量/活跃/拒答率/点赞率/P50-P95 + 未命中 Top，60 秒缓存 | [`backend/app/services/analytics.py`](backend/app/services/analytics.py) |
| 身份画像（N-20） | ✅ 本科/专科口径分流；检索按文档适用对象过滤；未设置不硬猜 | [`backend/app/services/profile.py`](backend/app/services/profile.py) |
| 三角色分权（student / staff / admin） | ✅ `staff_scope` 六业务域（报修/工单/预约/失物/公告/知识库）；路由守卫 + 菜单显隐 + 落地页；管理员可在用户管理新建账号并分配业务域 | [`backend/app/core/permissions.py`](backend/app/core/permissions.py) · [`frontend/src/utils/permissions.ts`](frontend/src/utils/permissions.ts) |
| 在线用户（管理员） | ✅ 会话跟踪（登录登记/请求刷新/登出/吊销/强制下线移除）、活跃窗口统计、强制下线（二次确认） | [`backend/app/services/online_users.py`](backend/app/services/online_users.py) · [`frontend/src/views/OnlineUsersView.vue`](frontend/src/views/OnlineUsersView.vue) |
| Agent 标准化动作 + 原子确认 | ✅ 44 个动作统一注册（`/api/v1/agent/*`）；所有代理动作强制二次确认（状态机 + TTL + 原子领取 + 归属校验）；前端 `ConfirmActionDialog` + `useConfirmation` 一处定义多处复用 | [`backend/app/services/agent_actions.py`](backend/app/services/agent_actions.py) · [`backend/app/services/confirmations.py`](backend/app/services/confirmations.py) |
| 并发一致性加固 | ✅ 预约容量/工单幂等/报修日限/状态流转行锁修复；连接池与 IO 线程池可配置；死锁重试与 503 映射；MySQL 并发回归 10 项全绿，压测 6 项异常全部转 PASS、吞吐 +35%~+119% | [`backend/app/db/session.py`](backend/app/db/session.py) · [`docs/并发问题分析与重构方案.md`](docs/并发问题分析与重构方案.md) |
| Docker 公网部署 | 🟡 Dockerfile ×2 + Compose + 部署文档已就绪；配置已通过 `docker compose config` 校验，待启动 Docker daemon 做镜像构建实测 | [`docker-compose.yml`](docker-compose.yml) · [`docs/deploy-public.md`](docs/deploy-public.md) |
| 数据库建表脚本 | ✅ 已补齐，MySQL 8.0（11 基础表 + 5 迁移表，8.0.44 实测） | [`sql/init_mysql.sql`](sql/init_mysql.sql) |

**答辩演示启动顺序**：

```powershell
# 1) 启动 Neo4j（单独开一个窗口，保持运行）
powershell -ExecutionPolicy Bypass -File .\scripts\start_neo4j.ps1

# 2) 首次/更新校规文档时入库（BGE 首次加载约 2~3 分钟）
cd backend
python scripts/ingest_rules.py --reset          # 默认入库 rules/wut 真实语料

# 3) 启动后端（start_backend.ps1 默认 SERVE_FRONTEND=1，直接访问 http://127.0.0.1:8000 即可）
cd ..
powershell -ExecutionPolicy Bypass -File .\scripts\start_backend.ps1

# 4) 可选：前端开发模式（改前端代码/热更新时用；日常演示直接用 8000 即可）
powershell -ExecutionPolicy Bypass -File .\scripts\start_frontend.ps1
# 浏览器：http://127.0.0.1:5173
# 演示账号：admin（管理员）、student（学生）；业务处理人（staff）由管理员在「用户管理 → 新建账号」创建并分配业务域
# 初始口令由首启 seed 生成（启动日志打印一次，请立即修改），也可用 INIT_ADMIN_PASSWORD / INIT_STUDENT_PASSWORD 指定；旧固定口令已于 2026-11-07 作废（安全修复 P0-4）
# 登录页也支持自助注册（默认学生角色），可用新账号演示"自己的历史会话"
```

> 单端口模式需要先构建一次前端：`cd frontend; npm run build`（已构建过可跳过）；
> 后端会把 `frontend/dist` 挂到 `8000`，`/api`、`/docs`、`/health` 仍然照常可用。
> 若 `npm run build` 报 `[vite:esbuild-transpile] remove ...: Access is denied`（火绒 / 电脑管家会拦截临时目录里文件的删除），
> 把临时目录换到仓库内再构建即可（构建完可删掉 `.tmpbuild`）：
> `cd frontend; $env:TEMP="$PWD\.tmpbuild"; $env:TMP=$env:TEMP; npm run build`
> 注意：vite 构建开始时会先清空 `dist/`，构建失败就会留下**空目录**，此时 8000 根路径只会返回接口信息 JSON。
> 不设置 `SERVE_FRONTEND=1` 时，`http://127.0.0.1:8000/` 仍返回后端信息 JSON。

> **本地 nginx 单入口（http://localhost，80 端口）**：静态页由 nginx 容器托管，
> `/api`、`/health`、`/docs` 反向代理到宿主机 8000，复用本机 MySQL / Neo4j / Qdrant 的现有数据（不另起空库）。
> 配置文件是 [`frontend/nginx.local.conf`](frontend/nginx.local.conf)，首次需 `docker pull nginx:1.27-alpine`（约 50MB）。启动/重建容器：
>
> ```powershell
> docker rm -f school-rules-nginx 2>$null
> docker run -d --name school-rules-nginx --restart unless-stopped -p 80:80 --add-host=host.docker.internal:host-gateway -v "${PWD}\frontend\dist:/usr/share/nginx/html:ro" -v "${PWD}\frontend\nginx.local.conf:/etc/nginx/conf.d/default.conf:ro" nginx:1.27-alpine
> ```
>
> 装/改前端后执行 `npm run build` 即可，无需重建容器（dist 是挂载进去的）。
> `docker-compose.yml` 那套是完整生产栈（自带 mysql/neo4j/qdrant 容器和空数据卷，需要根目录 `.env` 与 `models/`），
> 本机日常演示用「start_backend.ps1 + 上面的 nginx 容器」即可。

> 手动启动：`cd backend; uvicorn app.main:app --port 8000`（默认 mock 模式，秒起，适合离线兜底）。
> 实际演示用 `start_backend.ps1` 时会自动设置 `AUTH_REQUIRED=1`（所有业务接口需带 Bearer token）。
> 当前测试：**449 项自动化用例**，MySQL 8.0 环境复跑 **449 项通过、4 项按环境跳过**（Neo4j/OCR/dist 等环境依赖跳过；覆盖图引擎 + SSE + MySQL 落库/历史/反馈 + 文档解析 + PDF + Neo4j 图谱 + 上传接口校验 + 登录/注册/鉴权/会话隔离 + Tool Calling/多轮记忆 + 三角色分权/业务域 + 在线用户 + Agent 标准化动作/确认状态机 + 用户管理 + 列表筛选 + 密码策略/日志脱敏 + MySQL 并发一致性 10 项）；
> 真实三库 + 真实 DeepSeek 已验证：答案同时带「知识图谱 · 文档/章节/条款」与「向量检索」两类来源。
> 并发与质量验证见：[压力测试报告-高并发暴力压力测试.md](docs/压力测试报告-高并发暴力压力测试.md) · [并发问题分析与重构方案.md](docs/并发问题分析与重构方案.md) · [测试覆盖报告-在线用户与Agent确认模块.md](docs/测试覆盖报告-在线用户与Agent确认模块.md)。
> 本轮已修复：降级答案不再进缓存、文档上传/删除后清空缓存、上传前预检 Neo4j 并在失败时回滚半成品、
> 图谱标题引用校验误判、启动脚本固定全局 Python；以及预约超卖/工单幂等重复/报修日限击穿/流转重复处理等并发缺陷。

### ⚠️ 已知限制与待补事项

1. **语料来源为官网公开页面**：`rules/wut/` 的 21 篇由 `scripts/fetch_rules.py` 抓取清洗，来源 URL 与抓取时间见 `rules/wut/_sources.json`；
   官网未公开整本《学生手册》，故为分项制度汇编；《学生管理规定》缺第十八至二十四条，同制度多版本并存（助学金金额口径不一致），
   详见 [`rules/README.md`](rules/README.md) 的"已知语料缺口"；
2. **扫描件 OCR 已可用但建议人工抽查**：`rapidocr_onnxruntime` + Pillow 已安装，实测单页约 8 秒；
   OCR 可能把「第1条」识别成「第1 条」（已做文本归一化修正），但真实扫描件的错字/页眉页脚仍需入库前抽查；
3. **未配置大模型 Key 时的行为**：问答不会整段失败——检索照常执行，生成节点降级为
   "模型不可用"提示文案，**提问记录仍按用户落库**（会话历史可查），响应里 `llm_failed=true`、
   `degraded=true`；前端在该条消息上显示"模型不可用"标签。填好 Key 重启后即可正常生成。
4. **登录令牌**：已改为无状态签名令牌（HMAC-SHA256，标准库实现，不引入新依赖），
   token 为 **HMAC-SHA256 无状态签名**（标准库实现，不依赖 PyJWT）；配置 `AUTH_TOKEN_SECRET` 后重启/多 worker 仍有效，**未配置时密钥为进程内随机值**，
   重启即失效（会在启动日志中告警）。登出用 jti 吊销表，多 worker 下按实例生效。
   仍未实现刷新令牌；注册未做邮箱验证/验证码/审核，适合课程演示，不适合直接公开上线；
   **鉴权默认开启**（`AUTH_REQUIRED=1`）：匿名只在显式 `DEV_MODE=1` 时放行，
   且使用独立的 `anonymous` 账号，不再回落 admin；
   **在线会话表（在线用户/强制下线）与 Agent 确认请求表均为进程内存储**：单进程部署完全可用，多 worker 部署需共享存储（Redis/DB）或使用单 worker + 粘性会话；
5. **Swagger UI 中的流式响应是“一次性显示”的**：想看打字机效果请用前端 <http://127.0.0.1:5173> 或 `curl -N`；
6. **“语义缓存”实际是问题归一化 + 精确匹配**：答辩时建议称“问题归一化缓存”，真正的向量语义缓存是后续计划；
7. 本地 MySQL 已从 5.5.11 升级到 **8.0.44**（服务名 `MySQL80`）：排序规则统一 `utf8mb4_0900_ai_ci`，
   旧 5.5 服务保留但设为**手动启动**，仅作回滚用；升级前的逻辑备份在 `.buildtmp/mysql-backup-20261211/`（已 gitignore）。

---

## 一、项目背景

学生在查询校园服务信息与校纪校规时长期面临三类痛点：

1. **信息分散** —— 规定散落在学籍管理、违纪处分、奖助学金、宿舍管理等多份 PDF/Word 文档中，缺乏统一入口；
2. **检索低效** —— 关键词检索难以匹配语义相近的表述，人工翻阅成本高；
3. **大模型幻觉** —— 通用大模型不掌握校内具体规定，容易编造条款，而校规场景对答案的**严谨性与可溯源性**要求极高。

本项目独立设计并实现了一套基于 **RAG（检索增强生成）与多智能体协作** 的垂直问答平台，将"向量语义检索 + 图谱关系推理 + 证据约束生成"结合，输出**带条款来源引用**的可靠回答。

## 二、核心特性

- **多库混合存储架构**：MySQL（业务数据 + 分块元数据）、Neo4j（校规知识图谱）、Qdrant（向量索引）三库分工，通过 `qdrant_point_id` 映射实现**数据溯源**。
- **多智能体协作编排**：设计"**检索 Agent → 图谱 Agent → 生成 Agent**"工作流，Qdrant 向量召回与 Neo4j 图谱检索并行执行，多路证据经 RRF 融合后统一交由生成 Agent 产出答案。
- **本地中文 Embedding**：使用本地部署的 `BGE-small-zh` 生成向量，数据不出校、调用零成本，适合中文校规文本。
- **防幻觉机制**：
  - 证据约束提示词，答案只能基于召回的条款片段生成；
  - 每条回答附带来源引用（文档、章节、分块 ID），支持逐条核对；
  - 对无证据支撑的问题触发"**拒答并引导人工咨询**"机制，杜绝编造。
- **高频问题归一化缓存**：对高频问题去掉标点/空格/大小写差异后精确匹配，命中即返回，降低 DeepSeek 调用延迟与成本（真正的向量语义缓存为后续计划）。
- **完整业务闭环**：多轮会话、问答记录、点赞/点踩反馈、文档上传与处理状态跟踪、标签分类、管理员公告、学生/管理员角色权限；2026-11 补齐工单流转、反馈归因、运营看板与身份画像（见 2.1）。

### 2.1 本轮新增（2026-11，四条 P0 扩展）

- **工单闭环**：学生提交 → 管理员受理/记录进展 → 关闭；关闭必须填写处理意见，学生端可见同一句话；学生只能看本人，越权统一 404。
- **反馈与未命中工作台**：点踩按 `pending → attributed → resolved → verified` 四态流转，归因与补语料说明必填；拒答问题按归一化文本聚合，可标记已补语料/忽略。
- **运营看板**：提问量、活跃用户、会话数、拒答率、点赞率、P50/P95、工具成功率、趋势、未命中 Top10、最近点踩；全部来自现有表，无额外埋点，60 秒进程内缓存。
- **身份画像**：用户可设本科/专科（随 token 下发，改资料换发 token）；文档入库标注适用对象，检索时同层次 + 通用文档才保留；未设置时在答案中说明口径差异。

新增接口：`GET/POST /api/v1/tickets`、`POST /api/v1/tickets/{id}/transition`、`GET /api/v1/admin/feedback`、`POST /api/v1/admin/feedback/{id}/transition`、`GET /api/v1/admin/unmatched`、`POST /api/v1/admin/unmatched/{hash}/mark`、`GET /api/v1/admin/stats/overview`、`PATCH /api/v1/auth/profile`。
数据库迁移：`sql/migrations/008-010`（列/索引/新表，只加不删，可重复执行；统一用 `backend/scripts/apply_extension_migration.py`）。

### 2.2 最新迭代（2026-12）

- **三角色分权**：`student / staff / admin` + `staff_scope` 六业务域（repair/ticket/reservation/lostfound/notice/knowledge）；集中权限判定在 `core/permissions.py`；前端路由守卫/菜单/落地页按角色与业务域显隐；管理员可在「用户管理 → 新建账号」直接创建业务处理人并分配业务域；用户管理支持启用/禁用/改角色/重置密码，业务域或角色变更后旧 token 立即失效。
- **在线用户**：管理员侧栏「在线用户」页面展示在线会话/用户数/最近活跃时间，支持活跃窗口筛选与强制下线；会话随登录登记、请求刷新、登出/禁用/改密/强踢自动失效。
- **Agent 标准化动作 + 原子确认**：44 个用户可操作能力统一注册为 `module.action` 并通过 `/api/v1/agent/actions` 暴露；`invoke` 仅生成待确认请求（不直接执行），必须由同一登录用户 `confirm` 后原子执行一次（TTL、归属校验、并发单次、取消/过期/执行失败状态机）；前端抽出纯展示原子组件 `ConfirmActionDialog.vue` 与组合式 `useConfirmation.ts`，在线用户「强制下线」与用户管理「启用/禁用」共用同一套确认逻辑。
- **并发一致性加固**：修复 MySQL 写路径并发缺陷——预约容量超卖、工单幂等重复、报修日限额击穿、状态流转/审核重复处理；统一使用用户行锁/目标行 `FOR UPDATE` 与首条 SQL 锁定读；连接池（默认 10+20/10s）与 IO 线程池（默认 64）可配置，退出释放连接池，死锁/超时映射 503；新增 `011_staff_scope.sql`、`012_concurrency_indexes.sql` 迁移与 `tests/test_concurrency_mysql.py`（10 项 MySQL 并发回归）。
- **质量与测试**：当前 449 项自动化用例（MySQL 8.0 复跑 449 通过、4 项环境跳过）；并发压测详见 [压力测试报告](docs/压力测试报告-高并发暴力压力测试.md) 与 [并发问题分析与重构方案](docs/并发问题分析与重构方案.md)。

## 三、系统架构

```mermaid
flowchart TB
    subgraph Client["前端层"]
        U[学生 / 管理员]
        FE["Vue3 + Vite<br/>会话问答 · 文档管理 · 公告反馈"]
    end

    subgraph Server["FastAPI 后端"]
        API["REST API / SSE 流式问答"]
        CACHE[(高频问题<br/>语义缓存)]
        subgraph Agents["多智能体编排层"]
            RA["检索 Agent<br/>向量语义召回"]
            GA["图谱 Agent<br/>主题关联扩展"]
            GE["生成 Agent<br/>证据约束生成 / 拒答判定"]
        end
    end

    subgraph Storage["混合存储层"]
        MYSQL[("MySQL<br/>业务数据 · 分块元数据 · ID 映射")]
        QDRANT[("Qdrant<br/>BGE 向量索引")]
        NEO4J[("Neo4j<br/>校规知识图谱")]
    end

    EMB["本地 BGE-small-zh<br/>Embedding 模型"]
    LLM["DeepSeek<br/>大语言模型"]

    U --> FE -->|"HTTP / SSE"| API
    API --> CACHE
    API --> RA & GA
    RA -->|"文本向量化"| EMB
    RA --> QDRANT
    GA --> NEO4J
    QDRANT -. "qdrant_point_id 映射" .- MYSQL
    RA -->|"证据片段"| GE
    GA -->|"关系路径"| GE
    GE -->|"证据约束 Prompt"| LLM
    GE -->|"问答记录 / sources"| MYSQL
```

### 问答工作流

```mermaid
flowchart LR
    Q[用户提问] --> C{语义缓存<br/>是否命中?}
    C -->|命中| A0[直接返回缓存答案]
    C -->|未命中| E[BGE-small-zh 向量化]
    E --> R[检索 Agent<br/>Qdrant 语义召回 Top-K 条款]
    Q --> G[图谱 Agent<br/>Neo4j 主题关联扩展]
    R --> M[多路证据融合<br/>映射回 MySQL 溯源]
    G --> M
    M --> J{证据是否充分?}
    J -->|否| X["拒答 + 引导人工咨询"]
    J -->|是| W[生成 Agent<br/>DeepSeek 证据约束生成]
    W --> A1[答案 + 条款来源引用]
    A1 --> S[写入语义缓存]
```

## 四、技术栈

| 层次 | 技术选型 |
| --- | --- |
| 前端 | Vue 3、Vite、TypeScript |
| 后端 | Python、FastAPI、SQLAlchemy、SSE 流式响应 |
| 关系数据库 | MySQL 8.0（InnoDB / utf8mb4） |
| 图数据库 | Neo4j 5.x（校规实体与关系、主题关联扩展） |
| 向量数据库 | Qdrant（BGE 向量存储与 ANN 检索） |
| Embedding | 本地 BGE-small-zh（中文向量模型） |
| 大模型 | DeepSeek（证据约束答案生成） |
| 智能体 | Multi-Agent 编排：检索 Agent / 图谱 Agent / 生成 Agent |

## 五、数据库设计

### 5.1 三库存储分工

| 存储 | 职责 | 说明 |
| --- | --- | --- |
| **MySQL** | 业务数据、文档/分块元数据、ID 映射 | 向量与图谱均**不冗余**存储于此，仅通过 ID 关联 |
| **Qdrant** | 分块向量及 ANN 索引 | 向量点 ID 回写 `chunks.qdrant_point_id` |
| **Neo4j** | 校规知识图谱（节点 + 关系） | 支撑实体关联查询与主题关联扩展（1 跳） |

**数据溯源链路**：

```text
Qdrant 向量点 → chunks.qdrant_point_id → chunks.document_id
            → documents（原始文件 / 章节）→ messages.sources（JSON）→ 前端来源引用
```

### 5.2 ER 关系

```mermaid
erDiagram
    users ||--o{ conversations : "发起"
    users ||--o{ documents : "上传"
    users ||--o{ feedback : "提交"
    users ||--o{ announcements : "发布"
    conversations ||--o{ messages : "包含"
    messages ||--o{ feedback : "接收"
    documents ||--o{ chunks : "切分为"
    documents ||--o{ document_tag_relations : ""
    document_tags ||--o{ document_tag_relations : ""
```

### 5.3 核心表一览（共 16 张）

| # | 表名 | 说明 | 关键字段 |
| --- | --- | --- | --- |
| 1 | `users` | 用户表 | `username` 唯一、`password`（PBKDF2-SHA256）、`role`（student/admin）、`status` |
| 2 | `conversations` | 会话表（一次连续多轮问答） | `user_id`、`title`、`updated_at` |
| 3 | `messages` | 问答记录表 | `role`、`content`、`sources`（来源 JSON）、`tokens` |
| 4 | `documents` | 校规文档表（PDF/Word/TXT） | `file_path`、`chunk_count`、`status`（pending/processing/done/failed） |
| 5 | `chunks` | 文档分块表（**Qdrant 映射**） | `qdrant_point_id` 唯一、`chapter`、`chunk_index` |
| 6 | `feedback` | 用户反馈表 | `message_id`、`rating`（1 赞 / -1 踩）、`comment` |
| 7 | `announcements` | 公告表 | `title`、`is_pinned`、`status`（发布/草稿） |
| 8 | `document_tags` | 文档标签表（入库时按条款主题自动打标） | `name` 唯一（学籍管理、违纪处分等） |
| 9 | `document_tag_relations` | 文档-标签关联表（多对多） | `document_id` + `tag_id` 联合唯一 |
| 10 | `tickets` | 转人工/投诉工单表（`create_ticket` Tool 写入） | `ticket_no` 唯一、`status`（open/processing/closed） |
| 11 | `tool_call_logs` | Tool Calling 审计日志（Agent 可观测性） | `run_id`、`tool_name`、`arguments`、`success`、`latency_ms` |
| 12 | `repair_requests` | 寝室报修表 | `status`（pending/processing/completed/closed）、`building`、`room` |
| 13 | `reservable_locations` | 可预约位置（容量模型） | `name`、`zone`、`capacity` |
| 14 | `location_reservations` | 座位预约记录 | `location_id`、`res_date`、`slot`、`status` |
| 15 | `lost_found_items` | 失物招领条目 | `kind`（lost/found）、`status`（先审后发） |
| 16 | `unmatched_marks` | 未命中问题处理标记 | `query_hash` 主键、`status`、`remark` |

> 建表脚本：`sql/init_mysql.sql`（MySQL 8.0+，utf8mb4 / `utf8mb4_0900_ai_ci` / InnoDB，含外键级联、索引与种子数据）。
> 已在本地 MySQL 8.0.44 上实测通过：11 张基础表 + 5 张迁移表 = 16 张；6 个默认标签；
> 账号由 `backend/scripts/seed_users.py` 首启生成（不再在 SQL 中内嵌口令哈希）。

### 5.4 初始化数据

- 默认账号：`admin`（管理员）、`student`（学生）；密码为 PBKDF2-SHA256 哈希（见 `app/core/security.py`），
  初始密码见项目交付说明、不写入仓库，**上线前请务必修改密码**
- 默认文档标签：学籍管理、违纪处分、奖助学金、宿舍管理、教学管理、校园安全

## 六、快速开始

> 项目现在有**两套可运行版本**：6.2 的极简版（零数据库依赖）和 6.3 起的 v2 正式工程（真实 MySQL + Qdrant/BGE，Neo4j 待接入）。
> 答辩演示建议用 v2；现场若外部依赖异常，可随时切回极简版或把 v2 切到 Mock 模式。

### 6.1 环境要求

| 场景 | 需要准备 |
| --- | --- |
| 极简版 Demo（当前可跑） | Python 3.10+、DeepSeek API Key |
| 完整版（规划中） | 另需 Node.js 18+、MySQL 8.0+、Neo4j 5.x、Qdrant 1.x、本地 BGE-small-zh 模型 |

### 6.2 极简版 Demo（当前可运行 · 无需任何数据库）

#### ① 安装依赖

```bash
cd backend
python -m venv .venv
# Windows PowerShell:      .\.venv\Scripts\Activate.ps1
# Windows CMD:             .venv\Scripts\activate.bat
# Linux / macOS:           source .venv/bin/activate
pip install -r requirements.txt
```

> 也可以跳过虚拟环境，直接 `pip install -r requirements.txt` 后用系统 Python 启动。

#### ② 配置 `.env`

```bash
copy .env.example .env               # 若 backend/.env 已存在可跳过；Linux/macOS 用 cp .env.example .env
```

编辑 `backend/.env`，把 `DEEPSEEK_API_KEY` 换成自己的真实 Key（其余保持默认即可）：

```env
DEEPSEEK_API_KEY=sk-你的真实密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
LLM_TEMPERATURE=0.2
LLM_TIMEOUT_SECONDS=60
```

> `.env` 已被 `.gitignore` 忽略，不会被提交到仓库。

#### ③ 启动服务

```bash
uvicorn main:app --reload --port 8000
```

看到 `Uvicorn running on http://127.0.0.1:8000` 即启动成功。
每次问答结束后，终端会打印一行 `[MySQL-Mock] ... 已存入数据库：...`，代表 Mock 落库成功。

#### ④ Swagger UI 测试

1. 浏览器打开 <http://127.0.0.1:8000/docs>；
2. 展开 `POST /chat` → 点击 **Try it out**；
3. 请求体填（先用 `stream=false` 看结构化结果）：

```json
{
  "query": "宿舍晚上几点熄灯？",
  "stream": false
}
```

4. 点击 **Execute**，可看到 `answer` / `sources` / `evidence_found` / `latency_ms` 四个字段；
5. 把 `stream` 改成 `true` 再执行，响应体会变成 SSE 原始事件流（`event: meta` / `event: delta` / `event: done`）。
   注意 Swagger 会把流式响应**一次性**显示出来，想看“打字机”效果请用第 ⑤ 步的演示页。

#### ⑤ 浏览器流式演示（答辩演示推荐）

打开 <http://127.0.0.1:8000/>，页面内置 5 个示例问题，答案逐字输出，并在下方展示向量 / 图谱来源引用。

#### ⑥ curl 直接测试

```bash
# 非流式
curl -X POST http://127.0.0.1:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"query":"宿舍晚上几点熄灯？","stream":false}'

# 流式：-N 关闭 curl 自身缓冲，才能看到逐块输出
curl -N -X POST http://127.0.0.1:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"query":"考试时带手机进考场会怎么处理？","stream":true}'
```

#### ⑦ SSE 事件格式（前端对接用）

| 事件 | data 示例 | 说明 |
| --- | --- | --- |
| `meta` | `{"evidence_found":true,"sources":[...]}` | 证据召回结果，先于正文推送 |
| `delta` | `{"content":"根据"}` | 大模型逐字增量，前端追加渲染即可 |
| `error` | `{"message":"DeepSeek 鉴权失败……"}` | 终止事件，之后不会再有 `done` |
| `done` | `{"answer":"...","latency_ms":1200,"refused":false}` | 完整答案、耗时、是否为防幻觉拒答 |

#### ⑧ 演示问题清单

| 提问 | 预期表现 |
| --- | --- |
| 宿舍晚上几点熄灯？ | 命中向量 + 图谱证据，正常流式作答 |
| 考试时带手机进考场会怎么处理？ | 命中考试纪律条款，正常作答 |
| 国家奖学金需要什么条件？ | 命中奖学金条款，正常作答 |
| 请假三天以上怎么审批？ | 命中考勤条款，正常作答 |
| 今天天气怎么样？ | `evidence_found=false`，直接拒答且**不调用大模型** |

### 6.3 初始化 MySQL（v2 正式工程）

> 本机已完成 5.5 → 8.0 升级与数据迁移，日常只需确认 Windows 服务 **MySQL80** 在运行
> （旧服务 `MySQL` 已设为手动启动，仅作回滚）；以下命令用于新机器或重装。
> 5.5 到 8.0 **不要原地替换数据目录**：用 `mysqldump` 逻辑备份 → 初始化 8.0 → 重新导入。
> 脚本已在本地 MySQL 8.0.44 实测通过；排序规则统一为 `utf8mb4_0900_ai_ci`。

```bash
# 1) 创建数据库 school_rules_rag，建 11 张基础表并写入标签/公告种子
mysql -u root -p --default-character-set=utf8mb4 < sql/init_mysql.sql

# 2) 补齐 5 张扩展表（校园服务 / 反馈未命中）与生命周期字段
#    （apply_extension_migration.py 同时包含 011 staff_scope 业务域、012 并发查询索引，幂等可重复执行）
cd backend
python scripts/apply_campus_service_migration.py
python scripts/apply_notice_migration.py
python scripts/apply_extension_migration.py
```

然后在 `backend/.env` 中配置：

```env
MYSQL_URL=mysql+pymysql://root:你的密码@127.0.0.1:3306/school_rules_rag?charset=utf8mb4
```

> MySQL 8.0 默认使用 `caching_sha2_password` 认证；`pymysql` 在**非空密码**下需要
> `cryptography`（已加入 `requirements.txt`）。本机 root 为空密码，可直接连接。

### 6.4 本机开发模式（Windows · 可选 Docker）

**方式 A：本机原生（答辩演示最快）**

- **Qdrant**：用 `qdrant-client` 的本地嵌入式模式，数据落在 `backend/data/qdrant`，无需启动服务；
- **BGE-small-zh**：直接读取本机缓存模型（`.env` 的 `EMBEDDING_MODEL_PATH`），无需下载；
- **Neo4j**：本机原生 5.26.30 + Java17，用脚本启动：

```powershell
# 前台运行，演示期间保持窗口打开；另开一个窗口跑后端
powershell -ExecutionPolicy Bypass -File .\scripts\start_neo4j.ps1
# 或
.\scripts\start_neo4j.cmd
```

启动后 bolt：`127.0.0.1:7687`（本机配置已关闭认证），浏览器控制台：<http://127.0.0.1:7474>。

**方式 B：Docker Compose（公网部署）**

前端 nginx + 后端 + MySQL 8 + Neo4j + Qdrant 服务模式，一条命令启动，数据库端口不对外暴露：

```bash
cp .env.docker.example .env      # 填 DEEPSEEK_API_KEY / MYSQL_ROOT_PASSWORD
docker compose run --rm model-download   # 下载 BGE 模型（或把本机模型拷到 ./models）
docker compose up -d --build
docker compose run --rm ingest   # 首次入库校规语料
# 浏览器：http://localhost:8080（服务器上 HTTP_PORT=80）
```

完整步骤（服务器要求、HTTPS、备份、排错）见 [`docs/deploy-public.md`](docs/deploy-public.md)。
> Docker 使用 Qdrant **服务端模式**，与本机嵌入式数据不互通，切换后需要重新入库。

**配域名 + HTTPS**（让简历上能写 `https://xxx.top` 而不是裸 IP）：

```bash
# 证书就位后，三个 -f 一起启动
docker compose -f docker-compose.yml -f docker-compose.4g.yml -f docker-compose.https.yml up -d
```

域名注册、ICP 备案、acme.sh 申请证书、Cloudflare 免备案方案、排错清单，完整流程见
[`docs/deploy-https.md`](docs/deploy-https.md)。

### 6.5 v2 后端配置（完整 `.env` 参考）

```env
# 运行模式：mock | qdrant / mock | neo4j / deepseek | fake
VECTOR_MODE=qdrant
GRAPH_MODE=neo4j
LLM_MODE=deepseek

# MySQL
MYSQL_URL=mysql+pymysql://root:你的密码@127.0.0.1:3306/school_rules_rag?charset=utf8mb4

# 数据库连接池 / IO 线程池（并发调优；有默认值，可按部署环境覆盖）
# 约束：worker 数 × (DB_POOL_SIZE + DB_MAX_OVERFLOW) < MySQL max_connections - 10
DB_POOL_SIZE=10
DB_MAX_OVERFLOW=20
DB_POOL_TIMEOUT=10
DB_POOL_RECYCLE=1800
DB_THREAD_WORKERS=64

# Qdrant 本地嵌入式 + 本机 BGE 模型
QDRANT_PATH=./data/qdrant
QDRANT_COLLECTION=rules_chunks
EMBEDDING_MODEL_PATH=G:\ai-models\hf\hub\models--BAAI--bge-small-zh-v1.5\snapshots\7999e1d3359715c523056ef9478215996d62a620

# Neo4j（本机已关闭认证）
NEO4J_URI=bolt://127.0.0.1:7687
NEO4J_USER=
NEO4J_PASSWORD=

# DeepSeek
DEEPSEEK_API_KEY=sk-REPLACE_ME
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat

# 登录鉴权：1=业务接口必须带 Bearer token（默认值；start_backend.ps1 也设 1）
AUTH_REQUIRED=1
# 仅本地调试/测试使用：允许匿名（与 AUTH_REQUIRED=1 互斥，同时开启会启动失败）
DEV_MODE=0
# token 签名密钥（多 worker / 重启免登录必填）
# 生成：python -c "import secrets;print(secrets.token_urlsafe(32))"
AUTH_TOKEN_SECRET=
# 限流与配额（公网部署必备）
RATE_LIMIT_ENABLED=1
RATE_LIMIT_PER_MINUTE=20
RATE_LIMIT_PER_DAY=300

# 单端口演示：1=后端托管 frontend/dist（先 npm run build），访问 8000 即可看到前端
SERVE_FRONTEND=1

# 是否开放学生自助注册：1=开放（默认），0=关闭
ALLOW_REGISTRATION=1

# 证据充分性判定：off=只用阈值；auto=灰区调模型（默认）；always=每题都判
SUFFICIENCY_JUDGE=auto
SUFFICIENCY_JUDGE_LOW=0.50
SUFFICIENCY_JUDGE_HIGH=0.78

# Agent 的 Tool Calling / 多轮记忆参数
MAX_TOOL_ROUNDS=2
MEMORY_WINDOW=6

# 检索融合：append=向量定排序、图谱只补充未命中条款（默认）；
#            gated=图谱质量不达标时整路不参与；rrf=两路等权（消融对照）
FUSION_MODE=append
GRAPH_QUALITY_MIN_SCORE=0.55
GRAPH_MAX_SHARE=0.5

# 工单副作用控制：窗口内同标题同描述复用同一工单；无明确意图只出草稿
TICKET_IDEMPOTENCY_SECONDS=600
TICKET_REQUIRE_INTENT=1
```

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### 6.6 校规文档入库（真实数据）

**方式一：上传接口（推荐，后端运行时使用）**

`POST /api/v1/documents/upload`（JSON 上传，默认**不需要任何新依赖**）：

| 文件类型 | 请求字段 | 依赖 |
| --- | --- | --- |
| `.md` / `.txt` | `content`（UTF-8 文本） | 无 |
| `.pdf`（文字版） | `content_base64`（文件 base64） | PyMuPDF（本机已装 ✅，零额外安装） |
| `.pdf`（扫描件） | 同上，自动尝试 OCR | 需额外安装 OCR 引擎（见下表） |

```bash
# .md / .txt 文本
curl -X POST http://127.0.0.1:8000/api/v1/documents/upload \
  -H "Content-Type: application/json" \
  -d '{"filename":"校园服务指南.md","content":"# XX大学……\n\n## 第一章……\n\n第1条……","replace":true}'

# 文字版 PDF（base64）
curl -X POST http://127.0.0.1:8000/api/v1/documents/upload \
  -H "Content-Type: application/json" \
  -d '{"filename":"学生手册.pdf","content_base64":"JVBERi0xLjQK...","replace":true}'
```

响应示例：`{"document_id":2,"chunk_count":16,"chapters":6,"status":"done","message":"入库成功"}`。
上传推荐接口：`POST /api/v1/documents/upload-raw?filename=xxx.pdf`（`application/octet-stream`，
服务端边收边落盘，不做 base64；前端已切换到该通道。旧的 JSON / multipart 通道保留兼容）。

工单接口：`POST /api/v1/tickets`（用户在前端确认草稿后正式建单，同参数在幂等窗口内复用同一工单）。

配套接口：`GET /api/v1/documents`（列表）、`GET /api/v1/documents/{id}`（详情+分块）、
`DELETE /api/v1/documents/{id}`（同时清理 Qdrant 向量与 Neo4j 图谱）。
Swagger <http://127.0.0.1:8000/docs> 里也能直接测。

> `python-multipart` 已安装，所以 `POST /api/v1/documents/upload-file`（multipart：file / title / replace）
> 也在 Swagger 里可用；前端仍走 JSON 上传，不强依赖 multipart。

**PDF / OCR 依赖说明（也就是"为什么要不要装 python-multipart"）**

| 需求 | 是否必须 | 说明 |
| --- | --- | --- |
| `python-multipart` | ❌ 不是必须 | **只和"怎么传文件"有关**，跟 PDF 解析、OCR、切块都无关；用 JSON/base64 上传就完全不需要 |
| PyMuPDF | ✅ 本机已装（1.28.2） | PDF 文字层提取；扫描件时用它把页面渲染成图片交给 OCR |
| `rapidocr_onnxruntime` + `pillow` | 仅扫描件需要 | 推荐 OCR 方案：中文友好、无需外部 exe |
| `pytesseract` + Tesseract | 备选 OCR | 需另装 Tesseract 程序 + `chi_sim` 中文语言包 |
| `pypdf` | 可选 | 本机已装，PyMuPDF 提取失败时可作为备用（当前未启用） |

安装命令（要在**你自己的终端**执行；演示脚本用的是全局 Python）：

```powershell
# 可选：启用标准 multipart 文件上传接口
& G:\DevEnv\Python\Python314\python.exe -m pip install python-multipart

# 扫描件 PDF OCR（推荐方案）
& G:\DevEnv\Python\Python314\python.exe -m pip install rapidocr_onnxruntime pillow
```

**切块逻辑**（PDF 文字层 / OCR 结果共用同一解析器）：

1. 优先按「第X章 / 第N条」结构化切块；
2. 没有条款结构时，按 600 字 + 80 字重叠兜底切块；
3. 单块超过 1200 字自动再拆分，避免向量过长影响召回；
4. OCR 文本建议入库前人工抽查（扫描件可能有错字、页眉页脚混入）。

**方式二：命令行批量入库（后端停止时使用）**

```bash
cd backend
python scripts/ingest_rules.py --reset          # 默认 rules/wut
```

> ⚠️ Qdrant 本地嵌入式模式同一目录只能被一个进程打开：**跑命令行入库前先停掉后端**；
> 后端运行时请用上传接口。命令行目前只处理 `.md` / `.txt`，PDF 请走上上传接口。
> 语料构成：`rules/wut/` 21 篇真实制度（498 个条款级 chunk）；`rules/_sample/` 是虚构样例，仅用于链路自测
> （`--dir ../rules/_sample`），不要用于生产。

### 6.7 前端启动（Vue3 + Vite）

```powershell
# 推荐：脚本启动（会自动检查 node_modules，缺失时先 npm install）
powershell -ExecutionPolicy Bypass -File .\scripts\start_frontend.ps1

# 或手动
cd frontend
npm install
npm run dev
```

- 开发地址：<http://127.0.0.1:5173>，Vite 已把 `/api`、`/health` 代理到 `127.0.0.1:8000`；
- 页面：**登录 / 注册**（登录 tab 可一键填演示账号；注册 tab 自助创建学生账号）、**智能问答**（SSE 流式回答 + Agent 轨迹 + 来源引用 + 点赞点踩）、**会话历史**、
  **文档管理**（上传 `.md/.txt/.pdf`、列表、删除；仅管理员可写）、**关于与状态**（运行模式 / 图节点 / 演示要点）；
- 生产构建：`npm run build`，产物在 `frontend/dist/`；
- 前端设计说明见 [`docs/frontend-design.md`](docs/frontend-design.md)。

## 七、项目结构

```text
school-rules-rag-platform/
├── backend/
│   ├── main.py              # ✅ 极简版单文件（现场回退方案）
│   ├── demo.html            # ✅ 极简版浏览器演示页
│   ├── requirements.txt     # ✅ 依赖
│   ├── .env.example         # ✅ 环境变量模板（v2 开关 / 三库 / DeepSeek）
│   ├── app/                 # ✅ v2 正式工程
│   │   ├── main.py          #   应用工厂 + 启动预热 + /health
│   │   ├── core/            #   配置 / 密码哈希
│   │   ├── agents/          #   图引擎 + 图定义 + 节点
│   │   │                    #   nodes.py 只放编排节点；提示词/融合/引用校验/
│   │   │                    #   工具调用已拆到 prompts|prompting|fusion|citations|tools_node
│   │   ├── api/v1/          #   chat / conversations（会话历史、反馈）
│   │   ├── services/        #   LLM / Qdrant+BGE / Neo4j / MySQL / 语义缓存适配器
│   │   ├── db/              #   SQLAlchemy 模型与引擎
│   │   └── schemas/         #   Pydantic 模型
│   ├── tests/               # ✅ 449 项测试（图引擎 + SSE + MySQL + 解析器 + PDF + Neo4j + 鉴权/注册 + Tool/Memory + 缓存/引用/OCR + 筛选/密码策略 + 三角色/在线用户/Agent 确认 + MySQL 并发一致性回归）
│   ├── scripts/
│   │   ├── ingest_rules.py  # ✅ 校规文档入库（MySQL + Qdrant + Neo4j）
│   │   ├── fetch_rules.py   # ✅ 抓取官网校规并清洗成可入库 Markdown
│   │   └── evaluate.py      # ✅ 离线评测（recall@3 / MRR / 拒答 / 引用通过率 / 时延）
│   └── data/                #   本地 Qdrant 数据（已 gitignore）
├── rules/                   # ✅ 校规语料
│   ├── wut/                 #   真实语料：21 篇官网制度 + _sources.json
│   ├── _sample/             #   虚构样例：仅链路自测，勿用于生产
│   └── README.md
├── frontend/                # ✅ Vue3 + Vite 前端
│   ├── src/
│   │   ├── api/             #   SSE 解析 + REST 客户端（含 Agent 动作/确认接口）
│   │   ├── components/      #   消息气泡 / Agent 轨迹 / 来源引用 / ConfirmActionDialog（通用确认原子组件）
│   │   ├── composables/     #   useConfirmation（发起→确认/取消→执行结果，业务无关）
│   │   ├── stores/          #   Pinia 会话状态 / 鉴权与业务域
│   │   └── views/           #   问答 / 历史 / 服务 / 公告 / 文档 / 用户管理 / 工单 / 反馈 / 看板 / 在线用户
│   └── vite.config.ts       #   /api、/health 代理到 8000
├── sql/
│   ├── init_mysql.sql       # ✅ 建表 + 种子数据（MySQL 8.0）
│   └── migrations/          # ✅ 增量迁移（002-012：含 staff_scope 业务域、并发查询索引）
├── scripts/
│   ├── start_neo4j.ps1      # ✅ 启动本机 Neo4j
│   ├── start_neo4j.cmd
│   ├── start_backend.ps1    # ✅ 一键启动 v2（固定全局 Python + 真实三库 + DeepSeek）
│   └── start_frontend.ps1   # ✅ 启动 Vue3 前端（自动检查 npm install）
├── docs/
│   ├── architecture-v2.md   # ✅ v2 架构 / 图设计 / 排期
│   ├── frontend-design.md   # ✅ 前端设计说明（页面 / SSE / 上传）
│   ├── 测试覆盖报告-在线用户与Agent确认模块.md
│   ├── 压力测试报告-高并发暴力压力测试.md
│   └── 并发问题分析与重构方案.md
├── LICENSE
└── README.md
```

## 八、当前进展与规划

### ✅ 已完成

- 系统总体架构设计：MySQL + Neo4j + Qdrant 多库混合存储方案
- MySQL 数据库设计：16 张表、外键与索引、`qdrant_point_id` 映射与溯源链路；建表脚本已落地并通过 8.0.44 实测
- **Tool Calling + 多轮记忆**：LLM 自主选择 13 个真实工具（7 只读 + 6 写操作草稿），ReAct 循环；历史消息注入 + 追问改写
- **Docker Compose 公网部署**：frontend/backend/MySQL/Neo4j/Qdrant 五服务，见 `docs/deploy-public.md`
- **代码审查整改（P0/P1）**：鉴权默认安全 + 匿名独立身份、token 无状态签名、限流/日配额/并发闸门、
  引用校验三态 + 条款号核对、查询拆分为 generation/retrieval、查询扩展不再空转、图谱分按覆盖率标定 + RRF 融合、
  工单意图门禁与幂等、缓存 TTL、SSE reset 事件与断开取消、审计日志转线程池、上传者身份贯通
- **离线评测脚本**：`backend/scripts/evaluate.py` + `tests/golden/qa_set.json`（recall@3 / MRR / 拒答准确率 / 引用通过率 / p50·p95），支持 `--fusion gated|rrf` 做融合消融
- **融合策略（真实语料实测定标）**：默认 `FUSION_MODE=append`——向量决定排序，图谱只补充向量未命中的条款。
  20 题消融：仅向量 recall@3 0.800 / MRR 0.600；等权 RRF 0.850 / 0.454（排序被弱图谱拖累）；append **0.850 / 0.610**
- **图谱不参与证据分**：`evidence_score` 只取向量 cosine，避免"关键词命中即判证据充分"导致拒答链路失效
- **证据充分性判定（拒答）**：`check_sufficiency` 从空实现改为三态判定（sufficient / insufficient / skipped），
  灰区才调模型（`SUFFICIENCY_JUDGE=auto`）。真实 24 题：拒答准确率 **0.833 → 1.000**、引用通过率 0.917 → 1.000，
  p50 3.87→3.89s、p95 5.35→5.70s。背景：可答题最低向量分 0.567 与应拒答题最高 0.620 **区间重叠**，
  单靠阈值必然同时误杀和漏放
- **工单二次确认**：Agent 的 `create_ticket` 一**律只生成草稿**（不再有"意图命中即落库"分支），用户点"确认提交"后才通过 `POST /api/v1/tickets` 落库，同参数幂等；投诉/报修意图已分开（报修走 `create_repair_draft`）
- **上传链路去 base64（P2-11）**：新增 `upload-raw` 原始字节流通道，边收边落盘、累计超限即时 413 并清理半成品；前端不再 `FileReader → base64`（20MB PDF 峰值内存从约 100MB 降到约 1 倍文件大小）
- **请求级 trace_id**：响应头回显 `X-Request-ID`，并写入每条应用日志与 `done` 事件，排查一次问答只需一个 id
- **前端可取消**：切页/开新对话时中止 SSE 请求（`AbortController`），后端同时取消在途图执行，不白烧 token
- **模型不可用时记录不丢**：生成节点捕获 LLM 异常并降级落库，接口层再加一层兜底落库；会话按 token 用户隔离，多用户各自独立
- **极简版 `backend/main.py` 已冻结**：仅作现场兜底，不再与 v2 同步；答辩口径以 v2 为准
- Neo4j 图谱本体（Ontology）设计
- **极简版多智能体闭环**：检索 / 图谱 Agent 并行召回（Mock）+ 证据融合 + 防幻觉拒答 + DeepSeek 流式生成 + MySQL Mock 落库
- **v2 正式工程（课程答辩版）**：
  - 自研 Agent 图引擎：15 节点（含 Tool Calling / 记忆 Agent），支持并行 / 选择 / 循环，SSE 实时输出节点轨迹；
  - 真实 Qdrant（本地嵌入式）+ 本地 BGE-small-zh 检索；
  - 真实 Neo4j 校规图谱（文档 → 章节 → 条款 → 主题），与向量检索并行双路召回；
  - 校规文档入库流水线：解析切分 → MySQL 记录 → BGE 向量 → Qdrant → Neo4j；支持命令行批量入库与 HTTP 上传接口；
  - 真实 MySQL 落库 + 会话历史 + 点赞点踩 API；
  - 真实 DeepSeek（deepseek-chat）端到端跑通；
  - PDF 文字版上传（base64）+ 扫描件 OCR 自动识别（已实测：单页约 8 秒，含「第N条」归一化）；
  - **Vue3 + Vite 前端**：登录页、SSE 流式问答、Agent 轨迹面板、来源引用、点赞点踩、会话历史、文档管理；
  - **登录鉴权 + 学生自助注册**：admin/student 演示账号、学生注册后自动登录、Bearer token、按用户隔离会话、管理员才能上传/删除文档；
  - **校园服务**：寝室报修 / 图书馆预约（按时段容量占位，余量实时显示）/ 失物招领（先审后发，驳回须选原因）/ 校园公告；
  - **用户管理（仅管理员）**：用户分页检索、改昵称/角色/业务域/状态、新建账号（可直接创建业务处理人）、重置密码；改密或降权后旧 token 立即失效，
    并有防自锁护栏（不能改自己的角色、业务域与状态、不能把最后一个可用管理员降级）；
  - **Agent 能力**：日期锚定（跨天追问不再算错"明天"）、取消/预约草稿续办、办理意图确定性兜底、
    语义缓存按用户隔离、拒答话术分场景、引用校验状态可见；
  - **本轮回归修复**：降级答案不进缓存、上传/删除后清空缓存、上传前 Neo4j 预检 + 失败回滚、
    图谱证据标题引用校验、启动脚本固定全局 Python、Neo4j driver 复用、multipart 路由 OpenAPI 修复；
  - **2026-12 迭代**：三角色分权（student/staff/admin + staff_scope 六业务域）；在线用户与强制下线；Agent 44 个标准化动作 + 原子二次确认体系（通用确认组件/组合式复用）；并发一致性重构（预约容量/工单幂等/报修限额/流转重复处理行锁修复、连接池与 IO 线程池可配置、死锁重试与 503 映射、并发索引迁移 012）；
  - **449 项自动化测试**（MySQL 8.0 复跑 449 通过、4 项按环境跳过）；并发压测复验 6 项异常全部 PASS，吞吐提升 35%~119%

### 🚧 进行中

- 扫描件 OCR 人工校对流程（识别已可用，真实文件入库前仍需抽查）
- DOCX 解析（当前支持 `.md/.txt/.pdf`）

### 📋 后续计划

- 刷新令牌、邮箱验证/验证码与注册审核（当前为 HMAC 无状态 token + 学生/业务处理人/管理员三角色与六业务域）
- 在线会话表与 Agent 确认请求表迁移共享存储（Redis/DB），支持多 worker 横向扩展（当前为进程内存储，单 worker 适用）
- 真正的问题语义缓存（embedding 相似度，当前是归一化精确匹配）
- DOCX 解析、扫描件 OCR 人工校对流程
- 审计日志持久化、文档上传分片/对象存储（当前为原始字节流上传）
- 答辩材料：PPT、实验报告、演示视频

## 九、分支与提交约定

采用「一次改动一条分支」的短生命周期工作流，`main` 始终保持可运行、可回滚：

1. **建分支**：任何改动（功能 / 修复 / 文档 / 配置）开始前，从最新 `main` 拉出分支，命名为 `feat/<主题>`、`fix/<主题>`、`chore/<主题>`。
2. **小步提交**：每完成一个可验证的功能点提交一次，提交信息用 `feat(scope): …` / `fix(scope): …` / `docs: …`。
3. **验收后再合并**：本地通过构建与测试后合回 `main`（`git switch main && git merge --no-ff <branch>`），避免在分支上长期堆积未合并改动。
4. **合并即删分支**：改动分支合并完成后立即删除（`git branch -d <branch>`）。若因远端同名分支滞后导致 `-d` 拒绝，先用 `git rev-list --count main..<branch>` 确认独有提交为 0，再用 `-D` 删除。
5. **不留僵尸分支**：定期清理已合并分支；确需保留的旧分支，先建 `refs/archive/<branch>` 归档引用或转成 `archive/<主题>` tag，再删除同名分支。
6. **并行开发用 worktree**：`git worktree add` 拉出独立目录，任务合并后 `git worktree remove`，避免分支被工作树长期占用。
7. **重要节点打 tag 便于回退**：合并后为关键基线打注释标签（如 `git tag -a backup-<主题> <commit>`），需要回退时可直接 `git reset --hard backup-<主题>` 或从标签拉修复分支。

## 十、开源协议

本项目基于 [Apache License 2.0](LICENSE) 开源。
