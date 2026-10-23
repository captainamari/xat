# 0.3.0：统一命名、JSON 访问与日志样式

本轮目标是让业务脚本的调用方式一致、嵌套 JSON 更易操作、终端日志更易阅读。
0.3.0 保留 xat 项目/包名和 unittest 执行方式；本页使用示例已更新为 0.4.0 的 xatrun 命令。
Python 最低版本保持 3.11，没有新增运行时依赖。

## 命名与迁移

这是早期版本的一次公开 API 调整。旧名称及旧模块路径不保留兼容别名，现有业务脚本应同步更新。
类用 PascalCase，模块/函数/方法用 snake_case；公开名字按职责命名，不重复添加项目专属前缀。

| 0.2.0 名称或路径 | 0.3.0 名称或路径 |
| --- | --- |
| `XBaseCase` | `BaseCase` |
| `XCaseContext` | `CaseContext` |
| `check_is_case` | `is_case_class` |
| `XBaseCase.x_name()` | `BaseCase.class_id()` |
| `api_call`、`xat.apicall` | `request`、`xat.http` |
| `x_log` | `logger`；也可按业务调用 `get_logger(...)` |
| `memorize` | `memoize` |
| `xat.util.decorator` | `xat.cache` |
| `xat.cmd.xatrun` | `xat.cli` |

推荐从包顶层导入常用 API：

```python
from xat import BaseCase, CaseContext, JsonView, request, memoize
from xat import configure_logging, get_logger, logger
```

`setup(context)`、`teardown(context)`、`self.context`、`self.log`、`test_*`、原生断言和
`addCleanup` 的使用方式不变。发现器现在识别 BaseCase 子类；按绝对路径去重的规则不变。

## JSON 视图

```python
import copy
from xat import JsonView

data = {"data": {"orders": [{"id": "A-1", "amount": 100}]}}
body = JsonView(data)
assert body.data.orders[0].amount == 100
assert body["data"]["orders"][0]["amount"] == 100
for order in body.data.orders:
    assert order.amount > 0

body.data.orders[0].amount = 200
assert data["data"]["orders"][0]["amount"] == 200
independent = copy.deepcopy(body)
independent.data.orders[0].amount = 300
assert body.data.orders[0].amount == 200
```

- 根对象必须是 dict/list，或已有 JsonView；嵌套 dict/list 返回视图，字符串、数字、布尔值和 None 保留原类型。
- 字典迭代返回键，列表迭代返回元素（容器元素包装为视图）。支持 len、in、值相等比较、列表下标与切片。
- 支持字段新增/修改/删除、列表 append 和切片赋值；直接赋入的 JsonView 会解包。
- 输入数据采用普通 JSON dict/list/标量结构；不会遍历任意对象图把内部任意位置的包装对象自动序列化。
- 字段名严格匹配，不把 order_id 自动匹配为 orderId；缺失属性抛 AttributeError，缺失字典键抛 KeyError，越界抛 IndexError。
- 字典可用 get(key, default) 显式设置缺省值；存在的 null 返回 None，缺省值本身原样返回。keys/items/values 可用于遍历字典。
- 方法名及下划线开头的字段用下标，如 `body["items"]`、`body["to_raw"]`、`body["_data"]`；含连字符等特殊字符的键也用下标。
- `to_raw()` 返回原数据引用。浅复制 `copy.copy` 复制外层容器、共享内层对象；深复制 `copy.deepcopy` 复制完整数据并遵守 memo 语义。
- 视图可变且不可哈希，不能直接作为 memoize 的参数键；可以作为其返回值，缓存仍按深拷贝隔离。
- 不提供自定义 JSON 编解码、字段类型强转、schema 校验、隐式补值或 `@b64(...)` 转换。

HTTP 接口保持原生语义：`response = request(...)`，按需调用 `JsonView(response.json())`。
发送请求或 JSON 序列化前显式使用 `body.to_raw()`，例如 `request("POST", url, json=body.to_raw())`。
非 JSON 响应仍使用 Response.text/content，不要求经过 JsonView。

## 日志颜色和样式

```bash
xatrun demo/test_support.py -v --log-level DEBUG --log-style simple --color always
xatrun demo -v --color never
```

`--log-style` 支持 standard（默认）和 simple；`--color` 支持 auto（默认）、always、never。
参数只控制 xat 日志，unittest 文本结果继续使用原生格式。

| 模式 | 行为 |
| --- | --- |
| auto | 输出流是终端、没有 NO_COLOR 环境变量且 TERM 不为 dumb 时启用颜色；重定向为纯文本 |
| always | 显式输出 ANSI 颜色，即使重定向或设置 NO_COLOR |
| never | 始终不添加颜色，包括显式强调的消息 |

终端需支持 ANSI 色彩；不支持时可使用 never。本轮不重绑 stdout，也不修改宿主终端设置。
默认 DEBUG 青、INFO 绿、WARNING 黄、ERROR 红、CRITICAL 品红；级别文字始终保留。

Python 程序可以自定义格式和时间格式；fmt 使用 logging 的百分号字段，覆盖内置 style：

```python
from xat import JsonView, configure_logging, get_logger

configure_logging(
    "DEBUG", color="auto",
    fmt="%(asctime)s [%(prefix)s] %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
log = get_logger("orders")
log.info("创建订单 %s", "A-1")
log.info("业务阶段完成", extra={"color": "green"})
log.debug(JsonView({"order": {"amount": 100}}))
```

显式 color 可选 red/green/yellow/blue/magenta/cyan，日志级别不变，仍受输出颜色模式控制。
着色在 formatter 完成，不修改原消息或 LogRecord 的颜色内容，其他纯文本 handler 不会收到添加的 ANSI 转义。
直接记录 JsonView 会先取原始数据并 pprint；作为 `%s` 参数时使用它的对象表示，不承诺 JSON 编码。
继续保留真实调用位置、extra、异常堆栈和日志级别过滤。

导入 xat 不配置控制台。CLI 显式配置日志并在导入测试前生效；重复配置只替换自己的 handler。
默认输出到 stderr，也可通过 stream 指定输出流；不禁用其他 logger、不修改 root。0.5.0 增加默认 HTTP 请求/响应日志，详见 [执行日志](EXECUTION_LOGGING.md)。
所有业务前缀共用项目 logger，日志级别仍统一控制，本轮不增加独立的框架/业务级别配置。

## 参考实现取舍

本轮基于最新 `log(2).py` 和 `xjson(1).py` 的思路重新实现，没有复制其公司相关配置和协议代码。

| 参考能力 | 本轮处理 |
| --- | --- |
| 彩色日志、自定义格式、业务前缀 | 采用；颜色集中在 formatter，保留标准日志方法 |
| 导入时 dictConfig、重绑 stdout | 不采用；由调用者显式配置 |
| 嵌套 JSON 点访问、下标、修改 | 采用；遍历和 get/items/values 也保持包装一致性 |
| 浅/深复制 | 使用标准复制语义；修正参考浅复制共享外层容器的问题 |
| x_copy_from | 不引入；参考实现自复制会清空原数据，现有赋值和复制足够 |
| 自动驼峰/下划线字段适配 | 不采用；用例应明确验证真实字段名 |
| 字节转义、自定义 JSON scanner | 不采用；保留标准 JSON 语义 |
| engine、平台、路由地址配置 | 不纳入客户端；业务用已有环境变量或配置工具 |

## 验证记录

环境：Linux / Python 3.12.14 / requests 2.34.2。验证日期：2026-10-23。

- 源码环境 65 项回归通过、无跳过：原有 48 项同步新命名，新增 12 项 JSON 视图和 5 项日志验证。
- 构建并独立安装 xat-0.3.0 wheel；将 tests/demo 复制到仓库外、清除 PYTHONPATH 后，65 项再次通过、无跳过。
- 确认导入来自 site-packages；wheel 中全部 xat Python 文件与源码一致，不含旧 apicall/cmd/util 模块和 demo/tests。
- JSON 覆盖嵌套下标/点访问/遍历、名称冲突、缺失与 null、修改与切片、浅/深复制、memo、缓存及上下文隔离。
- 日志覆盖格式与时间格式、终端自动着色、NO_COLOR/TERM、强制开关、消息强调、其他 handler 保持纯文本、CLI 参数与 JsonView 展示；实际 PTY 也验证了 auto 颜色。
- 原有生命周期、清理、请求参数/网络异常、发现去重、日志调用位置及缓存语义回归通过。

| 独立安装后的业务验证 | 结果 |
| --- | --- |
| `xat run demo -v` | 10 个场景通过，退出 0，订单清空 |
| `xat run demo/test_support.py -v --log-level DEBUG --log-style simple --color always` | JsonView 请求/响应、缓存副本和颜色日志正常，退出 0，订单清空 |
| `python -m xat run demo/test.py -v` | 1 个场景通过，退出 0 |
| `python -m unittest discover -s demo -t . -v` | 10 个场景通过，退出 0，订单清空 |
| `python demo/test.py` | 1 个场景通过，退出 0 |
| 错误总价服务下完整目录和 test_support 单文件 | 检出断言失败，退出 1，清理日志可见，订单清空 |

文档相对链接、Python 3.11 语法解析和 diff 空白检查通过。
未运行远端 CI；Python 3.11 的语法检查不等于运行时验证，Windows/macOS 和其他 Python 版本尚未实测。
现有许可证保持不变，本轮未接入真实公司服务。

当前命令与并发行为见 [0.4.0 运行器说明](RUNNER.md)。上面的历史验证记录保留原版本结果。
