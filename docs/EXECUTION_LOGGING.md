# 0.6.0 执行日志

## 默认输出

无需修改现有 case，`xatrun` / `python -m xat` 默认提供：

- `[CASE START]`：带时区的开始时间、完整方法名、唯一 case run_id；`-v` 额外显示场景说明。
- `[REQUEST BEGIN/END]`：调用参数（method、url、params、显式 headers、body）、http_id、所属 case/run_id。
- `[RESPONSE BEGIN/END]`：HTTP 状态、响应 URL、headers、可读 body、耗时及同一个 http_id。
- `[CASE END]`：SUCCESS/ASSERT_ERROR/SCRIPT_ERROR/SYSTEM_ERROR/TIMEOUT_ERROR（跳过等显示执行备注）、方法名、耗时、run_id；正常执行时在 teardown 和 addCleanup 后输出；强制超时时由父进程补充 TIMEOUT_ERROR 结束行，清理不保证完成。
- 最终清单：分别列出成功、失败方法及跳过/expectedFailure 执行备注，包含完整方法名、文件、耗时、run_id 和简要失败原因；完整 traceback 继续输出。

每个 test 方法是一条 case。失败清单包含断言失败、脚本/清理异常、框架故障、执行超时和 unexpected success；expected failure 作为执行备注单列，不算成功或失败。HTTP 4xx/5xx 只是响应状态，由用例断言决定执行结果；传输异常以 `[RESPONSE ERROR]` 记录后原样抛出。

导入、模块/类 fixture、worker、报告写入等异常单列为运行级事件。已知方法 worker 崩溃还会记录该方法为 SYSTEM_ERROR；发现阶段未知方法不伪造结果。结果不完整时明确显示 `complete=false`，缺失结果不会被计为成功。强制结束进程或 worker 崩溃时无法保证子进程输出 CASE END，此时以父进程的运行级事件和不完整标记为准。

串行实时输出；并发按任务完成顺序成块显示，默认每个方法一块，`--parallel-scope file` 则每个文件一块。请求/响应不会被其他 worker 的日志插入，最终分类清单只由父进程打印一次。串行同样使用 worker，通过父进程实时转发日志。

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

full 和 summary 的正常 HTTP 日志使用 INFO，异常使用 ERROR，继续受 `--log-level` 过滤；case 边界和结果清单是运行结果输出，不受日志级别过滤。Python 入口支持 `RunRequest(..., http_log="summary")`；直接作为库调用 HTTP 时可配置：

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
- JSON v2 报告仍保存运行结果，不把 HTTP 报文放进报告。边界和最终清单中的 run_id 对应 `CaseResult.case_run_id`，不是整个 RunResult 的运行 ID。

## 完整单 case 实际日志

以下为 0.6.0 实际执行 `xatrun demo/test_support.py -v --log-style simple --color never` 的输出（另存 JSON 校验）。本地 demo 服务使用临时端口。复现时可先启动 `python -m demo.server` 使用默认 8080；时间、ID、端口和耗时每次变化。仅将机器仓库路径替换为 `<repo>`。

```text
=== <repo>/demo/test_support.py :: demo.test_support.CaseToolsTests.test_cached_template_and_http_request ===

[CASE START] 2026-10-24T16:06:39.945+08:00 | demo.test_support.CaseToolsTests.test_cached_template_and_http_request
  run_id=3612533e-cbfd-4727-9bf0-979d48ba3e01
  场景：缓存模板副本，发送业务请求并清理资源
[demo.test_support.CaseToolsTests.test_cached_template_and_http_request] [INFO] 准备订单模板场景
[http] [INFO] [REQUEST BEGIN] POST http://127.0.0.1:45513/orders | http_id=4255fe1b68d6 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=3612533e-cbfd-4727-9bf0-979d48ba3e01
{
  "method": "POST",
  "url": "http://127.0.0.1:45513/orders",
  "params": null,
  "headers": {},
  "body": {
    "sku": "A-1",
    "qty": 2
  }
}
[REQUEST END] http_id=4255fe1b68d6
[http] [INFO] [RESPONSE BEGIN] HTTP 201 | 0.003s | http_id=4255fe1b68d6 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=3612533e-cbfd-4727-9bf0-979d48ba3e01
{
  "status_code": 201,
  "url": "http://127.0.0.1:45513/orders",
  "headers": {
    "Server": "BaseHTTP/0.6 Python/3.12.14",
    "Date": "Sat, 24 Oct 2026 08:06:39 GMT",
    "Content-Type": "application/json",
    "Content-Length": "80"
  },
  "body": {
    "id": "79c80a2125474f7da0795f4de0deb2dc",
    "sku": "A-1",
    "qty": 2,
    "total": 200
  }
}
[RESPONSE END] http_id=4255fe1b68d6
[demo.test_support.CaseToolsTests.test_cached_template_and_http_request] [INFO] 订单创建成功：79c80a2125474f7da0795f4de0deb2dc
[http] [INFO] [REQUEST BEGIN] DELETE http://127.0.0.1:45513/orders/79c80a2125474f7da0795f4de0deb2dc | http_id=2806ed7a1385 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=3612533e-cbfd-4727-9bf0-979d48ba3e01
{
  "method": "DELETE",
  "url": "http://127.0.0.1:45513/orders/79c80a2125474f7da0795f4de0deb2dc",
  "params": null,
  "headers": {},
  "body": null
}
[REQUEST END] http_id=2806ed7a1385
[http] [INFO] [RESPONSE BEGIN] HTTP 204 | 0.001s | http_id=2806ed7a1385 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=3612533e-cbfd-4727-9bf0-979d48ba3e01
{
  "status_code": 204,
  "url": "http://127.0.0.1:45513/orders/79c80a2125474f7da0795f4de0deb2dc",
  "headers": {
    "Server": "BaseHTTP/0.6 Python/3.12.14",
    "Date": "Sat, 24 Oct 2026 08:06:39 GMT",
    "Content-Type": "application/json",
    "Content-Length": "0"
  },
  "body": ""
}
[RESPONSE END] http_id=2806ed7a1385
[demo.test_support.CaseToolsTests.test_cached_template_and_http_request] [INFO] 订单已清理：79c80a2125474f7da0795f4de0deb2dc
[CASE END] SUCCESS | demo.test_support.CaseToolsTests.test_cached_template_and_http_request | 0.006s
  run_id=3612533e-cbfd-4727-9bf0-979d48ba3e01
----------------------------------------------------------------------
Ran 1 test in 0.007s

OK

=== 总计：1 个文件，调度粒度=case，耗时 0.280s ===
Ran 1 tests in 0.280s
tests=1 failures=0 errors=0 skipped=0 expected_failures=0 unexpected_successes=0 worker_errors=0
OK

[运行汇总] exit_code=0 complete=true duration=0.282s
成功用例（1）
  [SUCCESS] demo.test_support.CaseToolsTests.test_cached_template_and_http_request | 0.006s | run_id=3612533e-cbfd-4727-9bf0-979d48ba3e01
    文件：<repo>/demo/test_support.py
失败用例（0）
执行备注（跳过/expectedFailure，不计成功）（0）
文件汇总（1，不计入方法数量）
  [SUCCESS] <repo>/demo/test_support.py
```

## 混合成功/失败：方法并发

启动注入错误的服务 `python -m demo.server --wrong-total`，运行 `xatrun demo/test.py demo/test1.py -c 2 -v`：负向 HTTP 400 场景断言通过，记 SUCCESS；正常创建场景总价断言失败，记 ASSERT_ERROR，其删除订单的清理请求仍执行。以下摘录实际结果：

```text
[运行汇总] exit_code=1 complete=true duration=0.372s
成功用例（1）
  [SUCCESS] demo.test1.InvalidOrderTests.test_invalid_quantity | 0.004s | run_id=5092416e-7bef-4a7a-a5fd-5b8c3bf42c7e
    文件：<repo>/demo/test1.py
失败用例（1）
  [ASSERT_ERROR] demo.test.OrderTests.test_create_and_get | 0.006s | run_id=b5ca30f4-5c5f-4b2c-aa32-6343fb61f90a
    文件：<repo>/demo/test.py
    assertion_failed: 100 != 200 : 两件商品的总价
执行备注（跳过/expectedFailure，不计成功）（0）
文件汇总（2，不计入方法数量）
  [ASSERT_ERROR] <repo>/demo/test.py
  [SUCCESS] <repo>/demo/test1.py
```
