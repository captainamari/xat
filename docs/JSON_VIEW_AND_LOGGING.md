# JSON 视图与日志配置

本文说明 `JsonView` 的访问/修改规则，以及控制台日志的样式、颜色和自定义格式配置。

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

- 根对象必须是 `dict`、`list` 或已有 `JsonView`；嵌套 `dict`/`list` 返回视图，字符串、数字、布尔值和 `None` 保留原类型。
- 字典迭代返回键，列表迭代返回元素（容器元素包装为视图）。支持 `len`、`in`、值相等比较、列表下标与切片。
- 支持字段新增/修改/删除、列表 `append` 和切片赋值；直接赋入的 `JsonView` 会自动解包。
- 输入数据采用普通 JSON `dict`/`list`/标量结构，不会递归遍历任意对象图自动转换内部包装对象。
- 字段名严格匹配，不自动转换大小写或驼峰/下划线；缺失属性抛 `AttributeError`，缺失字典键抛 `KeyError`，越界抛 `IndexError`。
- 字典支持 `get(key, default)`、`keys()`、`items()`、`values()`；存在的 `null` 返回 `None`，缺省值原样返回。
- 方法名及下划线开头的字段使用下标访问，如 `body["items"]`、`body["to_raw"]`、`body["_data"]`；含连字符等特殊字符的键同样使用下标。
- `to_raw()` 返回原数据引用。浅复制 `copy.copy` 复制外层容器、共享内层对象；深复制 `copy.deepcopy` 复制完整数据并遵守 `memo` 语义。
- 视图可变且不可哈希，不能直接作为 `memoize` 的参数键；可以作为返回值，缓存按深拷贝隔离。
- 不提供自定义 JSON 编解码、字段类型强转、schema 校验或隐式补值。

HTTP 接口保持原生语义：`response = request(...)`，按需调用 `JsonView(response.json())`。
发送请求或 JSON 序列化前显式使用 `body.to_raw()`，例如 `request("POST", url, json=body.to_raw())`。
非 JSON 响应直接使用 `Response.text` / `Response.content`，无需经过 `JsonView`。

## 日志颜色和样式

```bash
xatrun demo/test_support.py -v --log-level DEBUG --log-style simple --color always
xatrun demo -v --color never
```

`--log-style` 支持 `standard`（默认）和 `simple`；`--color` 支持 `auto`（默认）、`always`、`never`。
参数控制 xat 日志的控制台样式与着色。

| 模式 | 行为 |
| --- | --- |
| `auto` | 输出流是终端、未设置 `NO_COLOR` 环境变量且 `TERM` 不为 `dumb` 时启用颜色；重定向时输出纯文本 |
| `always` | 显式输出 ANSI 颜色，即使重定向或设置了 `NO_COLOR` |
| `never` | 始终不添加颜色，包括显式强调的消息 |

终端需支持 ANSI 色彩；不支持时可使用 `--color never`。框架不重绑 `stdout`，也不修改宿主终端设置。
默认颜色：DEBUG 青、INFO 绿、WARNING 黄、ERROR 红、CRITICAL 品红；级别文字始终保留。

Python 程序可以自定义格式和时间格式；`fmt` 使用标准 `logging` 的百分号字段，覆盖内置 `style`：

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

- 显式 `color` 可选 `red`、`green`、`yellow`、`blue`、`magenta`、`cyan`，日志级别不变，仍受输出颜色模式控制。
- 着色在 formatter 完成，不修改原消息或 `LogRecord` 内容，其他纯文本 handler 不会收到 ANSI 转义序列。
- 直接记录 `JsonView` 会先取原始数据并 `pprint`；作为 `%s` 参数时使用其对象表示。
- 保留真实调用位置、`extra`、异常堆栈和日志级别过滤。
- 导入 `xat` 不会自动配置控制台。CLI 显式配置日志并在导入测试前生效；重复调用 `configure_logging` 只替换自有 handler。
- 默认输出到 `stderr`，可通过 `stream` 指定输出流；不禁用其他 logger、不修改 root logger。
- 所有业务前缀共用项目 logger，日志级别统一控制。HTTP 请求/响应日志详见 [执行日志](EXECUTION_LOGGING.md)。
