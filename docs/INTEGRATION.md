# 接入自己的 HTTP 业务

本页介绍如何使用 xat 编写、组织和运行自己的业务测试。

## 1. 请求和响应不规定业务结构

```python
from xat import request

response = request("POST", base_url + "/users",
                    json={"name": "alice"},
                    headers={"Authorization": "Bearer " + token})
self.assertEqual(response.status_code, 200, response.text)
body = response.json()
self.assertEqual(body["code"], 0)  # 如公司有统一信封，由业务自己解释
user = body["data"]
```

- `params=`：查询参数；`json=`：JSON 请求体；`data=`：表单、文本、字节。
- `headers=`：鉴权、签名、业务标识等。`auth/files/verify/cert` 等参数直接传给 requests。
- 返回原生 `requests.Response`：使用 `status_code`、`headers`、`text`、`content`、`json()`。
- HTTP 4xx/5xx 不自动抛出，可用于负向用例；需要时自己调用 `response.raise_for_status()`。
- 默认超时 10 秒，不自动重试、不跟随重定向。需要跳转可显式传 `allow_redirects=True`。
- 网络异常使用 requests 原生异常；不捕获时由 unittest 报为 ERROR。

登录和签名写普通 Python 函数即可，不要求继承鉴权类或实现请求中间件。

## 2. 生命周期函数

每个 `test_*` 方法独立执行：`setup(context)` → `test_*()` → `teardown(context)` → 已登记的 cleanup。
`self.context` 是该测试实例独有的 CaseContext 字典，支持 get_global 读取环境变量。原生 `setUp()/tearDown()` 同样可用；任选一种风格，避免混用。
不要覆盖 `run()`，它是 unittest 的执行入口。

- setup 成功后，测试通过、失败或抛异常都会执行 teardown。
- setup 失败时不会执行 teardown，这是 unittest 的标准行为。
- 若 setup 已创建部分资源，立即用 `self.addCleanup(...)` 登记回收；setup 随后失败仍会执行。
- 清理按登记的倒序执行；某个 cleanup 失败后其余 cleanup 仍会继续。清理失败会使运行失败。
- 被强杀时 Python 清理代码无法执行，框架不承诺外部资源一定被回收。

```python
def setup(self, context):
    resource = create_resource()
    self.addCleanup(delete_resource, resource["id"])
    context["resource"] = resource
    prepare_other_conditions()  # 这里失败，之前登记的清理仍会执行
```

如需登录 cookie 或连接复用，显式管理 Session：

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

业务目录可放在单独仓库。先在同一 Python 环境中安装 xat，再执行 `xatrun 路径 -v`。
可传多个路径，例如 `xatrun orders users/test_login.py -c 4 -v`。默认串行，`-c` 大于 1 时按文件并发；
默认每个测试方法独立进程，类/模块 fixture 会随各任务分别执行；`--parallel-scope file` 保留文件内串行。升级后需重新安装。
递归发现普通目录无需 `__init__.py`。若使用 `from .helper import ...`，则将相关目录声明为标准 Python 包，保留 `__init__.py`。
普通目录中的独立脚本按绝对路径生成独立模块名，不依赖当前工作目录来导入同目录工具；需要共享代码时采用上述包结构。
默认文件名匹配 `test*.py`，类继承 `BaseCase`，方法名以 `test_` 开头。支持间接继承及继承的测试方法。
只收集当前文件定义的测试类，导入类不在当前文件重复执行。原生 unittest 类继续用原生 unittest 运行器执行。
显式传入文件只运行该文件；同次目录扫描按规范化绝对路径去重，不记录跨运行的“已执行”状态。
环境地址、账号、token 等用你现有的环境变量或配置文件读取；不要将凭证写入可提交的样例。

新增业务通过普通 Python 函数和业务基类组织，无需修改框架内核。

## 4. 从业务需求组织回归场景

一个文件组织相关业务规则，一个测试方法表达一个可独立执行的场景。
例如 `demo/test_rules.py` 将必填和类型校验放在 RequiredAndTypeTests，将单笔限购规则放在 OrderLimitTests。
示例接口规定 qty 为正整数，单笔最多 5 件；4、5、6 分别演示小于、等于、大于上限。
`demo/test1.py` 覆盖 0，`demo/test.py` 覆盖正常创建、查询及清理，再加 `demo/test_support.py` 的日志与缓存场景，共 10 个场景。
这是演示业务的规则，不是 xat 对请求字段或业务限额的规定。

`demo/helpers.py` 展示普通 Python 请求函数和业务基类复用；它们不属于框架内核。
同一剧本需要先创建再查询，就在一个 `test_*` 方法中按顺序调用。
每个方法独立准备资源，创建后立即登记 addCleanup 或在 teardown 中恢复，避免跨方法依赖执行顺序。
示例中正常请求的资源都会回收；注入错误总价后，断言失败仍执行回收。

从仓库根目录运行：

```bash
xatrun demo -v
xatrun demo/test_rules.py -v
python -m unittest discover -s demo -t . -v
```

前两条分别运行 10 个和 7 个场景。最后一条用原生 unittest 验证标准包导入，`-t .` 指定仓库根目录。
共享业务包需要唯一的包名；若不同路径的同名包与已导入模块冲突，CLI 会报错，避免运行错文件。

## 5. 框架与业务的职责

| xat 提供 | 业务项目决定 |
| --- | --- |
| 文件发现、测试生命周期、断言与结果 | 场景、业务规则与预期结果 |
| 通用 HTTP/HTTPS 请求 | 请求报文、响应结构、认证和签名 |
| teardown 与 cleanup 的执行机制 | 如何创建、删除或恢复资源 |
| CLI、标准文本输出和退出码 | 环境配置以及由哪套流水线触发 |

用例基类与运行器不要求使用 request；有其他协议需求的项目可以在测试方法里调用自己的 SDK。
当前不增加多协议适配体系，也不依赖管理平台、账号池或远程执行服务。

用例描述、上下文注入、项目日志和方法缓存的详细说明见 [用例、日志与缓存](CASE_LOG_CACHE.md)。

需要嵌套 JSON 点访问时显式使用 `JsonView(response.json())`；发送包装后的请求体时传 `json=body.to_raw()`。
JSON 字段名称、日志样式和旧脚本迁移见 [0.3.0 说明](NAMING_JSON_LOGGING.md)。

并发脚本不要依赖其他方法先执行，也不要假定模块全局变量、缓存或 Session 跨方法共享。
0.6.0 默认方法级调度；需要同文件共享 fixture 时显式指定 `--parallel-scope file`。
账号、订单等可修改业务资源应独立准备与清理；需要全套串行共享流程时继续使用默认 `-c 1`。
命令迁移和完整结果说明见 [xatrun 使用说明](RUNNER.md)。

## 可选的统一运行与 HTTP 扩展

可使用 RunRequest/run 获取结构化结果，或用 --json-report 保存 JSON v2 报告；结果使用 CaseRunState 五种定义。
现有 request 保持原生响应；需要集中准备请求或扩展业务响应时，显式使用 HttpClient。
用法与 Session/流式响应的关闭职责见 [结果与 HTTP 客户端](RESULTS_HTTP_CLIENT.md)。
