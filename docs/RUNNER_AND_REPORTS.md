# 运行器、新五态归因、并发隔离与报告规范

## 1. 极简运行方式

安装 `xat` 后自动注册 `pytest11` 插件，支持 **`xatrun`** 与原生 **`pytest`** 两种等价入口：

```bash
# 极简 xatrun（6 个高频短参数，其余原样透传 pytest）
xatrun tests -n 4 -m "smoke and not negative" -t 60 -o report.json --junitxml report.xml -v

# 原生 pytest 等价命令
pytest tests -n 4 -m "smoke and not negative" --timeout 60 --xat-out report.json --junitxml report.xml -v
```

### Python 编程入口

```python
from xat import RunRequest, run

result = run(RunRequest(paths=["demo"], workers=4, marker="smoke", json_report="report.json"))
print(result.exit_code, result.counts)
```

## 2. 按责任归属划分的新五态模型

| `CaseRunState` | 值 | 涵盖异常与子码（`ErrorInfo.code`） | 责任主体 / 建议动作 |
| --- | ---: | --- | --- |
| `SUCCESS` | 0 | 全部阶段通过 | 无需动作 |
| `ASSERT_ERROR` | 1 | `assertion_failed`、`response_contract_error`、`wait_timeout`、`xpass` | 服务端业务 / 契约 Bug |
| `CONNECT_ERROR` | 2 | `connection_error`、`ssl_error`、`http_timeout`、`http_hang_timeout` | 测试环境 / 网络故障（建议重试） |
| `SCRIPT_ERROR` | 3 | `script_error`、`request_contract_error`、`fixture_error`、`script_timeout` | 用例或 AI 生成脚本缺陷（触发自愈） |
| `SYSTEM_ERROR` | 4 | `worker_crash`、`interrupted`、`runner_error` | CI / 执行器基础设施故障 |

> **超时细拆原则**：
> - 单次 HTTP 请求超时（`requests.Timeout` / `httpx.TimeoutException`）或用例在在途 HTTP 请求上挂起触发 `pytest-timeout` → **`CONNECT_ERROR`**；
> - 无未返回 HTTP 请求、纯脚本死循环触发 `pytest-timeout` → **`SCRIPT_ERROR`**；
> - `wait_until` / `async_wait_until` 有界轮询未收敛 → **`ASSERT_ERROR`**。

## 3. 并发下的数据恢复与状态隔离

`xat 0.8.0` 依托 `pytest-xdist` 常驻 Worker 池提供高吞吐并发，按以下两条简单约定即可确保用例间零污染：

1. **外部业务数据恢复**：
   - 使用内置 `cleanup` fixture（`cleanup.add(delete_fn, resource_id)`）或自定义 `yield` fixture，无论断言成功、失败还是部分构造报错，均按 **LIFO 逆序**自动执行清理。
   - 并发用例优先创建独立测试资源；确需修改全局唯一共享配置的少数用例，添加 `@pytest.mark.xdist_group("global_cfg")` 强制同组串行恢复。
2. **进程内存状态隔离**：
   - 修改环境变量、模块全局变量或字典统一使用 `pytest` 内置 `monkeypatch` fixture（用例结束自动还原）。
   - HTTP Session/Cookie 隔离使用默认函数级 `xat_client`；仅在显式需要跨用例复用连接与登录态时使用 `xat_session_client`。

## 4. JSON 报告格式（`schema_version=3`）、退出码与 HTTP 现场

- `case_id` 直接采用标准 pytest `nodeid`（如 `demo/test_rules.py::test_order_within_limit[at_limit]`）。
- `counts` 直接统计：`total`、`passed`、`assert_error`、`connect_error`、`script_error`、`system_error`、`skipped`。
- **HTTP 现场原样保留**：默认不做脱敏（方便部门内部直接复制请求头/报文复现排障）；仅失败用例保留最近 20 条 `http_exchanges`，通过用例置空 `[]` 防报告膨胀。若后续有安全扫描或云端 LLM 接入需要，可按需调用 `configure_http_redactor(fn)` 挂载自定义过滤函数。
- **退出码**：沿用 `pytest` 标准退出码（`0` 全部通过、`1` 存在失败、`2` 运行中断、`3` 内部错误、`4` 参数错误、`5` 未收集到用例）。

```json
{
  "schema_version": 3,
  "run_id": "...",
  "complete": true,
  "duration": 0.42,
  "exit_code": 1,
  "counts": {
    "total": 2,
    "passed": 1,
    "assert_error": 1,
    "connect_error": 0,
    "script_error": 0,
    "system_error": 0,
    "skipped": 0
  },
  "cases": [
    {
      "case_id": "examples/contract_onboarding/test_orders_contract.py::test_create_order",
      "state": "ASSERT_ERROR",
      "source_file": "examples/contract_onboarding/test_orders_contract.py",
      "duration": 0.08,
      "execution": "completed",
      "case_run_id": "...",
      "meta": {
        "playbook_id": "PB-ORD-001",
        "kb_refs": ["KB-ORD-CREATE-01"],
        "tags": ["orders", "smoke"]
      },
      "issues": [
        {
          "code": "assertion_failed",
          "message": "assert 100 == 300",
          "state": "ASSERT_ERROR",
          "phase": "call",
          "exception_type": "builtins.AssertionError",
          "traceback": "...",
          "target": "examples/contract_onboarding/test_orders_contract.py::test_create_order"
        }
      ],
      "http_exchanges": [
        {
          "http_id": "a1b2c3d4e5f6",
          "method": "POST",
          "url": "http://127.0.0.1:8080/orders",
          "headers": {"Authorization": "Bearer demo-internal-token"},
          "request_body": {"sku": "A-1", "qty": 3},
          "status_code": 201,
          "response_body": {"id": "...", "qty": 3, "total": 100},
          "duration": 0.012
        }
      ]
    }
  ],
  "issues": []
}
```

## 5. `HttpClient` 扩展与日志

- **函数式请求**：`request("POST", url, json=...)` 返回原生 `requests.Response`，4xx/5xx 原样返回不抛异常。
- **客户端扩展**：继承 `HttpClient(base_url=..., headers=..., timeout=10)`，覆写 `prepare_request()`（统一签名/鉴权）与 `wrap_response()`（业务响应视图），支持 `get`/`post`/`put`/`patch`/`delete` 便捷方法；参考 [demo/client_example.py](../demo/client_example.py)。
- **业务日志**：通过 `from xat import get_logger` 记录业务日志（自动附带当前 `case=` nodeid），通过 `--xat-log-level DEBUG` 控制级别，不修改 root logger。

