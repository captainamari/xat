# 0.5.0：结构化执行结果与可选 HTTP 客户端

本轮基于 main 的 0.4.0，完善运行请求、结果和 HTTP 扩展边界。现有 case 无需迁移。
原 `request()` 继续返回 `requests.Response`，网络异常仍是 requests 原生异常；
`xatrun` 的入口、默认串行、文件级并发、退出码、unittest 生命周期和清理规则保持不变。
不实现远程执行引擎、管理平台或 HTML/JUnit 报告。

## 1. Python 运行入口

```python
from xat import RunRequest, RunStatus, CaseStatus, run

result = run(RunRequest(paths=["demo"], concurrent=4, json_report="result.json"))
print(result.status, result.exit_code, result.complete)
for case in result.cases:
    print(case.case_id, case.status, case.duration)
    for issue in case.issues:
        print(issue.code, issue.message, issue.traceback)
```

先启动示例服务 `python -m demo.server`。普通业务用例仍使用 `BaseCase`、`test_*`、
`setup/teardown/addCleanup`；不需要自行构造 RunRequest。

`RunRequest` 接收单个路径或路径列表，支持 `concurrent/pattern/verbose/log_level/log_style/color/json_report/http_log`。
`run()` 返回 RunResult，不调用 sys.exit；CLI 最后才返回 `result.exit_code`。
无效路径或并发数会返回 `invalid_input`；错误的 API 对象类型会抛 TypeError。
运行期间显式配置 xat 日志，与 CLI 一致；`stream=` 可指定 unittest 和运行汇总的输出流，
不重定向业务 print 或 xat 日志。串行重复调用遵循 Python 已导入模块缓存；需全新模块状态时使用并发文件进程模式。

| RunStatus | 退出码 | 含义 |
| --- | --- | --- |
| passed | 0 | unittest 判定成功；允许 skip、expectedFailure |
| failed | 1 | 断言/异常/意外成功、worker 或运行器/报告写入错误 |
| invalid_input | 2 | 参数或输入路径错误 |
| no_tests | 3 | 未收集到测试 |
| interrupted | 130 | 用户中断 |

业务 HTTP 400/500 不等于用例失败；由断言决定。例如负向测试收到预期的 400，仍应通过。

## 2. 结果模型与计数

- `RunResult`：run_id、status、files、cases、issues、counts、complete、duration；exit_code 为派生值。
- `CaseResult`：case_id、case_run_id、source_file、status、duration、issues。
- `ErrorInfo`：code、message、status、exception_type、traceback、target、scope、source_file。
  它也记录 skip/expectedFailure 等非错误事件，不能用 `issues` 非空直接判定失败。
- 时长单位均为秒。运行 ID 和每次方法执行 ID 独立生成，不依赖模块全局 UUID。

CaseStatus 包含 passed、failed、error、skipped、expected_failure、unexpected_success、interrupted。
同一个方法可产生多条事件。例如断言失败又 cleanup 失败，最终方法状态为 error，两个事件都保留。
方法状态汇总优先级为 error > failed > unexpected_success > expected_failure > skipped > passed。
subTest 的事件 target 保留参数描述；只有跳过事件且没有成功回调的方法记为 skipped。
执行中被中断且未形成结果的方法记为 interrupted；已有失败不会被覆盖成通过。

`scope` 区分 case、subtest、fixture、import、worker、run。
当前不改写 unittest 生命周期，因此不猜测异常发生在 setup/test/teardown/cleanup 的哪个阶段；
具体位置以 traceback 为准。fixture 错误保留 unittest 提供的目标标识，不从文本猜测源码路径。

常用错误代码：assertion_failed、script_error、http_timeout、connection_error、request_error、
fixture_error、import_error、worker_error、runner_error、report_write_error、invalid_input、interrupted。
超时/网络异常仅在未被用例捕获时进入错误报告；`assertRaises` 验证预期异常仍然可以通过。
JSON 解析异常属于请求库异常分类时可记为 request_error，不等于网络传输一定失败。

`counts` 保留 0.4.0 原生计数：collected、tests、failures、errors、skipped、expected_failures、
unexpected_successes、worker_errors。其中 tests 是 unittest.testsRun，导入错误占位也可能计入；
cases 仅包含已开始执行的真实测试方法。类/模块 fixture 和导入异常记录在运行级 issues 中。

事件数不能相加作为方法总数；不能用 tests-failures-errors 推算通过数。
需要通过方法数时统计 `case.status == CaseStatus.PASSED`。
全部 skip 可以退出 0，但通过方法数仍为 0。setUpClass 失败时 tests 可能为 0，仍退出 1。

`complete` 表示结果统计是否完整，不表示通过。普通断言失败通常 complete=true；
worker 崩溃或中断为 false。没有完整报告的文件不补造其方法结果。
并发中断保留父进程已接收的结果，对未返回的文件记录 interrupted；不承诺回收外部业务资源。

## 3. JSON 报告

```bash
xatrun demo -c 4 -v --json-report result.json
```

默认仍输出原生文本，不写报告。指定路径后保存 `schema_version: 1` 的 UTF-8 JSON；
枚举在 JSON 中是语义字符串。报告包含 traceback，不自动收集 HTTP 请求体或响应体。
写入采用同目录临时文件加原子替换；父目录需预先存在。再次执行会替换同名报告。
禁止将 Python 源码作为报告目标；不让报告覆盖测试文件。

JSON 读回与校验：

```python
import json
from pathlib import Path
from xat import RunResult

result = RunResult.from_dict(json.loads(Path("result.json").read_text(encoding="utf-8")))
```

串行、并发使用同一模型。worker 报告会校验版本、字段、计数、事件、文件身份和退出码；
损坏或缺失报告记 worker_error，不能作为成功。schema 目前只接受 v1，不静默接受未来版本。

输入路径错误也会写 invalid_input 报告；argparse 尚未成功解析的命令语法错误仍退出 2，不能保证生成报告。
报告目标自身无效或存在源码冲突时不写文件。写入失败会明确提示，正常执行的用例结果仍保留在 Python 返回对象中；
原本成功的命令变为退出 1。中断/无效输入保持 130/2，写入错误追加到 issues。
进程遭到 SIGKILL、解释器崩溃或业务调用 os._exit 时，串行无法保证生成报告；并发父进程可记录 worker_error。

## 4. 保留原接口，按需启用 HttpClient

下面写法完全保持原有类型及语义：

```python
from xat import request
response = request("GET", "http://127.0.0.1:8080/health")
# response 是 requests.Response
```

可选的对象入口：

```python
from xat import HttpClient, HttpRequest

with HttpClient() as client:
    response = client.send(HttpRequest(
        method="GET", url="http://127.0.0.1:8080/health",
        headers={"X-Test-Client": "example"}, metadata={"step": "健康检查"},
    ))
    assert response.status_code == 200
    assert response.json()["ok"] is True
    print(response.metadata)
```

也支持 `client.request(method, url, params=..., json=..., data=..., headers=..., timeout=..., **kwargs)`。
`HttpRequest.options` 对应额外 requests 参数，如 files/auth/verify/cert/proxies/stream/hooks；
不得重复放入已有字段或 session。请求体、参数与编码仍交给 requests，不额外包装线上报文。
metadata 只在本地供扩展使用，不自动加入报文。

HttpResponse 提供 status_code、headers、content、text、elapsed、url、encoding、json()、
raise_for_status()、iter_content()、iter_lines()、close() 和上下文管理。
`request` 属性是本次 HttpRequest；本地的原生 PreparedRequest 等信息通过
`native_response.request` 访问，其他 requests 特有能力使用 native_response。
它不承诺是 requests.Response 的子类；只有使用新接口的调用者会得到包装对象。

响应视图不自动解析 JSON，不自动转换 JsonView，不剥离业务 code/data；非 JSON 或空响应可读取 content/text，
主动调用 json() 时保留 requests 的解析异常。encoding 可按需显式设置。
bool(response) 保留 requests 的 HTTP 状态判断，不代表业务成功。
elapsed 保留 requests 的响应头计时语义，不代表完整流下载时间。

默认 timeout=10、不跟随重定向、不增加自动重试；可显式覆盖。
timeout 沿用 requests 连接/读取超时语义，不是整个请求的绝对截止时间。
网络异常原样抛出，HTTP 4xx/5xx 原样返回；raise_for_status 仍需显式调用。
默认 HTTP 日志会为展示尝试解析已缓存响应体，但不改变响应对象和 json() 行为，也不消费流。详见 [执行日志](EXECUTION_LOGGING.md)。

## 5. 业务扩展与资源所有权

可继承 HttpClient，覆盖 `prepare_request(HttpRequest) -> HttpRequest` 和 `wrap_response(HttpResponse)`。
prepare_request 可补充签名、认证、路由参数；wrap_response 可返回业务响应子类或添加元数据。
请求 headers/options/metadata 的顶层映射每次复制，避免常见的跨调用修改；
嵌套对象、请求体、文件句柄不会深拷贝，业务若要修改嵌套模板，应自己复制。

完整示例是 [demo/client_example.py](../demo/client_example.py)：OrderClient 增加业务 header 和 metadata，
OrderResponse 显式提供 body_view()，负向场景收到 HTTP 400 仍判定通过。

```bash
# 先启动 demo.server
python -m demo.client_example
```

- `HttpClient()` 创建并拥有 Session，close/with 结束时关闭，显式客户端内部可以复用连接和 Cookie。
- `HttpClient(session=外部会话)` 不关闭外部 Session；调用者负责其生命周期。
- `HttpClient(transport=外部传输对象)` 不关闭外部 transport；它实现 send(HttpRequest) -> HttpResponse。
- client 关闭后禁止继续发送。自建客户端不要跨并发用例共享；文件级独立进程不会隔离业务账号等外部资源。
- 流式响应不会在包装时读取；必须用 response.close() 或 `with client.request(..., stream=True) as response` 回收。
  关闭客户端不能替代关闭尚未读取完的响应。
- wrap_response 抛异常时框架尝试关闭响应，保留原始异常；请求构造/认证等异常不转换成伪造 HTTP 响应。

`RequestsTransport` 是当前默认实现。HttpTransport 负责单次 HTTP 调用，远程运行 Python case 是另一条执行边界。
本轮没有实现引擎协议或远程执行开关。HttpRequest 含文件流、认证对象等本地值，不能直接当 JSON 任务协议使用；
未来接引擎需另定能力范围、序列化与异常映射，不能默默退回本地执行。

## 6. 验证记录

验证日期：2026-10-23；Linux / Python 3.12.14 / requests 2.34.2。
基线：main `2f471b32667658704de6a2a28576638a0e43305f`（已合并 PR #5）。

- 源码回归 101 项通过、无跳过：原有 80 项测试保持不变，新增 21 项结果/HTTP 专项测试。
- 构建 xat-0.5.0 wheel，独立虚拟环境安装；将 tests/demo 复制到仓库外、清除 PYTHONPATH，101 项再次通过、无跳过。
- 验证安装从 site-packages 导入，wheel 内 xat 源码与工作树一致，未打包 tests/demo。
- 原有 demo 10 个场景未改写 API：安装后的 xatrun 串行/并发 3 均通过，JSON 报告含 10 个方法结果，退出 0，订单清空。
- 错误总价服务下相同两种模式均检出失败、退出 1，报告状态一致，订单清空。
- 可选 HttpClient 业务扩展示例在正常/错误服务下均检出预期 HTTP 400；原生 unittest 和直接脚本入口通过。
- 结果专项覆盖主断言与清理错误共存、fixture/导入错误、subTest、skip/xfail/unexpectedSuccess、
  worker 崩溃和损坏报告、串并行中断报告、输入错误、报告写入失败和源码覆盖保护。
- HTTP 专项覆盖原接口原生类型、查询参数、表单/文件、默认重定向、超时与不重试、
  流式响应惰性读取/关闭、响应 hook 异常、Session 所有权、业务扩展和非 JSON/空响应/编码。
- Python 3.11 语法解析、文档相对链接及 git diff --check 通过。

没有运行远端 CI，仓库本轮没有新增 Actions workflow。Windows/macOS、Python 3.11 运行时、
真实公司接口与远程引擎未验证；语法检查不能代替运行时验收。未修改许可证。
