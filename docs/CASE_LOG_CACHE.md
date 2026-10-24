# 用例增强、项目日志与方法缓存

这些能力最初在 0.2.0 引入。本页示例已同步为 0.3.0 命名；底部保留 0.2.0 的历史验证记录。
当前命名迁移、日志样式和 JSON 视图见 [0.3.0 使用说明](NAMING_JSON_LOGGING.md)。

## 附件评审与采用范围

本轮重新读取了 case(1).py、log.py、decorator.py、callstack.py、mock.py、apicall(1).py，
将它们作为迭代后的参考实现分析，没有按旧文件名沿用之前的结论。

| 参考内容 | 评审结论 | xat 实现 |
| --- | --- | --- |
| case：name/desc、x_name、check_is_case | 与公司基础设施无关，适合统一用例描述和识别 | 保留这些能力；描述接入 unittest 详细输出，发现器复用 is_case_class |
| case：XCaseContext.get_global | 环境变量覆盖上下文适合本地及流水线 | 提供独立字典上下文、默认值和显式上下文注入 |
| case：延迟抛出异常、middleware、as_execute | 原实现 before 不在保护范围，after 失败还可能遮住原始断言；另建执行流程会与 unittest 重复 | 保持原生 TestCase.run，使用 tearDown/addCleanup，分别保留主失败与清理失败 |
| log：业务前缀、结构化对象、级别 | 通用；导入时 dictConfig 且 disable_existing_loggers=True 会干扰宿主日志 | LoggerAdapter + 显式配置，只管理 xat 自有控制台 handler |
| decorator：memoize、返回副本 | 通用；原默认空 cache_keys 会共用一个键，拼接字符串可能碰撞，且只接受关键字参数 | 使用完整参数归一化与 functools.lru_cache，限制大小，保存/返回时深拷贝 |
| apicall：请求日志与模板缓存 | 可供业务按需使用；内部执行代理、协议生成、响应信封不通用 | 保留直接 HTTP 和原生 Response；通过日志/装饰器供业务显式组合，HTTP 请求不自动缓存 |
| callstack | 依赖内部辅助服务、Redis 数据格式、报文头关联 ID、链路展示平台以及特定网卡实现 | 不纳入本轮内核 |
| mock | 依赖远程协议打包、mock 注册服务以及下游识别专用报文头 | 不纳入本轮内核 |

原 memoize 的局部 cache_keys 不继续提供：影响结果的参数应全部进入缓存键。
原 mock 还存在 append 返回 None 后覆盖列表、pop 修改原始状态的问题；这些代码不直接迁入 xat。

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

- `context` 是 CaseContext，继承 dict，已有下标、get、update 等写法不变。
- `get_global(name, default=None)` 每次按环境变量 → 当前字典 → 默认值读取。空环境变量仍优先；环境变量是字符串，不隐式转成数字或布尔值。
- `name`、`desc` 是可选类属性。`-v` 描述优先使用测试方法 docstring，其次 desc，再其次 name；不会更改测试方法 ID。
- `class_id()` 返回模块与类的限定名称；`self.id()` 还包含具体方法名。
- `self.log` 的前缀是 `case`，准备、测试和清理阶段都可用；在 xatrun 执行上下文内自动附带完整方法 ID 和 run_id。原生 unittest 下没有 xatrun 运行 ID，不伪造关联字段。
- `is_case_class(obj)` 只识别 BaseCase 的子类，允许间接继承，排除基类自身和实例。

程序化构造用例时可注入上下文：

```python
case = OrderTests("test_create", context={"tenant": "demo", "options": {"enabled": True}})
```

注入映射深拷贝到当前实例，嵌套列表/字典也不会跨用例共享。
连接、文件和 Session 等运行时资源在 setup 中创建并用 addCleanup 管理，不放进注入映射。
CLI 没有新增配置文件格式或 context 注入参数，仍可直接从环境读取配置。

生命周期仍为 unittest：setup 成功后运行测试及 teardown；setup 失败仍执行已登记的 cleanup。
清理按倒序执行，一项清理失败不阻止其他 cleanup，主断言与清理错误都保留。
继续使用 test_* 编写用例，不提供独立 run(context)/as_execute/middleware 执行器。

## 2. 日志

```python
from xat import configure_logging, get_logger, logger

configure_logging("INFO")  # 普通 Python 程序显式配置；xatrun 已自动调用
log = get_logger("orders")
log.info("订单 %s 创建成功", "A-1")
log.debug({"request": {"qty": 2}, "response": {"status": "created"}})
logger.warning("业务测试环境尚未准备完成")
```

支持 debug/info/warning/error/critical/exception、标准 `%s` 参数和 extra 字段。
直接传 JsonView 时先取原数据；传 dict/list/tuple 时，用 Python pprint 格式展示，保留中文与 Python 对象结构，不承诺 JSON 格式。
输出包含业务前缀、时间、实际调用文件和行号、进程 ID、级别。exception 保留 traceback。

```bash
xatrun demo -v --log-level DEBUG
```

`--log-level` 控制业务日志；默认 INFO；执行边界、阶段和异常详情始终打印。`-v` 保留兼容，当前默认已显示场景说明。
日志写到 stderr，重复调用 configure_logging 替换自有 handler，不重复打印；不关闭传入的 stream。
自定义输出可调用 `configure_logging("DEBUG", stream=...)`，或按标准 logging 为 `logging.getLogger("xat")` 添加 handler。

导入 xat 只注册 NullHandler，不设置 root logger、不禁用已有 logger。
configure_logging 只设置 xat 的级别、自己的控制台 handler 和传播行为（propagate=False）；第三方日志保持原有配置。
所有 get_logger 前缀共用项目级 logger，setLevel 调整的是项目日志级别。
0.5.0 中，xat HTTP 请求默认记录显式请求参数和已缓存响应体，支持 full/summary/off。日志不包含文件/流内容，不会提前消费流；业务补充信息仍可显式记录。详见 [执行日志](EXECUTION_LOGGING.md)。

## 3. memoize

`memoize` 是方法缓存的统一入口。
支持 `@memoize`、`@memoize()` 和 `@memoize(maxsize=128)`。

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

- 完整调用参数决定缓存键。按函数签名归一化，位置/关键字调用和显式/省略默认值可命中同一项；关键字顺序不影响命中。
- 普通参数必须可哈希；dict/list 等参数明确报 TypeError，不转成字符串或静默绕过缓存。顶层参数使用 lru_cache 的 typed=True 语义；容器内部元素仍按 Python 的哈希及相等规则比较。
- 结果在存入和每次返回时均 deepcopy，适合可复制的模板、字典、列表等数据。返回值不能 deepcopy 时直接报错，不静默改变语义。
- 抛出的异常不缓存。失败后下一次显式调用会再次执行；装饰器不自行重试。
- 默认最多 128 项，采用 LRU 淘汰。maxsize=0 表示不保存缓存；cache_info 查看命中/未命中和大小，cache_clear 清空并重置统计。
- 缓存属于被装饰的函数、存在于当前进程；各次 CLI 运行独立，没有持久化、TTL 或自动过期。
- 实例方法按首参数 self 的对象身份区分；类方法按首参数 cls 的身份区分，即使实例比较相等也不串缓存。每个被装饰方法的容量和 cache_clear 对全部实例共同生效。
- 实例在对应缓存项淘汰或清空前会被缓存引用。相同实例的内部状态变化不会自动使缓存失效；需要把变化量作为参数，或显式清空缓存。
- 类方法/静态方法使用 `@classmethod` 或 `@staticmethod` 在外、`@memoize` 在内的装饰顺序。
- 仅支持同步非生成器函数；拒绝 coroutine/generator/async generator。继承 lru_cache 的线程安全存储行为，并发首次未命中可能重复计算，不提供单次执行保证。

不要给创建订单等有副作用的操作加缓存；本轮 request 不加装饰器。
演示中的缓存只保存稳定请求模板，修改模板副本后仍会实际发送 HTTP 请求。

## 4. callstack / mock 的接入边界

附件的 callstack 是服务间调用链关联与远程存储，不是 Python 异常堆栈。
异常堆栈已经可由 unittest 与 log.exception 输出；仅凭通用 HTTP 客户端无法获取下游各微服务的内部调用链。
需要接入公司追踪平台时，由业务工具处理 trace header、查询和展示，并在用例中调用。

附件的 mock 用于控制被测后端的下游响应，要求服务端或测试网关识别 mock 标识。
Python 的 unittest.mock 只能替换本地进程对象，不能等价替代这套远程能力。
有公司 mock 管理 API 的团队，可以在 setup 注册规则后立即 addCleanup 注册撤销操作。
本轮不增加空的 CallStackManager/MockManager、适配器注册中心或专用配置目录。

## 验证记录

以下为 0.2.0 交付时的记录；0.3.0 验证结果见 [本轮说明](NAMING_JSON_LOGGING.md#验证记录)。

环境：Linux / Python 3.12.14 / requests 2.34.2 / urllib3 2.8.0。

- 48 项回归通过、无跳过：继承 initial 的 29 项，新增 5 项用例支持、5 项日志、9 项缓存验证。
- 日志验证包含宿主 logger 保持不变、重复配置不重复输出、中文结构化值、exception traceback、真实调用行号、extra/extra=None，以及 CLI 级别控制。
- 缓存验证包含完整参数/默认值归一化、类型及字符串边界、返回值与源对象隔离、异常不缓存、LRU 淘汰、手动清空、不同实例隔离、类方法/静态方法、非法调用及异步函数拒绝。
- 构建 xat-0.2.0 wheel，安装到独立虚拟环境，将 tests/demo 复制到仓库外并清除 PYTHONPATH 后，完整 48 项再次通过。
- 确认导入来自 site-packages，wheel 内全部 xat Python 文件与提交源码一致；wheel 不包含 demo/tests。

| 独立 wheel 安装后的业务验证 | 结果 |
| --- | --- |
| `xat run demo -v` | 10 个场景通过，退出 0，订单为空 |
| `xat run demo/test_support.py -v --log-level DEBUG` | 新场景通过；DEBUG 请求日志、业务日志和调用位置可见，订单为空 |
| `python -m xat run demo/test.py -v` | 1 个场景通过，退出 0 |
| `python -m unittest discover -s demo -t . -v` | 10 个场景通过，退出 0，订单为空 |
| `python demo/test.py` | 1 个场景通过，退出 0 |
| 错误总价服务下完整目录与新场景单文件执行 | 均检出断言失败、退出 1；新场景清理日志可见，订单为空 |

文档相对链接及 git diff 空白检查通过；包内没有公司内部服务地址或 xautotestcli 依赖。
未运行远端 CI，未验证 Windows/macOS 或其他 Python/依赖版本。本轮未接入真实公司服务。

当前命令与并发行为见 [0.4.0 运行器说明](RUNNER.md)。上面的历史验证记录保留原版本结果。
