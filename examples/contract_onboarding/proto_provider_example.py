"""大厂 IDL / Protobuf 团队接入参考：实现与 JsonTemplateProvider 相同的 ContractProvider 协议。

示例说明（无需安装 protobuf 即可阅读；真实团队将 _PROTO_REGISTRY 替换为公司内部
按 (module, api) 查询 generated *_pb2.py 或 IDL 平台接口的逻辑）：
  1. 剧本与测试代码永远只需要提供业务差异字段 patch（JSON/dict）；
  2. Provider 按 (module, api) 取出基准 Req 对象，填充 patch 并校验字段名/类型；
  3. 负向测试传 strict=False 可绕过客户端校验，直接向服务端发送原始非法 JSON/报文。
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from xat import ContractError, OMIT


class ProtoLikeContractProvider:
    """演示如何将团队自有的强类型 Req/Resp 注册表适配到 xat.ContractProvider。

    实际使用 protobuf 时，可将 build_request 内部替换为：
        req_cls = registry.get_request_class(module, api)
        message = req_cls(**default_fields)
        json_format.ParseDict(patch, message, ignore_unknown_fields=not strict)
        return json_format.MessageToDict(message, preserving_proto_field_name=True)
    """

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
            raise ContractError(f"IDL 注册表中不存在接口：{module}.{api}")
        schema = self._registry[key]
        result = deepcopy(schema["defaults"])
        allowed_types = schema.get("types", {})

        for field, value in (patch or {}).items():
            if value is OMIT:
                result.pop(field, None)
                continue
            if strict:
                if field not in result and field not in allowed_types:
                    raise ContractError(f"Proto Req {module}.{api} 不存在字段：{field}")
                expected_type = allowed_types.get(field)
                if expected_type is not None and not isinstance(value, expected_type):
                    # Python 中 bool 是 int 子类，需显式拦截。
                    raise ContractError(
                        f"Proto Req {module}.{api}.{field} 类型不匹配：期望 {expected_type.__name__}，实际 {type(value).__name__}"
                    )
                if expected_type is int and isinstance(value, bool):
                    raise ContractError(f"Proto Req {module}.{api}.{field} 不接受布尔值作为整数")
            result[field] = deepcopy(value)
        return result

    def validate_response(self, module: str, api: str, body: Any) -> None:
        key = (module, api)
        if key not in self._registry:
            raise ContractError(f"IDL 注册表中不存在接口：{module}.{api}")
        required = self._registry[key].get("response_required", ())
        if required and (not isinstance(body, dict) or any(f not in body for f in required)):
            missing = [f for f in required if not isinstance(body, dict) or f not in body]
            raise ContractError(f"Proto Resp {module}.{api} 缺少必填字段：{', '.join(missing)}")


if __name__ == "__main__":
    provider = ProtoLikeContractProvider({
        ("pay.inventory", "Reserve"): {
            "defaults": {"sku": "SKU-001", "quantity": 1, "request_id": "req-default"},
            "types": {"sku": str, "quantity": int, "request_id": str},
            "response_required": ["code", "reservation_id"],
        }
    })
    print("正向请求（只填业务差异字段）：", provider.build_request("pay.inventory", "Reserve", {"quantity": 3}))
    print("负向请求（透传非法类型给服务端校验）：", provider.build_request("pay.inventory", "Reserve", {"quantity": "3"}, strict=False))
