# 范围、需求映射与验收门禁

> 2026-10-08 更新：内核（K、R 系列）改为按 `REDESIGN.md` 重写，“当前实现”列仅作回归基准参考，“动作”列中的“保留／改造”应读作“重写并通过回归基准”；`REDESIGN.md` 第 3 节的场景矩阵新增为“开箱即用”的验收。P、X 系列不受影响。

状态：G1 产出，2026-10-07。所有“当前实现”列来自只读源码审计（计划文档第 12 节），未运行验证；“验证”列是要在对应阶段补充的证据，当前均**未执行**。

## 1 范围

### 1.1 首期范围（含）

- 内核五项（`case.py`、`apicall.py`、`log.py`、`callstack.py`、`cmd/xautotestrun.py`）的通用化，含 `collect` 子命令与 Runner 契约。
- requests 层 HTTP/JSON 请求，可选 OpenAPI 响应校验（有 schema 时校验，无 schema 时报告标明未校验）。
- 本地与 CI 全闭环：JSON、JUnit、基础报告、退出码门禁。
- 平台：项目、仓库、方法集、任务完整模型；按 revision 展示用例；手动、定时、webhook 触发；运行状态、历史、失败详情、取消；拉取式 HTTP worker；内置调度进程；本地用户与 `APIToken` 认证；管理 API、OpenAPI 接口文档与流程图（本期不含前端界面）。
- 两个独立虚构 HTTP 业务样例；缺陷注入元测试；干净环境安装验证。
- pytest 适配插件（G3）。

### 1.2 首期范围外（不含，不得顺手实现）

- gRPC、Protobuf、streaming、消息队列等其他协议（仅留 `Transport` 扩展点）。
- Go 调度器（待 G2 之后的吞吐对比数据）。
- 账号池、mock 平台、业务库、星海、蓝盾、cube、engine 传输、assist 远程函数（公司专有，不进通用工作区）。
- 覆盖率（`codecov`、`modcov`）、统计运营（`statistic`、`scheduletask` 的统计部分）、代码生成（`codegen`）、虚拟商户、验收标准同步。
- Web IDE、可视化编排、自研 DSL、多租户、复杂 RBAC、Kubernetes Operator、不可信代码沙箱。
- 数据库分表（默认不启用；仅旧库兼容抽象）。

## 2 需求映射

阶段：G2 内核与 CLI 闭环；G3 扩展与 pytest；G4 平台与 worker；G5 验收发行。

### 2.1 内核与运行器

| ID | 需求 | 当前实现 | 目标模块 | 迁移／补充动作 | 验证 | 阶段 |
| --- | --- | --- | --- | --- | --- | --- |
| K1 | 用例生命周期 setup→test→teardown | `case.py` `XUnitTestBaseCase.run`、`setUp`/`tearDown` 委托 `setup()`/`teardown()` | `case.py` | 保留语义；去除对公司模块的 import | 生命周期特征测试：顺序、异常时仍清理、失败不吞 | G2 |
| K2 | 中间件 before 顺序、after 倒序 | `_Middleware` 硬编码字符串，`importlib` 加载 8 个公司中间件 | `case.py` 中间件注册表 | 改注册表；默认仅调用链、日志、结果收集；公司中间件移出 | 注册顺序测试；默认配置下不 import 私有模块 | G2 |
| K3 | 上下文传递 | `XCaseContext`，环境变量优先于上下文字典 | `case.py` | 保留；记录优先级规则到文档 | 优先级测试 | G2 |
| K4 | requests 层请求 | `apicall.py:api_call` 经 engine HTTP 代发；`HeaderType` 6 种 | `apicall.py`＋`Transport` | 改 `requests` 直连；移除私有协议与 proto 模板路径；记录旧到新调用映射 | 对本地虚构服务：成功、4xx、5xx、超时、重试 | G2 |
| K5 | 请求前后钩子 | `_HANDLERS` 动态加载 9 个处理器 | `apicall.py` 钩子注册 | 改注册；去除路由、mock、票据等公司处理器 | 钩子顺序、异常隔离测试 | G2 |
| K6 | 调用链本地记录 | `callstack.py` 依赖 assist＋redis | `callstack.py` 默认层 | 重写默认层；定义 `CallChainProvider` | 无外部服务时失败用例工件含请求链；脱敏测试；示例扩展实现 | G2 |
| K7 | 日志 | `log.py` | `log.py` | 保留 | 现有 `test_log` 离线可运行性核实 | G2 |
| K8 | 配置 | `util/config.py`，导入期读取、内网域名、`/usr/local/qspace` | 新配置层 | 重写；环境变量＋文件；无配置时可 import | 空环境 `import xautotestcli` 成功且无网络访问 | G2 |
| K9 | 重试与头注入思路 | `xcdc/request.py`（`retrying`，5xx 重试、4xx 不重试） | `apicall.py` | 仅取思路；默认不重试有副作用请求；公司头名不带入 | 重试策略测试 | G2 |
| R1 | 发现与选择 | `CaseRunner.run_path`、`-run` 正则 | `cmd/xautotestrun.py` | 保留；稳定 `case_id` | 参数化用例 ID 稳定性测试 | G2 |
| R2 | 数据驱动 | `-d` csv／json／`@file` | `cmd/xautotestrun.py` | 保留（不含 ddbf） | 数据驱动测试 | G2 |
| R3 | 并发 | `multiprocessing.Pool`，并发小于 100 | `cmd/xautotestrun.py` | 保留；并发隔离（run／case 命名空间） | 并发不串用资源测试 | G2 |
| R4 | 结构化结果与门禁 | 表格输出；星海与 xcdc 上报 | `ResultSink`（JSON、JUnit） | 新增；去除星海与 xcdc 上报 | 元测试：0 用例、全跳过、配置错误的退出码与报告 | G2 |
| R5 | 超时与取消 | `CaseRunState.TIMEOUT_ERROR`；无外部取消 | Runner 契约 | SIGTERM 取消、宽限期、部分结果 | 取消与超时测试（含 Windows 行为核实） | G2 |
| R6 | 用例清单提取 | 外部 case scanner（缺失） | `collect` 子命令 | 新增 | 样例仓库清单与 `case_id` 稳定性 | G2 |
| R7 | 资源生命周期 | 账号池中间件 `_AccountMiddleWare`（专有） | `ResourceProvider` 接口＋本地默认 | 新接口；不迁入账号池 | 并发隔离、部分初始化失败释放、清理失败不覆盖主失败 | G2 |
| R8 | 鉴权 | `xcdc/auth.py` OA 登录（专有） | `AuthProvider` 接口＋环境变量默认 | 新接口 | 凭证不出现在日志与工件的扫描测试 | G2 |
| R9 | pytest 适配 | 无 | pytest 插件 | 新增（ADR-001） | 同一批用例在两种入口结果一致；验证中间件仍执行 | G3 |
| R10 | 可选 OpenAPI 响应校验 | 无 | 内核可选组件 | 新增 | 注入结构错误必失败；无 schema 时报告标明未校验 | G3 |

### 2.2 平台与 worker

| ID | 需求 | 当前实现 | 目标模块 | 迁移／补充动作 | 验证 | 阶段 |
| --- | --- | --- | --- | --- | --- | --- |
| P1 | 配置脱离配置中心 | `util/rainbow_client.py`，import 期初始化约 40 处调用 | settings＋环境变量 | 替换；所有 import 期外部初始化改惰性 | 无内网下 `check`、`migrate`、`runserver` 通过 | G4 |
| P2 | 项目与仓库 | `project`：`Project`、`Repo`、`ProjectMember`、`ProjectRole`、`RepoDirectory` | `project` | 保留；去 `ProjectDomain` 与组织架构视图；通用 webhook | 增删改查、权限、webhook 签名测试 | G4 |
| P3 | 用例清单与结果 | `caseinfo`：`CaseFileInfo`（含 `FCaseCode`）、`TestMethodInfo`、`TestCaseInfo`、`TestCaseExecutionResult` | `caseinfo` | 去源码字段；单表；去 XUC 关联；新增 `attempt_id` | 新库读写测试；按 revision 展示 | G4 |
| P4 | 方法集与数据驱动文件 | `methodset`：`MethodSet`、`DataDrivenFile`、`DataFileContent` | `methodset` | 保留；去 CI 相关模型；存储去 COS | 方法集执行测试；数据文件与 `-d` 一致 | G4 |
| P5 | 任务定义与实例 | `task`：`Task`、`TaskCoverMethodSet`、`TaskExecutionInstance` | `task` | 保留；通知通用化；新增触发来源 | 手动触发、取消、状态测试 | G4 |
| P6 | 任务拆分与下发 | `execution/distribution.py` `send_task` 到 Celery（Redis 库 5） | `execution` ＋任务表 | 改写为创建 `WorkItem`；去 Celery | 切分策略、数据驱动拆分测试 | G4 |
| P7 | worker 领取与租约 | worker 为 Celery 消费端；无心跳、无取消 | `xautotestworker`＋ worker 协议 | 重写（ADR-003） | 原型五场景；重复投递、失联、取消 | G4 |
| P8 | 结果回收 | 直写 MySQL、Redis 计数、TDMQ 三路 | worker `result` 端点 | HTTP 提交结果与工件；迟到结果拒绝 | 迟到结果不回退终态；幂等提交 | G4 |
| P9 | 重试与补偿 | `DistributionRetryTask`、`detect_case.py`（SQL CAS） | `execution` | 按新 attempt 机制重写；保留所有 attempt | 重试后通过仍可见失败 attempt | G4 |
| P10 | 定时触发 | `django_celery_beat` `PeriodicTask` | 调度进程 | 新增（ADR-003 3.5） | 重启补触发、双实例不重复、重叠跳过、时区边界 | G4 |
| P11 | 用例扫描 | 外部 case scanner（缺失），`project/task.py` 空桩 | 扫描工作单元＋`collect` | 新增 | 推送后清单按 revision 更新；重复推送幂等 | G4 |
| P12 | 认证与权限 | 公司网关 OA 加 JWE；`APIToken` 回退；`DEBUG` 时放行 | Django 本地用户＋`APIToken`＋worker 令牌 | 新增本地登录；去 OA | 登录、权限、未认证拒绝、非调试模式不放行 | G4 |
| P13 | 通知 | `util/msg_sender.py`、`send_task_notify`（专有） | 通用 webhook／邮件 | 新写，范围最小 | 失败／完成通知触发测试；通知失败可见 | G4 |
| P14 | 结果保留期 | 无（靠分表） | 管理命令清理 | 新增，默认 3 个月，全局与按项目可配置 | 清理边界与不误删测试 | G4 |
| P15 | 管理 API、接口文档与流程图（本期不含前端界面，ADR-003 3.5b） | 前端源码不在仓库 | REST API＋OpenAPI 文档＋Mermaid 流程图 | 新写；覆盖计划文档 12.8 范围内的全部管理操作 | API 端到端：触发→worker→被测服务→结果查询；OpenAPI 与实现一致性测试 | G4 |
| P16 | 部署 | `build/`、`conf/`、`.ci/`（公司镜像、`kickStart`） | `deploy/` | 重写通用 Dockerfile 与 compose | 干净环境一键拉起 | G4 |

### 2.3 跨领域

| ID | 需求 | 当前实现 | 目标 | 动作 | 验证 | 阶段 |
| --- | --- | --- | --- | --- | --- | --- |
| X1 | 凭证脱敏 | 多处硬编码（位置见计划文档 12.4） | 通用工作区无凭证 | 从脱敏快照建库；扫描 | 全文检索无公司域名、凭证、个人邮箱 | G0 收尾 |
| X2 | 公司耦合清零 | 内网域名、私有包 import | 零耦合 | 剥离与对照表 | 检索加断网运行 | G2、G4 |
| X3 | 结果模型 | 两套状态码（ADR-006） | 统一模型 | 迁移适配层映射 | 映射表测试 | G2 |
| X4 | 旧调用映射 | 旧 `api_call` 配置字典 | 新调用方式 | 记录旧到新映射 | 迁移文档中的样例可运行 | G2 |

## 3 验收门禁

每个阶段的完成必须附实际命令、结果与代码提交；未执行的验证不得标记为通过。

### G2 门禁（内核与 CLI 闭环）

1. 空环境安装并 `import xautotestcli`，不访问公司网络；检索无内网域名与凭证。
2. 对虚构 HTTP 订单服务运行完整场景（准备数据→创建→查询→业务断言→清理），成功路径通过。
3. 注入真实缺陷（响应结构错误、业务状态错误、鉴权错误）后用例失败，运行器退出码非零；元测试自动检查退出码与报告内容。
4. 0 用例、全跳过、配置错误、报告丢失均不被当成成功。
5. 失败用例的结果工件含完整请求链且已脱敏。
6. 并发运行时资源不串用；setup、断言、teardown 任一失败时已获取的资源被释放，清理失败与主失败分别保留。
7. 运行器可被外部子进程调用，取消与超时有测试。
8. Go 调度器的对比基线（现有 `multiprocessing.Pool` 的吞吐数据）已记录。
9. 契约测试（ADR-009）：`xat` 的真实输出——通过、失败、配置错误、被强杀后的事件文件各一份——通过结果与事件 schema 校验；全部黄金样例通过校验。
10. 结果判定规则（ADR-006 补充）：构造“结果文件写完后进程崩溃”和“被取消”两种场景，运行级结果都不是 `passed`。
11. 钩子兼容（ADR-007 修正 b）：给某个事件新增一个参数后，按旧参数列表声明的外部钩子仍能运行。
12. `collect`（ADR-007 修正 a）：输出的 `case_id` 与按目录、相对目录、单个文件运行时的 `case_id` 一致。

### G3 门禁

1. pytest 入口与原生入口对同一批用例结果一致；中间件仍执行。
2. 第二个 HTTP 业务（不同鉴权与数据准备）只增加业务包与配置，核心未改；若改了，记录原因与缺失的扩展点。
3. 缺陷注入元测试覆盖两个业务。
4. 有 OpenAPI 时结构错误被检出；无 schema 时报告标明“契约未校验”。

### G4 门禁（平台与 worker）

1. 无内网服务下 `check`、`migrate`、`runserver` 通过；从零建库。
2. 12.7 原型五场景全部通过（领取互斥、失联中断、取消、迟到结果拒绝、领取延迟已记录）。
3. 同一用例在 CLI 与平台运行，业务断言结果一致。
4. 定时：重启补触发、双实例不重复、重叠跳过、时区边界测试通过；调度进程停止时页面有提示。
5. 重试后通过的任务仍可查看失败 attempt。
6. webhook 推送后用例清单按 revision 更新，重复推送幂等。
7. API 端到端：触发→worker→被测服务→结果查询；OpenAPI 文档与实现一致，流程图覆盖触发、领取、心跳、取消、回传、定时、扫描。
8. 非调试模式下默认配置不放行未认证请求。
9. 契约（ADR-009）：服务端用黄金样例校验入库；遇到未知枚举值不崩溃（记为 `unknown`）；遇到未知 `schema_version` 明确拒绝；CI 重新生成 OpenAPI 文件并与提交的文件对比，不同则失败。
10. 闭环验收（`REDESIGN.md` 4.7.6）六条全部可运行：创建任务到查到结果；CLI 与平台结果一致；注入缺陷显示 failed 及请求链；强杀 worker 后为 interrupted；取消后为 cancelled；旧 attempt 的迟到结果被拒绝。
11. 调度器（ADR-007：必要功能，发布前必须有）：验收条目见 ADR-003 3.5。

### G5 门禁

沿用计划文档第 10 节，以两个 HTTP 业务样例、CLI 模式、平台模式在干净环境、断网条件下运行；CI 结果只有在真实可核验时才记录，未访问真实 CI 时只报告本地验证；每条范围对应实现位置、测试名、命令、结果与代码 SHA。

## 4 度量项（实测后记录，不预设数值）

首次运行耗时、新增一个接口用例的耗时、第二业务接入改动量、失败定位耗时、Runner 并发吞吐（Go 对比基线）、任务领取延迟、结果表增长与清理耗时。缺陷检出须列明注入缺陷清单；业务覆盖须定义风险／场景分母，不以“调用过多少接口”代替。
