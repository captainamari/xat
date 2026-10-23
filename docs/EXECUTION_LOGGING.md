# 0.5.0 执行日志

## 默认输出

无需修改现有 case，`xatrun` / `python -m xat` 默认提供：

- `[CASE START]`：带时区的开始时间、完整方法名、唯一 case run_id；`-v` 额外显示场景说明。
- `[REQUEST BEGIN/END]`：调用参数（method、url、params、显式 headers、body）、http_id、所属 case/run_id。
- `[RESPONSE BEGIN/END]`：HTTP 状态、响应 URL、headers、可读 body、耗时及同一个 http_id。
- `[CASE END]`：PASS/FAIL/ERROR/SKIP/XFAIL/XPASS/INTERRUPTED、方法名、耗时、run_id；在 teardown 和 addCleanup 执行后输出。
- 最终清单：分别列出成功、失败、跳过、预期失败、中断用例，包含完整方法名、文件、耗时、run_id 和简要失败原因；完整 traceback 继续输出。

每个 test 方法是一条 case。失败清单包含断言失败、脚本/清理异常和 unexpected success；expected failure 单列，不算失败。HTTP 4xx/5xx 只是响应状态，由用例断言决定 PASS/FAIL；传输异常以 `[RESPONSE ERROR]` 记录后原样抛出。

导入、模块/类 fixture、worker、报告写入等异常单列为运行级事件，不伪造测试方法。结果不完整时明确显示 `complete=false`，缺失结果不会被计为成功。强制结束进程或 worker 崩溃时无法保证子进程输出 CASE END，此时以父进程的运行级事件和不完整标记为准。

串行实时输出；并发仍按文件完成顺序成块显示，文件内部请求/响应不会被其他 worker 的日志插入。最终分类清单只由父进程打印一次，不改变原有文件级并发方式。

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
- JSON v1 报告仍保存运行结果，不把 HTTP 报文放进报告。边界和最终清单中的 run_id 对应 `CaseResult.case_run_id`，不是整个 RunResult 的运行 ID。

## 完整单 case 实际日志

下面记录真实执行 `xatrun demo/test_support.py -v --log-style simple --color never` 的输出（本地 demo 服务使用临时端口，另以 `--json-report` 验证结果一致）。包含 setup 中的业务日志、创建订单请求、断言通过后的业务日志、cleanup 删除请求和最终汇总。时间、端口、ID、耗时每次运行会变化。

复现时先启动 `python -m demo.server`；默认端口 8080。下方仅把机器绝对仓库路径替换成 `<repo>`。

```text
[CASE START] 2026-10-23T21:26:13.576+09:00 | demo.test_support.CaseToolsTests.test_cached_template_and_http_request
  run_id=edb42880-f23c-4935-948d-c7753bccb064
  场景：缓存模板副本，发送业务请求并清理资源
[demo.test_support.CaseToolsTests.test_cached_template_and_http_request] [INFO] 准备订单模板场景
[http] [INFO] [REQUEST BEGIN] POST http://127.0.0.1:38797/orders | http_id=5c4297d753e7 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=edb42880-f23c-4935-948d-c7753bccb064
{
  "method": "POST",
  "url": "http://127.0.0.1:38797/orders",
  "params": null,
  "headers": {},
  "body": {
    "sku": "A-1",
    "qty": 2
  }
}
[REQUEST END] http_id=5c4297d753e7
[http] [INFO] [RESPONSE BEGIN] HTTP 201 | 0.017s | http_id=5c4297d753e7 | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=edb42880-f23c-4935-948d-c7753bccb064
{
  "status_code": 201,
  "url": "http://127.0.0.1:38797/orders",
  "headers": {
    "Server": "BaseHTTP/0.6 Python/3.12.14",
    "Date": "Fri, 23 Oct 2026 12:26:13 GMT",
    "Content-Type": "application/json",
    "Content-Length": "80"
  },
  "body": {
    "id": "c2d58bd9506a4b6697bd58af1ac10f91",
    "sku": "A-1",
    "qty": 2,
    "total": 200
  }
}
[RESPONSE END] http_id=5c4297d753e7
[demo.test_support.CaseToolsTests.test_cached_template_and_http_request] [INFO] 订单创建成功：c2d58bd9506a4b6697bd58af1ac10f91
[http] [INFO] [REQUEST BEGIN] DELETE http://127.0.0.1:38797/orders/c2d58bd9506a4b6697bd58af1ac10f91 | http_id=f3b74317994b | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=edb42880-f23c-4935-948d-c7753bccb064
{
  "method": "DELETE",
  "url": "http://127.0.0.1:38797/orders/c2d58bd9506a4b6697bd58af1ac10f91",
  "params": null,
  "headers": {},
  "body": null
}
[REQUEST END] http_id=f3b74317994b
[http] [INFO] [RESPONSE BEGIN] HTTP 204 | 0.001s | http_id=f3b74317994b | case=demo.test_support.CaseToolsTests.test_cached_template_and_http_request | run_id=edb42880-f23c-4935-948d-c7753bccb064
{
  "status_code": 204,
  "url": "http://127.0.0.1:38797/orders/c2d58bd9506a4b6697bd58af1ac10f91",
  "headers": {
    "Server": "BaseHTTP/0.6 Python/3.12.14",
    "Date": "Fri, 23 Oct 2026 12:26:13 GMT",
    "Content-Type": "application/json",
    "Content-Length": "0"
  },
  "body": ""
}
[RESPONSE END] http_id=f3b74317994b
[demo.test_support.CaseToolsTests.test_cached_template_and_http_request] [INFO] 订单已清理：c2d58bd9506a4b6697bd58af1ac10f91
[CASE END] PASS | demo.test_support.CaseToolsTests.test_cached_template_and_http_request | 0.024s
  run_id=edb42880-f23c-4935-948d-c7753bccb064
----------------------------------------------------------------------
Ran 1 test in 0.024s

OK

[运行汇总] status=passed exit_code=0 complete=true duration=0.024s
成功用例（1）
  [PASS] demo.test_support.CaseToolsTests.test_cached_template_and_http_request | 0.024s | run_id=edb42880-f23c-4935-948d-c7753bccb064
    文件：<repo>/demo/test_support.py
失败用例（0）
跳过用例（0）
预期失败用例（0）
中断用例（0）
```

## 负向 HTTP 与混合结果

实际执行 `demo/test1.py` 收到 HTTP 400，用例断言匹配，结果为 PASS：

```text
[http] [INFO] [RESPONSE BEGIN] HTTP 400 | 0.003s | http_id=b5509f5e3011 | case=demo.test1.InvalidOrderTests.test_invalid_quantity | run_id=04b2c4e4-f8e2-4aff-bb48-fbb56ca228e2
[CASE END] PASS | demo.test1.InvalidOrderTests.test_invalid_quantity | 0.003s
[运行汇总] status=passed exit_code=0 complete=true duration=0.004s
成功用例（1）
失败用例（0）
预期失败用例（0）
```

向 demo 服务注入 `--wrong-total` 后执行 `xatrun demo/test.py demo/test1.py -v`，完整方法清单如下（摘录真实串行输出；并发 `-c 2` 亦验证为相同判定）：

```text
[运行汇总] status=failed exit_code=1 complete=true duration=0.008s
成功用例（1）
  [PASS] demo.test1.InvalidOrderTests.test_invalid_quantity | 0.001s | run_id=b38252c5-3c9c-4840-9d72-3bd59a75a84b
    文件：<repo>/demo/test1.py
失败用例（1）
  [FAIL] demo.test.OrderTests.test_create_and_get | 0.005s | run_id=506383fd-12c6-4f41-8fd6-fa41ea47c21a
    文件：<repo>/demo/test.py
    assertion_failed: 100 != 200 : 两件商品的总价
跳过用例（0）
预期失败用例（0）
中断用例（0）
```

验证：111 项自动化测试在源码环境及隔离 wheel 安装环境通过；新增覆盖串行/并发生命周期、cleanup 的请求归属、HTTP 400/403 负向通过、分类清单、日志模式透传、超时原样抛出、流和上传不读取、空/二进制响应和日志 handler 故障。真实 demo 还验证故障断言后的订单清理。
