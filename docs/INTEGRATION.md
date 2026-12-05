# 接入自己的 HTTP 业务

本页介绍如何使用 xat 编写、组织和运行业务接口测试。

## 1. 请求和响应不规定业务结构

```python
from xat import request

response = request("POST", base_url + "/users",
                    json={"name": "alice"},
                    headers={"Authorization": "Bearer " + token})
self.assertEqual(response.status_code, 200, response.text)
body = response.json()
self.assertEqual(body["code"], 0)  # 如业务有统一响应信封，由业务侧自行断言
user = body["data"]
```

- `params=`：查询参数；`json=`：JSON 请求体；`data=`：表单、文本、字节。
- `headers=`：鉴权、签名、业务标识等。`auth`/`files`/`verify`/`cert` 等参数直接透传给 `requests`。
- 返回原生 `requests.Response`：使用 `status_code`、`headers`、`text`、`content`、`json()`。
- HTTP 4xx/5xx 不自动抛异常，适合负向用例；需要时显式调用 `response.raise_for_status()`。
- 默认超时 10 秒，不自动重试、不跟随重定向。需要跳转可显式传入 `allow_redirects=True`。
- 网络异常保留 `requests` 原生异常；未捕获时记为 `SCRIPT_ERROR`。

登录和签名只需编写普通 Python 函数，不要求继承鉴权类或实现请求中间件。

## 2. 生命周期函数

每个 `test_*` 方法独立执行：`setup(context)` → `test_*()` → `teardown(context)` → 已登记的 cleanup。
`self.context` 是该测试实例独有的 `CaseContext` 字典，支持 `get_global` 读取环境变量。原生 `setUp()`/`tearDown()` 同样可用；任选一种风格，避免混用。
不要覆盖 `run()`，它是 `unittest` 的执行入口。

- `setup` 成功后，无论测试通过、失败或抛异常都会执行 `teardown`。
- `setup` 失败时不会执行 `teardown`，这是 `unittest` 的标准行为。
- 若 `setup` 已创建部分资源，应立即用 `self.addCleanup(...)` 登记回收；后续 `setup` 失败仍会执行已登记的清理。
- 清理按登记的倒序执行；某个 cleanup 失败后其余 cleanup 仍会继续，且清理失败会使该用例判定失败。
- 进程被强杀时 Python 清理代码无法执行，外部资源应具备兜底回收手段。

```python
def setup(self, context):
    resource = create_resource()
    self.addCleanup(delete_resource, resource["id"])
    context["resource"] = resource
    prepare_other_conditions()  # 这里失败，之前登记的清理仍会执行
```

如需登录 cookie 或连接复用，显式管理 `Session`：

```python
import requests

def setup(self, context):
    context["session"] = requests.Session()
    self.addCleanup(context["session"].close)

def test_profile(self):
    response = request("GET", base_url + "/profile", session=self.context["session"])
    self.assertEqual(response.status_code, 200, response.text)
```

## 3. 业务目录与运行

业务测试目录可放在独立仓库。在同一 Python 环境中安装 `xat` 后执行 `xatrun <路径> -v`。
可传入多个路径，例如 `xatrun orders users/test_login.py -c 4 -v`。默认 `-c 1` 串行执行，`-c` 大于 1 时按测试方法并发（每个测试方法独立进程，类/模块 fixture 会随各任务分别执行）；如需文件内串行与共享 fixture，可指定 `--parallel-scope file`。

- 递归发现普通目录无需 `__init__.py`。若使用 `from .helper import ...`，将相关目录声明为标准 Python 包并保留 `__init__.py`。
- 普通目录中的独立脚本按绝对路径生成独立模块名，不依赖当前工作目录导入同目录工具；需要共享代码时采用标准包结构。
- 默认文件名匹配 `test*.py`，类继承 `BaseCase`，方法名以 `test_` 开头。支持间接继承及继承的测试方法。
- 只收集当前文件定义的测试类，导入的类不在当前文件重复执行。原生 `unittest.TestCase` 类可继续用 `unittest` 命令运行。
- 显式传入的文件只运行该文件；同次扫描按规范化绝对路径去重，不跨运行缓存已执行状态。
- 环境地址、账号、token 等建议通过环境变量或外部配置文件读取，避免将凭证写入源码。

新增业务通过普通 Python 函数和业务基类组织，无需修改框架内核。

## 4. 按业务需求组织回归场景

一个文件组织一组相关业务规则，一个 `test_*` 方法表达一个可独立执行的场景。
例如 `demo/test_rules.py` 将必填和类型校验放在 `RequiredAndTypeTests`，将单笔限购规则放在 `OrderLimitTests`。
示例服务规定 `qty` 为正整数、单笔最多 5 件，`4`/`5`/`6` 分别演示低于、等于、超过上限的场景。
`demo/test1.py` 覆盖 `qty=0`，`demo/test.py` 覆盖创建、查询及清理，`demo/test_support.py` 覆盖上下文、日志与模板缓存，共 10 个场景。

`demo/helpers.py` 展示普通 Python 请求函数和业务基类的复用方式；同一场景需要先创建再查询时，在一个 `test_*` 方法内按顺序调用即可。每个方法独立准备资源，创建后立即登记 `addCleanup` 或在 `teardown` 中回收，避免测试方法之间依赖执行顺序。

从仓库根目录运行：

```bash
xatrun demo -v
xatrun demo/test_rules.py -v
python -m unittest discover -s demo -t . -v
```

前两条分别运行 10 个和 7 个场景；最后一条用原生 `unittest` 验证标准包导入（`-t .` 指定仓库根目录）。
共享业务包需保持唯一包名；若不同路径的同名包与已导入模块冲突，CLI 会报错，避免误执行错误文件。

## 5. 框架与业务的职责划分

| xat 提供 | 业务项目决定 |
| --- | --- |
| 文件发现、测试生命周期、断言与结果 | 场景设计、业务规则与预期结果 |
| 通用 HTTP/HTTPS 请求与可选客户端扩展 | 请求报文、响应结构、认证和签名 |
| 契约模板协议与差异 Patch 辅助 | 接口契约定义与后端协议适配 |
| `teardown` 与 `cleanup` 执行机制 | 如何创建、删除或恢复业务资源 |
| CLI、并发调度、超时监督与多格式报告 | 环境配置以及 CI/定时流水线接入 |

用例基类与运行器不绑定特定通信协议；有其他协议需求的项目可以直接在测试方法中调用自有 SDK。

## 6. 更多扩展能力

- 用例描述、上下文注入、项目日志和方法缓存见 [用例、日志与缓存](CASE_LOG_CACHE.md)。
- 需要嵌套 JSON 点访问时显式使用 `JsonView(response.json())`，发送请求体前调用 `body.to_raw()`；日志样式与颜色规则见 [JSON 视图与日志配置](JSON_VIEW_AND_LOGGING.md)。
- 并发脚本不要依赖方法间执行顺序，也不要假定模块全局变量、缓存或 Session 跨方法共享。默认采用方法级调度，需要同文件共享 fixture 时指定 `--parallel-scope file`。完整调度规则、超时与退出码说明见 [xatrun 使用说明](RUNNER.md)。
- 需要程序化获取结构化结果、保存 JSON 报告，或通过 `HttpClient` 统一预处理请求与包装响应时，详见 [结果与 HTTP 客户端](RESULTS_HTTP_CLIENT.md)。
- 契约模板、`@case_meta`、HTTP 脱敏、`wait_until` 与 JUnit XML 每日回归接入见 [契约模板与工作流接入](CONTRACT_AND_AI_WORKFLOW.md)。
