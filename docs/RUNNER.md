# xatrun：命令行运行器与并发调度

一个 `test_*` 方法是一条独立场景，也是结果统计的最小单位。一个文件可以组织多个类和多个方法，文件数量不等于用例数量。

## 命令与调度粒度

```bash
# 默认串行，执行所有已发现的方法
xatrun tests -v

# 按方法并发：同一文件内的多个方法也会并发调度
xatrun test_order.py -c 4 -v

# 指定更大的并发任务数（如 8）
xatrun tests/orders tests/users -c 8

# 按文件并发：同文件方法串行，保留共享类/模块 fixture
xatrun tests -c 4 --parallel-scope file

# 等价模块入口
python -m xat tests -c 4 --json-report result.json
```

| 参数 | 含义 |
| --- | --- |
| 文件/目录（可多个） | 先验证全部输入；按规范化绝对路径去重 |
| `-c N` / `--concurrent N` | 正整数，默认 1；限制同时执行的 worker 任务数 |
| `--parallel-scope case` | 默认；每个测试方法一个独立进程任务 |
| `--parallel-scope file` | 每个文件一个独立进程任务，文件内串行执行 |
| `--case-timeout 秒数` | 每方法执行时限，默认 300（5 分钟）；必须为有限正数 |
| `-v` / `--verbose` | 详细输出模式（默认已显示场景说明和执行阶段） |
| `-p PATTERN` | 目录发现模式，默认 `test*.py`；显式指定的文件不受限制 |
| `--log-level` | `DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL`，默认 `INFO` |
| `--log-style` / `--color` | `standard`/`simple`；`auto`/`always`/`never` |
| `--http-log` | `full`/`summary`/`off`，默认 `full` |
| `--redact-http` | 开启控制台 HTTP 日志自动脱敏（JSON 报告中的失败 HTTP 摘要始终脱敏） |
| `--json-report PATH` | 保存结构化 JSON 结果（含 `meta` 与失败脱敏 HTTP 摘要） |
| `--junit-xml PATH` | 导出标准 JUnit XML 报告，便于接入 CI 与每日回归看板 |
| `-k KEYWORD` / `--keyword` | 按测试方法标识或 `playbook_id` 关键字过滤执行 |
| `--tag TAG` | 按 `@case_meta` 标签过滤执行，可重复或逗号分隔（需同时满足） |

`-c 1` 依次执行独立 worker；`-c N` 最多同时执行 N 个 worker。串行同样采用进程隔离，使业务代码阻塞时父进程仍可实施执行时限。默认每方法一个任务，`--parallel-scope file` 每文件一个任务。并发模式不保证方法的完成顺序，测试场景应保持独立。

## 发现、隔离与 fixture

目录递归、包内相对导入、不同目录同名脚本及继承测试方法均受支持。仅收集当前模块定义的 `BaseCase` 子类；导入的基类和同一类的重复别名不会重复执行。只收集 `test_*` 方法，不回退到 `runTest`。

方法模式先在隔离子进程中导入文件并收集方法清单，再按“文件路径 + 类 + 方法”启动独立进程执行。发现阶段不执行 `setup`、测试方法或 `teardown`；测试对象构造与模块导入应保持无业务副作用。执行 worker 只构造被选中的方法实例；若清单与实际方法发生变化，明确报系统错误，不静默执行其他方法。

父进程不导入业务测试模块，不跨进程序列化 `TestCase`、`Session` 或 `context`。线程池仅管理子进程，测试代码始终在子进程中执行。每条方法任务拥有独立模块状态、缓存和连接，正常调用各自的 `setup`/`teardown`/`addCleanup`。

**方法模式下 `setUpModule`/`setUpClass` 及其 teardown 会随各方法任务分别执行。** 若类/模块初始化开销较大，或同文件多个方法需要共享类/模块 fixture 状态，请使用 `--parallel-scope file`；该模式跳过独立发现进程，文件内 fixture 保持文件级作用范围。

方法模式在发现和各执行进程中都会导入测试模块；导入期输出在执行阶段展示，发现失败时会展示诊断输出。不要在模块顶层发送业务请求或分配外部资源，应放在 `setup` 中并登记清理。全局外部资源（如共享账号、数据库记录）不会因 Python 进程隔离而自动隔离。

## 用例执行状态

业务通过断言判断预期，框架不根据 HTTP 状态码或响应中的业务字段自行判定成功。请求返回预期的 400/403/500 且断言通过，或预期异常被 `assertRaises` 正确捕获，均属于 `SUCCESS`。

| CaseRunState | 数值 | 来源 |
| --- | ---: | --- |
| `SUCCESS` | 0 | 方法及其 `setup`/`teardown`/`cleanup` 正常通过 |
| `ASSERT_ERROR` | 1 | 未通过的断言（含清理中的断言） |
| `SCRIPT_ERROR` | 2 | 未处理的脚本异常 |
| `SYSTEM_ERROR` | 3 | worker 崩溃、任务结果损坏/不匹配、执行中断等框架执行异常 |
| `TIMEOUT_ERROR` | 4 | 方法执行超过配置的时限（默认 300 秒） |

对外日志与 JSON 报告使用状态名称展示。`SCRIPT_ERROR` 是框架正常捕获的 Python 脚本异常；未处理的 `requests.Timeout` / `TimeoutError` 也属于脚本异常，被 `assertRaises` 等业务逻辑正确捕获则判定 `SUCCESS`。`SYSTEM_ERROR` 表示框架执行故障（如 worker 异常退出、报告损坏或框架自身异常）。

一个文件正常完成且其中方法全部通过、文件导入及类/模块 fixture 无错时，文件汇总为 `SUCCESS`。单个方法存在多个错误时保留全部原因与 traceback，主分类优先级为：`SYSTEM_ERROR` > `TIMEOUT_ERROR` > `SCRIPT_ERROR` > `ASSERT_ERROR`。类/模块 fixture 或导入错误单列为运行级事件，不会伪造成功方法。

保留标准 unittest 特殊行为：`skip` / `expectedFailure` 作为执行备注，`state=null`，不计入成功或失败方法清单；`unexpectedSuccess` 记为 `ASSERT_ERROR`。仅含跳过或 `expectedFailure` 时退出码为 0，但成功方法数为 0。验证预期业务异常应使用明确断言或 `assertRaises`，不要用 `expectedFailure` 替代业务断言。

## 每方法执行时限

```bash
xatrun tests -c 4                       # 每方法默认 300 秒
xatrun tests -c 4 --case-timeout 600    # 每方法最多 10 分钟
```

Python API 使用 `RunRequest(..., case_timeout=300)`。时限必须为有限正数，不能使用 0、负数、NaN 或无穷大。该监督能力由 `xatrun` / `run()` 父进程实施；直接通过原生 `unittest` 运行脚本不包含此超时监督。

- `case` 模式（默认）：从选定方法准备进入 unittest suite 开始，到该方法的 `setup`、`test`、`teardown`、`cleanup` 以及所属类/模块 fixture 完成为止。排队、解释器启动、模块导入和发现阶段不计入方法时限。
- `file` 模式：每个 `startTest` 到 `stopTest`（含该方法 `setup`/`test`/`teardown`/`cleanup`）独立计时；共享的类/模块 fixture 不计入单个方法。需要约束类/模块 fixture 时请使用 `case` 模式。
- 父进程约每 20ms 检查原子进度快照，超过时限强制终止并回收 worker。Python 死循环或持有 GIL 的阻塞操作均无法通过捕获异常绕过时限；进程正常退出后也会核对实际耗时，防止落在轮询间隔边界的超限任务被误判成功。
- `case` 模式超时后继续执行其他方法；`file` 模式终止该文件进程，保留已完成方法及超时方法的结果，该文件后续方法不再执行，其他文件继续。
- 超时方法记为 `TIMEOUT_ERROR`、`execution=timed_out`，保留 `run_id`、已记录的断言/异常和超时原因，退出码为 1，`complete=false`。强杀进程不保证 `teardown`/`cleanup` 执行，外部业务资源应具备兜底清理机制。

## 汇总、日志与异常

每条方法日志包含开始、`SETUP`/`TEST`/`TEARDOWN`/`CLEANUP` 实际执行阶段、HTTP 请求/响应、业务日志、异常详情和结束边界。`setup` 失败不打印未执行的 `TEST`/`TEARDOWN`；未登记 cleanup 则无对应阶段。`case` 模式由父进程核对时限及 worker 报告后打印最终 `CASE END`；`file` 模式正常方法在 `stopTest` 输出结束，超限方法由父进程输出最终结果。

批次结束由父进程输出一次 `[运行汇总]`，分别列出成功方法、失败方法与执行备注（含类/方法名、相对文件路径、短运行 ID 和耗时；失败表附带失败类型，不重复原因或堆栈）。长名称自动换行，窄屏自动切换为逐条字段展示，并按文件/方法稳定排序。原始失败详情在对应方法/fixture 执行日志中查看。

并发日志按任务完成后成块输出（`case` 模式每方法一块，`file` 模式每文件一块）；串行模式实时输出。完整日志格式见 [执行日志](EXECUTION_LOGGING.md)。

已知方法的 worker 崩溃或报告校验失败时，保留该方法身份并记为 `SYSTEM_ERROR`，其余方法继续执行；发现进程崩溃时仅记录文件级系统错误，两者均标记 `complete=false`。收到 `Ctrl+C`（`SIGINT`）时停止排队任务、终止活动 worker，已知未返回的方法标记为 `SYSTEM_ERROR` / `interrupted`，退出码为 130。

| 进程退出码 | 含义（与 `CaseRunState` 数值相互独立） |
| --- | --- |
| 0 | 执行无失败（可包含 `skip` / `expectedFailure` 备注） |
| 1 | 方法失败，或加载、fixture、worker、报告写入等错误 |
| 2 | 命令行参数或输入路径无效，未产生用例结果 |
| 3 | 未收集到测试用例 |
| 130 | 用户中断执行 |

报告的 `counts.tests` 表示方法结果数，不含导入错误占位。其他 unittest 事件计数作为诊断计数保留，不能直接相加作为方法总数（例如一个方法同时发生断言失败和 cleanup 失败，只计为 1 个失败方法）。详细字段模型见 [结果与 HTTP 客户端](RESULTS_HTTP_CLIENT.md)。
