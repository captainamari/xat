# 契约模板、诊断元数据与 AI 测试工作流接入（0.7.0）

本文说明新团队如何在 `xat` 上快速搭建「契约请求构造 + 脱敏日志 + JUnit 每日回归 + AI 测试工作流对接」的最小闭环。

## 1. 为什么采用「契约提供方 + 差异字段 Patch」模式

不同团队的接口契约形式不同：
- **大厂 IDL 团队**（如 Protobuf / Thrift）：通常按 `(模块名, 接口名)` 从系统拉取强类型 `Req`，只往里填本次用例关心的业务差异字段；
- **REST / OpenAPI 或中小团队**：通常用 OpenAPI 或一份基准 JSON 请求样本 + 差异覆盖。

`xat.contract` 用统一的 `ContractProvider` 协议屏蔽差异：

```python
from xat import JsonTemplateProvider, OMIT

contracts = JsonTemplateProvider.from_directory("examples/contract_onboarding/contracts")

# 1) 正向场景：只填差异字段，返回深拷贝，不污染模板
req = contracts.build_request("orders", "create_order", {"qty": 3})

# 2) 负向场景（缺必填字段）：用 OMIT 显式移除模板字段
req_missing = contracts.build_request("orders", "create_order", {"qty": OMIT})

# 3) 负向场景（非法类型/未声明字段）：传 strict=False 透传给服务端校验
req_bad_type = contracts.build_request("orders", "create_order", {"qty": "2"}, strict=False)

# 4) 响应最小契约校验
contracts.validate_response("orders", "create_order", resp.json())
```

### 大厂 Protobuf / OpenAPI 团队如何替换为自家契约源？

无需修改 `xat` 内核，只需实现 `ContractProvider` 的两个方法（`build_request` / `validate_response`）。完整参考实现见 [examples/contract_onboarding/proto_provider_example.py](../examples/contract_onboarding/proto_provider_example.py)。

## 2. `@case_meta` 元数据与脱敏 HTTP 失败现场

结合 `ai-test-workflow` 批量生成测试脚本时，可在测试类或方法上附加来源元数据：

```python
from xat import BaseCase, case_meta

@case_meta(tags=("orders", "regression"))
class OrderContractTests(BaseCase):
    @case_meta(playbook_id="PB-ORD-001", kb_refs=("KB-ORD-CREATE-01",), tags=("smoke",))
    def test_create_order_from_contract_template(self):
        ...
```

执行后：
- `CaseResult.meta` 会原样写入 JSON v2 报告（以及 JUnit XML 的 `<properties>`），便于失败时精准反查对应剧本和知识库规则；
- **用例失败时**，`CaseResult.http_exchanges` 会自动附带本次用例最近（最多 20 条）**已脱敏**的 HTTP 请求/响应摘要；**通过的用例保持为空列表**，避免报告膨胀；
- 控制台日志开启 `--redact-http`（或在代码中调用 `configure_http_redactor(default_redactor)`）即可自动脱敏 `Authorization`、`Cookie`、`X-Api-Key`、`token`、`password`、`secret` 等常见敏感字段。

## 3. 异步最终一致性观察：`wait_until`

针对异步落库、消息消费或延迟回调场景，使用有界轮询代替硬编码 `time.sleep`：

```python
from xat import wait_until

order = wait_until(
    lambda: (r := self.api_get_order(order_id)).status_code == 200 and r.json(),
    timeout=5.0,
    interval=0.2,
    description="订单状态收敛为 PAID",
)
```

超时时抛出 `AssertionError`，框架会将其归类为 `ASSERT_ERROR`（业务未收敛），与进程卡死的 `TIMEOUT_ERROR` 明确区分。**只用于只读观察，不要用它重试会产生副作用的写操作。**

## 4. 每日定时回归：筛选与 JUnit XML 导出

```bash
# 先启动本地示例服务
python -m demo.server

# 运行完整接入参考示例（并发 + 脱敏 + JSON v2 + JUnit XML）
xatrun examples/contract_onboarding/test_orders_contract.py -c 2 --redact-http \
  --json-report report.json --junit-xml report.xml

# 只跑冒烟标签（适合 PR 门禁）
xatrun examples/contract_onboarding/test_orders_contract.py --tag smoke -v

# 按 playbook_id 或方法名关键字精准复跑单条失败用例
xatrun examples/contract_onboarding/test_orders_contract.py -k PB-ORD-002 -v
```

完整可执行参考文件：
- [examples/contract_onboarding/contracts/orders.json](../examples/contract_onboarding/contracts/orders.json)
- [examples/contract_onboarding/test_orders_contract.py](../examples/contract_onboarding/test_orders_contract.py)
- [examples/contract_onboarding/proto_provider_example.py](../examples/contract_onboarding/proto_provider_example.py)
