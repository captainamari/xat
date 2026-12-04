# xat：最小 HTTP 业务测试骨架

xat 是一个轻量的 Python 接口业务测试框架，提供 HTTP 请求、测试用例生命周期和命令行批量执行能力。
使用者通过 Python 编写业务场景，按自己的接口规范、认证方式和测试环境进行定制。

当前版本 0.7.0 提供方法级并发执行、用例上下文、契约模板层（`JsonTemplateProvider` / `ContractProvider`）、`@case_meta` 业务元数据、脱敏失败 HTTP 诊断摘要、有界轮询 `wait_until`、JUnit XML 导出及 `-k`/`--tag` 筛选。HTTP/HTTPS 请求由 requests 发送，
请求体、响应格式和业务成功条件由用例决定；用例基类与运行器本身不绑定通信协议。

0.3.0 统一了公开 API 命名，旧脚本需按 [命名迁移表](docs/NAMING_JSON_LOGGING.md#命名与迁移) 更新导入和调用。
0.4.0 将命令从 `xat run` 改为 `xatrun`，升级后重新安装包即可使用；旧命令不再提供。

适合这样的工作方式：为接口的正常流程、入参必填/类型/边界和业务规则分别编写测试（或由上层 AI 测试工作流批量生成），
批量执行后查看每个场景的结果，用于开发自测和每日回归。

## 功能介绍

| 能力 | 当前提供的功能 |
| --- | --- |
| HTTP 请求 | `request` 支持 HTTP/HTTPS、查询参数、JSON、表单、请求头和显式 Session；返回原生响应，业务结构由使用者定义 |
| 契约模板层 | `ContractProvider` 协议与内置 `JsonTemplateProvider`（深拷贝基准模板 + 差异 Patch + `OMIT` 缺参负向 + 响应必填校验），可平滑替换为 Protobuf / OpenAPI |
| 批量执行与筛选 | `xatrun` 接收多个文件/目录，递归发现 `test*.py` 中的 `BaseCase` 子类；`-c N` 方法级进程并发，支持 `-k` 关键字与 `--tag` 标签筛选 |
| 断言与异步观察 | 继承 unittest 断言，另提供 `wait_until` 有界轮询用于异步状态收敛观察（超时归类为 `ASSERT_ERROR`） |
| 用例骨架与元数据 | `setup`、测试方法、`teardown`、`addCleanup` 与独立上下文；`@case_meta` 绑定 `playbook_id`、`kb_refs`、`tags` 透传到报告 |
| 日志与脱敏 | 等级过滤、用例/业务标识、HTTP 请求响应日志；支持 `--redact-http` 与可插拔 `configure_http_redactor` 脱敏凭证 |
| JSON 访问 | 可选的 `JsonView`，支持点访问、下标、列表遍历和修改，字段严格按原名读取 |
| 上下文与配置读取 | `self.context` 存放当前场景的数据；`get_global` 按环境变量、上下文、默认值的顺序读取 |
| 方法缓存 | 显式使用 `memoize`，有界缓存、返回副本、可清空；适合稳定模板等数据，HTTP 请求不自动缓存 |
| 执行结果与报告 | unittest 文本结果、结构化 RunResult、JSON v2 报告（失败自动附带脱敏 HTTP 现场摘要）、标准 JUnit XML 及稳定退出码 |
| 可选 HTTP 扩展 | HttpClient、HttpRequest、HttpResponse 支持业务准备与响应扩展；原 request 保持原生返回类型 |

“用例脚手架”目前指可继承的基类和可复制的接入参考示例（见 `examples/contract_onboarding/`），尚未提供自动生成项目或文件的命令。
日志目前支持级别、来源区分和可选脱敏，尚未提供独立的业务步骤报告、分布式链路追踪或按层分文件输出。
结果支持文本输出、JSON v2 报告、JUnit XML 和 Python 结构化结果；未提供通过率百分比或 HTML 报告。

## 快速开始

需要 Python 3.11+，并已具备该仓库的访问权限。以下操作从获取代码开始；已有本地仓库时进入仓库根目录即可。

### 1. 获取代码并安装

```bash
git clone https://github.com/captainamari/xat.git
cd xat
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell 使用：.venv\Scripts\Activate.ps1
python -m pip install -e .
```

### 2. 启动示例服务并批量运行

终端 A，在仓库根目录、激活虚拟环境后启动本地服务：

```bash
python -m demo.server
```

终端 B，同样激活虚拟环境并在根目录运行：

```bash
xatrun demo -v
# 或者仅运行一个文件
xatrun demo/test.py -v
# 最多同时执行 4 个测试方法（可改为 8 等，4 不是框架上限）
xatrun demo -c 4 -v
# 等价入口
python -m xat demo -v
```

默认服务地址为 `http://127.0.0.1:8080`。换端口时，终端 A 使用 `--port 8090`，终端 B 设置
`XAT_DEMO_URL=http://127.0.0.1:8090`（PowerShell：`$env:XAT_DEMO_URL="http://127.0.0.1:8090"`）。
这是示例使用的环境变量，框架不规定业务配置系统。

预期：10 个测试通过，终端结尾显示以下形式，进程退出码为 0：

```text
Ran 10 tests in ...s

OK
```

访问 `http://127.0.0.1:8080/orders` 得到 `[]`，说明资源已删除。
也可执行 `python demo/test.py` 或 `python -m unittest discover -s demo -t . -v`。

### 3. 确认能检出业务错误

验证失败路径：停止终端 A 的服务，用 `python -m demo.server --wrong-total` 重启，
在终端 B 再运行 `xatrun demo -v`。预期总价断言失败、进程退出 1，订单仍通过 teardown 或已登记的 cleanup 删除。
终端显示 unittest 的用例名称、具体断言和 traceback。
验证后停止错误服务，再用 `python -m demo.server` 恢复正常服务。

## 编写自己的测试

从 `demo/test.py` 复制开始。下面是业务接入模板，保存为 `test_users.py`，将地址、路径和预期字段替换成自己的接口约定：

```python
from xat import BaseCase, request

class UserTests(BaseCase):
    def setup(self, context):
        context["base_url"] = "http://你的测试服务"
        context["user_id"] = None

    def test_create_user(self):
        ctx = self.context
        response = request("POST", ctx["base_url"] + "/users", json={"name": "test-user"})
        self.assertEqual(response.status_code, 201, response.text)
        ctx["user_id"] = response.json()["id"]
        self.assertEqual(response.json()["name"], "test-user")

    def teardown(self, context):
        if context["user_id"] is not None:
            response = request("DELETE", context["base_url"] + "/users/" + str(context["user_id"]))
            self.assertEqual(response.status_code, 204, response.text)
```

完成替换并准备好业务测试服务后，执行 `xatrun test_users.py -v`；把多个测试文件放入目录后，执行 `xatrun <目录> -v`。
无需修改即可运行的样例在 `demo/`。若前置条件会创建资源，可在创建后立即用 `self.addCleanup(...)` 登记清理，后续 setup 失败时仍会执行。
更多写法见 [接入说明](docs/INTEGRATION.md)，边界见 [支持范围](docs/SUPPORT.md)。

## 命令行与结果

```text
xatrun <目录或.py文件> [更多路径 ...] [-v] [-c N] [-p test*.py]
       [-k KEYWORD] [--tag TAG]
       [--log-level INFO] [--log-style standard|simple] [--color auto|always|never]
       [--parallel-scope case|file] [--case-timeout 300]
       [--http-log full|summary|off] [--redact-http]
       [--json-report result.json] [--junit-xml report.xml]
```

- 目录入口递归查找 `test*.py`，普通嵌套目录不要求 `__init__.py`；`-p` 可更改文件名模式。
- 文件入口只加载指定 `.py` 文件，不递归；明确指定的文件不受名称模式限制。
- 支持多个文件/目录：`xatrun tests/orders tests/users/test_login.py -c 4 -v`；重叠路径只收集一次，所有入口验证通过后才执行。
- 只收集当前模块定义的 `BaseCase` 子类，支持间接继承；只执行 `test_*` 方法。
- 导入的测试类、同一类的重复别名不重复收集；原生 `unittest.TestCase` 请用 unittest 命令运行。
- 同一次命令按 `Path.resolve()` 后的绝对路径去重，符号链接指向同一文件时只收集一次；再次运行命令会重新执行。
- 一个文件内的多个测试类、多个方法都执行。不同目录的同名脚本各自执行。
- 包内相对导入使用标准 `__init__.py` 包结构；公共业务工具建议放在业务包中。
- 导入失败显示文件路径和异常、返回非零退出码，同时继续收集和执行其他正常用例。

一个文件组织一组相关场景，一个 `test_*` 方法表达一个可独立运行的场景。
同一场景的多个请求按顺序写在该方法中，不让不同测试方法依赖执行顺序或共享 context。
用例基类为 `BaseCase`；命令是 `xatrun`，实现位于 `xat/cli.py`。

默认 `-c 1` 依次运行独立的方法进程；`-c N` 最多同时运行 N 个测试方法，单文件多方法也会拆分调度。
每方法默认执行时限 **300 秒（5 分钟）**，可用 `--case-timeout 秒数` 调整。超过时限终止该方法进程，记 `TIMEOUT_ERROR`，继续其他方法。
方法模式的类/模块 fixture 会在各任务中分别执行。需要同文件共享初始化时使用 `--parallel-scope file`，保留文件内串行。
并发场景应使用独立的业务资源；Python 进程隔离不会隔离共同操作的数据库记录或账号。

| 退出码 | 含义 |
| --- | --- |
| 0 | unittest 判定成功，允许跳过及 expectedFailure；实际数量看终端输出 |
| 1 | 断言失败、脚本/网络异常、执行超时、框架故障、导入/fixture/清理失败或 unexpectedSuccess |
| 2 | 命令行参数或输入路径错误 |
| 3 | 没有收集到用例 |
| 130 | 用户中断执行 |

串行实时输出开始、setup/test/teardown/cleanup、HTTP 请求/响应、异常详情和最终结束状态；并发按任务完成顺序输出，默认每方法一块。最后统一打印成功表、失败表和批次概览；失败表只含类型，不重复原因或堆栈。中文表格支持长名称换行、窄屏逐条展示。
并发运行中任务的日志会在该任务完成后显示。子进程异常退出也会判为失败，不会丢失失败后返回成功。
详细并发边界和计数说明见 [xatrun 使用说明](docs/RUNNER.md)。

## 结构化结果与可选 HTTP 扩展

现有 case 无需修改。需要程序读取结果或保存报告时使用：

```bash
xatrun demo -c 4 --json-report result.json
```

```python
from xat import RunRequest, run
result = run(RunRequest(paths=["demo"], concurrent=4))
for case in result.cases:
    print(case.case_id, case.state.name if case.state is not None else case.execution, case.issues)
```

报告区分方法结果、fixture/导入错误和 worker 异常，保留主失败与清理错误；
`complete=False` 表示结果不完整。用例结果统一为 `SUCCESS=0`、`ASSERT_ERROR=1`、`SCRIPT_ERROR=2`、`SYSTEM_ERROR=3`、`TIMEOUT_ERROR=4`，JSON v2 保存名称。
业务通过断言判断预期；预期的 HTTP 403 或已正确捕获的异常均可判定 SUCCESS。参数错误是运行诊断，不作为 case 状态。
`TIMEOUT_ERROR` 专指方法超过配置的执行时限；HTTP 请求本身抛出的超时异常若未被业务处理，属于 `SCRIPT_ERROR`。
`request()` 仍返回原生 requests.Response；需要业务扩展时显式使用 `HttpClient`。
完整模型、资源所有权、扩展示例和验证边界见 [结果与迁移说明](docs/RESULTS_HTTP_CLIENT.md)。

## 上下文、日志与缓存

`self.context` 保留字典操作，并提供 `get_global(name, default=None)`：环境变量优先，其次当前上下文，最后默认值。
`self.log` 带当前测试方法标识；类的 `name`、`desc` 可补充业务描述。

```python
from xat import configure_logging, get_logger, memoize

# xatrun 自动配置 INFO 日志；普通 Python 程序按需显式配置。
configure_logging("INFO")
log = get_logger("orders")
log.info("开始处理订单 %s", "A-1")

@memoize(maxsize=128)
def request_template(sku):
    return {"sku": sku, "qty": 1}

body = request_template("A-1")
body["qty"] = 2  # 修改副本，不影响下次返回的模板
request_template.cache_clear()
```

完整用法见 [用例、日志与缓存](docs/CASE_LOG_CACHE.md)，可执行场景见 `demo/test_support.py`。
默认记录每次 xat HTTP 请求与响应（可读 JSON、http_id、case run_id）；`--http-log summary` 只保留摘要，`--http-log off` 关闭 HTTP 日志。完整真实执行日志与边界见 [执行日志](docs/EXECUTION_LOGGING.md)。

查看业务 DEBUG 日志：`xatrun demo/test_support.py -v --log-level DEBUG`。

简洁彩色日志：`xatrun demo/test_support.py --log-style simple --color always`。
默认颜色为 `auto`，重定向输出时使用纯文本；`--color never` 可显式关闭。
Python 程序可用 `configure_logging(style="simple", color="auto")`，也可传 `fmt` 和 `datefmt` 自定义格式。

## JSON 访问视图

`request` 返回原生 Response；需要方便访问嵌套字段时，显式包装 JSON：

```python
from xat import JsonView

body = JsonView({"data": {"orders": [{"amount": 100}]}})
assert body.data.orders[0].amount == 100
body.data.orders[0].amount = 200
assert body["data"]["orders"][0]["amount"] == 200
raw = body.to_raw()  # 原数据引用；可传给 request(..., json=raw)
```

视图修改作用于原数据；需要独立副本时使用 `copy.deepcopy(body)`。
字段缺失正常报错，不自动转换大小写或驼峰/下划线。`items` 等与方法重名的字段使用 `body["items"]`。
完整规则和日志样式用法见 [JSON 与日志说明](docs/NAMING_JSON_LOGGING.md)。

## 项目结构与更多文档

```text
xat/
  http.py           通用 HTTP 请求
  case.py           用例基类、描述与独立上下文
  log.py            项目日志与控制台配置
  cache.py          memoize 方法缓存
  json_view.py      JSON 访问视图
  contract.py       契约提供方协议与 JsonTemplateProvider
  wait.py           异步观察有界轮询 wait_until
  junit.py          标准 JUnit XML 导出
  cli.py            命令行参数与退出码
  runner.py         Python/CLI 共用执行入口
  result.py         语义状态、元数据与可序列化结果
  _discovery.py     用例发现、筛选与模块加载（内部）
  _result.py        unittest 结果收集器（内部）
  _parallel.py      并发方法/文件调度与结果汇总（内部）
  _worker.py        独立任务执行入口（内部）
demo/
  server.py         本地示例订单服务
  test.py           创建、查询、断言与清理
  test1.py          业务错误响应断言
  test_rules.py     必填、类型及单笔限购边界
  helpers.py        业务公共请求函数和基类
  test_support.py   上下文、日志和模板缓存
examples/contract_onboarding/
  contracts/orders.json      JSON 契约模板样例
  test_orders_contract.py    契约 + @case_meta + 脱敏 + 轮询 + 标签回归样例
  proto_provider_example.py  大厂 IDL/Protobuf 契约提供方参考实现
tests/              框架回归测试
docs/               接入说明与能力边界
```

- [框架架构与执行流程图（HTML）](docs/architecture.html)：离线可打开的分层架构图、方法级并发执行流程图与退出码速查。
- [契约模板、诊断与 AI 工作流接入](docs/CONTRACT_AND_AI_WORKFLOW.md)：JSON/Protobuf 契约、脱敏、JUnit 每日回归与团队接入参考。
- [接入自己的 HTTP 业务](docs/INTEGRATION.md)：认证、Session、资源清理和业务目录组织。
- [用例、日志与缓存](docs/CASE_LOG_CACHE.md)：详细 API、使用约束和实现取舍。
- [支持范围](docs/SUPPORT.md)：当前能力及尚未提供的功能。
- [xatrun 使用说明](docs/RUNNER.md)：多入口、方法级调度、文件兼容模式、日志和退出码。

## 回归验证

```bash
python -m unittest discover -s tests -v
```

回归使用本地 HTTP 服务，无需访问公司或外部业务环境。执行环境与结果见
[当前实现与验证记录](docs/RESULTS_HTTP_CLIENT.md#6-验证记录)；没有声称已通过远端 CI。

许可沿用仓库现有的 [专有评估许可](LICENSE)。项目计划通用化后开源，但当前许可尚未切换；
对外开源发布前需要由维护者选定许可证并更新声明。
