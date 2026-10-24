# 0.6.0 执行日志

## 默认输出

单条用例日志还原执行过程；批次表只回答哪些方法成功、哪些失败。无需修改业务 case。

标准前缀为 `[来源] 时间 [文件:行号] [进程ID] [级别] 内容`。`xat` 表示框架事件，`case` 表示 self.log，`http` 表示请求/响应；自定义 get_logger 前缀仍受支持。时间沿用执行环境本地时区；本页实测以 Asia/Shanghai 运行。开始/结束使用完整 case_run_id，HTTP 同时带 http_id；self.log 在 xatrun 方法上下文内附带 case 和 run_id。

- `[CASE START]`：完整方法名、相对文件路径、完整 run_id、执行时限和场景说明（存在时默认展示）。
- `[SETUP]` / `[TEST]` / `[TEARDOWN]` / `[CLEANUP]`：按真实调用输出开始和完成/异常退出。setup 失败不输出未执行的 TEST/TEARDOWN；每个已登记 cleanup 各有边界，无 cleanup 则不打印。阶段完成不代表整条 case 成功。
- `[REQUEST BEGIN/END]`：method、URL、params、显式 headers、body、http_id、case/run_id。
- `[RESPONSE BEGIN/END]`：HTTP 状态、响应 URL、headers、body、耗时及关联 ID。传输异常用 `[RESPONSE ERROR]`；HTTP 400/403 等本身不决定用例失败。
- 业务日志由业务主动记录步骤、前置条件和关键变量；框架不自动解释业务响应或打印每条成功断言。
- 断言和脚本异常在所属阶段打印类型、原始消息、完整 traceback；subTest 和 cleanup 的后续错误也保留。suite 收尾不重复打印堆栈。
- `[CASE END]`：五种结果名称（跳过等显示执行备注）、完整方法名、耗时和同一个 run_id。默认方法模式由父进程核对 worker 报告/执行时限后输出一次，避免类清理超时前先输出成功。文件模式正常方法在 stopTest 输出；已超限的方法交父进程确认。

批次结束只由父进程输出一次 `[运行汇总]`：

1. 调度粒度、并发、方法时限、方法结果数/成功数/失败数/备注数、总耗时、exit_code、complete。
2. 成功表：编号、类/方法名＋相对路径、耗时、运行 ID。
3. 失败表：编号、类/方法名＋相对路径、失败类型、耗时、运行 ID。
4. 有记录时展示执行备注、运行级事件索引；末尾另列文件汇总，文件数不计入方法数。

表内不展示上下文、原因摘要、调用栈链接或重复失败详情。运行 ID 默认显示 8 位前缀，冲突时自动延长；完整 ID 在执行边界及 JSON 中。表格按文件/方法排序；中文按显示宽度对齐，长方法名和路径换行，不截断；空间不足时改为逐条字段展示。重定向/无法检测终端宽度时使用 120 列；数字、状态文字在无颜色时仍可读。表格不增加第三方依赖。

导入和类/模块 fixture 在没有方法上下文时打印运行级详情，不制造成功方法；事件索引只保留类型、范围、代码及定位，原始错误已在前文。父进程可接管的超时/已知方法 worker 崩溃会补充结束结果；可信进度存在时保留原 run_id。缺失结果不计成功，complete=false 提示不完整。强杀不保证业务清理；父进程自身被强杀时无法保证末尾日志。

串行实时转发 worker 输出，每条任务结束后才开始下一条；并发按完成顺序成块输出，默认每方法一块，file 模式每文件一块。结果表排序不依赖完成顺序。

## 控制输出

```bash
# 默认：完整 HTTP 日志，标准时间/调用位置前缀
xatrun demo/test_support.py -v

# 更紧凑的前缀、纯文本
xatrun demo/test_support.py -v --log-style simple --color never

# 只输出 HTTP 方法/URL/状态/耗时和关联 ID，不打印 headers/body
xatrun demo -c 3 --http-log summary

# 关闭 HTTP 诊断日志，仍有 case 边界和最终分类清单
xatrun demo --http-log off
```

full 和 summary 的正常 HTTP 日志使用 INFO，异常使用 ERROR，继续受 `--log-level` 过滤；case 边界、阶段、异常详情和结果清单是执行报告，不受日志级别过滤。`-v` 保留兼容，默认已显示场景说明。Python 入口支持 `RunRequest(..., http_log="summary")`；直接作为库调用 HTTP 时可配置：

```python
from xat import configure_logging, configure_http_logging, request

configure_logging("INFO", style="simple", color="never")
configure_http_logging("full")
response = request("GET", "http://127.0.0.1:8080/health")
```

不会在 import xat 时添加控制台 handler 或改动 root logger。普通 Python 程序需配置 handler 才会展示 INFO 日志。HTTP 日志配置为进程级；每次 run 根据 RunRequest 重新配置，并将选项传到 worker。

## 行为边界

- 覆盖 `xat.request()` 和默认 RequestsTransport 的 HttpClient；不拦截直接调用 requests、第三方 SDK 或自行实现的 transport。
- 请求块展示传给 xat 的参数，不是网络抓包：Session 自动补充的 cookie/header、auth 签名、重定向中间跳转不会逐条展开。响应 URL 为实际返回的 URL。
- 普通 JSON 展开缩进，文本直接展示。文件、迭代器、自定义对象只显示类型占位，不遍历或读取；无法按文本解码的字节显示长度。
- `stream=True` 仅展示响应状态/headers 和未读取提示，不读取 content、不关闭响应。流由业务消费和关闭。请求耗时是请求调用耗时，不包括后续流下载或日志展示耗时。
- 非流式请求使用 requests 已缓存的 content，仅为日志尝试解析 JSON；不改变原生 Response、返回值、异常、重试、超时和业务判定。诊断格式化或 handler 异常不替代 HTTP 结果。
- 日志不自动脱敏或截断。可用 summary/off 控制报文输出；URL、异常文本及业务自己打印的内容仍由业务控制。
- case 关联使用当前执行上下文；模块导入和类 fixture 等没有具体方法上下文时显示 `<outside-case>`。业务自行创建的线程不自动继承 case 关联。
- JSON v2 报告仍保存运行结果，不把 HTTP 报文放进报告。执行边界中的完整 ID 和最终清单中的短 ID 对应 `CaseResult.case_run_id`，不是整个 RunResult 的运行 ID。

## 完整单 case 实际日志

以下为 0.6.0 实际执行 `xatrun demo/test_support.py -v --color never` 的输出（另存 JSON 校验）。本地 demo 服务使用临时端口。复现时可先启动 `python -m demo.server` 使用默认 8080；时间、ID、端口和耗时每次变化。仅将机器仓库路径替换为 `<repo>`。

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
[http] 2026-10-24 17:13:44,522 [_http_log.py:46] [15] [INFO] [REQUEST BEGIN] POST http://127.0.0.1:33835/orders | http_id=85c55d222d5c | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
{
  "method": "POST",
  "url": "http://127.0.0.1:33835/orders",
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
  "url": "http://127.0.0.1:33835/orders",
  "headers": {
    "Server": "BaseHTTP/0.6 Python/3.12.14",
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
[http] 2026-10-24 17:13:44,525 [_http_log.py:46] [15] [INFO] [REQUEST BEGIN] DELETE http://127.0.0.1:33835/orders/44b53052673b4e9cb9c05b27edd774f2 | http_id=7eeaabe79be1 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
{
  "method": "DELETE",
  "url": "http://127.0.0.1:33835/orders/44b53052673b4e9cb9c05b27edd774f2",
  "params": null,
  "headers": {},
  "body": null
}
[REQUEST END] http_id=7eeaabe79be1
[http] 2026-10-24 17:13:44,529 [_http_log.py:46] [15] [INFO] [RESPONSE BEGIN] HTTP 204 | 0.003s | http_id=7eeaabe79be1 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=8ce366e2-2809-435b-8192-dc8a9508e8ca
{
  "status_code": 204,
  "url": "http://127.0.0.1:33835/orders/44b53052673b4e9cb9c05b27edd774f2",
  "headers": {
    "Server": "BaseHTTP/0.6 Python/3.12.14",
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

启动注入错误的服务 `python -m demo.server --wrong-total`，运行 `xatrun demo/test.py demo/test1.py -c 2 -v`：负向 HTTP 400 场景断言通过，记 SUCCESS；正常创建场景总价断言失败，记 ASSERT_ERROR，其删除订单的清理请求仍执行。以下摘录实际结果：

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

## 失败详情的位置（实际摘录）

同一次错误总价 demo 的断言详情如下，位于 TEST 异常后、TEARDOWN 开始前；原始 traceback 保留业务测试文件与行号，不使用 unittest 会裁去包装后业务帧的默认过滤。下面摘录到 TEARDOWN 开始，后续 HTTP 清理和 CASE END 仍继续打印。最终汇总不重复这些原因。

```text
[xat] 2026-10-24 17:13:46,432 [_console.py:57] [34] [ERROR] [TEST] ASSERT_ERROR | assertion_failed
run_id=90db0fb9-68c5-4e12-8562-3c2576dc958e
目标：demo.test.OrderTests.test_create_and_get
Traceback (most recent call last):
  File "/opt/codex/runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/unittest/case.py", line 58, in testPartExecutor
    yield
  File "/opt/codex/runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/unittest/case.py", line 634, in run
    self._callTestMethod(testMethod)
  File "<repo>/xat/case.py", line 61, in _callTestMethod
    return self._run_phase('TEST', super()._callTestMethod, method)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "<repo>/xat/case.py", line 46, in _run_phase
    value = call(*args, **kwargs)
            ^^^^^^^^^^^^^^^^^^^^^
  File "/opt/codex/runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/unittest/case.py", line 589, in _callTestMethod
    if method() is not None:
       ^^^^^^^^
  File "<repo>/demo/test.py", line 19, in test_create_and_get
    self.assertEqual(order["total"], 200, "两件商品的总价")
  File "/opt/codex/runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/unittest/case.py", line 885, in assertEqual
    assertion_func(first, second, msg=msg)
  File "/opt/codex/runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/unittest/case.py", line 878, in _baseAssertEqual
    raise self.failureException(msg)
AssertionError: 100 != 200 : 两件商品的总价
[xat] 2026-10-24 17:13:46,432 [_result.py:137] [34] [INFO] [TEARDOWN] 开始 | run_id=90db0fb9-68c5-4e12-8562-3c2576dc958e
```
