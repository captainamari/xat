# xat：最小 HTTP 业务测试骨架

xat 是一个轻量的 Python 接口业务测试框架，提供 HTTP 请求、测试用例生命周期和命令行批量执行能力。
使用者通过 Python 编写业务场景，按自己的接口规范、认证方式和测试环境进行定制。

当前版本在 initial 基础上提供用例上下文、项目日志和可选的方法缓存，继续保持本地编写与批量回归的最小流程。HTTP/HTTPS 请求由 requests 发送，
请求体、响应格式和业务成功条件由用例决定；用例基类与运行器本身不绑定通信协议。

```text
xat/
  apicall.py       api_call：通用 HTTP 请求
  case.py          XBaseCase：unittest 基类、用例描述与独立上下文
  log.py           项目日志与控制台配置
  util/decorator.py  memoize / memorize：方法缓存
  cmd/xatrun.py    xat run：发现并执行测试
demo/
  server.py       本地示例订单服务
  test.py         创建 → 查询 → 断言 → 清理
  test1.py        业务错误响应断言
  test_rules.py   必填、类型及单笔限购边界
  helpers.py      业务项目自己的公共请求函数和基类
  test_support.py 上下文、日志、模板缓存与实际 HTTP 请求
tests/            框架回归测试
```

安装及运行从**仓库根目录**开始。需要 Python 3.11+。

## 安装

```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell 使用：.venv\Scripts\Activate.ps1
python -m pip install -e .
```

## 跑通最小流程

终端 A，在仓库根目录、激活虚拟环境后启动本地服务：

```bash
python -m demo.server
```

终端 B，同样激活虚拟环境并在根目录运行：

```bash
xat run demo -v
# 或者仅运行一个文件
xat run demo/test.py -v
# 等价入口
python -m xat run demo -v
```

默认服务地址为 `http://127.0.0.1:8080`。换端口时，终端 A 使用 `--port 8090`，终端 B 设置
`XAT_DEMO_URL=http://127.0.0.1:8090`（PowerShell：`$env:XAT_DEMO_URL="http://127.0.0.1:8090"`）。
这是示例使用的环境变量，框架不规定业务配置系统。

预期：10 个测试通过。访问 `http://127.0.0.1:8080/orders` 得到 `[]`，说明资源已删除。
也可执行 `python demo/test.py` 或 `python -m unittest discover -s demo -t . -v`。

验证失败路径：停止终端 A 的服务，用 `python -m demo.server --wrong-total` 重启，
在终端 B 再运行 `xat run demo -v`。预期总价断言失败、进程退出 1，订单仍被 teardown 删除。
终端显示 unittest 的用例名称、具体断言和 traceback。

## 编写自己的测试

从 `demo/test.py` 复制开始。基本写法如下：

```python
from xat import XBaseCase, api_call

class UserTests(XBaseCase):
    def setup(self, context):
        context["base_url"] = "http://你的测试服务"
        context["user_id"] = None

    def test_create_user(self):
        ctx = self.context
        response = api_call("POST", ctx["base_url"] + "/users", json={"name": "test-user"})
        self.assertEqual(response.status_code, 201, response.text)
        ctx["user_id"] = response.json()["id"]
        self.assertEqual(response.json()["name"], "test-user")

    def teardown(self, context):
        if context["user_id"] is not None:
            response = api_call("DELETE", context["base_url"] + "/users/" + str(context["user_id"]))
            self.assertEqual(response.status_code, 204, response.text)
```

上面是业务接入模板，路径、状态码、字段由你自己的接口决定。可运行样例在 `demo/`。
更多写法见 [接入说明](docs/INTEGRATION.md)，边界见 [支持范围](docs/SUPPORT.md)。

## 命令行与结果

```text
xat run <目录或.py文件> [-v] [-p test*.py] [--log-level INFO]
```

- 目录入口递归查找 `test*.py`，普通嵌套目录不要求 `__init__.py`；`-p` 可更改文件名模式。
- 文件入口只加载指定 `.py` 文件，不递归；明确指定的文件不受名称模式限制。
- 只收集当前模块定义的 `XBaseCase` 子类，支持间接继承；只执行 `test_*` 方法。
- 导入的测试类、同一类的重复别名不重复收集；原生 `unittest.TestCase` 请用 unittest 命令运行。
- 同一次命令按 `Path.resolve()` 后的绝对路径去重，符号链接指向同一文件时只收集一次；再次运行命令会重新执行。
- 一个文件内的多个测试类、多个方法都执行。不同目录的同名脚本各自执行。
- 包内相对导入使用标准 `__init__.py` 包结构；公共业务工具建议放在业务包中。
- 导入失败显示文件路径和异常、返回非零退出码，同时继续收集和执行其他正常用例。

一个文件组织一组相关场景，一个 `test_*` 方法表达一个可独立运行的场景。
同一场景的多个请求按顺序写在该方法中，不让不同测试方法依赖执行顺序或共享 context。
当前仍使用 `XBaseCase` 名称；命令是 `xat run`，实现位于 `xatrun.py`。

| 退出码 | 含义 |
| --- | --- |
| 0 | unittest 判定成功，允许跳过及 expectedFailure；实际数量看终端输出 |
| 1 | 断言失败、脚本/网络异常、导入错误、fixture/清理失败或 unexpectedSuccess |
| 2 | 命令行参数或输入路径错误 |
| 3 | 没有收集到用例 |

结果使用标准 unittest 文本输出。

## 上下文、日志与缓存

`self.context` 保留字典操作，并提供 `get_global(name, default=None)`：环境变量优先，其次当前上下文，最后默认值。
`self.log` 带当前测试方法标识；类的 `name`、`desc` 可补充业务描述。

```python
from xat import configure_logging, get_logger, memoize

# xat run 自动配置 INFO 日志；普通 Python 程序按需显式配置。
configure_logging("INFO")
log = get_logger("orders")
log.info("开始处理订单 %s", "A-1")

@memoize(maxsize=128)  # memorize 是相同装饰器的另一种拼写
def request_template(sku):
    return {"sku": sku, "qty": 1}

body = request_template("A-1")
body["qty"] = 2  # 修改副本，不影响下次返回的模板
request_template.cache_clear()
```

完整用法见 [用例、日志与缓存](docs/CASE_LOG_CACHE.md)，可执行场景见 `demo/test_support.py`。
查看业务 DEBUG 日志：`xat run demo/test_support.py -v --log-level DEBUG`。

## 回归验证

```bash
python -m unittest discover -s tests -v
```

回归使用本地 HTTP 服务，无需访问公司或外部业务环境。执行环境与结果见
[当前实现与验证记录](docs/CASE_LOG_CACHE.md#验证记录)；没有声称已通过远端 CI。

许可沿用仓库现有的 [专有评估许可](LICENSE)。项目计划通用化后开源，但当前许可尚未切换；
对外开源发布前需要由维护者选定许可证并更新声明。
