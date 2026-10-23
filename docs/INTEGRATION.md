# 接入自己的 HTTP 业务

本页针对根目录 `xat/` 最小实现。旧 `prototype/` 的 Service/Endpoint/钩子 API 不适用于这里。

## 1. 请求和响应不规定业务结构

```python
from xat import api_call

response = api_call("POST", base_url + "/users",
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
`self.context` 是该测试实例独有的字典。原生 `setUp()/tearDown()` 同样可用；任选一种风格，避免混用。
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
    response = api_call("GET", base_url + "/profile", session=self.context["session"])
    self.assertEqual(response.status_code, 200, response.text)
```

## 3. 业务目录与运行

业务目录可放在单独仓库。先在同一 Python 环境中安装 xat，再执行 `xat run 路径 -v`。
若目录中使用 `from .helper import ...`，保留 `__init__.py`。文件名匹配 `test*.py`，方法名以 `test_` 开头。
环境地址、账号、token 等用你现有的环境变量或配置文件读取；不要将凭证写入可提交的样例。

附件旧实现的映射：

| 旧概念 | 新实现 |
| --- | --- |
| `api_call({config, reqJson})`，经内部执行服务转发 | `api_call(method, url, json=...)`，直接 HTTP |
| `ApiCallResult.response/success` | 原生 Response，状态与业务成功由用例断言 |
| `XBaseCase.setup(context)/teardown(context)` | 保留熟悉的接口，转交 unittest 生命周期 |
| `run(context)`、`as_execute()` | `test_*()`、`self.context`、标准 unittest 运行 |
| `xautotestrun -f ...` | `xat run <文件或目录>` |

此分支是新实现，不承诺原脚本不经修改即可兼容。新增业务无需修改框架内核。
