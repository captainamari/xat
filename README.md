# xat：轻量 HTTP 与契约业务测试框架

xat 是一个轻量的 Python 接口业务测试框架，提供 HTTP 请求、契约模板拼装、测试用例生命周期、方法级进程并发执行与多格式结构化报告能力。
使用者通过 Python 编写业务场景，按自己的接口规范、认证方式和测试环境灵活定制。

HTTP/HTTPS 请求由 `requests` 发送，请求体、响应格式和业务成功条件均由用例自行决定；用例基类与运行器本身不绑定通信协议。
适合为接口的正常流程、入参必填/类型/边界和业务规则编写独立回归测试（或由上层 AI 测试工作流批量生成），用于开发自测与 CI 每日回归。

## 核心能力

| 能力 | 说明 |
| --- | --- |
| HTTP 请求 | `request` 支持 HTTP/HTTPS、查询参数、JSON、表单、请求头和显式 Session；返回原生 `requests.Response`，业务结构由调用方定义 |
| 可选 HTTP 扩展 | `HttpClient`、`HttpRequest`、`HttpResponse` 支持统一请求预处理与响应包装；`request()` 保持原生返回类型 |
| 契约模板层 | `ContractProvider` 协议与内置 `JsonTemplateProvider`（深拷贝基准模板 + 差异 Patch + `OMIT` 缺参负向 + 响应必填校验），可平滑替换为 Protobuf / OpenAPI |
| 批量执行与筛选 | `xatrun` 接收多个文件/目录，递归发现 `test*.py` 中的 `BaseCase` 子类；`-c N` 方法级进程并发，支持 `-k` 关键字与 `--tag` 标签筛选 |
| 断言与异步观察 | 继承 `unittest` 断言，提供 `wait_until` 有界轮询用于异步状态收敛观察（超时归类为 `ASSERT_ERROR`） |
| 用例骨架与元数据 | `setup`、测试方法、`teardown`、`addCleanup` 与独立上下文；`@case_meta` 绑定 `playbook_id`、`kb_refs`、`tags` 并透传到报告 |
| 日志与脱敏 | 等级过滤、用例/业务标识、HTTP 请求响应日志；支持 `--redact-http` 与可插拔 `configure_http_redactor` 脱敏凭证 |
| JSON 访问 | 可选的 `JsonView`，支持点访问、下标、列表遍历和修改，字段严格按原名读取 |
| 上下文与配置读取 | `self.context` 存放当前场景数据；`get_global` 按环境变量、当前上下文、默认值顺序读取 |
| 方法缓存 | 显式使用 `memoize`，有界内存缓存、存取深拷贝、可清空；适合稳定模板等数据，HTTP 请求不自动缓存 |
| 执行结果与报告 | 终端逐例日志与分类汇总表、结构化 `RunResult`、JSON 报告（失败自动附带脱敏 HTTP 现场摘要）、标准 JUnit XML 及稳定退出码 |

## 快速开始

需要 Python 3.11+。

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

终端 A，在仓库根目录激活虚拟环境后启动本地示例服务：

```bash
python -m demo.server
```

终端 B，同样激活虚拟环境并在根目录运行：

```bash
xatrun demo -v
# 或者仅运行单个文件
xatrun demo/test.py -v
# 方法级并发执行（按需调整并发数）
xatrun demo -c 4 -v
# 等价模块入口
python -m xat demo -v
```

默认服务地址为 `http://127.0.0.1:8080`。换端口时，终端 A 使用 `--port 8090`，终端 B 设置
`XAT_DEMO_URL=http://127.0.0.1:8090`（PowerShell：`$env:XAT_DEMO_URL="http://127.0.0.1:8090"`）。
这是示例服务使用的环境变量，框架不强制规定业务配置方式。

预期：10 个测试全部通过，终端末尾输出如下汇总，进程退出码为 `0`：

```text
[运行汇总] xatrun 执行结果：成功
调度：方法级 · 并发：1 · 每方法时限：300s
方法结果：10 · 成功：10 · 失败：0 · 执行备注：0
总耗时：...s · exit_code=0 · complete=true
```

访问 `http://127.0.0.1:8080/orders` 返回 `[]`，说明测试创建的订单已全部清理。
也可直接通过原生 `unittest` 运行：`python demo/test.py` 或 `python -m unittest discover -s demo -t . -v`。

### 3. 验证失败路径与资源清理

停止终端 A 的服务，用 `python -m demo.server --wrong-total` 重启，再在终端 B 运行 `xatrun demo -v`。
预期总价断言失败、进程退出码为 `1`，终端输出具体断言错误与 traceback，并在末尾的失败用例汇总表中展示失败方法；订单仍会通过 `teardown` 或 `addCleanup` 清理。
验证后重启正常服务 `python -m demo.server` 即可。

## 编写自己的测试

可从 `demo/test.py` 或 `examples/contract_onboarding/` 复制起步。下面是一个最小业务测试模板，保存为 `test_users.py` 并将地址、路径与断言替换为实际接口约定：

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

执行 `xatrun test_users.py -v` 运行单文件，或将多个测试文件放入目录后执行 `xatrun <目录> -v`。
若前置步骤创建了多个资源，建议在创建后立即调用 `self.addCleanup(...)` 登记清理，后续 `setup` 失败时仍会按倒序执行已登记的清理。
更多接入实践见 [接入说明](docs/INTEGRATION.md)，能力边界见 [支持范围](docs/SUPPORT.md)。

## 命令行与结果

```text
xatrun <目录或.py文件> [更多路径 ...] [-v] [-c N] [-p test*.py]
       [-k KEYWORD] [--tag TAG]
       [--log-level INFO] [--log-style standard|simple] [--color auto|always|never]
       [--parallel-scope case|file] [--case-timeout 300]
       [--http-log full|summary|off] [--redact-http]
       [--json-report result.json] [--junit-xml report.xml]
```

- 目录入口递归查找 `test*.py`，普通嵌套目录不要求 `__init__.py`；`-p` 可自定义文件名模式。
- 文件入口只加载指定 `.py` 文件，不递归；明确指定的文件不受名称模式限制。
- 支持多路径输入：`xatrun tests/orders tests/users/test_login.py -c 4 -v`；重叠路径与符号链接按 `Path.resolve()` 去重，所有入口校验通过后才开始执行。
- 只收集当前模块定义的 `BaseCase` 子类（支持间接继承），只执行 `test_*` 方法；导入的类与重复别名不重复收集；原生 `unittest.TestCase` 请使用 `unittest` 运行。
- 同一个文件内的多个测试类、多个方法均会执行；不同目录的同名脚本各自独立加载。
- 包内相对导入使用标准 `__init__.py` 包结构；公共业务工具建议组织在业务包中。
- 导入失败会展示文件路径与异常并返回非零退出码，同时继续执行其他正常用例。

默认 `-c 1` 依次在独立方法进程中执行；`-c N` 最多同时运行 N 个测试方法（单文件内的多方法也会拆分并发调度）。
每方法默认执行时限 **300 秒（5 分钟）**，可通过 `--case-timeout` 调整；超时会终止对应 worker 并记为 `TIMEOUT_ERROR`，继续执行其他方法。
方法级调度下，类/模块 fixture 会在各任务中分别执行；需要同文件共享初始化时可使用 `--parallel-scope file`。
进程隔离不会隔离共同操作的数据库记录或测试账号，并发用例应使用独立业务资源。

| 退出码 | 含义 |
| --- | --- |
| 0 | 执行无失败（允许包含 `skip` 及 `expectedFailure` 备注） |
| 1 | 断言失败、脚本/网络异常、执行超时、框架故障、导入/fixture/清理失败、报告写入失败或 `unexpectedSuccess` |
| 2 | 命令行参数或输入路径错误 |
| 3 | 未收集到用例 |
| 130 | 用户中断执行 |

串行模式实时输出用例阶段、HTTP 请求/响应、异常详情和结束状态；并发模式按任务完成顺序成块输出。批次末尾统一打印成功表、失败表、运行级事件索引及文件汇总（长名称自动换行，窄屏自动逐条展示）。详细调度边界和计数规则见 [xatrun 使用说明](docs/RUNNER.md)。

## 结构化结果与可选 HTTP 扩展

需要程序读取结果或导出报告时使用 `--json-report` / `--junit-xml` 或 Python API：

```bash
xatrun demo -c 4 --json-report result.json --junit-xml report.xml
```

```python
from xat import RunRequest, run

result = run(RunRequest(paths=["demo"], concurrent=4))
for case in result.cases:
    print(case.case_id, case.state.name if case.state is not None else case.execution, case.issues)
```

报告区分方法结果、fixture/导入错误与 worker 异常，完整保留主失败与清理错误；`complete=False` 表示批次未完整结束。
用例结果统一为 `SUCCESS=0`、`ASSERT_ERROR=1`、`SCRIPT_ERROR=2`、`SYSTEM_ERROR=3`、`TIMEOUT_ERROR=4`，JSON 报告（`schema_version=2`）以状态名称保存。
业务通过断言判定预期（预期的 HTTP 403 或被 `assertRaises` 捕获的异常均可判定 `SUCCESS`）。
`TIMEOUT_ERROR` 专指方法超过配置的执行时限；HTTP 请求超时若未被业务捕获，归类为 `SCRIPT_ERROR`。
`request()` 返回原生 `requests.Response`；需要统一请求准备或业务响应包装时显式使用 `HttpClient`。
完整模型、资源所有权与扩展示例见 [结果与 HTTP 客户端说明](docs/RESULTS_HTTP_CLIENT.md)。

## 上下文、日志与缓存

`self.context` 支持标准字典操作，并提供 `get_global(name, default=None)`（按环境变量 → 当前上下文 → 默认值读取）。
`self.log` 自动附带当前测试方法标识；类属性 `name`、`desc` 可补充业务描述。

```python
from xat import configure_logging, get_logger, memoize

# xatrun 自动配置 INFO 日志；普通 Python 程序按需显式配置
configure_logging("INFO")
log = get_logger("orders")
log.info("开始处理订单 %s", "A-1")

@memoize(maxsize=128)
def request_template(sku):
    return {"sku": sku, "qty": 1}

body = request_template("A-1")
body["qty"] = 2  # 修改副本，不影响缓存中的模板
request_template.cache_clear()
```

完整用法见 [用例、日志与缓存](docs/CASE_LOG_CACHE.md)，可执行样例见 `demo/test_support.py`。
默认记录每次 xat HTTP 请求与响应（可读 JSON、`http_id`、`case`/`run_id`）；`--http-log summary` 仅输出摘要，`--http-log off` 关闭 HTTP 日志，`--redact-http` 开启凭证脱敏。完整日志示例与边界见 [执行日志与终端汇总](docs/EXECUTION_LOGGING.md)。

```bash
# 查看业务 DEBUG 日志
xatrun demo/test_support.py -v --log-level DEBUG

# 简洁彩色日志（默认 --color auto，重定向时自动切换为纯文本）
xatrun demo/test_support.py --log-style simple --color always
```

## JSON 访问视图

`request()` 返回原生 `Response`；需要便捷访问嵌套字段时，可显式使用 `JsonView` 包装：

```python
from xat import JsonView

body = JsonView({"data": {"orders": [{"amount": 100}]}})
assert body.data.orders[0].amount == 100
body.data.orders[0].amount = 200
assert body["data"]["orders"][0]["amount"] == 200
raw = body.to_raw()  # 返回原数据引用，可直接传给 request(..., json=raw)
```

视图修改直接作用于原数据；需要独立副本时使用 `copy.deepcopy(body)`。
字段缺失正常报错，不自动转换大小写或驼峰/下划线；与方法重名或下划线开头的键使用下标访问（如 `body["items"]`）。
完整规则和日志样式配置见 [JSON 视图与日志配置](docs/JSON_VIEW_AND_LOGGING.md)。

## 项目结构与文档导航

```text
xat/
  http.py           通用 HTTP 请求与可选 HttpClient
  case.py           用例基类、@case_meta 元数据与独立上下文
  log.py            项目日志与控制台着色配置
  cache.py          memoize 显式方法缓存
  json_view.py      JSON 访问视图
  contract.py       契约提供方协议与 JsonTemplateProvider
  wait.py           异步观察有界轮询 wait_until
  junit.py          标准 JUnit XML 导出
  cli.py            命令行参数与退出码
  runner.py         Python/CLI 共用执行入口
  result.py         语义状态、元数据与可序列化结果
  _console.py       逐例执行边界日志与终端分类汇总（内部）
  _deadline.py      原子进度快照与超时监控（内部）
  _discovery.py     用例发现、筛选与模块加载（内部）
  _http_log.py      HTTP 诊断日志与凭证脱敏（内部）
  _parallel.py      并发方法/文件进程池调度与结果汇总（内部）
  _result.py        unittest 结果收集器（内部）
  _table.py         终端中文对齐表格渲染（内部）
  _worker.py        隔离子进程发现与单任务执行入口（内部）
demo/
  server.py         本地示例订单服务
  test.py           创建、查询、断言与清理
  test1.py          业务错误响应断言
  test_rules.py     必填、类型及单笔限购边界
  helpers.py        业务公共请求函数和基类
  test_support.py   上下文、日志和模板缓存
  client_example.py HttpClient / HttpResponse 扩展示例
examples/contract_onboarding/
  contracts/orders.json      JSON 契约模板样例
  test_orders_contract.py    契约 + @case_meta + 脱敏 + 轮询 + 标签回归样例
  proto_provider_example.py  Protobuf / IDL 契约提供方参考实现
tests/              框架回归测试
docs/               使用指南与架构文档
```

- [框架架构与执行流程图（HTML）](docs/architecture.html)：离线可打开的分层架构图、方法级并发执行流程图与退出码速查。
- [契约模板、诊断与 AI 工作流接入](docs/CONTRACT_AND_AI_WORKFLOW.md)：JSON/Protobuf 契约、脱敏、JUnit 每日回归与团队接入参考。
- [接入自己的 HTTP 业务](docs/INTEGRATION.md)：认证、Session、资源清理和业务目录组织。
- [xatrun 使用说明](docs/RUNNER.md)：多入口、方法级/文件级调度、执行时限和退出码。
- [结果与 HTTP 客户端说明](docs/RESULTS_HTTP_CLIENT.md)：结构化结果模型、JSON 报告与 `HttpClient` 扩展。
- [执行日志与终端汇总](docs/EXECUTION_LOGGING.md)：逐例执行日志、HTTP 日志控制与终端输出示例。
- [用例、日志与缓存](docs/CASE_LOG_CACHE.md)：`BaseCase`、`CaseContext`、日志与 `memoize` 详细 API。
- [JSON 视图与日志配置](docs/JSON_VIEW_AND_LOGGING.md)：`JsonView` 规则与日志样式/颜色配置。
- [支持范围与能力边界](docs/SUPPORT.md)：当前能力范围与设计边界。

## 回归测试

```bash
python -m unittest discover -s tests -v
```

回归测试使用本地模拟 HTTP 服务，不依赖外部环境。

## 许可证

本项目采用 [MIT License](LICENSE)。
