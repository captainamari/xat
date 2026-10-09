# 架构决策记录（ADR）

> 2026-10-08 更新：内核部分已按 `REDESIGN.md` 重新设计，ADR-001、002、004、005、006 中涉及“把现有五个文件迁入”的表述，以 `REDESIGN.md` 第 8 节的影响表为准（内核改为重写，现有行为作为回归基准）。ADR-003（平台）不受影响。
>
> 2026-10-09 更新：新增 ADR-007（闭环骨架与执行契约）、ADR-008（服务端框架与版本）、ADR-009（契约文件）；ADR-006 末尾补充两条结果判定规则。ADR-001—005 的正文其余部分仍保持原文，未逐条改写，冲突处以 `REDESIGN.md` 与 ADR-007—009 为准。

状态：G1 产出，2026-10-07。依据为只读源码审计（`automation-framework-portability-plan.md` 第 12 节），未运行任何构建、迁移或原型。每条决策标注状态：

- **已确认**：用户已明确确认。
- **暂定**：用户已采纳方向，但依赖后续验证；验证不通过时按所列条件改选。
- **提议**：本文提出，用户尚未逐项确认；不阻塞 G2 开工，但相关阶段开始前须确认。

---

## ADR-001 运行内核：unittest 为主，pytest 作后续适配

状态：已确认（2026-10-07）

**背景**：用例基类 `XUnitTestBaseCase` 继承 `unittest.TestCase`（`xautotestcli/case.py`），运行器 `cmd/xautotestrun.py` 的 `CaseRunner` 负责发现、数据驱动、`multiprocessing.Pool` 并发与结果表格。中间件在 `XUnitTestBaseCase.run` 中包裹 `setUp → test_* → tearDown`。

**决策**：

1. G2 以 `XUnitTestBaseCase` 与 `CaseRunner` 的现有语义为内核，不替换运行内核。
2. pytest 作为适配插件在 G3 提供：收集 `unittest.TestCase` 子类，把结果映射为 ADR-006 的结果模型。不重新实现 pytest 的发现与 fixture 体系。
3. 适配插件不得改变用例语义：中间件顺序（before 顺序、after 倒序）、`case_run_id` 生成、清理时机与原运行器一致。

**未验证的假设**：pytest 对 `unittest.TestCase` 的原生支持会调用 `TestCase` 的 `run`/`__call__`，因此 `XUnitTestBaseCase.run` 里的中间件应当仍被执行。此点需在 T3.1 用生命周期特征测试（T0.5 产出）验证，不能直接当成事实。

**更新（2026-10-09）**：用户决定 pytest 暂不考虑，先实现 unittest。原型 2026-10-08 在默认运行时验证过一次通过路径，此后新增的功能未在 pytest 下验证；相关测试默认跳过（设置 `XAT_TEST_PYTEST=1` 运行）。pytest 适配仍按本 ADR 排在后续阶段。

**后果**：现有基于 unittest 的用例无需改写；pytest 生态（插件、fixture）只能在适配层使用，不进入内核。

---

## ADR-002 请求层与 Go 引擎

状态：已确认方向；Go 调度器的引入条件为暂定

**背景**：现有 `apicall.py:api_call` 把请求配置字典经 HTTP 交给公司 engine（`/api/execute`），由 engine 代发 svrkit、appsvr、logicsvr 等私有协议。engine（Go）源码缺失。用户确认的 engine 设计意图是用 Go 并发执行 case 以提升效率。

**决策**：

1. 内核只内置一个传输实现：基于 `requests` 的 HTTP/JSON。svrkit、appsvr、logicsvr、transferlogic、xcgi 等 `HeaderType` 及 proto 模板路径（`_req_json_template`、`XPBMessage`）不进通用工作区。
2. 定义最小 `Transport` 扩展点（见 TARGET_ARCHITECTURE.md 第 4 节），使 gRPC 等协议日后可作为插件提供；首期不实现、不验收。
3. Go 引擎的定位为“运行器之上的并发调度器”：以子进程方式调用 CLI 运行器，实现与 Python worker 相同的 HTTP 协议（ADR-003），不重新实现用例语义，不介入请求发送。
4. 引入 Go 调度器的前提：G2 完成后，用同一批 case 对比 `CaseRunner` 现有 `multiprocessing.Pool` 与 Go 调度的吞吐、资源占用和调度开销。数据支持才实现；没有数据不宣称 Go 更快。

**后果**：G2 必须把运行器做成可被外部进程稳定调用的接口（Runner 契约，见 TARGET_ARCHITECTURE.md 第 3 节），这是 Go 调度器与 Python worker 的共同前提。

---

## ADR-003 平台数据通路

状态：任务下发方式暂定（原型验证后定版）；其余已确认或提议，逐条标注

### 3.1 用例真源与 JobSpec（提议）

- Git 为用例源码唯一真源。`CaseFileInfo` 保留文件路径、仓库、revision 等元数据，去掉 `FCaseCode` 源码字段（现状 worker 即从该字段读取并 `exec`）。
- 任务以 `JobSpec` 引用不可变输入：仓库与 revision、用例选择、环境引用、依赖锁摘要、参数与 seed。不序列化 Python 函数，不携带源码与凭证。
- worker 负责检出 revision 并用依赖锁建环境；Git 访问凭证存放于 worker 侧配置，不进 `JobSpec`。首期只运行受信仓库。

### 3.2 任务下发：拉取式 HTTP worker（暂定，已确认采纳）

- 不沿用 Celery，也不引入通用任务队列库。管理台持有任务表，worker 经 HTTP 注册、领取、心跳续租、回传事件与结果工件；取消经心跳响应下发。
- 理由（见计划文档 12.7）：需求核心是租约、心跳、取消与幂等，通用队列库只能部分提供；现有 worker 也是靠 `acks_late`、补偿扫描与 SQL CAS 自行补足。该方案同时消除 Redis／RabbitMQ、TDMQ 依赖，并使 worker 不再持有管理台数据库凭证。
- 与 ADR-002 相容：Go 调度器可实现同一份协议，作为另一种 worker。
- 协议与状态机的初版见 TARGET_ARCHITECTURE.md 第 5 节。
- **验证条件（定版前必做的原型）**：① 两个 worker 竞争同一任务不重复领取；② 强杀 worker 后租约过期并标记中断；③ 取消运行中任务；④ 过期 `attempt_id` 的迟到结果被拒绝；⑤ 记录领取延迟。
- **改选条件**：原型显示延迟或数据库负载不可接受，或发现无法覆盖的功能点时，优先改用 Procrastinate（需 PostgreSQL），其次继续使用 Celery。worker 与运行器的契约不变，因此改选只影响任务通道。
- 这是自研方案；预计的实现规模未经验证。

### 3.3 管理台模型：保留完整模型（已确认）

保留“项目、仓库、方法集、任务”完整模型。范围、不带入的部分与后果见计划文档 12.8 与 MIGRATION_PLAN.md。核心是：公司专有字段与模块不带入；用例清单来源（原 case scanner，源码缺失）由 CLI `collect` 命令加扫描任务补上（T4.7b）。

### 3.4 数据库与分表（已确认：新库不分表）

- 新库默认不分表。128／256 张按项目 ID 或接口 ID 取模的表、按天的结果表、按月的任务实例表，在新库中均改为普通单表，由 Django migrations 创建。
- 数据访问层保留“按表名后缀访问”的抽象，仅在兼容旧库时启用，默认关闭。
- 结果表与任务实例表增长最快：默认以**可配置的保留期清理**（定期删除超期结果；**默认保留 3 个月，可全局与按项目自定义**，已确认 2026-10-08）控制规模，并建立 `(项目 ID, 创建时间)` 类复合索引。是否需要分区，以 G4 后实际数据量与查询耗时为准。
- 数据库选择（**已确认 2026-10-08**）：Django ORM 为唯一访问方式（去掉直连 `DBConnector` 与原始 SQL 建表）；主支持 **MySQL 8.0+**（现有模型与迁移基于 MySQL，旧库迁移路径最短）；PostgreSQL 在 CI 矩阵中验证后列为支持；SQLite 仅限本地单进程演示，不用于多 worker。领取任务使用 `select_for_update(skip_locked=True)`，MySQL 与 PostgreSQL 的实际行为须在原型中验证，SQLite 不支持并发领取。
- 迁移文件：通用版以清理后的模型生成新的初始迁移，不沿用 `case` 22 个、`caseinfo` 21 个等历史迁移（它们含已移除模型且无法保证从零 `migrate`，该点未验证）。旧库升级另给显式迁移脚本与回滚步骤，不改写历史迁移。

### 3.5 定时调度（已确认必要）

- 内置轻量调度进程（管理命令，独立于 Web 与 worker），到点写入与手动触发完全相同的任务记录，不另起执行路径。
- 防重复：以 `(任务 ID, 计划触发时间)` 为唯一键，辅以行锁，多实例下同一时刻只触发一次。
- 显式策略：错过触发（重启或宕机期间）默认补一次并标明“迟到触发”；上一次运行未结束时默认跳过并记录；均可按任务配置。
- 时区：按任务显式配置，数据库统一存 UTC。
- 可见性：调度进程有心跳，停止超过阈值时页面提示。
- 不依赖 Celery beat 与 `django_celery_beat`。

### 3.5b 管理界面交付形态（已确认 2026-10-08）

- 本期只交付**服务端**，不交付前端界面。服务端以 REST API 形式提供全部管理能力，并配套：① OpenAPI 接口文档（由代码生成并纳入测试，保证与实现一致）；② 流程图（任务触发、领取、心跳、取消、结果回传、定时触发、用例扫描的时序图与状态机图，使用 Mermaid，随文档版本管理）。
- 目的：后续可用任意前端技术快速搭建界面；API 不得依赖服务端渲染页面才能使用。
- 因此“页面端到端”类验收改为“API 端到端”：由测试脚本经 API 完成触发→worker→被测服务→结果查询。界面验收待前端阶段另立。
- 前一版文档中“服务端渲染 Django 模板”的建议作废。

### 3.6 认证与配置（提议）

- 配置：全部由环境变量与 settings 提供，无配置中心；`SECRET_KEY`、数据库、worker 令牌等无默认值或仅有显式不安全的开发默认并在非调试模式下拒绝启动。
- 认证：保留 `APIToken`（`apisecurity`）作为 API 访问方式，新增 Django 本地用户登录用于界面；worker 使用独立的 worker 令牌（库内仅存哈希）。公司 OA 网关认证不带入。需要对接 SSO 的使用者通过 Django 的 `AUTHENTICATION_BACKENDS` 自行接入，不再自建插件框架。
- 默认值修正：`ALLOWED_HOSTS`、CORS、`debug_toolbar`、`CELERY_ACCEPT_CONTENT` 的 pickle 等现有不安全默认均不带入（现状证据见计划文档 12.3）。

---

## ADR-004 调用链设计：本地记录加可选回查

状态：已确认（2026-10-07）

**背景**：现有 `callstack.py` 依赖 assist 与 redis 做跨服务器调用链回查，原因是公司全面采用微服务部署；并非所有使用者如此。

**决策**：保留调用链这一设计，分两层：

1. 默认层：按 `case_run_id`，对每次请求记录 `trace_id`、请求序号、方法与 URL、状态码、耗时、请求与响应摘要（敏感头与字段脱敏），写入日志与结果工件。`trace_id` 经请求头传递，头名可配置；默认建议使用 W3C Trace Context 的 `traceparent`（设计建议，落地前核实）。无任何外部依赖。
2. 扩展层：`CallChainProvider` 接口，含请求前、响应后、用例结束后三个钩子，用例结束后可回查服务端调用链并并入结果工件。assist＋redis 的实现属公司专有，不进通用工作区。

**验收**：无外部服务时默认层可用；扩展点有一个本地示例实现，证明钩子足以承载跨服务回查。

---

## ADR-005 通用资产边界与剥离原则

状态：已确认（2026-10-07）

**决策**：

1. xautotestcli 的通用内核限定为五项：`case.py`、`apicall.py`（改为 requests 层）、`log.py`、`callstack.py`（ADR-004）、`cmd/xautotestrun.py`，加引用闭包所需的支撑代码（`util/xjson.py`、`util/decorator.py`、`util/pyload.py:load_module_clearly`、`xcdc/const.py` 中的 `CaseRunState` 与 `CtxKeys`）；`util/config.py` 重写。
2. 业务库（`business/*`、`xautotestbusi`）不进通用资产；通用工程仅自备虚构样例业务包用于验收与示范。
3. 公司专有能力不进通用工作区，也不作为“外置适配器”维护，留在原公司分支：账号池、mock、星海、cube／depmonitor、engine 传输与 proto 解析、OA 认证、assist 远程函数、路由头等（清单见计划文档 12.0）。内核只提供钩子与接口。
4. `ddbf/`、`ddbf2/` 去掉（已确认）。
5. 开箱即用的验收标准：第二个业务只增加业务包与配置，内核无需改动；若需改动，说明缺少扩展点。
6. 通用工作区从**脱敏后的快照**建立，不带入凭证、内网地址与个人信息（位置清单见计划文档 12.4）。原公司分支保持不变，作为回退依据。

---

## ADR-006 结果模型与旧状态码映射

状态：提议（G2 的 T2.5 定稿）

**背景**：现有存在两套互不相同的状态码，且有换算关系。CLI 的 `CaseRunState`（`xcdc/caserun.py`）为 SUCCESS=0、ASSERT_ERROR=1、SCRIPT_ERROR=2、SYSTEM_ERROR=3、TIMEOUT_ERROR=4。worker／websvr（`xautotestworker/utils/global_variable.py`、`caseinfo/models/test_case_execution_result_model.py`）为 0 未执行、1 执行中、2 成功、3 断言失败、4 脚本失败、5 系统错误、6 超时、7 跳过、8 异常中止、9 内存溢出，另有 201—204（私有库同步）、301（TDMQ 队列满）、501—506（worker 内部）。worker 的 `case_state_to_method_state` 为 `state + 2`。

**决策**：新模型将生命周期、结果与失败类型分开，并为重跑单独记录 attempt：

| 维度 | 取值 |
| --- | --- |
| 生命周期 | pending、running、finished、cancelled、interrupted |
| 结果（finished 时） | passed、failed、error、skipped |
| 失败类型 | assertion、script（用例脚本未预期异常）、configuration、resource、transport、timeout、framework、cleanup |

相对计划文档第 7 节新增 `script`，因为现有 `SCRIPT_ERROR` 表示用例代码异常，既非断言失败也非框架故障。

**旧码映射（迁移适配层使用，新核心不使用旧码）**：

| 旧码（worker／websvr） | 新模型 |
| --- | --- |
| 0 未执行 | pending |
| 1 执行中 | running |
| 2 成功 | finished／passed |
| 3 断言失败 | finished／failed／assertion |
| 4 脚本失败 | finished／error／script |
| 5 系统错误 | finished／error／framework |
| 6 超时 | finished／error／timeout |
| 7 已跳过 | finished／skipped |
| 8 异常中止 | interrupted |
| 9 内存溢出 | finished／error／resource |
| 201—204、301 | 公司专有（私有库同步、TDMQ），不带入 |
| 501 已执行过 | 重复投递被拒绝，不改变状态（记录事件） |
| 502 信息无效 | finished／error／configuration |
| 503 丢失、504 运行无结果 | interrupted |
| 505 开始重试 | 新建 attempt |
| 506 补偿失败 | finished／error／framework |

CLI 的 `CaseRunState` 0—4 按同一语义映射（0→passed、1→failed／assertion、2→error／script、3→error／framework、4→error／timeout）。

**待核实**：9（OOM）归为 `error／resource` 还是 `interrupted`，取决于进程是否能写出结果；以 G2 的子进程失败测试为准。

**约束**：0 用例、全跳过、worker 中断、报告丢失不得被当成成功；`passed` 之前若有失败 attempt，必须保留 attempt 记录，不折叠为“稳定通过”。

**补充（2026-10-09，来自 ADR-007 的修正 c、d；均未实现）**：

- 结果文件与进程退出码冲突时取更差者；不一致本身标为 `interrupted`，失败类型记 `framework`（例如结果文件已写“全部通过”但进程随后崩溃）。
- 被取消或被强杀的运行，即使已完成的用例全部通过，运行级结果也不得是 `passed`。

---

## ADR-007 闭环骨架与执行契约

状态：已确认（2026-10-09：`REDESIGN.md` 4.7.4 的划分标准采纳；4.7.3 的修正 a—e 采纳，f 按建议处理）

**背景**：用户把“最小单元”定义为“最小可跑通的闭环，包含闭环上各项工具和功能”，即业界所称的 walking skeleton。此前设计中的“最小单元”只是其中一层，即部件之间的接缝（执行契约）。

**决策**：

1. 第一版交付**闭环骨架**：每个部件的最薄实现，串通“写用例→发现→执行→留痕→结果→平台入库→查询”。
2. **划分标准只有一条：功能是否引入新的接缝（部件之间的新接口）。**
   - 进骨架：worker 协议、`collect`、钩子机制及一个示例、`Transport` 与 `Auth` 扩展点（各一个内置实现）、契约文件（ADR-009）。
   - 骨架之后：数据驱动、并发与 Go 调度器、重试、结果保留期清理，以及调度器（定时回归）。调度器只是另一个任务生产者，写同一张任务记录；用户已确认其为必要功能，放在骨架之后、**发布之前**。
3. **执行契约**（接缝层）：身份 `(run_id, case_id, param_id, attempt)`；一次调用一个进程；结果文档；事件文件（无 `run_end` 即判中断）；退出码 0—5（定义见 `REDESIGN.md` 4.6）。
4. 采纳的修正：
   - a. `collect` 移入骨架，做最薄版本（输出 `case_id` 与源码位置）。
   - b. 钩子改为关键字参数传递，并按钩子函数声明的参数名剪裁，使事件日后新增参数不破坏已有钩子。
   - c、d. 见 ADR-006 补充。
   - e. 契约允许一个进程运行多个用例；失败后是否换进程由执行机决定，不写入契约，默认建议换。
   - f. 第一版不整体采用 CTRF；结果字段命名避开其已知字段；CTRF 导出器后续再做，采用前先读规范。

**验证状态**：4.6 所列执行契约的各项已有原型与 27 个通过的测试（Python 3.11.9，Windows）；修正 a—e **均未实现**；闭环的六条验收（`REDESIGN.md` 4.7.6）尚无法运行，因为平台半边未开始。

**后果**：契约（接缝）先于实现固定，并以文件加契约测试保证（ADR-009）；血肉功能后加，不改契约。

---

## ADR-008 服务端框架与版本

状态：已确认（2026-10-08：Django＋DRF＋drf-spectacular，前后端分离，Django 6.0、Python 3.13）

**决策**：

1. 服务端用 Django＋DRF＋drf-spectacular，**只做服务端**；前端待接口文档与流程图完成后另做。Django admin 作运维入口，不作产品界面。
2. Django 6.0，要求 Python 3.12 及以上；服务端用 Python 3.13（本机有 3.13.2）。`xat` 最低 Python 3.11，两者独立部署、独立虚拟环境，互不 import。
3. drf-spectacular 固定到 0.30.x（该库刻意停留在 0.x，次版本升级可能带来破坏性变化，升级时须对比 schema 差异）；DRF 版本在实际安装后固定。
4. 生成的 OpenAPI 文件纳入版本管理，CI 中重新生成并对比（ADR-009）。

**依据**（2026-10-08、10-09 查阅官方页面）：Django 官方页面表明 6.0 及以上要求 Python 3.12＋；drf-spectacular 的 PyPI 页面与文档均把 Django 6.0 与 DRF 3.17 列入支持范围，并说明可用命令行输出接口文件、提供 Swagger UI 与 Redoc 视图。

**风险与未验证**：

- Django 6.0 是否为长期支持版：官方页面未直接写明，我据一般了解认为不是；采用 6.0 意味着需要持续跟随升级，这是用户的取舍。
- **三者在 Python 3.13 上的实际安装与 `manage.py check` 均未验证**（安装命令曾因等待审批超时而未执行）；DRF 对 Django 6.0 的支持只核对了 drf-spectacular 声明的范围，未核对 DRF 自身。
- worker 的长轮询在同步 Django 下占用线程，先用短轮询加间隔规避，未做原型验证。

---

## ADR-009 契约文件

状态：提议（2026-10-09，`REDESIGN.md` 4.8；待用户确认，未实现）

**决策（提议）**：

1. **范围**：管理 API、worker 协议、`JobSpec` 用 OpenAPI（1—3 类，即接口文档）；结果文档、事件文件用 JSON Schema（数据格式文档）；调用约定（命令行、环境变量、退出码）用文字加契约测试。契约与普通文档的区别是有测试在两侧强制。
2. **真源**：OpenAPI 以服务端代码为真源，生成后提交入库；JSON Schema 手写为真源。共同原则：文件一定提交入库，测试证明代码与文件一致（OpenAPI 在 CI 中重新生成并对比，JSON Schema 用 `xat` 的真实输出与黄金样例校验）。
3. **位置可配置，但位置与版本分开**：版本由文件名（`result.v1.json`）与文档内的 `schema_version` 决定，位置只决定文件所在目录。解析顺序：显式参数或设置 → 配置键 `contracts.dir`（环境变量 `XAT_CONTRACTS_DIR`，沿用现有配置规则）→ 包内自带拷贝 → 仅测试时用仓库根的 `contracts/`。默认走包内拷贝，不配置也能工作。`contracts` 成为保留的顶层配置名。
4. **运行时谁读**：服务端读结果文档 schema 用于入库校验；`xat` 与 worker 第一版运行时不读 schema，但 worker 必须按契约解析事件文件，并以黄金样例测试。
5. **拆仓库之后**：契约归产出方所有——结果与事件的 schema、黄金样例归 `xat`，OpenAPI 归服务端；消费方持有按版本固定的拷贝，CI 检查拷贝与归属方逐字节一致。不设单独的契约仓库。
6. **兼容规则**：主版本写入文件名与 `schema_version`，只新增可选字段不升主版本；生产方严格（`extra` 之外不允许多余字段）；消费方宽容（忽略未知字段，未知枚举值记为 `unknown` 并保留原值）；未知 `schema_version` 明确拒绝；`extra` 自由，键建议带命名空间前缀。

**未验证**：未安装 drf-spectacular，未生成过接口文件；结果文档 schema 尚未编写，不知现有原型输出能否通过；服务端的宽容处理尚未实现；包内拷贝与同步脚本的做法未验证；让生成命令在有警告时失败的选项需要用 `--help` 确认。
