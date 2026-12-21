# 测试覆盖与高风险代码排查报告（在线用户 + Agent 标准化动作/确认体系）

- 基线 commit：`8435f1e`（`main`，在线用户模块与 Agent 动作/确认体系合并后）
- 测试日期：2026-12-21
- 测试环境：Windows、全局 Python 3.14（`G:\DevEnv\Python\Python314\python.exe`）、MySQL 8（`school_rules_rag`）、Node/Vite 6
- 方法：全量自动化回归 + 新增边界探针脚本 + 新模块逐行静态审查 + 前端构建 + 无头浏览器走查
- 说明：本轮只做测试与排查，**未修改生产代码**；新增 5 条风险探针仅用于复现，执行后已清理临时数据与脚本。

---

## 1. 总体结论

| 项目 | 结果 |
|---|---|
| 后端全量回归 | `Ran 431 tests in 63.169s` → **OK（skipped=4）** |
| 其中原有基线 | 373 项全部通过（无回归） |
| 其中新增测试 | 58 项：`test_online_users.py` 22 项、`test_confirmations.py` 10 项、`test_agent_actions.py` 26 项 |
| 前端构建 | `npm run build` 通过（仅既有 chunk > 500kB 提示） |
| 浏览器走查 | 在线用户列表/强制下线确认弹窗、用户管理复用同一确认弹窗并取消，均通过 |
| 静态审查/探针发现 | **12 项风险/漏缺**（高 1 项、中 4 项、低 7 项）+ 3 类覆盖缺口 |
| 4 项跳过 | 环境依赖类用例（Neo4j/OCR/dist 等），与基线一致 |

结论：主干功能与边界（极值、并发、权限、过期、取消、跨用户）整体健壮，**未发现数据损坏或越权级严重缺陷**；但确认模块存在 1 处容量回收漏洞、Agent 确认存在 1 处事件循环阻塞风险，公告动作存在日期校验缺口，建议优先修复（详见第 3 节）。

---

## 2. 测试覆盖矩阵

### 2.1 后端自动化测试

| 范围 | 测试文件 | 用例数 | 已覆盖关键场景 | 覆盖评价 |
|---|---|---:|---|---|
| 会话跟踪/在线用户 | `tests/test_online_users.py` | 22 | 签发登记、请求刷新活跃、登出/吊销/吊销全部移除、会话过期清理、重启后补登记、0 在线用户、活跃窗口边界/夹紧、单用户多会话、300 用户+50 会话极值、8 线程并发查询、并发强制下线唯一成功、匿名 401、学生/staff 403、踢下线仅失效目标会话、踢未知会话 404、参数 422、MySQL 账号刷新与幽灵/禁用账号过滤 | 高 |
| 通用确认模块 | `tests/test_confirmations.py` | 10 | 创建/待确认结构、原子领取唯一成功、重复确认 409、归属校验 404、取消后确认 409、过期 410、失败记录、10 线程并发领取、容量上限与终态淘汰、保留期清理、clear | 高（缺“过期 pending 不回收”场景，已由探针发现 F-01） |
| Agent 标准化动作 | `tests/test_agent_actions.py` | 26 | 目录不变量（44 动作均强制确认）、模块覆盖、allowed 权限标记、缺参/类型/枚举/范围/正则/额外字段/默认值/数组项校验、鉴权 401、未知动作/确认 404、invoke 不执行、确认后执行且仅一次、取消不落库、越权 403、跨用户 404、确认时权限复核失败、过期 410、处理器失败记录 failed、10 线程并发确认唯一执行、预览不泄露密码、工单/报修/预约/失物/公告/文档/反馈/看板/会话/问答/画像流程、MySQL 用户管理动作 | 中高（部分动作仅覆盖异常分支或无 MySQL 正常流程） |
| 既有业务全量 | `tests/` 其余 21 个文件 | 373 | 既有鉴权、会话、缓存、图引擎、校园服务、公告、文档、管理员、反馈等正常 + 异常回归 | 基线全绿 |

### 2.2 前端与端到端

| 范围 | 验证方式 | 结果 | 缺口 |
|---|---|---|---|
| 前端构建 | `npm run build` | 通过 | — |
| 在线用户页面 | 无头浏览器：管理员登录 → 在线用户 → 强制下线 → 确认弹窗 → 确认 → 目标行消失 | 通过 | 无前端单测 |
| 确认组件复用 | 用户管理切换启用开关 → 同一 `ConfirmActionDialog` 弹出（`admin_users.update`）→ 取消后状态不变 | 通过 | 无前端单测；自动刷新/异常分支未自动化 |

### 2.3 新增代码按高风险维度排查

| 高风险维度 | 排查要点 | 结果 |
|---|---|---|
| 边界条件 | `active_within_minutes` 1/1440/越界/0/负数；会话数 0/350；确认 TTL 边界；容量上限；多端会话 | 覆盖较全；**F-01 边界回收缺失** |
| 空值/异常值输入 | `params=None/[]/非对象`；缺必填；`None` 可选值；超长字符串；非法枚举/日期；额外字段 | 多数严格拒绝；**F-02 日期字符串未校验、F-06 null 被丢弃** |
| 逻辑分支路径 | 确认状态机 6 种状态及非法转移；权限 allowed/denied；处理器成功/HTTPException/未知异常；DB 异常降级 | 主分支覆盖；**F-07 取消异常分支未回收 executing、F-08 DB 降级分支** |
| 数据类型转换 | bool 冒充 int、数字/字符串类型错误、枚举、数组元素类型、时间戳格式化、Pydantic 结果 JSON 编码 | 主要路径通过；显式 null 语义有缺口（F-06） |
| 异步操作时序 | 并发确认/并发查询/并发踢下线；前端重复请求序号；确认期间组件状态 | 后端原子性与前端 `requestSeq` 良好；**F-03 事件循环阻塞、F-05 chat 限流失效、F-09 前端重入竞态** |
| 资源释放 | 确认终态保留期清理；会话过期清理；数据库 session 上下文；前端定时器卸载清理 | 终态/会话/DB/定时器正常；**F-01 过期 pending 记录占用容量不释放** |
| 外部依赖调用点 | MySQL 查询（在线用户、用户管理、文档、反馈、看板）；LLM 图引擎；向量/图谱；异常映射 | 错误映射基本一致；**F-03 同步 DB/哈希阻塞、F-05 绕过限流、F-08 降级等待长且可能返回旧数据** |

---

## 3. 发现的漏缺项与潜在 Bug 清单

> 风险等级：**高**＝并发下明显影响可用性/时延；**中**＝边界下功能错误、数据错误或敏感信息暴露；**低**＝罕见边界、复用契约或一致性改进项。所有“确认”项均由临时探针脚本实测。

### F-01【中】确认存储的“过期未处理”记录不参与回收，容量打满后确认功能持续 429 锁死
- **位置**：`backend/app/services/confirmations.py:116-150`（`_purge_locked` / `_trim_for_capacity_locked`）
- **问题**：`_purge_locked` 只清理状态为 `executed/failed/cancelled/expired` 的终态记录；`pending` 记录即使超过 `expires_at`，在无人调用 `get/claim/cancel` 前状态仍为 `pending`，既不标记过期也不被淘汰。`_trim_for_capacity_locked` 只淘汰终态记录，当 `max_records`（2000）被打满且均为过期 pending 时，新 `create` 直接抛 429，且无法自愈（除非逐条访问旧记录触发过期标记）。
- **复现证据（探针 P1）**：`ConfirmationStore(ttl_seconds=60, max_records=2)` → 在 `now=1000` 创建 2 条 pending → `now=2000`（已过期 940 秒）再 `create` 返回 `ConfirmationError 429 待确认的操作过多，请先处理后再试`。
- **影响**：Agent/前端大量发起但未确认的操作会永久占满确认表，导致后续所有确认功能不可用，属于边界型可用性缺陷。
- **建议**：`_purge_locked(now)` 内先遍历 `pending` 且 `expires_at <= now` 的记录并标记为 `expired`（或直接移除/计入淘汰），再执行容量淘汰；补充“过期 pending 占满容量后仍可新建”的回归用例。

### F-02【中】公告类 Agent 动作未校验日期格式：非法日期被静默吞掉，更新时还会清空原有有效期
- **位置**：`backend/app/services/agent_catalog.py:730, 853, 879, 764-781`；`backend/app/services/notices.py:107-118, 394-397, 423-426`
- **问题**：`notices.create/notices.update` 的 `effective_at/expires_at` 仅用 `_s(maxLength=32)` 声明为普通字符串，未使用 `pattern`/格式校验；服务层 `_parse_dt` 解析失败返回 `None`：
  - 创建时传 `expires_at="not-a-date"` → 静默丢弃有效期，公告照常创建（应 400）；
  - 更新时先设置有效 `expires_at`，再传非法值 `"bad-date"` → 成功返回且 `expires_at` 被清空为 `None`（数据误改）。
- **复现证据（探针 P2a/P2b/P2c）**：`notices.create` 携带 `expires_at="not-a-date"` 确认后返回 200，`result.expires_at=None`；随后设置 `2026-12-31 23:59:59` 成功；再更新为 `bad-date` 返回 200 且结果 `expires_at=None`。
- **影响**：Agent 代理调用时绕过 REST 层 Pydantic `datetime` 校验，导致公告时效错误或有效期被意外清空。
- **建议**：在动作 schema 为日期字段增加格式 `pattern`（如 `^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$`）并在处理器中显式解析，非法时抛 400；或复用 Pydantic 模型校验后再交给 service；补充非法日期/空串用例。

### F-03【高】确认执行阶段同步处理器在事件循环线程直接运行，慢 DB/密码哈希会阻塞整个后端
- **位置**：`backend/app/services/agent_actions.py:260-310`（尤其 `:286 result = action.handler(...)`）；`backend/app/api/v1/agent.py:74-84`
- **问题**：`confirm_action` 是 `async`，但对同步 handler 直接 `action.handler(ctx, record.params)`，没有 `asyncio.to_thread`。`agent_catalog.py` 中绝大多数 handler 是同步函数且会执行真实 MySQL 查询/写入或 `hash_password` 等 CPU 计算（如 `admin_users.create/update/reset_password`、`documents.list/get`、`chat` 之外的管理类动作）。现有 `invoke` 已正确使用 `asyncio.to_thread`，`confirm` 路径漏掉。
- **证据**：测试日志中 `admin_users.create` 确认请求耗时约 180ms（`10:19:56.942 → 10:19:57.120`），该时间全部占用事件循环；真实 MySQL 慢查询/并发确认时，所有并发 HTTP 请求（含 `/health`、其他页面）都会被排队卡住。对比：既有 REST 接口（如 `admin_users.py`）均通过 `asyncio.to_thread` 调用 service。
- **影响**：高并发或慢依赖下整站响应劣化，属于异步时序高风险点。
- **建议**：`confirm_action` 区分协程/同步 handler：同步 handler 用 `await asyncio.to_thread(action.handler, ctx, record.params)`；或为动作声明执行器类型统一调度；补充并发确认 + 慢 handler 的时序测试。

### F-04【中】密码类参数在确认请求响应与内存记录中明文暴露
- **位置**：`backend/app/services/confirmations.py:62-80`（`to_dict` 原样返回 `params`）；`backend/app/services/agent_catalog.py:1072`（`admin_users.create` password）、`:1128`（`admin_users.reset_password` new_password）
- **问题**：确认弹窗前端做了字段脱敏（`password/passwd/token/secret`），预览 `summary` 也未含密码；但 `invoke` 返回的 JSON `params`、`GET /confirmations/{id}` 响应以及进程内存记录中均为明文密码，会进入浏览器网络面板/前端内存/Agent 调用日志。
- **复现证据（探针 P3）**：管理员 invoke `admin_users.create` 后响应中 `params.password == "Plain-Secret-2026!"`，`summary` 不含密码。
- **影响**：管理员初始密码/重置密码在确认流程中被不必要地扩散，违背最小暴露原则。
- **建议**：确认响应中统一对敏感 key 脱敏（如 `"***"`），真实参数仅在服务端记录/执行时保留；或改为“设置密码”只在执行时由一次性安全通道提交；补充断言响应不含明文密码的测试。

### F-05【中】`chat.ask` 动作绕过问答限流/并发控制，失败时也不落库失败记录
- **位置**：`backend/app/services/agent_catalog.py:1348-1395` vs `backend/app/api/v1/chat.py:97-120, 179-209`
- **问题**：聊天 REST 入口会执行 `limiter.hit_daily`（每日问答配额）与 `limiter.acquire/release`（并发问答互斥），异常时调用 `persist_failure` 落库；Agent 动作 `chat.ask` 直接创建 `WorkflowEngine` 并 `await engine.run(state)`，既不检查日配额/并发，也不在失败时保存失败记录。
- **影响**：Agent 可无限次触发问答消耗 LLM 配额并并发压垮模型/向量依赖；失败问题在会话历史不可见（排障与审计缺口）。
- **建议**：在 `chat.ask` handler 复用 chat 路由的限流/并发/失败落库逻辑（抽为公共异步函数）；补充 mock 限流器命中测试。

### F-06【低】参数校验把显式 `null` 当作“未传”，可空字段无法通过 Agent 动作清空
- **位置**：`backend/app/services/agent_actions.py:177-183`
- **问题**：`if key in params and params[key] is not None` 分支将显式 `null` 与缺失等同。对于 `notices.update` 的 `effective_at/expires_at` 等可为 `None` 的字段，Agent 无法传入 `null` 将其清空；REST 接口（Pydantic `exclude_unset`）支持显式置空。
- **复现证据（探针 P4）**：`validate_action_params(notices.update, {"notice_id":1,"expires_at":None,"title":"x"})` 结果丢弃 `expires_at`，仅保留 `notice_id/title`。
- **影响**：Agent 与 REST 能力语义不一致，无法通过代理移除公告有效期。
- **建议**：区分“字段缺失”与“显式 null”：对 `nullable` 字段保留 `None` 并透传给处理器；在 schema 增加 `nullable: true` 标记；补测试。

### F-07【低】确认执行缺少超时/取消异常兜底，异常中断时记录可能永久停留在 `executing`
- **位置**：`backend/app/services/agent_actions.py:260-310`
- **问题**：`claim` 后状态置为 `executing`；处理器仅捕获 `Exception`，`asyncio.CancelledError`（BaseException）或进程内其他中断不会调用 `finish`，记录将保持 `executing`（后续确认/取消均 409），直到进程重启（因存储为内存）；同时没有执行超时控制，慢 LLM/入库任务会长期占用记录。
- **影响**：罕见中断场景下单个确认请求卡死、容量被逐步占用（与 F-01 叠加风险）；影响面有限（低概率 + 内存存储重启即恢复）。
- **建议**：`try/except BaseException` 对取消也执行 `finish(error="执行被中断")` 后重抛；为耗时动作增加超时包装；补取消/超时单测。

### F-08【低】在线用户 MySQL 回查失败静默降级，可能返回旧角色/已禁用账号并伴随连接超时等待
- **位置**：`backend/app/services/online_users.py:36-71`
- **问题**：`_user_rows` 捕获全部异常后返回空映射，服务回退到 token 快照：token 中的角色/业务域可能已过期（或账号已禁用但尚未触发吊销），且每次查询都要等待数据库连接失败。探针 P5 使用不可达 DB（`connect_timeout=1`）耗时约 2.0s 才返回，生产配置无短超时可能更久。
- **影响**：MySQL 故障时在线列表展示过期信息且接口变慢；属降级可用性设计，不是数据错误，但缺乏可观测标识（前端不知道已降级）。
- **建议**：返回降级标记（如 `degraded: true`）；数据库连接配置短超时；异常时明确日志/监控；补 DB 不可达用例。

### F-09【低】前端 `useConfirmation.run()` 重入竞态：弹窗等待决策期间再次调用会覆盖 resolver，旧 Promise 永不结束
- **位置**：`frontend/src/composables/useConfirmation.ts:46-69`
- **问题**：`run()` 仅在 `loading` 为真时拦截；invoke 完成后 `loading` 被置回 `false`，弹窗等待用户决策期间为 `false`。若同一 composable 实例在此期间再次调用 `run()`（组件卸载/复用/键盘快捷触发/其他模块复用），会覆盖 `request` 与 `resolver`，前一次 `run()` 返回的 Promise 永不 resolve，且前一条后端确认请求悬挂至 TTL。
- **影响**：当前两个使用页面有模态遮罩，实际触发概率低；但作为“可被所有模块复用”的原子组件，应在内部杜绝。
- **建议**：增加 `if (resolver) { onError('请先处理当前确认弹窗'); return null }` 或在 `run` 开始时若已有 pending 先取消；组件卸载时 settle(null)。

### F-10【低】`ConfirmActionDialog` 关闭按钮/ESC 仅触发 `cancel` 事件，未同步 `update:modelValue`
- **位置**：`frontend/src/components/ConfirmActionDialog.vue`（`onVisibleChange`）
- **问题**：点击右上角关闭或按 ESC 时 `onVisibleChange(false)` 仅 `emit('cancel')`；`visible` 的关闭依赖父组件监听 `@cancel` 并调用 composable 的 `cancel()`。若新模块仅使用 `v-model` 而未绑定 `@cancel`，弹窗视觉上无法关闭（父值仍为 true）。
- **影响**：对复用方的使用契约要求较高，容易误用。
- **建议**：关闭时同时 `emit('update:modelValue', false)` 与 `emit('cancel')`，或在组件内统一处理。

### F-11【低】`reservations.create` 冲突错误在确认记录中的 `error` 为 Python 字典字符串，展示/返回一致性弱
- **位置**：`backend/app/services/agent_catalog.py:451-467`；`backend/app/services/agent_actions.py:290`
- **问题**：冲突时 `HTTPException(detail={...})`，`confirm_action` 以 `str(exc.detail)` 写入 `error`，变成 `"{'message': ..., 'conflict_reservation_id': ...}"`；与普通字符串错误格式不一致，前端/Agent 解析体验差。
- **建议**：统一错误消息提取函数（dict 取 `message`）；补充冲突确认用例。

### F-12【低】文档删除的未链接清理对 `file_path` 类型敏感（既有代码被新动作复用）
- **位置**：`backend/app/api/v1/documents.py:127-133, 547`；`backend/app/services/agent_catalog.py:929`（`documents.delete` handler）
- **问题**：`_unlink_upload` 仅捕获 `OSError`，若历史数据/异常写入导致 `file_path` 为 `None` 或非路径值，`Path(None)` 会抛 `TypeError`，此时数据库/向量已删除但接口 500。当前 ORM 字段非空，实际概率低。
- **建议**：`_unlink_upload` 入参判空并捕获 `(OSError, TypeError, ValueError)`；该风险为既有实现，Agent 删除动作直接复用后同样受影响。

### 架构性已知限制（记录，不计为本次缺陷）
- **R-01【中，部署相关】** `AuthTokenStore` 会话表与 `ConfirmationStore` 均为**进程内存**：多 worker 部署时在线列表/强制下线/确认请求跨进程不一致；项目既有 token 吊销表同样有此限制，代码注释已说明。单进程/演示环境不受影响；若上多 worker 需替换 Redis/DB 共享存储。

---

## 4. 测试覆盖缺口（建议补充的用例）

1. **online_users.kick 的 Agent 确认正向自动化用例**：目前仅权限拒绝用例 + 浏览器人工走查通过，缺少 API 级“invoke→confirm 后目标 token 401”的自动化测试。
2. **MySQL 真实模式下的 Agent 动作正常流程**：自动化仅覆盖 `admin_users.*`；`documents.list/get/delete`、`admin_analytics.overview`、`admin_feedback.*`、`admin_unmatched.*` 在无 MySQL/无真实向量时只验证了错误映射，建议增加 MySQL/Qdrant mock 环境的正常流程与边界用例。
3. **前端自动化测试**：项目当前没有前端单测/组件测试；`ConfirmActionDialog` 的脱敏、关闭/取消、`useConfirmation` 重入与卸载、`OnlineUsersView` 自动刷新与请求序号未自动化。
4. **文档上传/失物图片上传**：为 multipart/二进制传输，未纳入 Agent 动作标准化接口（若要求“所有功能点”均可代理调用，需要补充 base64/临时文件协议设计）。
5. **4 项环境跳过用例**：Neo4j/OCR/dist 等依赖环境，本次仍跳过；建议在 CI 或具备依赖的环境补跑。

---

## 5. 建议修复优先级

| 优先级 | 编号 | 建议动作 |
|---|---|---|
| P0 | F-03 | 确认执行时同步 handler 改走 `asyncio.to_thread`，避免阻塞事件循环；加并发慢 handler 用例 |
| P1 | F-01 | 过期 pending 纳入清理/淘汰；补容量回收用例 |
| P1 | F-02 | 公告日期字段加 schema 校验/显式解析，非法返回 400；补数据误改用例 |
| P1 | F-04 | 确认响应与记录对 password/new_password 脱敏；补充响应不含明文断言 |
| P2 | F-05、F-08、R-01 | `chat.ask` 复用限流/并发/失败落库；在线列表降级标记与短连接超时；多 worker 前迁移共享存储 |
| P3 | F-06、F-07、F-09、F-10、F-11、F-12 | 空值语义、取消异常兜底、前端重入/关闭契约、错误格式与清理健壮性 |

---

## 6. 附录：执行记录

```powershell
# 全量后端回归
cd backend
& 'G:\DevEnv\Python\Python314\python.exe' -m unittest discover -s tests
# => Ran 431 tests in 63.169s; OK (skipped=4)

# 新增模块定向执行
& 'G:\DevEnv\Python\Python314\python.exe' -m unittest tests.test_online_users tests.test_confirmations -v
# => Ran 32 tests; OK
& 'G:\DevEnv\Python\Python314\python.exe' -m unittest tests.test_agent_actions -v
# => Ran 26 tests; OK

# 前端构建（TEMP 指向项目内临时目录，构建后清理）
cd frontend
npm run build
# => built in 12.28s（仅 chunk 体积提示）

# 风险探针（临时脚本，已删除）
# P1 确认容量过期 pending → 429（已复现）
# P2 公告非法日期静默通过/清空有效期（已复现）
# P3 确认响应 params.password 明文（已复现）
# P4 显式 null 被丢弃（已复现）
# P5 MySQL 不可达时在线列表回退约 2.0s（已复现）
```

---

## 7. 修复记录（本节为报告出具后的后续修复）

分支：`fix/test-report-findings` → 合并回 `main`；修复后全量回归 **439 项通过（skipped=4）**，前端构建通过。

| 编号 | 状态 | 修复内容 | 新增/更新测试 |
|---|---|---|---|
| F-03 | 已修复 | `confirm_action` 对同步 handler 改用 `asyncio.to_thread` 执行，协程 handler 保持 await | `test_sync_handler_executes_off_event_loop`（校验 handler 不在事件循环线程执行） |
| F-01 | 已修复 | `_purge_locked` 先将过期 `pending` 标记为 `expired`，容量满时可按终态淘汰 | `test_expired_pending_records_are_reclaimed_for_capacity` |
| F-02 | 已修复 | 公告动作日期字段增加 `pattern` 校验；处理器 `_validate_notice_time` 显式拒绝非法/不存在的日期（含日历非法日期），不再清空原有效期 | `test_notices_date_validation_and_nullable_clear` |
| F-04 | 已修复 | 确认记录 `to_dict()` 对 `password/passwd/token/secret/credential` 键统一脱敏为 `***`；内部执行仍使用完整参数 | `test_preview_never_exposes_passwords` 更新为断言响应全文不含明文密码 |
| F-05 | 已修复 | Agent 上下文注入 `limiter`；`chat.ask` 复用每日配额/并发互斥（`hit_daily`/`acquire`/`release`）并在失败时落库降级记录 | `test_chat_ask_uses_rate_limiter_and_releases` |
| F-06 | 已修复 | 参数校验支持 `nullable: true`：显式 `null` 保留并透传（`notices.update` 日期字段可清空） | `test_defaults_and_array_item_validation` 增加 nullable 断言、公告清空有效期断言 |
| F-07 | 已修复 | `confirm_action` 捕获 `BaseException`（含 `CancelledError`）并将确认标记为 failed 后重抛，避免 `executing` 永久卡死 | `test_cancelled_handler_marks_confirmation_failed` |
| F-08 | 已修复 | 在线用户响应新增 `degraded` 字段；前端页面 DB 降级时展示警告提示 | `test_db_failure_marks_degraded_and_falls_back_to_snapshot`、MySQL 测试断言 `degraded=false` |
| F-09 | 已修复 | `useConfirmation.run` 增加 pending resolver 重入保护；组件卸载时自动取消悬挂确认请求并 settle Promise | 前端无单测（构建 + 人工契约检查） |
| F-10 | 已修复 | `ConfirmActionDialog` 关闭/ESC 同时 `emit('update:modelValue', false)` 与 `cancel` | 同上 |
| F-11 | 已修复 | 新增 `_error_detail_message`，`detail` 为字典时提取 `message` 写入确认记录/返回 | `test_dict_error_detail_is_normalized` |
| F-12 | 已修复 | `_unlink_upload` 判空并捕获 `(OSError, TypeError, ValueError)`；删除动作传 `data.get("file_path")` | `test_unlink_upload_handles_missing_path` |
| R-01 | 保留（架构限制） | 会话表/确认表仍为进程内存储（单进程适用）；多 worker 部署需迁移共享存储 | — |

修复后测试统计：原有 373 项 + 新模块 66 项 = **439 项**（`OK (skipped=4)`）。
