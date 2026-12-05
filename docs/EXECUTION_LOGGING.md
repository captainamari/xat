# 执行日志与终端汇总

## 默认输出

单条用例日志还原完整执行过程；批次汇总表集中呈现哪些方法成功、哪些失败。

标准前缀为 `[来源] 时间 [文件:行号] [进程ID] [级别] 内容`。`xat` 表示框架事件，`case` 表示 `self.log`，`http` 表示请求/响应；自定义 `get_logger` 前缀同样受支持。时间沿用执行环境本地时区。开始/结束边界包含完整 `case_run_id`，HTTP 日志附带 `http_id`；`self.log` 在 `xatrun` 方法上下文内自动附带 `case` 和 `run_id`。

- `[CASE START]`：完整方法名、相对文件路径、完整 `run_id`、执行时限和场景说明（存在时默认展示）。
- `[SETUP]` / `[TEST]` / `[TEARDOWN]` / `[CLEANUP]`：按真实调用输出开始和完成/异常退出。`setup` 失败不输出未执行的 `TEST`/`TEARDOWN`；每个已登记 cleanup 各有边界，无 cleanup 则不打印。阶段完成不代表整条用例成功。
- `[REQUEST BEGIN/END]`：method、URL、params、显式 headers、body、`http_id`、`case`/`run_id`。
- `[RESPONSE BEGIN/END]`：HTTP 状态、响应 URL、headers、body、耗时及关联 ID。传输异常用 `[RESPONSE ERROR]`；HTTP 400/403 等状态本身不决定用例失败。
- 业务日志由业务主动记录步骤、前置条件和关键变量；框架不自动解释业务响应或打印每条成功断言。
- 断言和脚本异常在所属阶段打印类型、原始消息和完整 traceback；`subTest` 和 `cleanup` 的后续错误同样保留，不会在 suite 收尾重复打印堆栈。
- `[CASE END]`：结果状态名称（跳过等显示执行备注）、完整方法名、耗时和对应 `run_id`。`case` 模式由父进程核对 worker 报告与执行时限后输出一次，避免类清理超时前提前输出成功；`file` 模式正常方法在 `stopTest` 输出，超限方法交父进程确认。

批次结束由父进程输出一次 `[运行汇总]`：

1. 调度粒度、并发数、方法时限、方法结果数/成功数/失败数/备注数、总耗时、`exit_code`、`complete`。
2. 成功表：编号、类/方法名 + 相对路径、耗时、短运行 ID。
3. 失败表：编号、类/方法名 + 相对路径、失败类型、耗时、短运行 ID。
4. 有记录时展示执行备注、运行级事件索引；末尾另列文件汇总（文件数不计入方法数）。

表内不展示上下文、原因摘要或重复堆栈。运行 ID 默认显示 8 位前缀，冲突时自动延长；完整 ID 保留在执行边界及 JSON 报告中。表格按文件/方法稳定排序；中文按显示宽度对齐，长方法名和路径自动换行不截断；终端过窄时自动切换为逐条字段展示。重定向或无法检测终端宽度时默认按 120 列渲染。

导入和类/模块 fixture 错误在无方法上下文时输出运行级详情，不制造成功方法；事件索引保留类型、范围、代码及定位，原始异常在前文查看。父进程可接管的超时或已知方法 worker 崩溃会补充结束结果；存在有效进度快照时保留原 `run_id`。缺失结果不计成功，并通过 `complete=false` 提示结果不完整。

串行模式实时转发 worker 输出，每条任务结束后再启动下一条；并发模式按完成顺序成块输出（`case` 模式每方法一块，`file` 模式每文件一块）。结果表排序不依赖完成顺序。

## 控制输出

```bash
# 默认：完整 HTTP 日志，标准时间/调用位置前缀
xatrun demo/test_support.py -v

# 更紧凑的前缀、纯文本
xatrun demo/test_support.py -v --log-style simple --color never

# 只输出 HTTP 方法/URL/状态/耗时和关联 ID，不打印 headers/body
xatrun demo -c 3 --http-log summary

# 开启控制台 HTTP 凭证脱敏
xatrun demo -c 3 --redact-http

# 关闭 HTTP 诊断日志，仍保留 case 边界和最终分类清单
xatrun demo --http-log off
```

`full` 和 `summary` 的正常 HTTP 日志使用 `INFO`，异常使用 `ERROR`，受 `--log-level` 过滤；case 边界、阶段、异常详情和结果汇总不受日志级别过滤。Python 入口支持 `RunRequest(..., http_log="summary", redact_http=True)`；直接作为库调用 HTTP 时可显式配置：

```python
from xat import configure_logging, configure_http_logging, configure_http_redactor, default_redactor, request

configure_logging("INFO", style="simple", color="never")
configure_http_logging("full")
configure_http_redactor(default_redactor)
response = request("GET", "http://127.0.0.1:8080/health")
```

导入 `xat` 不会添加控制台 handler 或修改 root logger。普通 Python 程序需显式配置 handler 才会展示 `INFO` 日志。HTTP 日志配置为进程级；每次 `run()` 根据 `RunRequest` 重新配置并传递给 worker。

## 行为边界

- 覆盖 `xat.request()` 和默认 `RequestsTransport` 的 `HttpClient`；不拦截直接调用 `requests`、第三方 SDK 或自定义 `HttpTransport`。
- 请求块展示传入 `xat` 的显式参数，不是网络抓包：`Session` 自动补充的 cookie/header、`auth` 签名、重定向中间跳转不会逐条展开。响应 URL 为实际返回的 URL。
- 普通 JSON 自动缩进展开，文本直接展示。文件、迭代器、自定义对象只显示类型占位，不遍历或读取；无法按文本解码的字节显示长度。
- `stream=True` 仅展示响应状态/headers 和未读取提示，不读取 `content`、不关闭响应。流由业务消费和关闭。请求耗时仅统计请求调用本身，不含后续流下载或日志格式化耗时。
- 非流式请求使用 requests 已缓存的 `content`，仅为日志展示尝试解析 JSON；不改变原生 `Response`、返回值、异常、重试、超时和业务判定。日志格式化或 handler 异常不会影响 HTTP 调用结果。
- 控制台日志默认不脱敏，可通过 `--redact-http` 或 `configure_http_redactor` 对常见敏感字段（如 `Authorization`、`Cookie`、`token`、`password`、`secret` 等）、URL 查询参数/凭据以及错误消息中的 URL 脱敏，也可使用 `--http-log summary` / `off` 控制输出粒度；业务自行打印的内容和自定义断言文本仍需业务侧注意脱敏。
- case 关联使用当前执行上下文；模块导入和类 fixture 等无具体方法上下文时显示 `<outside-case>`。业务自行创建的子线程不自动继承 case 关联。
- JSON 报告在用例通过时保持 `http_exchanges` 为空列表，用例失败时自动附带脱敏后的 HTTP 诊断摘要。执行边界中的完整 ID 和最终清单中的短 ID 对应 `CaseResult.case_run_id`，而不是整个 `RunResult.run_id`。

## 完整单用例输出示例

以下为执行 `xatrun demo/test_support.py -v --color never` 的典型输出示例（先启动 `python -m demo.server`；时间、ID、端口和耗时每次运行都会变化，仓库路径已简写为 `<repo>`）：

```text
=== <repo>/demo/test_support.py :: demo.test_support.CaseToolsTests.test_cached_template_and_http_request ===
[xat] 2026-10-24 17:13:44,521 [_console.py:44] [15] [INFO] [CASE START] ---------- 开始运行测试用例 ----------
用例：demo.test_support.CaseToolsTests.test_cached_template_and_http_request
文件：demo/test_support.py
run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
执行时限：300s
场景：缓存模板副本，发送业务请求并清理资源
[xat] 2026-10-24 17:13:44,521 [_result.py:137] [15] [INFO] [SETUP] 开始 | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[case] 2026-10-24 17:13:44,521 [test_support.py:19] [15] [INFO] 准备订单模板场景 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[xat] 2026-10-24 17:13:44,521 [_result.py:140] [15] [INFO] [SETUP] 完成 | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[xat] 2026-10-24 17:13:44,521 [_result.py:137] [15] [INFO] [TEST] 开始 | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[http] 2026-10-24 17:13:44,522 [_http_log.py:46] [15] [INFO] [REQUEST BEGIN] POST http://127.0.0.1:8080/orders | http_id=85c55d222d5c | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
{
  "method": "POST",
  "url": "http://127.0.0.1:8080/orders",
  "params": null,
  "headers": {},
  "body": {
    "sku": "A-1",
    "qty": 2
  }
}
[REQUEST END] http_id=85c55d222d5c
[http] 2026-10-24 17:13:44,525 [_http_log.py:46] [15] [INFO] [RESPONSE BEGIN] HTTP 201 | 0.003s | http_id=85c55d222d5c | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
{
  "status_code": 201,
  "url": "http://127.0.0.1:8080/orders",
  "headers": {
    "Server": "BaseHTTP/0.6 Python/3.12",
    "Date": "Sat, 24 Oct 2026 09:13:44 GMT",
    "Content-Type": "application/json",
    "Content-Length": "80"
  },
  "body": {
    "id": "44b53052673b4e9cb9c05b27edd774f2",
    "sku": "A-1",
    "qty": 2,
    "total": 200
  }
}
[RESPONSE END] http_id=85c55d222d5c
[case] 2026-10-24 17:13:44,525 [test_support.py:32] [15] [INFO] 订单创建成功：44b53052673b4e9cb9c05b27edd774f2 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[xat] 2026-10-24 17:13:44,525 [_result.py:140] [15] [INFO] [TEST] 完成 | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[xat] 2026-10-24 17:13:44,525 [_result.py:137] [15] [INFO] [TEARDOWN] 开始 | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[xat] 2026-10-24 17:13:44,525 [_result.py:140] [15] [INFO] [TEARDOWN] 完成 | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[xat] 2026-10-24 17:13:44,525 [_result.py:137] [15] [INFO] [CLEANUP] 开始 | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[http] 2026-10-24 17:13:44,525 [_http_log.py:46] [15] [INFO] [REQUEST BEGIN] DELETE http://127.0.0.1:8080/orders/44b53052673b4e9cb9c05b27edd774f2 | http_id=7eeaabe79be1 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
{
  "method": "DELETE",
  "url": "http://127.0.0.1:8080/orders/44b53052673b4e9cb9c05b27edd774f2",
  "params": null,
  "headers": {},
  "body": null
}
[REQUEST END] http_id=7eeaabe79be1
[http] 2026-10-24 17:13:44,529 [_http_log.py:46] [15] [INFO] [RESPONSE BEGIN] HTTP 204 | 0.003s | http_id=7eeaabe79be1 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
{
  "status_code": 204,
  "url": "http://127.0.0.1:8080/orders/44b53052673b4e9cb9c05b27edd774f2",
  "headers": {
    "Server": "BaseHTTP/0.6 Python/3.12",
    "Date": "Sat, 24 Oct 2026 09:13:44 GMT",
    "Content-Type": "application/json",
    "Content-Length": "0"
  },
  "body": ""
}
[RESPONSE END] http_id=7eeaabe79be1
[case] 2026-10-24 17:13:44,529 [test_support.py:37] [15] [INFO] 订单已清理：44b53052673b4e9cb9c05b27edd774f2 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[xat] 2026-10-24 17:13:44,529 [_result.py:140] [15] [INFO] [CLEANUP] 完成 | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[xat] 2026-10-24 17:13:44,529 [_result.py:137] [15] [INFO] [CLEANUP] 开始 | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[xat] 2026-10-24 17:13:44,529 [_result.py:140] [15] [INFO] [CLEANUP] 完成 | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
[xat] 2026-10-24 17:13:44,560 [_console.py:48] [12] [INFO] [CASE END] SUCCESS ---------- 测试用例运行结束 ----------
用例：demo.test_support.CaseToolsTests.test_cached_template_and_http_request
耗时：0.009s
run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca

[运行汇总] xatrun 执行结果：成功
调度：方法级 · 并发：1 · 每方法时限：300s
方法结果：1 · 成功：1 · 失败：0 · 执行备注：0
总耗时：0.293s · exit_code=0 · complete=true

成功用例（1）
┌──────┬──────────────────────────────────────────────────────┬────────┬───────────┐
│ 编号 │ 测试方法 / 文件                                      │ 耗时   │ 运行 ID   │
├──────┼──────────────────────────────────────────────────────┼────────┼───────────┤
│ S1   │ CaseToolsTests.test_cached_template_and_http_request │ 0.009s │ 8ce366e2… │
│      │ demo/test_support.py                                 │        │           │
└──────┴──────────────────────────────────────────────────────┴────────┴───────────┘

失败用例（0）

文件汇总（1，不计入方法数量）
  [SUCCESS] demo/test_support.py
```

## 混合成功/失败：方法并发

启动注入错误的服务 `python -m demo.server --wrong-total`，运行 `xatrun demo/test.py demo/test1.py -c 2 -v`：负向 HTTP 400 场景断言通过，记 `SUCCESS`；正常创建场景总价断言失败，记 `ASSERT_ERROR`，其删除订单的清理请求仍正常执行：

```text
[运行汇总] xatrun 执行结果：失败
调度：方法级 · 并发：2 · 每方法时限：300s
方法结果：2 · 成功：1 · 失败：1 · 执行备注：0
总耗时：0.260s · exit_code=1 · complete=true

成功用例（1）
┌──────┬─────────────────────────────────────────┬────────┬───────────┐
│ 编号 │ 测试方法 / 文件                         │ 耗时   │ 运行 ID   │
├──────┼─────────────────────────────────────────┼────────┼───────────┤
│ S1   │ InvalidOrderTests.test_invalid_quantity │ 0.003s │ 7ea92c65… │
│      │ demo/test1.py                           │        │           │
└──────┴─────────────────────────────────────────┴────────┴───────────┘

失败用例（1）
┌──────┬────────────────────────────────┬──────────────┬────────┬───────────┐
│ 编号 │ 测试方法 / 文件                │ 失败类型     │ 耗时   │ 运行 ID   │
├──────┼────────────────────────────────┼──────────────┼────────┼───────────┤
│ F1   │ OrderTests.test_create_and_get │ ASSERT_ERROR │ 0.006s │ 90db0fb9… │
│      │ demo/test.py                   │              │        │           │
└──────┴────────────────────────────────┴──────────────┴────────┴───────────┘

文件汇总（2，不计入方法数量）
  [ASSERT_ERROR] demo/test.py
  [SUCCESS] demo/test1.py
```

## 失败详情的位置

断言详情位于 `TEST` 异常退出后、`TEARDOWN` 开始前；原始 traceback 完整保留业务测试文件与行号，后续清理和 `CASE END` 仍继续输出，最终汇总表不再重复这些详情：

```text
[xat] 2026-10-24 17:13:46,432 [_console.py:57] [34] [ERROR] [TEST] ASSERT_ERROR | assertion_failed
run_id=90db0fb9-68c5-4e12-8562-3c2576dc958e
目标：demo.test.OrderTests.test_create_and_get
Traceback (most recent call last):
  File "<python>/unittest/case.py", line 58, in testPartExecutor
    yield
  File "<python>/unittest/case.py", line 634, in run
    self._callTestMethod(testMethod)
  File "<repo>/xat/case.py", line 61, in _callTestMethod
    return self._run_phase('TEST', super()._callTestMethod, method)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "<repo>/xat/case.py", line 46, in _run_phase
    value = call(*args, **kwargs)
            ^^^^^^^^^^^^^^^^^^^^^
  File "<python>/unittest/case.py", line 589, in _callTestMethod
    if method() is not None:
       ^^^^^^^^
  File "<repo>/demo/test.py", line 19, in test_create_and_get
    self.assertEqual(order["total"], 200, "两件商品的总价")
  File "<python>/unittest/case.py", line 885, in assertEqual
    assertion_func(first, second, msg=msg)
  File "<python>/unittest/case.py", line 878, in _baseAssertEqual
    raise self.failureException(msg)
AssertionError: 100 != 200 : 两件商品的总价
[xat] 2026-10-24 17:13:46,432 [_result.py:137] [34] [INFO] [TEARDOWN] 开始 | run_id=90db0fb9-68c5-4e12-8562-3c2576dc958e
```
