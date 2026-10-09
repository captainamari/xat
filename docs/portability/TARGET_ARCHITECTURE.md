# 目标架构

> 2026-10-08 更新：第 3、4 节（内核与扩展点）已被 `REDESIGN.md` 第 4 节具体化，并有可运行原型（`prototype/`）；两处冲突时以 `REDESIGN.md` 为准。第 5 节（平台与 worker）不受影响。

状态：G1 产出，2026-10-07。决策来源见 `ADR.md`。本文中的接口、协议与字段均为**初版设计**，在 G2（运行器与内核）和 G4（平台与 worker）实现时按实际代码与测试修订；未经原型验证的部分已标注。

## 1 总览

```mermaid
flowchart TB
    subgraph 本地与CI
        CLI["xautotestrun（CLI／CI）"]
    end
    subgraph 内核 xautotestcli
        Case["case.py 用例生命周期"]
        Api["apicall.py requests 层"]
        Trace["callstack.py 调用链（本地记录）"]
        Log["log.py"]
        Runner["cmd/xautotestrun.py 运行器"]
    end
    subgraph 平台（可选）
        Web["xautotestwebsvr（Django）"]
        Sched["调度进程（管理命令）"]
        DB[("数据库")]
    end
    Worker["xautotestworker（拉取式）"]
    GoW["Go 调度器（后续，同一协议）"]
    Target["被测系统（HTTP）"]

    CLI --> Runner
    Runner --> Case --> Api --> Target
    Case --> Trace
    Api --> Trace
    Sched --> DB
    Web --> DB
    Worker -- "HTTP：注册／领取／心跳／结果" --> Web
    GoW -. "同一 HTTP 协议" .-> Web
    Worker --> Runner
    GoW -.-> Runner
```

三条原则：

1. 本地与 CI 模式不依赖平台、数据库或任何队列。`xautotestrun` 单独可用。
2. 平台只有一条执行路径：手动触发、定时触发、扫描任务都写入同一张任务表，由 worker 领取并调用同一个运行器。
3. 内核不预设技术栈。协议、资源、鉴权、mock 由使用者通过扩展点接入；内置实现只保证零依赖可跑通。

## 2 工作区布局（提议）

通用工作区建立在从脱敏快照新建的 Git 仓库中，保留三个项目目录，不为追求形式合并或搬动：

```text
xautotest/
  xautotestcli/        内核（Python 包，沿用现有包名）
  xautotestwebsvr/     管理台（Django）与调度进程
  xautotestworker/     拉取式 worker
  examples/
    order_service/     虚构 HTTP 订单服务（被测对象）
    biz_order/         业务包 A（订单流程）
    biz_second/        业务包 B（第二个 HTTP 业务，不同鉴权与数据准备方式）
  tests/               内核特征测试、元测试（缺陷注入）、平台集成测试
  docs/portability/    本目录文档
  deploy/              通用 Dockerfile 与 compose
```

目录名为示意，G2 开始时可调整，但三个项目各自独立发布的原则不变。

> 2026-10-08 补充（以 `REDESIGN.md` 4.7.7 为准）：目标为两个仓库（`xat`、服务端），开发初期同仓库不同目录；两个目录各有 `pyproject.toml` 与虚拟环境、互不 import，仅共享 `contracts/`（schema 与协议文件）。服务端为 Django 6.0＋Python 3.13；`xat` 最低 Python 3.11；worker 经子进程调用 `xat`。

## 3 内核与 Runner 契约

### 3.1 内核五项的目标形态

| 文件 | 目标职责 |
| --- | --- |
| `case.py` | `XUnitTestBaseCase` 生命周期；`XCaseContext`；中间件注册表（before 顺序、after 倒序）。默认中间件仅：调用链记录、日志、结果收集 |
| `apicall.py` | `api_call` 入口、`ApiCallReq`、`ApiCallResult`、重试；基于 `Transport` 发请求；请求前后钩子可注册 |
| `log.py` | 日志，保持现状 |
| `callstack.py` | 调用链默认层与 `CallChainProvider` 钩子（ADR-004） |
| `cmd/xautotestrun.py` | 发现、`-d` 数据驱动、`-ctx`、`-run` 选择、并发、结果输出、退出码；新增 `collect` 子命令 |

### 3.2 Runner 契约（G2 的 T2.5 定稿；Go 调度器与 worker 共用）

下列为设计目标。现有已存在的参数为 `-d`、`-ctx`、`-run`（出自审计，未运行验证），其余为新增。

| 项 | 约定 |
| --- | --- |
| 调用方式 | 子进程：`xautotestrun <路径> [-run <正则>] [-d <数据>] [-ctx <JSON>] --result-json <文件> --junit <文件> --artifact-dir <目录> --timeout <秒>` |
| 输入 | 用例选择、上下文 JSON、数据文件、环境引用均来自参数与环境变量；不读管理台，不读库 |
| 输出 | 结构化 JSON 结果（schema 见 3.3）、JUnit、人类可读报告、工件目录（日志、请求链） |
| 退出码 | 0 全部通过；1 存在失败；2 存在错误；3 收集到 0 个用例；4 配置错误；5 全部跳过（门禁策略可配置为失败）；130 被取消。具体数值在 T2.5 定稿，并有元测试覆盖 |
| 取消 | 收到 SIGTERM 后，在宽限期内终止子进程、执行清理，写出带 `cancelled` 的部分结果；宽限期后强杀。Windows 的等价机制在 G2 验证 |
| 超时 | `--timeout` 为整体截止时间，另有单用例超时；超时按 ADR-006 归为 `error／timeout` |
| 幂等 | 同一 `run_id`＋`attempt_id` 重复执行会生成独立工件目录，不覆盖已有结果 |

### 3.3 结果 JSON（初版字段）

```text
run:      run_id, attempt_id, revision, started_at, finished_at, lifecycle
summary:  total, passed, failed, error, skipped
cases[]:  case_id, name, outcome, failure_class, duration_ms, message,
          requests[]: seq, trace_id, method, url, status, duration_ms,
                      request_summary, response_summary（已脱敏）
          cleanup:    status, message          （清理失败与主失败分别保留）
artifacts: 日志、请求链等文件相对路径
```

`case_id` 在 Git 源码位置与参数化标识上保持稳定；`lifecycle`、`outcome`、`failure_class` 的取值见 ADR-006。

## 4 内核扩展点（最小接口）

只定义有明确用途的接口，每个接口首期至多一个内置实现。有第二个实现之前不拆独立包，不建复杂插件框架。

| 接口 | 最小方法 | 首期内置实现 | 约束 |
| --- | --- | --- | --- |
| `Transport` | `send(request) → response`；能力声明（不支持的能力显式报错） | `requests` HTTP | 业务失败与传输失败分开；保留原始状态码；默认不自动重试有副作用请求 |
| 请求钩子 | `before_request(req)`、`after_response(req, resp)` | 无（调用链默认层通过它实现） | 可注册多个，顺序确定 |
| `AuthProvider` | `prepare(request)`，凭证来自环境变量或配置引用 | 环境变量／配置 | 不写日志与结果工件；公司票据不内置 |
| `ResourceProvider` | `acquire(scope) → lease`、`release(lease)` | 本地命名空间资源 | 只声明真实并发作用域；初始化部分失败时释放已获取部分；不假装分布式锁 |
| `ResultSink` | `emit(event)`、`finalize(result)` | JSON、JUnit | 平台上报失败必须可见，不静默 |
| `CallChainProvider` | `on_request`、`on_response`、`on_case_end` | 本地记录 | ADR-004 |
| 中间件 | `before_test(ctx)`、`after_test(ctx)` | 调用链、日志、结果收集 | 注册表替代现有硬编码字符串 `importlib` 加载 |

mock 不在首期接口内。需要时作为中间件加 `ResourceProvider` 组合实现，带 run／case 命名空间，禁止全局 reset。

## 5 平台与 worker

### 5.1 任务模型（对现有模型的取舍，提议）

| 对象 | 说明 | 与现有模型关系 |
| --- | --- | --- |
| `Task` | 任务定义：方法集、cron、时区、并发数、最大重试数、通知 | 沿用 `task.Task`、`TaskCoverMethodSet`；去除企业微信专有字段，通知改为通用 webhook／邮件 |
| `TaskExecutionInstance` | 一次任务触发 | 沿用；新增触发来源（手动、定时、扫描、webhook）与计划触发时间 |
| `WorkItem` | 一次运行器调用的工作单元：用例选择、`JobSpec` | 新增。默认按测试方法切分（含其数据驱动行），分组策略可配置；该切分策略是提议，需 G4 按实际用例规模验证 |
| `Attempt` | 某工作单元的一次执行：`attempt_id`、`worker_id`、租约到期时间、状态、结果、工件索引 | 新增，取代 Celery 任务 ID 与 Redis 计数 |
| `TestCaseExecutionResult` | 用例级结果 | 沿用；新增 `attempt_id`；单表；状态改用 ADR-006 |
| `Worker` | `worker_id`、标签、容量、最后心跳、令牌哈希 | 新增 |
| `ScheduleTrigger` | `(任务 ID, 计划触发时间)` 唯一记录 | 新增，用于调度防重复 |

### 5.2 状态机（Attempt）

```text
pending ──claim──▶ running ──result──▶ finished
   │                  │──cancel──▶ cancelled
   │                  └─lease expired──▶ interrupted
   └──cancel before claim──▶ cancelled
```

规则：

- 领取在数据库事务内原子完成；一个工作单元同时至多一个活动 attempt。
- 终态（finished、cancelled、interrupted）不可回退。带过期或已终结 `attempt_id` 的迟到结果被拒绝，并记录事件。
- 租约到期且无心跳时，管理台将 attempt 置为 `interrupted`，不伪造断言失败；是否自动重投由任务的“最大重试数”决定，重投创建新的 `attempt_id`。
- 重试后通过的任务，结果中保留所有 attempt，不折叠。

### 5.3 worker HTTP 协议（初版，原型验证后定版）

| 端点（示意） | 作用 |
| --- | --- |
| `POST /worker/v1/register` | 注册，提交标签、容量；返回 `worker_id` 与心跳间隔 |
| `POST /worker/v1/claim` | 按标签与剩余容量领取工作单元，可长轮询；返回 `JobSpec`、`attempt_id`、租约到期时间 |
| `POST /worker/v1/attempts/{attempt_id}/heartbeat` | 续租；响应中带取消指令 |
| `POST /worker/v1/attempts/{attempt_id}/events` | 增量事件（可选，用于实时进度） |
| `POST /worker/v1/attempts/{attempt_id}/result` | 提交最终结果 JSON 与工件；幂等 |

认证：worker 令牌（库内存哈希），与用户登录、`APIToken` 分开。所有写端点按 `attempt_id` 做幂等与状态校验。端点路径与字段为示意，实现时以 OpenAPI 描述固定并纳入测试。

### 5.4 worker 行为

1. 从 `JobSpec` 取仓库与 revision，在本地缓存目录检出（凭证来自 worker 配置）。
2. 按依赖锁摘要获取或创建虚拟环境（缓存键含锁文件摘要）。
3. 以子进程调用运行器（3.2），读取结果 JSON 与工件并上传。
4. 心跳线程独立运行；收到取消指令后向运行器发送 SIGTERM。
5. worker 不读管理台数据库，不 `exec` 库内代码，不加载公司专有库。

### 5.5 调度进程

管理命令形式，与 Web、worker 分离。每个周期扫描启用的 `Task`，对到期触发点写入 `ScheduleTrigger`（唯一键保证多实例只触发一次），再创建与手动触发相同的 `TaskExecutionInstance`。错过与重叠策略、时区、心跳可见性见 ADR-003 3.5。

### 5.6 用例清单与扫描

CLI `collect` 子命令输出用例清单 JSON（`case_id`、模块、标签、优先级、源码位置）。仓库的 webhook 或手动触发创建“扫描”类工作单元，经同一 worker 通道执行 `collect` 并回传，管理台据此按 revision 更新 `caseinfo`。重复推送幂等（同一 revision 的清单覆盖写）。webhook 校验用通用方案（每仓库独立密钥，可兼容 GitLab、GitHub、Gitea 的常见签名方式，具体兼容范围实现时核实），取代固定前缀 token 与域名限制。

## 6 安全与隔离

- 运行用户测试代码的 worker 与管理台进程隔离，部署于独立进程或容器。容器是运行环境，不是对任意不可信代码的完整沙箱；首期只运行受信仓库与固定工件。
- 凭证：不写日志、结果工件与 `JobSpec`；请求链中敏感头与字段脱敏（名单可配置）。
- 管理台默认值：非调试模式下无 `SECRET_KEY` 拒绝启动；`ALLOWED_HOSTS`、CORS 显式配置；`debug_toolbar` 仅调试启用；不使用 pickle 序列化。

## 7 与计划文档的关系

本文细化计划文档第 4、6、7 节；与其冲突处以 `ADR.md` 的已确认决策为准。需求到实现的逐项映射见 `SCOPE_AND_GATES.md`，迁移与删除定案见 `MIGRATION_PLAN.md`。
