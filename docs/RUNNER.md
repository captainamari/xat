# 0.4.0：xatrun 与文件级并发

## 快速使用

```bash
# 升级后安装新入口
python -m pip install -e .

xatrun demo/test.py -v
xatrun demo -c 4 -v
xatrun tests/orders tests/users/test_login.py -c 4 -v
python -m xat demo -c 4 -v
```

示例依赖本地服务，请先在另一个终端执行 `python -m demo.server`。
命令由原来的 `xat run PATH` 调整为 `xatrun PATH`，`python -m xat run PATH` 调整为 `python -m xat PATH`。
不保留旧入口别名。项目和导入包名仍是 xat，公开 Python API 不变。

| 参数 | 行为 |
| --- | --- |
| 一个或多个路径 | 文件或目录均可，所有路径先验证，再收集执行 |
| `-c N` / `--concurrent N` | 正整数，默认 1；最大同时执行文件数 |
| `-v` / `--verbose` | 在逐例边界中增加 shortDescription 场景说明 |
| `-p PATTERN` / `--pattern PATTERN` | 目录扫描模式，默认 test*.py；显式文件不受模式限制 |
| `--log-level` | DEBUG/INFO/WARNING/ERROR/CRITICAL，默认 INFO |
| `--log-style` | standard/simple，默认 standard |
| `--color` | auto/always/never，默认 auto |
| `--http-log` | full/summary/off，默认 full（0.5.0） |

## 发现与执行粒度

只执行当前文件定义的 BaseCase 子类中的 test_* 方法，支持间接继承及继承的测试方法。
目录递归扫描、符号链接循环检测和包内相对导入沿用已有规则。
多个入口之间也按 Path.resolve() 后的绝对路径去重；同一文件经目录、文件路径、符号链接重复传入，只执行一次。
去重只在本次命令内有效，下次运行仍会重新执行。

- `-c 1`：当前进程串行执行，沿用原有 unittest suite 和日志方式。
- `-c N`（N > 1）：以整个测试文件作为任务；同一文件内的多个类和方法仍串行运行。
- `xatrun test_order.py -c 4` 只有一个文件任务，不会把其中的方法拆成四份。
- 每个文件启动新的 Python 解释器，由子进程导入模块、构造用例并执行，不跨进程序列化 TestCase、上下文或 Session。
- 每个文件的模块/class fixture 按 unittest 的标准作用范围运行；module/class skip、setup 失败、teardown 和 addCleanup 结果都保留。
- 导入失败计入该文件的 unittest 错误，其他正常文件继续执行。子进程崩溃记为执行进程失败，其他文件仍可完成。

实际调度使用标准库 ThreadPoolExecutor 限制同时启动的 Python 子进程数；线程只管理子进程，不运行业务用例。
每个文件使用新进程，避免复用进程带入上一个文件的模块、环境变量修改或缓存。
无需 multiprocessing 的 fork 状态继承和动态测试类 pickle，也不连接远程执行引擎。

## 并发隔离与清理

不同文件不共享 Python 模块变量、memoize 缓存或 Session。启动时继承父进程的环境变量和工作目录，
用户选择的日志选项在每个文件导入前配置。普通目录中同名文件仍可执行；包内公共函数按正常相对导入使用。
串行和并发模式都要求测试不依赖跨文件执行顺序。

进程隔离不等于业务数据隔离：多个文件若修改同一账号、订单或配置，仍可能互相影响。
适合并发的场景各自准备资源并登记清理；存在共享外部状态的回归使用串行模式或由业务自行协调。
框架不自动加锁业务资源、不自动重试失败用例。

普通断言、异常、setup/teardown 失败仍由 unittest 管理清理。Ctrl+C 会停止排队任务、终止并回收运行器创建的活动子进程，返回 130；
强制终止不保证子进程的 teardown/addCleanup 执行。业务脚本自行创建的后台进程不在本轮进程树管理范围内。
暂不提供单文件超时，长期阻塞的文件需用户中断或由外部任务系统限制执行时长。

## 输出与判定

串行输出保持原样。并发时每个子进程的 stdout、stderr 和日志写入临时文件，完成后由父进程整块输出到 stderr，
以绝对文件路径作为标题；按完成顺序展示，不等待最早提交的文件。运行中的文件不会实时输出日志。
临时日志和 worker 结果在运行结束时清理；0.5.0 可用 `--json-report` 另存完整结构化报告。
颜色 auto 根据父进程终端判断，仍遵循 NO_COLOR 和 TERM=dumb；重定向时默认纯文本。

末尾输出总文件数、墙钟耗时及以下计数：

| 字段 | 含义 |
| --- | --- |
| tests | 各文件 unittest testsRun 之和 |
| failures / errors | 断言失败/异常事件数，包含 fixture、subTest、清理错误 |
| skipped | unittest 跳过事件数，包括跳过的子测试及类 fixture |
| expected_failures / unexpected_successes | 预期失败/意外成功事件数 |
| worker_errors | 子进程异常退出、启动失败或未能返回有效结果的文件任务数 |

这些是 unittest 的原生事件计数，不能简单相加当成方法总数。例如，一个方法可能同时产生主断言失败和清理失败；
setUpClass 失败时 tests 可以是 0 而 errors 为 1。崩溃文件没有完整报告时不推断其方法结果，worker_errors 会明确标记统计不完整。
文件总数是去重后候选文件数，可能包含没有 BaseCase 的文件；不输出通过率百分比。

| 退出码 | 含义 |
| --- | --- |
| 0 | unittest 判定成功，允许 skip 和 expectedFailure |
| 1 | failures/errors/unexpectedSuccess 或执行进程失败 |
| 2 | 参数/路径错误，包括非法并发数 |
| 3 | 全部文件都未收集到用例，或目录没有匹配文件 |
| 130 | 用户中断 |

是否收集到用例与 testsRun 分开判断：类 fixture 跳过导致 testsRun=0 时，仍按 unittest 返回成功；类 fixture 失败则返回 1。

## 参考附件的采用范围

参考的是本轮提供的 `xautotestrun(1).py`：保留默认并发 1、按文件分配进程、多路径输入和汇总结果的思路。
实现改为本地独立 Python 子进程和标准 unittest 结果。参考实现捕获执行异常后可能返回空结果，
本轮明确把缺失报告或异常退出记为失败，避免错误被汇总成成功。
不迁入平台登录、Git 仓库元信息注入、路由、远程状态枚举、CSV/JSON 数据驱动或方法筛选功能。

## 验证记录

验证日期：2026-10-23。环境：Linux / Python 3.12.14 / requests 2.34.2。

- 源码环境 80 项通过、无跳过：继承 65 项，新增 15 项并发专项验证；原业务 demo 回归也扩展了并发模式。
- 构建 xat-0.4.0 wheel 独立安装，将 tests/demo 复制到仓库外、清除 PYTHONPATH 后，80 项再次通过、无跳过。
- 用不同文件间的启动握手和时间区间证实任务确实重叠执行，最大并发为设定的 2；3 个文件使用 3 个不同进程，同文件内方法保持顺序。
- 验证了跨文件模块状态隔离、fixture 执行、重叠路径/符号链接去重、显式文件/自定义模式、多入口预验证，以及空用例退出 3。
- 验证了导入失败、断言/异常/清理失败、subTest 跳过、expectedFailure/unexpectedSuccess、类 fixture 在 testsRun=0 时的结果语义。
- 子进程 os._exit(7) 被记为 worker_errors=1，其他文件完成且整体退出 1；Ctrl+C 返回 130，活动子进程回收，排队任务未启动。
- 并发 stdout/stderr/日志按文件成块输出，级别和样式在导入前生效；重定向默认不带 ANSI，强制颜色及实际 PTY 自动颜色验证通过。
- wheel 中 xat 源码与工作树一致；安装后的命令为 xatrun。文档相对链接、Python 3.11 语法解析和 diff 空白检查通过。

| 独立安装后的业务验证 | 结果 |
| --- | --- |
| `xatrun demo -v` | 10 个场景通过，退出 0，订单清空 |
| `xatrun demo -c 3 -v` | 10 个场景通过，退出 0，订单清空 |
| `xatrun demo demo/test.py -c 2 -v` | 仍为 10 个场景，无重复执行，退出 0，订单清空 |
| 错误总价服务下上述三种入口 | 均检出失败并退出 1，订单清空 |
| `xatrun demo/test_support.py -v --log-level DEBUG --log-style simple --color always` | JSON/缓存/日志正常，正常服务退出 0、错误服务退出 1，清理完成 |
| `python -m xat demo/test.py -v` | 1 个场景通过 |
| 原生 unittest discover 和直接运行 demo/test.py | 分别 10 个与 1 个场景通过 |

没有新增运行时依赖，没有运行远端 CI。Windows/macOS、其他 Python 运行时和真实公司环境尚未实测；
Python 3.11 语法解析不等于该版本的运行时验收。许可证保持不变。

## 0.5.0 增量

`--json-report result.json` 可保存统一的串行/并发结果。退出码保持不变；默认文本增加 case 边界、请求/响应与分类用例清单，详见 [执行日志](EXECUTION_LOGGING.md)。
Python API、模型、计数、worker 校验与中断报告见 [结果与 HTTP 客户端](RESULTS_HTTP_CLIENT.md)。
