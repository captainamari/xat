# 结构化执行结果与可选 HTTP 客户端

框架记录用例的执行事实，业务通过断言判定预期。`request()` 返回原生 `requests.Response`，HTTP 4xx/5xx 不自动抛异常，网络异常原样抛出。并发调度规则见 [xatrun 使用说明](RUNNER.md)。

## 1. Python 运行入口

```python
from xat import CaseRunState, RunRequest, run

result = run(RunRequest(paths=["demo"], concurrent=4, parallel_scope="case",
                        http_log="summary", json_report="result.json"))
print(result.exit_code, result.complete)
for case in result.cases:
    print(case.case_id, case.state.name if case.state is not None else case.execution)
    for issue in case.issues:
        print(issue.message, issue.traceback)
print("成功", len(result.successful_cases), "失败", len(result.failed_cases))
```

`RunRequest` 支持以下参数：`paths`、`concurrent`、`parallel_scope`、`case_timeout`、`pattern`、`verbose`、`log_level`、`log_style`、`color`、`http_log`、`redact_http`、`json_report`、`junit_xml`、`keyword`、`tags`。
`parallel_scope` 默认 `"case"`，也可指定 `"file"`；`case_timeout` 默认 300 秒。`run()` 返回 `RunResult`，不调用 `sys.exit`。
串行和并发均使用独立 worker 进程；`stream=` 接收运行输出、汇总以及 worker 的 stdout/stderr（串行实时转发，并发按任务完成后成块输出）。

终端展示与 JSON 报告职责分离：成功/失败汇总表仅展示结果与定位，不重复 `issues.message` 或 `traceback`，表内短运行 ID 用于区分本次各方法；JSON 报告（`schema_version=2`）保留完整 ID、错误详情、计数、`meta` 元数据以及失败用例的脱敏 `http_exchanges` 摘要。

## 2. 五种用例结果

用例执行状态使用 `CaseRunState`（`IntEnum`）定义：

| 枚举 | 值 | 含义 |
| --- | ---: | --- |
| `SUCCESS` | 0 | 执行通过 |
| `ASSERT_ERROR` | 1 | 断言失败 |
| `SCRIPT_ERROR` | 2 | 脚本异常 |
| `SYSTEM_ERROR` | 3 | 框架/worker 执行异常 |
| `TIMEOUT_ERROR` | 4 | 方法超过 `case_timeout` 执行时限 |

判断成功时不要写 `if case.state`：`SUCCESS` 的整数值为 0，应使用 `case.state == CaseRunState.SUCCESS`。

`CaseResult` 包含 `case_id`、`state`、`source_file`、`duration`、`issues`、`case_run_id`、`execution`、`meta`（来自 `@case_meta`）和 `http_exchanges`（失败用例自动记录脱敏 HTTP 摘要，成功用例为空列表）。
`execution` 是执行备注：正常完成为 `completed`（含执行完成后得到失败结果的情况）；`skip` / `expectedFailure` 分别为 `skipped` / `expected_failure` 且 `state=null`、不计成功；中断为 `interrupted` 且 `state=SYSTEM_ERROR`；执行超时为 `timed_out` 且 `state=TIMEOUT_ERROR`、`complete=false`。`unexpectedSuccess` 归类为 `ASSERT_ERROR`。

`ErrorInfo` 保存 `code`、`message`、`state`、`exception_type`、`traceback`、`target`、`scope`、`source_file`、`event`。`scope` 区分 `case`/`subtest`/`fixture`/`import`/`worker`/`run`；`event` 保留 unittest 回调事件及框架执行超时的 `error` 事件，用于诊断计数。主断言和清理错误均会保留，多错误主分类优先级为：`SYSTEM_ERROR` > `TIMEOUT_ERROR` > `SCRIPT_ERROR` > `ASSERT_ERROR`。

`RunResult` 保存 `files`、`cases`、`issues`、`run_id`、`counts`、`complete`、`duration` 和 `exit_code`。参数或路径错误无用例结果，作为运行级事件报告并退出 2；未收集到用例退出 3；中断退出 130。报告写入失败会影响退出码，但不会篡改已通过的方法结果。

`successful_cases` / `failed_cases` 返回方法级清单。`file_states` 提供文件汇总视图：只有文件内方法全部通过且加载/fixture 无错才为 `SUCCESS`；有失败时取最高优先级错误分类；无方法或含跳过备注且无失败时为 `None`。`counts.tests` 等于方法明细数量（不含导入错误占位）；`counts.collected` 包含发现的候选方法和导入错误占位。`failures`、`errors`、`skipped`、`expected_failures`、`unexpected_successes` 为 unittest 事件计数，`worker_errors` 为子进程异常任务数（方法超时计入 `errors`，不重复计入 `worker_errors`），不能直接相加作为失败方法数。

fixture 失败发生在方法执行之前时，只保留 fixture 事件，不制造成功方法。已知方法的 worker 崩溃会产生 `SYSTEM_ERROR` 方法结果且 `complete=false`；发现阶段崩溃则记录文件级诊断事件。

## 3. JSON 报告格式（`schema_version=2`）

```bash
xatrun demo -c 4 --json-report result.json --junit-xml result.xml
```

JSON 报告固定使用 `schema_version=2`，`state` 以枚举名称字符串（`SUCCESS`/`ASSERT_ERROR`/`SCRIPT_ERROR`/`SYSTEM_ERROR`/`TIMEOUT_ERROR`）或 `null` 表示。报告包含完整 `traceback`、`meta`（未声明时为 `{}`）以及失败用例的脱敏 `http_exchanges` 摘要（成功用例为空列表 `[]`）。写入采用临时文件原子替换，写入失败返回非零退出码，且禁止报告覆盖 `.py` 源码文件。

`RunResult.from_dict()` 严格校验 `schema_version=2` 的必填字段、枚举名称、耗时、方法身份与运行 ID 去重、事件计数、执行备注及退出码一致性（`meta` 与 `http_exchanges` 为可选字段）。父进程额外校验 worker 返回的文件与方法身份，防止损坏或错配报告误报成功。

## 4. 函数式 `request()` 与可选 `HttpClient`

直接使用 `request()` 返回原生 `requests.Response`：

```python
from xat import request

response = request("GET", "http://127.0.0.1:8080/health")
# response 是 requests.Response
```

需要统一请求预处理或响应包装时，使用可选的 `HttpClient`：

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

同时支持 `client.request(method, url, params=..., json=..., data=..., headers=..., timeout=..., **kwargs)`。
`HttpRequest.options` 传递额外 requests 参数（如 `files`/`auth`/`verify`/`cert`/`proxies`/`stream`/`hooks`），不可重复放入已有请求字段或 `session`。请求体、参数与编码交给 requests，不额外包装线上报文。`metadata` 仅在本地供扩展使用，不自动加入报文。

`HttpResponse` 提供 `status_code`、`headers`、`content`、`text`、`elapsed`、`url`、`encoding`、`json()`、`raise_for_status()`、`iter_content()`、`iter_lines()`、`close()` 和上下文管理。
`request` 属性指向本次 `HttpRequest`；原生 `PreparedRequest` 等信息通过 `native_response.request` 访问，其余 requests 特有能力通过 `native_response` 访问。`HttpResponse` 是独立包装视图，不是 `requests.Response` 的子类。

- 响应视图不自动解析 JSON，不自动转换 `JsonView`，不剥离业务 `code`/`data`；非 JSON 或空响应可直接读取 `content`/`text`，主动调用 `json()` 时保留 requests 解析异常。`encoding` 可按需显式设置。
- `bool(response)` 遵循 requests 的 HTTP 状态判断，不代表业务成功。
- `elapsed` 保留 requests 的响应头计时语义，不代表完整流下载时间。
- 默认 `timeout=10`、不跟随重定向、不自动重试，可按调用显式覆盖。`timeout` 遵循 requests 连接/读取超时语义，不是整个请求的绝对截止时间。
- 网络异常原样抛出，HTTP 4xx/5xx 原样返回；`raise_for_status()` 需显式调用。
- HTTP `timeout` 与 `case_timeout` 属于两层设置：前者限制单次网络调用，未捕获时归类为 `SCRIPT_ERROR`；后者由父进程监督方法总耗时，超限才归类为 `TIMEOUT_ERROR`。被业务正确捕获的预期网络异常判定为 `SUCCESS`。
- 默认 HTTP 日志仅基于已缓存响应体展示，不改变响应对象和 `json()` 行为，也不消费流式响应。详见 [执行日志](EXECUTION_LOGGING.md)。

## 5. 业务扩展与资源所有权

可继承 `HttpClient`，覆盖 `prepare_request(HttpRequest) -> HttpRequest` 和 `wrap_response(HttpResponse)`：
- `prepare_request` 可补充签名、认证或路由参数；
- `wrap_response` 可返回业务响应子类或附加元数据。
- 请求的 `headers`/`options`/`metadata` 顶层字典每次发送都会复制，避免跨调用污染；嵌套对象、请求体和文件句柄不做深拷贝，如需修改嵌套模板应由调用方自行复制。

完整扩展示例见 [demo/client_example.py](../demo/client_example.py)：`OrderClient` 增加业务 header 与 metadata，`OrderResponse` 提供 `body_view()`，负向场景收到 HTTP 400 仍按业务预期通过。

```bash
# 先启动 demo.server
python -m demo.client_example
```

资源生命周期约定：
- `HttpClient()` 创建并拥有内部 `Session`，`close()` 或 `with` 退出时自动关闭，可在同一客户端内复用连接和 Cookie。
- `HttpClient(session=外部会话)` 不关闭外部 `Session`，由调用者管理生命周期。
- `HttpClient(transport=外部传输对象)` 不关闭外部 `transport`，其需实现 `send(HttpRequest) -> HttpResponse`。
- 客户端关闭后禁止继续发送。自建客户端不要跨并发用例共享；进程隔离不会隔离共享的外部业务账号或数据记录。
- 流式响应在包装时不会提前读取，必须显式调用 `response.close()` 或使用 `with client.request(..., stream=True) as response` 回收；关闭客户端不能替代关闭未读完的流式响应。
- `wrap_response` 抛出异常时框架会尝试关闭响应并保留原始异常；请求构造或认证异常不会伪造为 HTTP 响应。
- `RequestsTransport` 是默认传输实现；如需自定义请求拦截或替换底层传输，可实现 `HttpTransport.send(HttpRequest) -> HttpResponse` 并传入 `HttpClient(transport=...)`。
