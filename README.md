# xat 0.8.0：基于 pytest 底座的轻量 HTTP 与契约业务测试框架

`xat` 是面向接口回归与上层 AI 测试工作流（如 `ai-test-workflow`）的轻量契约业务测试框架，以 **`pytest` + `pytest-xdist` + `pytest-timeout`** 为标准底座，通过 `pytest11` 原生插件提供契约模板校验、HTTP 抓包、资源清理与新五态归因报告。

## 核心能力

| 能力 | 说明 |
| --- | --- |
| 纯 pytest 原生体验 | 函数式用例、声明式 Fixture DI、`@pytest.mark.parametrize`、原生 `assert` AST Diff、IDE 一键断点调试 |
| 极简核心依赖 | 核心仅依赖 `pytest`、`pytest-xdist`、`pytest-timeout`、`requests`；`jsonschema`/`pydantic`/`httpx`/`protobuf` 均放可选 `extra` |
| 契约模板与强校验 | `ContractProvider` 协议与零依赖 `JsonTemplateProvider`（差异 Patch、`OMIT` 缺参、`strict=True` 标量/结构类型拦截、嵌套与数组路径 `data.items[].sku` 校验） |
| 按责任划分的新五态归因 | `SUCCESS` / `ASSERT_ERROR` / `CONNECT_ERROR` / `SCRIPT_ERROR` / `SYSTEM_ERROR`，精确分离服务端 Bug、网络/环境超时、脚本错误与 Worker 故障 |
| 原样 HTTP 现场抓包 | 基于 `ContextVar` 自动捕获当前用例最近 20 条 HTTP 交互；失败用例自动写入 JSON 报告，成功用例自动置空（内部排障默认不脱敏，保留可选 `configure_http_redactor` 钩子） |
| 并发与资源恢复 | 常驻 `pytest-xdist` 进程池（`-n 4`）；内置 `cleanup`（LIFO 逆序清理）、`xat_client`（用例级隔离 Session）与 `xat_session_client`（会话级连接复用） |
| 元数据与布尔筛选 | `@case_meta(playbook_id=..., kb_refs=..., tags=...)` 自动映射为合法 `pytest.mark`（零未知 marker 警告），原生支持 `-m "smoke and not negative"` 与 `-k` 筛选 |
| 异步收敛观察 | `wait_until` / `async_wait_until` 有界轮询，超时抛 `WaitTimeoutError(AssertionError)`，精准归类为 `ASSERT_ERROR` |
| 极简 CLI 与多格式报告 | `xatrun` 收敛为 6 个高频短参数并透传任意 `pytest` 参数；输出 `schema_version=3` 结构化 JSON 报告与标准 JUnit XML |

## 快速开始

需要 Python 3.11+。

### 1. 安装

```bash
git clone https://github.com/captainamari/xat.git
cd xat
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .

# 按需安装可选扩展
# python -m pip install -e ".[schema]"   # jsonschema + pydantic
# python -m pip install -e ".[async]"    # httpx + pytest-asyncio
# python -m pip install -e ".[proto]"    # protobuf
```

### 2. 启动示例服务并并发运行

终端 A 启动本地示例服务：

```bash
python -m demo.server
```

终端 B 运行示例用例（`xatrun` 与原生 `pytest` 完全等价）：

```bash
# 极简 xatrun 入口：并发 4 进程 + 输出 JSON 报告
xatrun demo -n 4 -o report.json -v

# 运行契约接入示例并按标签布尔过滤
xatrun examples/contract_onboarding -m "orders and smoke" -v

# 直接使用原生 pytest（自动加载 xat 插件）
pytest demo examples/contract_onboarding -n 4 --xat-out=report.json --junitxml=report.xml
```

访问 `http://127.0.0.1:8080/orders` 返回 `[]`，说明测试创建的订单均已通过 `cleanup` 自动清理恢复。

## 编写契约测试

### 1. 在 `conftest.py` 中装配共享契约与业务客户端

```python
from pathlib import Path
import pytest
from xat import JsonTemplateProvider

@pytest.fixture(scope="session")
def contracts():
    return JsonTemplateProvider.from_directory(Path(__file__).parent / "contracts")

@pytest.fixture
def order_api(xat_client, contracts):
    class OrderApi:
        def create(self, patch=None, *, strict=True):
            payload = contracts.build_request("orders", "create_order", patch, strict=strict)
            return xat_client.post("http://127.0.0.1:8080/orders", json=payload)

        def delete(self, order_id: str):
            resp = xat_client.delete(f"http://127.0.0.1:8080/orders/{order_id}")
            assert resp.status_code == 204, resp.text

    return OrderApi()
```

### 2. 编写纯函数式用例

```python
import pytest
from xat import OMIT, case_meta

@case_meta(playbook_id="PB-ORD-001", kb_refs=("KB-ORD-CREATE-01",), tags=("orders", "smoke"))
def test_create_order(order_api, contracts, cleanup):
    resp = order_api.create({"qty": 3})
    assert resp.status_code == 201, resp.text
    order = resp.json()
    contracts.validate_response("orders", "create_order", order)  # 失败抛 ResponseContractError → ASSERT_ERROR
    cleanup.add(order_api.delete, order["id"])                     # 无论成功或失败均逆序清理
    assert order["total"] == 300

@pytest.mark.parametrize(
    "patch, strict",
    [
        pytest.param({"qty": OMIT}, True, id="missing_qty"),
        pytest.param({"qty": "2"}, False, id="string_qty"),
    ],
)
@case_meta(tags=("orders", "negative"))
def test_invalid_qty(order_api, patch, strict):
    resp = order_api.create(patch, strict=strict)
    assert resp.status_code == 400, resp.text
```

## 极简 CLI：`xatrun`

```text
xatrun [paths ...] [-n N] [-k EXPR] [-m EXPR] [-t SEC] [-o FILE] [--http full|brief|off] [任意 pytest 参数...]
```

| 参数 | 等价 `pytest` 选项 | 说明 |
| --- | --- | --- |
| `-n N` / `--workers N` | `-n N` | 并发进程数（如 `4` / `auto`；省略或 `1` 时串行零进程开销） |
| `-k EXPR` | `-k EXPR` | 按用例名或 `playbook_id` 布尔过滤 |
| `-m EXPR` | `-m EXPR` | 按 `@case_meta` 标签布尔过滤（如 `"smoke and not negative"`） |
| `-t SEC` / `--timeout SEC` | `--timeout SEC` | 单用例超时秒数 |
| `-o FILE` / `--out FILE` | `--xat-out FILE` | 输出 `schema_version=3` 结构化 JSON 报告 |
| `--http {full,brief,off}` | `--xat-http` | HTTP 日志档位（默认 `brief`，失败报告始终保留完整现场） |
| 其余参数 | 原样透传 | 如 `-v`、`-s`、`--lf`、`--junitxml report.xml`、`--xat-junit report.xml` |

## 新五态归因模型（`CaseRunState`）

| 状态 | 数值 | 典型原因 | 归因责任主体 |
| --- | ---: | --- | --- |
| `SUCCESS` | 0 | 用例及清理全部通过 | — |
| `ASSERT_ERROR` | 1 | `assert` 失败、`ResponseContractError`、`wait_until` 超时 | 被测服务端业务 / 契约 Bug |
| `CONNECT_ERROR` | 2 | 连接拒绝、DNS/SSL 异常、HTTP 请求超时、挂起在 HTTP 上的用例超时 | 测试环境 / 网络 / 下游服务 |
| `SCRIPT_ERROR` | 3 | `KeyError`/`TypeError`、`RequestContractError`、Fixture 错、脚本死循环超时 | 用例代码 / AI 生成脚本缺陷 |
| `SYSTEM_ERROR` | 4 | `xdist` Worker 崩溃、运行中断、报告写盘失败 | CI / 执行器基础设施 |

## 项目结构与文档

```text
xat/
  contract.py         契约协议、JsonTemplateProvider（嵌套路径+类型校验+OMIT）与可选扩展
  http.py             request() 与可扩展 HttpClient（base_url / Session 复用）
  http_capture.py     ContextVar 原样抓包与 HTTP 日志（预留可选 redactor 钩子）
  wait.py             wait_until / async_wait_until 有界轮询
  meta.py             @case_meta → 原生 pytest.mark 映射
  result.py           新五态 CaseRunState 与 schema_version=3 JSON 报告
  junit.py            JUnit XML 导出
  log.py              轻量项目日志（不污染 root logger）
  cli.py              极简 6 参数 xatrun 入口
  runner.py           Python API run(RunRequest)
  pytest_plugin/      pytest11 原生插件（fixtures / 五态归因 / xdist 聚合）
demo/                 本地订单服务与参数化示例
examples/             契约模板与 Protobuf 适配参考
tests/                框架 pytest 单元与端到端回归测试
docs/                 契约指南、运行与报告规范、静态架构图
```

- [框架架构与并发执行全景图（HTML）](docs/architecture.html)
- [契约层与业务接入指南](docs/CONTRACT.md)
- [运行器、五态归因、隔离与报告规范](docs/RUNNER_AND_REPORTS.md)

## 运行框架回归测试

```bash
pytest -v
```

## 许可证

本项目采用 [MIT License](LICENSE)。
