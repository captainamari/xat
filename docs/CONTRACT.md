# 契约模板、校验与业务扩展指南

`xat.contract` 为接口业务测试与 `ai-test-workflow` 提供统一的契约抽象层：**核心零额外依赖**，同时保留面向 `jsonschema`、`pydantic`、`protobuf` / OpenAPI 的平滑扩展点。

## 1. 异常分层与自动归因

`xat` 将契约异常清晰拆分为两类，自动驱动五态归因：

- `RequestContractError(ContractError, ValueError)`：契约缺失、重复定义，或 `strict=True` 时 patch 包含未声明字段/非法标量类型 → 自动归类为 **`SCRIPT_ERROR`**（指向测试脚本/AI 生成问题）。
- `ResponseContractError(ContractError, AssertionError)`：服务端响应缺少必填字段、字段类型不符或 Schema 校验失败 → 继承 `AssertionError`，自动归类为 **`ASSERT_ERROR`**（指向服务端业务/契约 Bug）。

## 2. 内置 `JsonTemplateProvider`（零外部依赖）

### 契约文件结构

```json
{
  "orders": {
    "create_order": {
      "method": "POST",
      "path": "/orders",
      "request": {
        "sku": "A-1",
        "qty": 1,
        "coupon": null
      },
      "request_types": {
        "coupon": ["str", "null"]
      },
      "response_required": [
        "id",
        "sku",
        "qty",
        "total"
      ],
      "response_types": {
        "id": "str",
        "sku": "str",
        "qty": "int",
        "total": ["int", "float"]
      }
    }
  }
}
```

### 请求构造与负向测试

```python
from xat import JsonTemplateProvider, OMIT

contracts = JsonTemplateProvider.from_directory("contracts/")

# 1. 正向差异 Patch（深拷贝不污染模板；strict=True 同时拦截未知字段与标量类型错误）
req = contracts.build_request("orders", "create_order", {"qty": 3})

# 2. 负向缺参测试：使用 OMIT 显式删除必填字段
req_missing = contracts.build_request("orders", "create_order", {"qty": OMIT})

# 3. 负向非法类型测试：传 strict=False 绕过客户端类型拦截，透传给服务端校验
req_bad_type = contracts.build_request("orders", "create_order", {"qty": "2"}, strict=False)
```

### 嵌套路径与数组项响应校验

`response_required` 与 `response_types` 支持顶层键、嵌套点路径和数组项遍历：

- `"id"`：顶层字段
- `"data.order.id"`：嵌套对象路径
- `"data.items[].sku"`：数组 `data.items` 中每一项的 `sku` 字段

支持的类型别名：`str`/`string`、`int`/`integer`（严格拒绝 `bool`）、`float`/`number`、`bool`/`boolean`、`dict`/`object`、`list`/`array`、`null`/`none`、`any`。

## 3. 可选扩展（按需安装 `extra`，不增加核心负担）

### JSON Schema 校验

安装 `pip install "xat[schema]"` 后，在契约 spec 中直接声明 `response_schema` 即可自动执行 `jsonschema.validate`：

```json
{
  "orders": {
    "create_order": {
      "request": {"sku": "A-1", "qty": 1},
      "response_schema": {
        "type": "object",
        "required": ["id", "total"],
        "properties": {"id": {"type": "string"}, "total": {"type": "integer"}}
      }
    }
  }
}
```

### Pydantic 模型校验

安装 `pip install "xat[schema]"` 后，可使用内置辅助 `validate_pydantic(Model, resp.json())`，校验失败自动转为 `ResponseContractError`（归类为 `ASSERT_ERROR`）。

### 自定义 Protobuf / OpenAPI 契约提供方

实现 `ContractProvider` 协议的 `build_request` 和 `validate_response` 两个方法即可平滑替换，详见 [examples/contract_onboarding/proto_provider_example.py](../examples/contract_onboarding/proto_provider_example.py)。
