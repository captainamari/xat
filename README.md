# xat：最小 HTTP 业务测试骨架

这个分支按 2026-10-23 的新目标重新实现：一个通用请求函数、一个 unittest 用例基类、一个命令行入口。
业务直接在 Python 中准备条件、构造 HTTP 请求、断言响应、清理资源。

```text
xat/
  apicall.py       api_call：通用 HTTP 请求
  case.py          XBaseCase：unittest 基类与每用例 context
  cmd/xatrun.py    xat run：发现并执行测试
demo/
  server.py       本地示例订单服务
  test.py         创建 → 查询 → 断言 → 清理
  test1.py        业务错误响应断言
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

预期：两个测试通过。访问 `http://127.0.0.1:8080/orders` 得到 `[]`，说明资源已删除。
也可执行 `python demo/test.py` 或 `python -m unittest discover -s demo -v`。

验证失败路径：停止终端 A 的服务，用 `python -m demo.server --wrong-total` 重启，
在终端 B 再运行 `xat run demo -v`。预期总价断言失败、进程退出 1，订单仍被 teardown 删除。
终端显示 unittest 的用例名称、具体断言和 traceback。

## 编写自己的测试

从 `demo/test.py` 复制开始。核心 API 只有：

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
xat run <目录或.py文件> [-v] [-p test*.py]
```

目录发现遵循 unittest：默认 `test*.py` 文件、`test_*` 方法；嵌套测试目录使用 `__init__.py` 声明包。
单文件入口只选择该文件；一次命令接受一个目录或文件。包内相对导入可用。

| 退出码 | 含义 |
| --- | --- |
| 0 | unittest 判定成功，允许跳过及 expectedFailure；实际数量看终端输出 |
| 1 | 断言失败、脚本/网络异常、导入错误、fixture/清理失败或 unexpectedSuccess |
| 2 | 命令行参数或输入路径错误 |
| 3 | 没有收集到用例 |

结果使用标准 unittest 文本输出，不再实现另一套结果状态模型。

## 回归与历史版本

```bash
python -m unittest discover -s tests -v
```

回归使用本地 HTTP 服务，无需访问公司或外部业务环境。执行环境与结果见
[实现与验证记录](docs/MINIMAL_IMPLEMENTATION.md)；没有声称已通过远端 CI。

`prototype/` 保留上一轮原型，`docs/portability/` 与 `docs/reviews/` 保留历史设计和评审。
它们不参与根目录新包的构建；本分支的现行用法以上述 README、INTEGRATION、SUPPORT 为准。
不要同时安装根目录和 `prototype/` 中的同名包。

许可沿用仓库现有的 [专有评估许可](LICENSE)。
