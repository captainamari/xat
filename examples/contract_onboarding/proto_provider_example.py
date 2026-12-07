"""大厂 IDL / Protobuf 团队接入参考：实现与 JsonTemplateProvider 相同的 ContractProvider 协议。

说明（无需安装 protobuf 即可运行参考；实际使用时可按需安装 `pip install xat[proto]`）：
  1. 请求构造错误抛 RequestContractError（xat 自动归类为 SCRIPT_ERROR）；
  2. 响应校验失败抛 ResponseContractError（xat 自动归类为 ASSERT_ERROR）。
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from xat import OMIT, RequestContractError, ResponseContractError


class ProtoLikeContractProvider:
    """演示如何将团队自有的强类型 Req/Resp 注册表适配到 xat.ContractProvider。"""

    def __init__(self, registry: dict[tuple[str, str], dict[str, Any]]):
        self._registry = deepcopy(registry)

    def build_request(
        self,
        module: str,
        api: str,
        patch: dict[str, Any] | None = None,
        *,
        strict: bool = True,
    ) -> dict[str, Any]:
        key = (module, api)
        if key not in self._registry:
            raise RequestContractError(f"IDL 注册表中不存在接口：{module}.{api}")
        schema = self._registry[key]
        result = deepcopy(schema["defaults"])
        allowed_types = schema.get("types", {})

        for field, value in (patch or {}).items():
            if value is OMIT:
                result.pop(field, None)
                continue
            if strict:
                if field not in result and field not in allowed_types:
                    raise RequestContractError(f"Proto Req {module}.{api} 不存在字段：{field}")
                expected_type = allowed_types.get(field)
                if expected_type is not None and not isinstance(value, expected_type):
                    raise RequestContractError(
                        f"Proto Req {module}.{api}.{field} 类型不匹配：期望 {expected_type.__name__}，实际 {type(value).__name__}"
                    )
                if expected_type is int and isinstance(value, bool):
                    raise RequestContractError(f"Proto Req {module}.{api}.{field} 不接受布尔值作为整数")
            result[field] = deepcopy(value)
        return result

    def validate_response(self, module: str, api: str, body: Any) -> None:
        key = (module, api)
        if key not in self._registry:
            raise RequestContractError(f"IDL 注册表中不存在接口：{module}.{api}")
        required = self._registry[key].get("response_required", ())
        if required and (not isinstance(body, dict) or any(f not in body for f in required)):
            missing = [f for f in required if not isinstance(body, dict) or f not in body]
            raise ResponseContractError(f"Proto Resp {module}.{api} 缺少必填字段：{', '.join(missing)}")


if __name__ == "__main__":
    provider = ProtoLikeContractProvider({
        ("pay.inventory", "Reserve"): {
            "defaults": {"sku": "SKU-001", "quantity": 1, "request_id": "req-default"},
            "types": {"sku": str, "quantity": int, "request_id": str},
            "response_required": ["code", "reservation_id"],
        }
    })
    print("正向请求：", provider.build_request("pay.inventory", "Reserve", {"quantity": 3}))
    print("负向请求：", provider.build_request("pay.inventory", "Reserve", {"quantity": "3"}, strict=False))
