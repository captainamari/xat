# 用例上下文、项目日志与方法缓存

本文介绍 `BaseCase` 与 `CaseContext`、项目级日志工具以及显式方法缓存 `memoize` 的用法与约定。
日志样式、颜色与 `JsonView` 规则见 [JSON 视图与日志配置](JSON_VIEW_AND_LOGGING.md)。

## 1. BaseCase 与上下文

```python
from xat import BaseCase

class OrderTests(BaseCase):
    name = "订单校验"
    desc = "测试订单业务规则"

    def setup(self, context):
        context["base_url"] = context.get_global("TEST_BASE_URL", "http://127.0.0.1:8080")
        self.log.info("准备订单测试")

    def test_create(self):
        """正常订单可创建。"""
        self.assertTrue(self.context["base_url"])
```

- `context` 是 `CaseContext`，继承自 `dict`，支持标准字典下标、`get`、`update` 等操作。
- `get_global(name, default=None)` 按环境变量 → 当前字典 → 默认值的顺序读取。空字符串环境变量仍优先；环境变量按原字符串返回，不隐式转换为数字或布尔值。
- `name`、`desc` 是可选类属性。用例描述优先使用测试方法 docstring，其次 `desc`，再其次 `name`；不会更改测试方法 ID。
- `class_id()` 返回模块与类的限定名称；`self.id()` 包含具体方法名。
- `self.log` 的前缀为 `case`，准备、测试和清理阶段均可用；在 `xatrun` 执行上下文内自动附带完整方法 ID 和 `run_id`。直接通过原生 unittest 运行时无 `run_id`。
- `is_case_class(obj)` 识别 `BaseCase` 子类（含间接继承），排除 `BaseCase` 自身及其实例。

程序化构造用例时可注入初始上下文：

```python
case = OrderTests("test_create", context={"tenant": "demo", "options": {"enabled": True}})
```

注入映射会深拷贝到当前实例，嵌套列表/字典不会跨用例共享。
连接、文件和 Session 等运行时资源应在 `setup` 中创建并用 `addCleanup` 管理，不要放入注入映射。
CLI 不要求额外配置文件格式，测试可直接从环境变量或上下文读取配置。

生命周期基于标准 unittest：`setup` 成功后运行测试方法及 `teardown`；`setup` 失败时仍会执行已登记的 `addCleanup`。
清理按倒序执行，一项清理失败不阻止其他 cleanup，主断言与清理错误都会保留。

## 2. 日志

```python
from xat import configure_logging, get_logger, logger

configure_logging("INFO")  # 普通 Python 程序按需显式配置；xatrun 已自动调用
log = get_logger("orders")
log.info("订单 %s 创建成功", "A-1")
log.debug({"request": {"qty": 2}, "response": {"status": "created"}})
logger.warning("业务测试环境尚未准备完成")
```

支持 `debug`/`info`/`warning`/`error`/`critical`/`exception`、标准 `%s` 参数和 `extra` 字段。
直接传入 `JsonView` 时先取原始数据；传入 `dict`/`list`/`tuple` 时以 Python `pprint` 格式展示，保留中文与 Python 对象结构。
标准输出包含业务前缀、时间、实际调用文件和行号、进程 ID、级别；`exception` 保留 traceback。

```bash
xatrun demo -v --log-level DEBUG
```

`--log-level` 控制业务与 HTTP 日志级别（默认 `INFO`）；用例执行边界、阶段和异常详情始终打印。
日志输出到 `stderr`，重复调用 `configure_logging` 只替换自有 handler，不会重复打印，也不会关闭传入的 `stream`。
自定义输出可调用 `configure_logging("DEBUG", stream=...)`，或按标准 `logging` 为 `logging.getLogger("xat")` 添加 handler。

导入 `xat` 仅注册 `NullHandler`，不修改 root logger，也不禁用已有 logger。
`configure_logging` 只设置 `xat` logger 的级别、自有控制台 handler 和传播行为（`propagate=False`），不影响第三方日志配置。
所有 `get_logger` 前缀共用项目级 logger，日志级别统一控制。
通过 `xat` 发送的 HTTP 请求默认记录请求参数和已缓存响应体，支持 `full`/`summary`/`off` 模式和脱敏配置，详见 [执行日志](EXECUTION_LOGGING.md)。

## 3. memoize

`memoize` 是方法缓存的显式装饰器，支持 `@memoize`、`@memoize()` 和 `@memoize(maxsize=128)`：

```python
from xat import memoize

@memoize(maxsize=128)
def request_template(sku, quantity=1):
    return {"sku": sku, "qty": quantity, "metadata": {}}

first = request_template("A-1")
first["qty"] = 5
second = request_template(sku="A-1", quantity=1)
assert second["qty"] == 1
assert request_template.cache_info().hits == 1
request_template.cache_clear()
```

- 完整调用参数决定缓存键：按函数签名归一化，位置/关键字调用和显式/省略默认值可命中同一项，关键字顺序不影响命中。
- 普通参数必须可哈希；`dict`/`list` 等不可哈希参数会抛出 `TypeError`。顶层参数采用 `lru_cache` 的 `typed=True` 语义；容器内部元素按 Python 哈希及相等规则比较。
- 返回值在存入和每次返回时均执行 `deepcopy`，适合可复制的模板、字典、列表等数据；不可 `deepcopy` 的返回值直接报错。
- 抛出的异常不缓存；失败后下一次调用会重新执行，装饰器不自动重试。
- 默认最多缓存 128 项，采用 LRU 淘汰。`maxsize=0` 表示禁用缓存；`cache_info()` 查看命中统计，`cache_clear()` 清空并重置统计。
- 缓存作用域为当前进程内的被装饰函数；每次 CLI 运行相互独立，不提供持久化、TTL 或自动过期。
- 实例方法按首参数 `self` 的对象身份区分，类方法按首参数 `cls` 的身份区分，即使实例比较相等也不共享缓存。容量上限与 `cache_clear()` 对全部实例共同生效。
- 实例在对应缓存项淘汰或清空前会被缓存引用；同一实例的内部状态变化不会自动使缓存失效，需要将变化量作为参数传入或显式清空缓存。
- 类方法/静态方法需将 `@classmethod` 或 `@staticmethod` 放在外层、`@memoize` 放在内层。
- 仅支持同步非生成器函数，拒绝 coroutine、generator 和 async generator。继承 `lru_cache` 的线程安全存储行为，并发首次未命中时可能重复计算。

不要给创建订单等具有副作用的操作添加缓存；`request()` 不会自动缓存。
示例中的缓存仅用于稳定请求模板，修改模板副本后仍会实际发送 HTTP 请求。
