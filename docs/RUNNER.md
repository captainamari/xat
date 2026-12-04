# xatrun：方法级调度与执行结果（0.6.0）

一个 `test_*` 方法是一条独立场景，也是结果统计的最小单位。一个文件可以组织多个类和多个方法，文件数量不等于用例数量。

## 命令与调度粒度

```bash
# 默认串行，执行所有已发现的方法
xatrun tests -v

# 默认按方法并发：同一个文件有 20 个方法，也最多同时执行 4 个方法
xatrun test_order.py -c 4 -v

# 8 是最大同时执行的方法数；4 只是示例，不是框架上限
xatrun tests/orders tests/users -c 8

# 兼容模式：按文件并发，同文件方法串行，保留共享类/模块 fixture
xatrun tests -c 4 --parallel-scope file

python -m xat tests -c 4 --json-report result.json
```

| 参数 | 含义 |
| --- | --- |
| 文件/目录，可多个 | 先验证全部输入；按规范化绝对路径去重 |
| `-c N` / `--concurrent N` | 正整数，默认 1；限制同时执行任务数，没有固定的 4 上限 |
| `--parallel-scope case` | 默认；每个测试方法一个进程任务 |
| `--parallel-scope file` | 每个文件一个进程任务，文件内串行 |
| `--case-timeout 秒数` | 每方法执行时限，默认 300（5 分钟）；必须为有限正数 |
| `-v` | 保留兼容；当前默认已显示场景说明和执行阶段 |
| `-p PATTERN` | 目录发现模式，默认 `test*.py`；显式文件不受限制 |
| `--log-level` | DEBUG/INFO/WARNING/ERROR/CRITICAL，默认 INFO |
| `--log-style` / `--color` | standard/simple；auto/always/never |
| `--http-log` | full/summary/off，默认 full |
| `--redact-http` | 开启控制台 HTTP 日志自动脱敏（JSON 报告中的失败 HTTP 摘要始终脱敏） |
| `--json-report PATH` | 保存 schema_version=2 的结构化结果（含 `meta` 与失败脱敏 HTTP 摘要） |
| `--junit-xml PATH` | 导出标准 JUnit XML 报告，便于接入 CI 与每日回归看板 |
| `-k KEYWORD` / `--keyword` | 按测试方法标识或 `playbook_id` 关键字过滤执行 |
| `--tag TAG` | 按 `@case_meta` 标签过滤执行，可重复或逗号分隔（需同时满足） |

`-c 1` 依次执行独立 worker；`-c N` 最多同时执行 N 个 worker。串行也采用进程隔离，使业务卡死时父进程仍能实施时限。默认每方法一个任务；文件兼容模式每文件一个任务。并发模式不保证方法的完成顺序，场景必须独立。

## 发现、隔离和 fixture

目录递归、包内相对导入、同名普通目录文件和继承测试方法仍受支持。仅收集当前模块定义的 BaseCase 子类；导入的基类和同一类的重复别名不会重复执行。只收集 `test_*`，不回退到 runTest。

方法模式先在隔离子进程中导入文件并收集方法身份，再按“文件路径＋类＋方法”启动新解释器执行。发现阶段不执行 setup、测试方法或 teardown；测试对象构造与模块导入应保持无业务副作用。执行 worker 只构造被选中的方法实例。清单和实际方法发生变化时明确报系统错误，不静默执行别的方法。

父进程不导入业务测试模块，不序列化 TestCase、Session 或 context。线程池只管理子进程；执行方法始终在子进程中。每条方法任务有独立模块状态、缓存和连接，每条方法正常调用自己的 setup/teardown/addCleanup。

**方法模式下 setUpModule/setUpClass 及其 teardown 会随各方法任务分别执行。** 若它们准备资源开销较大，或旧代码依赖同文件多个方法共享状态，选择 `--parallel-scope file`；该模式不进行额外的方法发现进程，文件内 fixture 保持原有作用范围。

方法模式需要在发现和各执行进程中重复导入模块；导入期 print/日志只在执行阶段展示，发现失败时会展示其诊断输出。不要在模块顶层执行有业务副作用的请求或分配资源，应放到 setup 并登记清理。全局环境、账号或数据库记录不会因 Python 进程隔离而自动隔离。

## 结果只反映用例执行

业务编写断言，框架不根据 HTTP 状态码或响应里的 code 自行判定业务成功。请求返回预期的 400/403/500 且断言通过，或预期异常被 assertRaises 正确捕获，都属于 SUCCESS。

| CaseRunState | 数值 | 来源 |
| --- | ---: | --- |
| SUCCESS | 0 | 方法及其 setup/teardown/cleanup 正常通过 |
| ASSERT_ERROR | 1 | 未通过的断言（含清理中的断言） |
| SCRIPT_ERROR | 2 | 未处理的脚本异常 |
| SYSTEM_ERROR | 3 | worker 崩溃、任务结果损坏/不匹配、执行中断等框架执行问题 |
| TIMEOUT_ERROR | 4 | 方法执行超过配置的时限（默认 300 秒） |

这些名称与数值采用参考 `caserun.py`，对外日志/JSON 展示名称。SCRIPT_ERROR 是框架正常捕获的 Python 脚本异常，不代表基类漏接。未处理的 requests.Timeout / TimeoutError 也属于脚本异常；被 assertRaises 等业务逻辑正确捕获则成功。SYSTEM_ERROR 表示框架执行故障，例如 worker 异常退出、报告损坏或框架代码自身报错，不以 HTTP 业务响应作判断。

一个文件正常完成且其中方法全部通过、文件导入及类/模块 fixture 未报错，整体运行成功。一个方法有多个错误，保留全部原因与 traceback；主分类优先级为 SYSTEM_ERROR、TIMEOUT_ERROR、SCRIPT_ERROR、ASSERT_ERROR。类/模块 fixture 或导入错误单列为运行级事件，不能冒充某个没有执行的方法成功。

保留标准 unittest 特殊行为：skip/expectedFailure 是执行备注，`state=null`，不计入成功或失败方法清单；unexpectedSuccess 按 ASSERT_ERROR 记录。只有这些备注时仍沿用 unittest 的退出 0，但成功方法数为 0。测试预期业务异常应使用明确断言/assertRaises，不应使用 expectedFailure 替代业务断言。

## 每方法 5 分钟时限

```bash
xatrun tests -c 4                       # 每方法默认 300 秒
xatrun tests -c 4 --case-timeout 600    # 每方法最多 10 分钟
```

Python API 使用 `RunRequest(..., case_timeout=300)`。时限必须是有限正数，不能用 0/负数/NaN/无穷大绕过。只由 xatrun/run 的父进程实施；直接运行原生 unittest 或脚本 main 不会自动获得该监督能力。

- 默认 case 模式：从选定方法准备进入 unittest suite 开始，到该方法的 setup、test、teardown、cleanup 以及所属类/模块 fixture 完成为止。排队、解释器启动、模块导入和发现不计入方法时限。
- file 兼容模式：每个 startTest 到 stopTest（含该方法 setup/test/teardown/cleanup）独立计时；共享的类/模块 fixture 不计入某一个方法。需要约束这些 fixture 时使用默认 case 模式。
- 父进程约每 20ms 检查原子进度快照，超过时限强制终止并回收 worker。普通 Python 死循环和持有 GIL 的阻塞代码都不能靠捕获异常绕过时限。进程终止时间仍受 OS 调度影响，不能保证微秒级精度；正常退出后也核对实际耗时，避免刚好落在两次检查之间的超限被算成功。
- 默认方法模式继续执行其他方法；文件模式终止共享进程，保留已完成方法及超时方法结果，该文件后续方法不重放、不伪造成功，其他文件继续。
- 超时方法记 TIMEOUT_ERROR，execution=timed_out，保留 run_id、已记录的断言/异常和时限原因，退出 1；complete=false 明确表示该任务未正常完成。强杀不保证 teardown/cleanup 执行，超时后的外部业务资源应由业务提供兜底清理。

## 汇总、日志与异常

每条方法日志包含开始、SETUP/TEST/TEARDOWN/CLEANUP 实际执行阶段、HTTP 请求/响应、业务日志及异常详情、结束。setup 失败不会打印未执行的 TEST/TEARDOWN；未登记 cleanup 则无该阶段。默认方法模式由父进程核对时限及 worker 报告后打印最终 CASE END，避免类清理超时前先显示成功。文件模式正常方法在 stopTest 输出结束，已超限的方法交父进程输出最终结果。共享类/模块 fixture 错误仍为运行事件，不改写方法结果规则。

最终分别列出成功方法、失败方法、执行备注，输出类/方法名、相对文件路径、短运行 ID 和耗时；失败表另列失败类型，不含原因摘要或重复堆栈。长名称换行，窄屏逐条展示，按文件/方法稳定排序。原始失败详情只在前面的所属方法/fixture 日志中展示。文件是组织入口，方法才是成功/失败统计单位。一个文件 6 个方法、5 成功 1 失败，汇总就是 5 成功 1 失败，命令退出 1。另列文件汇总，只有文件内方法全部通过且加载/fixture 无错才显示文件 SUCCESS；文件数量不会混入方法计数。

并发日志按任务完成后成块输出：默认每个方法一块；file 模式每个文件一块。运行中任务的日志暂存在临时文件中，完成后输出；最终结果清单只由父进程输出一次。串行实时输出。完整日志格式见 [执行日志](EXECUTION_LOGGING.md)。

已知方法的 worker 崩溃或报告无法验证时，保留该方法身份并记录 SYSTEM_ERROR，其他方法继续执行；发现进程崩溃时尚不知道方法清单，只记录文件级系统错误。两者均 `complete=false`。Ctrl+C 停止排队任务、终止并回收活动 worker，已知而未返回的方法标记系统错误/中断备注，退出 130。强杀不保证业务 cleanup；父进程能接管时为已知方法补充结束结果，父进程自身被强杀则无法保证输出。

| 进程退出码 | 含义（不是 CaseRunState 数值） |
| --- | --- |
| 0 | 执行没有失败；可以包含 skip/expectedFailure 备注 |
| 1 | 方法失败，或加载、fixture、worker、报告写入等错误 |
| 2 | 命令参数/输入路径错误，未产生 case 结果 |
| 3 | 未收集到用例 |
| 130 | 用户中断 |

报告的 `counts.tests` 是方法结果数，不再将导入错误占位当作方法。其他 unittest 事件计数保留为诊断信息，不能直接相加作为方法总数。例如一个方法既断言失败又 cleanup 失败，只算一个失败方法。详情见 [结果模型](RESULTS_HTTP_CLIENT.md)。

## 与参考实现的关系和迁移

参考 `xautotestrun(1).py` 使用进程池调度“文件＋上下文”，之后按方法汇总结果。0.6.0 按本项目需求进一步将默认调度拆到方法；不迁入平台登录、Git 元信息、远程路由或数据驱动。

0.4/0.5 的 `-c N` 是文件级，升级后默认是方法级。依赖原行为的命令追加 `--parallel-scope file`。0.5 的 CaseStatus/RunStatus 与 JSON v1 被五种 CaseRunState 和 JSON v2 替代；业务 case 和 request 的接口无需改动，报告消费者需按 [迁移说明](RESULTS_HTTP_CLIENT.md) 更新。

## 本轮验证

2026-10-24：Linux / Python 3.12.14 / requests 2.34.2。源码与独立安装的 xat-0.6.0 wheel 各 147 项测试通过，无跳过；安装包测试将 tests/demo 放在仓库外并清除 PYTHONPATH。其中 111 项既有回归按新结果协议/显式文件模式迁移，新增 12 项方法调度与结果专项测试，另有 12 项执行时限专项测试及 12 项结果展示/日志专项测试。原有输出断言按新的展示格式更新，计数通过 JSON 继续验证。

验证了单文件 6 方法在 -c 2 时峰值为 2、-c 6 时峰值为 6；各方法独立进程，fixture 各执行一次。覆盖继承/别名/重叠路径去重、五种状态、预期异常成功、部分收集失败不执行场景、方法消失与报告身份错配、worker 崩溃和 Ctrl+C 回收、文件清理失败、JSON v2 校验。既有 HTTP 400/403、流式响应、日志和资源所有权测试继续通过。执行时限验证使用较短预算（不实际等待 5 分钟），覆盖默认值/参数校验、串行/并发死循环、C 正则阻塞、fixture/cleanup、队列等待不计时、文件中止保留结果、时限调整、既有断言保留、HTTP 超时与方法超时区分，以及两个轮询之间完成的边界。

真实 demo 在串行和方法并发下分别验证正常服务成功、错误总价服务失败，订单资源全部清理，JSON 与退出码一致。[执行日志](EXECUTION_LOGGING.md) 已更新为本版实测输出。安装包源码与工作树一致，Python 3.11 语法、文档链接与 diff 检查通过。

未运行远端 CI，未新增 Actions workflow；Windows/macOS、Python 3.11 运行时和真实公司接口未实测。许可证未修改。
