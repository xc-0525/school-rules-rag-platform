# 校园服务智能问答系统 · v2 架构设计（课程答辩版）

> 题目定稿：《基于 FastAPI 和 Vue 的校园服务智能问答系统的设计与实现》
> （原题目《基于 RAG 与多智能体协作的校纪校规问答平台》；名称变更与选题口径见 [`选题与名称记录.md`](选题与名称记录.md)。）

> 状态：**Day1 已完成**（图引擎 + 15 节点 + SSE 轨迹 + Mock 适配器）
> **Day2 已完成**：真实 Qdrant（本地嵌入式）+ 本地 BGE、MySQL 9 表建库、问答落库、会话历史、点赞点踩；真实 DeepSeek 端到端跑通。
> **Day3（提前）已完成**：校规文档解析入库流水线 + Neo4j 校规图谱，真实三库并行召回已联调。
> **Day4 已完成**：Vue3 + Vite 前端（登录 / 问答 SSE / Agent 轨迹 / 来源引用 / 反馈 / 会话历史 / 文档管理）；
> 登录鉴权：admin、student 两级角色 + 学生自助注册 + Bearer token + 会话按用户隔离，管理员才能上传/删除文档。
> 本轮回归修复（降级缓存、缓存失效、Neo4j 预检与回滚、引用校验、启动脚本解释器、driver 复用）。
> 当前 **308 项自动化用例（307 通过、1 项按环境跳过）**；前端设计见 [`frontend-design.md`](frontend-design.md)。
> 目标：1 周内交付可现场演示的课程答辩系统，之后平滑扩展为正常平台。
> 注意：本机 MySQL 已于 2026-12-11 从 5.5.11 升级到 8.0.44，排序规则统一 utf8mb4_0900_ai_ci；
> 旧 5.5 服务（服务名 MySQL）保留但设为手动启动，仅作回滚用。

## 0. 本机开发环境复用（公网部署见 Docker Compose）

本机开发/答辩演示复用本地已有环境（不需要 Docker、不需要下载模型）；
公网部署使用 Docker Compose（backend + frontend + MySQL 8 + Neo4j + Qdrant 服务模式），
见 [`deploy-public.md`](deploy-public.md)。

| 组件 | 位置 / 版本 | 用法 | 实测 |
| --- | --- | --- | --- |
| Qdrant | `qdrant-client` 本地嵌入式模式 | `QdrantClient(path=backend/data/qdrant)`，数据落盘 | ✅ 建集合、写入、语义检索通过 |
| BGE-small-zh | `G:\ai-models\hf\hub\models--BAAI--bge-small-zh-v1.5\snapshots\7999e1d...` | `EMBEDDING_MODEL_PATH` 指向该目录，零下载 | ✅ 512 维，冷启动加载约 2~3 分钟，之后单次检索约 0.05s |
| Neo4j | `G:\neo4j` · 5.26.30 · `auth_enabled=false` | `scripts/start_neo4j.ps1` 使用本机 Java17 启动 | ✅ 已灌入样例手册：1 文档 / 8 章节 / 26 条款 / 7 主题 / 74 关系 |
| MySQL | 本机服务 MySQL80 · 8.0.44 · root 无密码 | `MYSQL_URL` + `school_rules_rag` 库（`sql/init_mysql.sql` + 迁移） | ✅ 16 张表 + 种子数据（账号由 `seed_users.py` 生成、6 标签、2 公告） |

> 注意：`backend/data/` 已加入 `.gitignore`；没有改动你原来 `G:\智能体学习\qdrant_data` 里的课程数据。

## 1. 答辩要求 → 实现映射

| 课程要求 | 实现 |
| --- | --- |
| 智能体设计、完整图构建、≥5 节点 | 15 个节点（13 个 Agent 节点 + 1 个并行分组 + 1 个终态节点），见 `app/agents/graph.py` |
| 至少 2 种控制结构 | 三种全有：并行（双路召回）、选择（缓存 / 充分性 / 引用校验）、循环（查询扩展重召回、引用校验重生成） |
| 完整前后端 | 后端 `backend/app`（FastAPI + SSE）；前端 `frontend/`（Vue3 + Vite + Element Plus，已实现） |
| 实际系统演示 | `/api/v1/chat` SSE 实时输出答案 + Agent 轨迹 |
| 不能用课程演示系统 | 自研系统，与毕设题目一致 |

## 2. 分层架构

```text
Vue3 SPA ── /api/v1/* + SSE ──> FastAPI (app/main.py)
                                     │
                          WorkflowEngine（并行 / 选择 / 循环 + trace）
                                     │
         13 个 Agent 节点（查询理解 / 记忆 / 工具选择 / 检索 / 图谱 / 融合 /
            充分性 / 扩展 / 生成 / 引用校验 / 拒答 / 降级 / 缓存）
                                     │
        Services 适配器（Mock ⇄ Qdrant / Neo4j / MySQL / DeepSeek）+ 3 个真实 Tool
                                     │
        Services 适配器（Mock ⇄ Qdrant / Neo4j / MySQL / DeepSeek）
```

**关键原则**：节点只依赖适配器接口；切换真实存储只改 `.env` 的 `*_MODE`，节点代码不动。

## 3. Agent 图

```mermaid
flowchart TD
    A([用户提问]) --> B{问题归一化缓存命中?}
    B -->|命中| P[落库 / 缓存]
    B -->|未命中| C[① 查询理解 Agent]
    C --> M[② 记忆 Agent（历史 + 追问改写）]
    M --> T{③ 工具选择 Agent（LLM 选 Tool）}
    T -->|query_announcements / create_ticket| P
    T -->|search_rules| E[④ 证据融合 Agent]
    T -->|不调用工具| D1[检索 Agent]
    T -->|不调用工具| D2[图谱 Agent]
    D1 --> E
    D2 --> E
    E --> F{⑤ 充分性判定}
    F -->|不足 且 轮次<2| G[⑥ 查询扩展 Agent]
    G -->|扩出新检索词| D1
    G -->|无同义词可扩，不再空跑| H
    G --> D2
    F -->|不足 且 轮次用尽| H[⑨ 拒答 + 人工引导]
    F -->|充分| I[⑦ 生成 Agent]
    I --> J{⑧ 引用校验}
    J -->|不通过 且 次数未超| I
    J -->|多次不通过| K[⑩ 降级回答]
    J -->|通过| P
    H --> P
    K --> P
```

### 3.1 融合与校验策略（与代码保持一致）

| 机制 | 实现 | 说明 |
| --- | --- | --- |
| 图谱分数标定 | `stores.calibrate_graph_score` | 按关键词覆盖率线性折算到 0~1；1/4 命中约 0.46（低于阈值，会触发查询扩展），2/4 约 0.63。旧实现 `0.55 + 0.1*hits` 会恒大于向量 cosine，导致"图谱一命中就判充分" |
| 融合排序 | `FUSION_MODE=append`（默认） | 向量检索决定排序，图谱只补充向量未命中的条款并追加到末尾。真实语料 20 题实测：仅向量 recall@3 0.800 / MRR 0.600，等权 RRF 0.850 / 0.454（排序被拖累），append 0.850 / 0.610。结论：图谱在当前语料下只有补充召回价值，不具备排序价值 |
| 图谱不参与证据分 | `_evidence_score` | `evidence_score` 只取向量 cosine；图谱分是按关键词覆盖率标定的代理值（真实语料下普遍 0.95），参与取最大值会让"证据充分"判定失效 |
| 质量闸门 | `GRAPH_QUALITY_MIN_SCORE`（gated 模式） | 图谱最高分低于准入线时整路不参与融合，`evidence_meta.graph_gated=true` 留痕。注意：真实语料下图谱分普遍 0.95，闸门几乎不触发，故默认改用 append |
| 占比上限 | `GRAPH_MAX_SHARE` | 最终证据中图谱条目不超过该比例，避免挤占 prompt |
| 证据充分性判定 | `check_sufficiency` + `SUFFICIENCY_JUDGE` | 三态输出：`sufficient`（可答）、`insufficient`（条款只是沾边或主体未出现，走扩展→拒答）、`skipped`（判定关闭/失败，退回阈值）。`auto` 模式下只有分数落在 `[LOW, HIGH)` 才调模型，24 题实测约 19 次调用。真实数据：拒答准确率 0.833→1.000，p95 +0.35s |
| 引用校验 | 三态 `verified / unverified / skipped` | 答案里出现的每个条款号都必须来自召回集（编造"第99条"直接不通过）；工具直答标 `skipped`，不写缓存、不计入引用通过率 |

## 4. Tool Calling 与多轮记忆

### 4.1 三个真实 Tool（`app/agents/tools.py`）

| Tool | 能力 | 真实落点 |
| --- | --- | --- |
| `search_rules` | 校规/校园服务检索 | 复用 Qdrant 向量检索 + Neo4j 图谱，返回证据与来源 |
| `query_announcements` | 查询已发布公告 | 真实查询 MySQL `announcements` 表 |
| `create_ticket` | 创建转人工/投诉工单 | 真实写 MySQL `tickets` 表并返回工单号 |

- 由 DeepSeek 原生 function calling（`tools` + `tool_choice=auto`）自主选择，最多 2 轮；
- 每次调用写 `tool_call_logs`（审计/可观测），并通过 SSE `tool` 事件推给前端轨迹面板；
- LLM/工具异常自动回退确定性 RAG，保证演示不翻车。

### 4.2 多轮记忆

- `memory_agent` 读取当前会话最近 6 条消息（`persistence.recent_messages`），注入生成 Prompt；
- 指代型追问（"那第二条呢""还有呢"）先用 LLM 改写为独立 query 再检索；
- 历史不会重复落库，只作为生成上下文。

## 5. 控制结构落点（答辩讲解用）

| 控制结构 | 图位置 | 演示看点 |
| --- | --- | --- |
| 并行 | 查询理解后 fan-out 到检索 / 图谱，`asyncio.gather` 汇合 | 轨迹面板两条分支同时 start，分支耗时分别展示 |
| 选择 | 缓存命中短路；充分性判定三分支；引用校验两分支 | 问“宿舍几点熄灯？”看缓存短路；问“今天天气怎么样？”看拒答分支 |
| 循环 | `check_sufficiency → expand_query → 并行召回`（≤2 轮）；`verify_grounding → generate_answer`（≤1 次） | 问“晚上不回寝室会怎样？”看扩展后第二轮召回；轨迹里两条 `route` 回到前序节点 |

循环有硬上限：`MAX_RETRIEVAL_ROUNDS`、`MAX_REGEN`、`MAX_STEPS`（全局步数）、单节点 `NODE_TIMEOUT`。

## 5. SSE 协议

| 事件 | 含义 |
| --- | --- |
| `meta` | 证据来源（融合后推送；缓存命中时带 `cached: true`） |
| `trace` | 节点轨迹：`{node, phase: start/end/route, kind, control, latency_ms, from, to, reason}` |
| `tool` | 工具调用：`{phase: tool_start/tool_end, tool, arguments, success, summary, latency_ms}` |
| `delta` | 大模型逐字增量 |
| `done` | 完整答案、来源、`refused/degraded/cached`、`runtime`（步数 / 访问节点 / 循环次数） |
| `error` | 终止错误 |

### REST 接口（Day2 已实现）

| 接口 | 说明 |
| --- | --- |
| `POST /api/v1/chat` | 多智能体问答（`stream=true` SSE；`stream=false` JSON） |
| `GET /api/v1/graph` | Agent 图定义（节点 / 边 / 控制结构），供前端画图 |
| `GET /api/v1/conversations` | 会话列表（含消息数） |
| `GET /api/v1/conversations/{id}` | 会话详情（完整消息 + 来源引用） |
| `POST /api/v1/messages/{id}/feedback` | 点赞 / 点踩 |
| `POST /api/v1/documents/upload` | 上传文档并入库（JSON：md/txt 文本 或 PDF 的 base64） |
| `POST /api/v1/documents/upload-file` | multipart 文件上传（安装 python-multipart 后自动出现） |
| `POST /api/v1/auth/login` | 登录（演示账号与初始密码见项目交付说明），返回 Bearer token |
| `POST /api/v1/auth/register` | 学生自助注册（默认 student 角色，注册成功返回 token） |
| `GET /api/v1/auth/me` | 当前登录用户（前端校验 token） |
| `POST /api/v1/auth/logout` | 退出登录（使 token 失效） |
| `GET /api/v1/documents` | 文档列表（含分块数/状态） |
| `GET /api/v1/documents/{id}` | 文档详情（分块预览 + qdrant_point_id） |
| `DELETE /api/v1/documents/{id}` | 删除文档（MySQL + Qdrant + Neo4j 同步清理） |
| `GET /health` | 健康检查（模式 / 图节点数 / 向量预热状态） |

## 5.1 校规文档入库流水线（已完成）

```text
rules/*.md|*.txt
   → rules_parser（识别「第X章」「第N条」，切分为条款）
   → MySQL：documents + chunks（记录 qdrant_point_id 溯源映射）
   → BGE-small-zh 向量化
   → Qdrant：写入 26 个向量点（payload 带文档/章节/条款）
   → Neo4j：(RuleDocument)-[:HAS_CHAPTER]->(Chapter)-[:HAS_RULE]->(Rule)-[:ABOUT]->(Topic)
```

命令：`cd backend && python scripts/ingest_rules.py --dir ../rules --reset`
（注意：Qdrant 本地模式同一目录只能被一个进程打开，跑命令行入库前请先停后端。）

后端运行中上传：`POST /api/v1/documents/upload`（JSON：filename / content 或 content_base64 PDF / title / replace），
复用已加载的 BGE 与 Qdrant 客户端；删除文档时同步清理 Qdrant 向量与 Neo4j 图谱节点。

PDF 策略：文字版 PDF 用 PyMuPDF 直接提取（零额外依赖，已实测）；扫描件自动回退 OCR
（`rapidocr_onnxruntime`，已实测单页约 8 秒，并对 OCR 文本做中文/数字空格归一化）。
切块优先按「第X章/第N条」，无结构时按 600 字+80 字重叠兜底，超长块再拆分。

图谱检索方式：问题关键词在 `Rule.content/article/Chapter.title` 上做包含匹配，命中后沿"文档 → 章节 → 条款 → 主题"遍历，返回带路径信息的证据（中文小语料下比全文索引更稳）。
命中不足 top_k 时再做一次**主题邻居扩展**（条款 → 主题 → 相邻条款，1 跳），邻居证据按 0.85 折价。
注意：这属于"主题关联扩展"，不是任意长度的多跳推理链路，论文表述请以此为准。

## 6. 目录

```text
backend/
├── app/
│   ├── main.py              # 应用工厂 + CORS + /health + 启动预热
│   ├── core/                # config.py（模式开关）、security.py（PBKDF2 密码哈希）
│   ├── schemas/             # chat.py / conversation.py（Pydantic）
│   ├── agents/
│   │   ├── state.py         # AgentState
│   │   ├── events.py        # EventBus（SSE 事件总线）
│   │   ├── runtime.py       # 图引擎（并行 / 选择 / 循环 + trace）
│   │   ├── graph.py         # 图定义（节点 + 路由）
│   │   └── nodes.py         # 节点实现 + Prompt
│   ├── services/            # llm / stores（Qdrant+BGE、Neo4j）/ persistence / rules_parser / ingestion
│   ├── db/                  # models.py（SQLAlchemy）、session.py
│   ├── api/v1/              # chat.py、conversations.py
│   ├── scripts/             # ingest_rules.py（文档入库命令行）
│   └── data/                # 本地 Qdrant 数据（gitignore）
├── main.py                  # 旧极简版（现场回退）
├── tests/                   # 图引擎 / SSE / MySQL / 解析器 / Neo4j
└── rules/                   # 校规文档目录（当前为虚构样例）
```

## 7. 排期

| 天 | 内容 | 状态 |
| --- | --- | --- |
| D1 | 图引擎 + 15 节点 + SSE trace + Mock 适配器 + 测试 | ✅ 完成 |
| D2 | Qdrant 本地模式 + 本地 BGE 小语料入库；MySQL 9 表 + 落库 + 会话历史 + 反馈 | ✅ 完成 |
| D3 | Vue3：登录/注册页 + 问答（SSE/轨迹/来源/反馈）+ 会话历史 + 文档管理 + token 鉴权 | ✅ 完成 |
| D4 | 文档上传/列表/详情/删除 API；上传前依赖预检 + 失败回滚 + 缓存失效（本轮修复） | ✅ 完成 |
| D5 | Neo4j 校规图谱灌入 + `GRAPH_MODE=neo4j` 联调（服务已在运行） | ✅ 完成（含文档入库流水线，真实三库联调通过） |
| D6 | 全链路彩排 + 种子数据 + 一键兜底 | ⏳ |
| D7 | PPT + 实验报告 + 演示视频脚本 | ⏳ |

## 8. 前端（Vue3 + Vite）

- 代码：`frontend/`；启动：`scripts/start_frontend.ps1`（默认 <http://127.0.0.1:5173>，Vite 代理 `/api`、`/health` 到 8000）。
- 页面：`/login` 登录/注册、`/chat` 智能问答（SSE + Agent 轨迹 + 来源 + 反馈）、`/history` 会话历史、`/documents` 文档管理（管理员可写）、`/about` 运行状态。
- 鉴权：前端登录后把 token 存 localStorage，所有 REST/SSE 请求带 `Authorization: Bearer <token>`；401 自动跳登录页。
- SSE 事件映射与设计细节见 [`frontend-design.md`](frontend-design.md)；上传走 JSON（文本/base64），不依赖 python-multipart。
- 权限：`admin` 可管理文档；`student` 只能问答与查看自己的历史会话；登录页支持学生自助注册（默认 student）；演示账号初始密码见交付说明。
