# xat

用 Python 写 **HTTP API 业务场景测试**的小型框架：把"鉴权、签名、响应格式"这些公司差异封装在一个业务包里，
用例只写"准备 → 调用 → 断言 → 清理"。基于标准库 `unittest`，不需要部署任何平台。

> 状态：**原型，可小范围试用**。适用范围与限制见 [docs/SUPPORT.md](docs/SUPPORT.md)。许可见 [LICENSE](LICENSE)（专有，仅限内部评估）。

## 适合谁

- 熟悉 Python、需要给 HTTP 接口写**多步骤业务场景**（创建 → 查询 → 等待 → 清理）的测试人员；
- 公司接口有自己的登录、签名或统一响应信封，现成工具要大量定制的团队；
- 想要 CLI + JUnit + JSON 结果直接接进流水线的团队。

不适合：UI 测试、性能压测、需要开箱即用的报告平台或调度平台的场景。

## 你会得到什么

| 能力 | 说明 |
| --- | --- |
| 业务包与用例分离 | 接口路径、鉴权、签名、响应解析写在一个文件里，用例里只剩业务断言 |
| 失败可定位 | 失败时自动打印**请求链**（方法、地址、状态码、耗时、trace_id），请求/响应已脱敏 |
| 清理有保证 | `self.defer(...)` 登记清理，用例失败也会执行；清理失败与主失败分开记录 |
| 异步等待 | `wait_until`（条件为真）与 `wait_assert`（断言通过）代替固定 sleep |
| 流水线友好 | 退出码、`--result-json`、`--junit` 开箱即用 |

## 30 分钟上手

要求：Python 3.11 及以上。以下命令都在仓库的 `prototype/` 目录里执行。

### 1. 安装（1 分钟）

```bash
cd prototype
python -m venv .venv
# Linux/macOS: source .venv/bin/activate    Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e .
```

### 2. 一条命令看完整演示（2 分钟）

```bash
python examples/demo.py
```

它会自动启动一个虚构的订单服务，先跑一遍全绿，再让服务端"把总价算错"，演示 xat 如何检出并给出诊断，
同时确认两种情况下测试数据都被清理了。输出末尾会列出生成的 JSON 与 JUnit 文件位置。

### 3. 手动跑一遍（5 分钟）

终端 A：启动示例服务（`--defect` 可选，用来制造失败：`wrong_total`、`drop_field`、`no_auth_check`）

```bash
python examples/order_service.py --port 8080 --token demo-token
```

终端 B：设置服务地址和 token，运行用例

```bash
# Linux/macOS
export XAT_ORDERS_BASE_URL=http://127.0.0.1:8080
export ORDER_TOKEN=demo-token
# Windows PowerShell
#   $env:XAT_ORDERS_BASE_URL="http://127.0.0.1:8080"; $env:ORDER_TOKEN="demo-token"

xat run examples/biz_orders --result-json result.json --junit junit.xml
```

也可以用配置文件代替服务地址的环境变量（token 仍然只走环境变量）：

```bash
xat run examples/biz_orders --config examples/xat.example.toml --env local
```

### 4. 故意制造失败，看诊断（3 分钟）

停掉终端 A 的服务，用缺陷模式重启：

```bash
python examples/order_service.py --port 8080 --token demo-token --defect wrong_total
```

再跑一次 `xat run examples/biz_orders`。你会看到类似：

```text
[FAILED/assertion] biz_orders.test_orders.OrderTests.test_create_then_query
  - assertion AssertionError: 100 != 200 : 2 件 A-1 的订单总价
  请求链（trace_id=...）：
    #1 POST http://127.0.0.1:8080/orders -> 200 (5ms)
    #2 DELETE http://127.0.0.1:8080/orders/xxxx -> 200 (2ms)
```

退出码为 1；完整的请求/响应摘要在 `result.json` 的 `cases[].requests` 里。
再试 `--defect drop_field`（响应缺字段）和 `--defect no_auth_check`（鉴权失效）。

### 5. 换成你自己的接口（约 20 分钟）

复制 `examples/biz_orders`，按 [docs/INTEGRATION.md](docs/INTEGRATION.md) 里的"接入表"改几个地方即可。不需要改 `xat/` 内核。

## 最小用例长什么样

```python
import xat
from .api import orders            # 业务包：见 examples/biz_orders/api.py

class OrderTests(xat.TestCase):
    def test_create_then_query(self):
        order = orders.create(sku="A-1", qty=2).data          # 调用；业务失败会直接报错并带请求链
        self.defer(orders.cancel, id=order.id)                 # 创建成功后立刻登记清理
        self.assertEqual(order.total, 200, "2 件 A-1 的订单总价")   # 业务预期写在断言里
        self.wait_until(lambda: orders.get(id=order.id).data.status == "PAID", timeout=5)
```

## 运行与结果

```text
xat run <路径...> [-k 正则] [--case 用例ID] [--config 文件] [--env 名]
                  [--result-json 文件] [--junit 文件] [--events 文件]
                  [--run-id ID] [--attempt N] [--pattern test*.py]
```

| 退出码 | 含义 |
| --- | --- |
| 0 | 全部通过（预期失败不影响） |
| 1 | 存在断言失败或"意外成功" |
| 2 | 存在错误（脚本异常、网络错误、清理失败、用例未能执行） |
| 3 | 没有收集到用例 |
| 4 | 配置或命令行输入错误（配置文件、`-k` 正则、路径、`--case`） |
| 5 | 全部被跳过 |
| 6 | 框架内部错误（发现/运行阶段） |
| 7 | 结果文件写入失败（本次结果不可信） |

接进 CI 时，**只把 0 当作通过**。

## 回归检查（改动 xat 或业务包之后）

```bash
python -m unittest discover -s tests -v
```

约 1 分钟，全部测试在本机完成，不依赖外部服务。仓库的 CI（`.github/workflows/ci.yml`）在 Linux 与 Windows、Python 3.11 到 3.13 上运行同一条命令。

## 目录

```text
prototype/
  xat/                 框架内核（改动需要跑回归）
  examples/
    demo.py            一键演示
    order_service.py   示例被测服务 1（信封响应、Bearer token）
    users_service.py   示例被测服务 2（先登录、HMAC 签名、无信封）
    biz_orders/        示例业务包 1 + 用例
    biz_users/         示例业务包 2 + 用例
  tests/               框架自身的测试
docs/
  INTEGRATION.md       接入自己的业务：改哪几处
  SUPPORT.md           支持范围与已知限制
  portability/         设计文档与决策记录（历史材料，选型试用无需阅读）
  reviews/             评审与风险分析
```
