# 结构化执行结果与可选 HTTP 客户端（0.6.0）

框架记录用例的执行事实，业务负责断言预期。原 request() 继续返回 requests.Response，HTTP 4xx/5xx 不自动抛异常，网络异常原样抛出。并发调度见 [运行器](RUNNER.md)。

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

RunRequest 支持 paths/concurrent/parallel_scope/case_timeout/pattern/verbose/log_level/log_style/color/http_log/redact_http/json_report/junit_xml/keyword/tags。parallel_scope 默认 case，file 为兼容模式。run() 返回结果，不调用 sys.exit。case_timeout 默认为 300 秒。串行和并发均使用独立 worker；stream= 接收运行结果、汇总以及 worker 的 stdout/stderr，串行实时转发、并发按任务完成后输出。

终端展示与 JSON 分离：成功/失败表不再重复 issues.message 或 traceback，表内短运行 ID 可区分本次各方法；JSON v2 继续保留完整 ID、错误和计数，0.7.0 起向后兼容新增可选 `meta` 与失败时的脱敏 `http_exchanges`。详细失败日志在对应执行阶段打印。

## 2. 五种用例结果

直接采用附件 caserun.py 的 CaseRunState（IntEnum）：

| 枚举 | 值 | 含义 |
| --- | ---: | --- |
| SUCCESS | 0 | 执行通过 |
| ASSERT_ERROR | 1 | 断言失败 |
| SCRIPT_ERROR | 2 | 脚本异常 |
| SYSTEM_ERROR | 3 | 框架/worker 执行异常 |
| TIMEOUT_ERROR | 4 | 方法超过 case_timeout 执行时限 |

判断 SUCCESS 时不要写 `if case.state`：SUCCESS 的整数值为 0，应使用 `case.state == CaseRunState.SUCCESS`。

CaseResult 包含 case_id、state、source_file、duration、issues、case_run_id、execution，以及 0.7.0 新增的 `meta`（来自 `@case_meta`）与 `http_exchanges`（失败用例自动记录脱敏 HTTP 摘要，成功用例为空列表）。execution 是执行备注：正常完成为 completed；skip/expectedFailure 分别为 skipped/expected_failure 且 state=null，不计成功；中断为 interrupted 且 state=SYSTEM_ERROR；执行超时为 timed_out 且 state=TIMEOUT_ERROR、complete=false。unexpectedSuccess 是 ASSERT_ERROR。正常完成包含执行完成后得到失败结果的情况。

ErrorInfo 保存 code、message、state、exception_type、traceback、target、scope、source_file、event。scope 区分 case/subtest/fixture/import/worker/run；event 保留 unittest 回调事件及框架执行超时的 error 事件，用于诊断计数。主断言和清理错误都会保留；多错误的主分类优先级为 SYSTEM_ERROR > TIMEOUT_ERROR > SCRIPT_ERROR > ASSERT_ERROR。

RunResult 保存 files、cases、issues、run_id、counts、complete、duration 和 exit_code，不再定义 RunStatus。参数/路径错误没有 case，作为运行事件报告并退出 2。未收集到用例退出 3；中断退出 130。报告写入失败会影响命令退出，不会篡改已经通过的方法结果。

`successful_cases` / `failed_cases` 是方法明细清单。`file_states` 是文件汇总视图：只有文件内方法全部通过且加载/fixture 无错才为 SUCCESS；有失败时采用对应分类，无方法或只有/含跳过备注时为 null，不记文件成功。counts.tests 等于方法明细数量；导入失败不计作测试方法。counts.collected 包含发现的候选方法和导入错误占位，用于兼容空发现与 fixture 阻塞的退出语义。failures/errors/skipped/expected_failures/unexpected_successes 是 unittest 事件计数，worker_errors 是子进程异常任务数（方法超时计入 errors，不再重复记 worker_errors），都不能直接相加当成失败方法数。

fixture 失败发生在方法执行之前时，只保留 fixture 事件，不制造成功方法。已知方法的 worker 崩溃则有 SYSTEM_ERROR 方法结果，complete=false；尚在发现阶段则只有文件诊断。

## 3. JSON v2 与迁移

```bash
xatrun demo -c 4 --json-report result.json --junit-xml result.xml
```

schema_version=2；state 在 JSON 中是 SUCCESS/ASSERT_ERROR/SCRIPT_ERROR/SYSTEM_ERROR/TIMEOUT_ERROR 名称或 null，保持易读。JSON 包含 traceback、`meta`（未声明时为 `{}`）以及失败用例的脱敏 `http_exchanges` 摘要（成功用例为空 `[]`）。临时文件原子替换，写入失败返回非零退出码，不允许报告覆盖 Python 源码。

0.5.0 → 0.6.0 需要更新报告消费者：

| 旧接口 | 新接口 |
| --- | --- |
| CaseStatus / case.status | CaseRunState / case.state；特殊执行备注看 execution |
| RunStatus / result.status | result.exit_code、complete、issues；通过清单看 successful_cases |
| schema_version=1 | schema_version=2，只接受新版本，不静默猜测旧字段 |
| -c N 文件调度 | 默认方法调度；需要原行为加 --parallel-scope file |

from_dict 严格检查字段、枚举名、耗时、方法身份去重、事件计数、执行备注及退出信息，同时向后兼容不含 `meta`/`http_exchanges` 的 0.6.0 JSON v2 报告。父进程额外检查 worker 的文件/方法身份是否与提交任务一致，防止缺失、损坏或错配报告误报成功。普通业务 case、HTTP 参数/返回值和原生 unittest 入口不变。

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
HTTP timeout 与 case_timeout 是两层设置：前者限制 requests 连接/读取，未处理时记 SCRIPT_ERROR；后者由父进程限制方法执行，超限才记 TIMEOUT_ERROR。预期的网络异常若被业务正确捕获则 SUCCESS。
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
- client 关闭后禁止继续发送。自建客户端不要跨并发用例共享；方法/文件独立进程不会隔离业务账号等外部资源。
- 流式响应不会在包装时读取；必须用 response.close() 或 `with client.request(..., stream=True) as response` 回收。
  关闭客户端不能替代关闭尚未读取完的响应。
- wrap_response 抛异常时框架尝试关闭响应，保留原始异常；请求构造/认证等异常不转换成伪造 HTTP 响应。

`RequestsTransport` 是当前默认实现。HttpTransport 负责单次 HTTP 调用，远程运行 Python case 是另一条执行边界。
本轮没有实现引擎协议或远程执行开关。HttpRequest 含文件流、认证对象等本地值，不能直接当 JSON 任务协议使用；
未来接引擎需另定能力范围、序列化与异常映射，不能默默退回本地执行。
