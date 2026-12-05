"""最小契约模板与请求拼装层；业务团队可按 Protobuf / OpenAPI / JSON 模板接入。"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any, Protocol


class _OmitType:
    """在 patch 中标记需要显式删除模板字段，用于负向必填项校验。"""

    def __repr__(self) -> str:
        return "OMIT"


OMIT = _OmitType()


class ContractError(ValueError):
    """契约不存在、patch 包含未声明字段或响应不符合最小契约约定。"""


class ContractProvider(Protocol):
    """契约提供方协议：按 (module, api) 构造请求体并可选校验响应。"""

    def build_request(
        self,
        module: str,
        api: str,
        patch: dict[str, Any] | None = None,
        *,
        strict: bool = True,
    ) -> dict[str, Any]: ...

    def validate_response(self, module: str, api: str, body: Any) -> None: ...


def _apply_patch(template: Any, patch: Any, *, strict: bool, path: str) -> Any:
    if not isinstance(patch, dict):
        return deepcopy(patch)
    if not isinstance(template, dict):
        if strict:
            raise ContractError(f"契约字段类型不匹配，预期非对象：{path}")
        return deepcopy(patch)
    result = deepcopy(template)
    for key, value in patch.items():
        field_path = f"{path}.{key}" if path else str(key)
        if value is OMIT:
            if strict and key not in result:
                raise ContractError(f"契约中不存在可移除字段：{field_path}")
            result.pop(key, None)
            continue
        if strict and key not in result:
            raise ContractError(f"契约中未声明的字段：{field_path}（负向测试可传 strict=False）")
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _apply_patch(result[key], value, strict=strict, path=field_path)
        elif strict and (isinstance(value, dict) or isinstance(result.get(key), dict)):
            raise ContractError(f"契约字段类型不匹配，预期对象与实际不符：{field_path}")
        else:
            result[key] = deepcopy(value)
    return result


class JsonTemplateProvider:
    """基于 JSON 基准模板的最小契约提供方。

    每个接口由 (module, api) 唯一标识，保存基准请求模板、可选 HTTP 方法/路径、
    以及可选响应必填字段。build_request() 每次返回深拷贝，避免跨用例污染模板。
    """

    def __init__(self, contracts: dict[tuple[str, str], dict[str, Any]] | None = None):
        self._contracts: dict[tuple[str, str], dict[str, Any]] = {}
        if contracts:
            for (module, api), spec in contracts.items():
                self.register(module, api, spec)

    def register(self, module: str, api: str, spec: dict[str, Any]) -> None:
        if not isinstance(module, str) or not module.strip():
            raise ValueError("module 必须是非空字符串")
        if not isinstance(api, str) or not api.strip():
            raise ValueError("api 必须是非空字符串")
        if not isinstance(spec, dict) or not isinstance(spec.get("request"), dict):
            raise ValueError("契约定义必须包含字典类型的 request 模板")
        required = spec.get("response_required")
        if required is not None:
            if (not isinstance(required, (list, tuple))
                    or any(not isinstance(field, str) or not field.strip() for field in required)):
                raise ValueError("response_required 必须是非空字符串列表")
        self._contracts[(module, api)] = deepcopy(spec)

    @classmethod
    def from_file(cls, path: str | Path) -> "JsonTemplateProvider":
        """从单个 JSON 文件加载契约。

        支持结构：
        {
          "orders": {
            "create_order": {
              "method": "POST",
              "path": "/orders",
              "request": {"sku": "A-1", "qty": 1},
              "response_required": ["id", "sku", "qty", "total"]
            }
          }
        }
        """
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ContractError("契约文件根节点必须是 JSON 对象")
        provider = cls()
        for module, apis in raw.items():
            if not isinstance(apis, dict):
                raise ContractError(f"模块 {module} 下的接口定义必须是对象")
            for api, spec in apis.items():
                try:
                    provider.register(module, api, spec)
                except ValueError as exc:
                    raise ContractError(f"契约 {module}.{api} 注册失败：{exc}") from exc
        return provider

    @classmethod
    def from_directory(cls, directory: str | Path) -> "JsonTemplateProvider":
        """从目录加载所有 *.json 契约文件并合并（重复接口名报错）。"""
        root = Path(directory)
        if not root.is_dir():
            raise ContractError(f"契约目录不存在：{root}")
        provider = cls()
        defined_sources = {}
        for file in sorted(root.rglob("*.json")):
            loaded = cls.from_file(file)
            for key, spec in loaded._contracts.items():
                if key in provider._contracts:
                    prev_file = defined_sources[key]
                    raise ContractError(f"重复的契约定义 {key[0]}.{key[1]}：同时存在于 {prev_file} 和 {file}")
                provider._contracts[key] = spec
                defined_sources[key] = file
        return provider

    def get_spec(self, module: str, api: str) -> dict[str, Any]:
        key = (module, api)
        if key not in self._contracts:
            raise ContractError(f"未找到契约：{module}.{api}")
        return deepcopy(self._contracts[key])

    def list_contracts(self) -> list[tuple[str, str]]:
        return sorted(self._contracts)

    def build_request(
        self,
        module: str,
        api: str,
        patch: dict[str, Any] | None = None,
        *,
        strict: bool = True,
    ) -> dict[str, Any]:
        spec = self.get_spec(module, api)
        base = spec["request"]
        if patch is None:
            return base
        if not isinstance(patch, dict):
            raise TypeError("patch 必须是字典或 None")
        return _apply_patch(base, patch, strict=strict, path=f"{module}.{api}.request")

    def validate_response(self, module: str, api: str, body: Any) -> None:
        spec = self.get_spec(module, api)
        required = spec.get("response_required")
        if not required:
            return
        if not isinstance(body, dict):
            raise ContractError(f"{module}.{api} 响应体不是 JSON 对象，无法校验必填字段")
        missing = [field for field in required if field not in body]
        if missing:
            raise ContractError(f"{module}.{api} 响应缺少契约必填字段：{', '.join(missing)}")

    def export_manifest(self) -> dict[str, Any]:
        """导出机器可读契约清单，供 ai-test-workflow 等上层工具读取。"""
        modules: dict[str, dict[str, Any]] = {}
        for (module, api), spec in sorted(self._contracts.items()):
            modules.setdefault(module, {})[api] = deepcopy(spec)
        return {"schema_version": 1, "provider": "json_template", "contracts": modules}
