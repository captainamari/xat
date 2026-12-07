"""契约模板与请求/响应校验层：核心零额外依赖，可选扩展 jsonschema / pydantic / protobuf。"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any, Protocol


class _OmitType:
    """在 patch 中标记显式删除模板字段，用于负向缺参测试。"""

    def __repr__(self) -> str:
        return "OMIT"


OMIT = _OmitType()


class ContractError(Exception):
    """契约相关异常基类。"""


class RequestContractError(ContractError, ValueError):
    """契约定义缺失、加载失败或请求拼装不合法（归类为 SCRIPT_ERROR）。"""


class ResponseContractError(ContractError, AssertionError):
    """响应体不符合契约必填路径、字段类型或 Schema（继承 AssertionError，归类为 ASSERT_ERROR）。"""


class ContractProvider(Protocol):
    """契约提供方协议：业务团队可按 JSON / OpenAPI / Protobuf 实现。"""

    def build_request(
        self,
        module: str,
        api: str,
        patch: dict[str, Any] | None = None,
        *,
        strict: bool = True,
    ) -> dict[str, Any]: ...

    def validate_response(self, module: str, api: str, body: Any) -> None: ...


_TYPE_ALIASES = {
    "str": "str",
    "string": "str",
    "int": "int",
    "integer": "int",
    "float": "float",
    "number": "number",
    "bool": "bool",
    "boolean": "bool",
    "dict": "dict",
    "object": "dict",
    "list": "list",
    "array": "list",
    "null": "null",
    "none": "null",
    "any": "any",
}


def _normalize_type_names(spec: str | list[str] | tuple[str, ...]) -> tuple[str, ...]:
    items = (spec,) if isinstance(spec, str) else tuple(spec)
    if not items or any(not isinstance(item, str) for item in items):
        raise ValueError(f"无效的类型声明：{spec!r}")
    normalized = []
    for item in items:
        key = item.strip().lower()
        if key not in _TYPE_ALIASES:
            raise ValueError(f"不支持的契约类型名：{item!r}")
        normalized.append(_TYPE_ALIASES[key])
    return tuple(dict.fromkeys(normalized))


def _matches_type_name(value: Any, type_name: str) -> bool:
    if type_name == "any":
        return True
    if type_name == "null":
        return value is None
    if type_name == "bool":
        return type(value) is bool
    if type_name == "int":
        return type(value) is int
    if type_name in ("float", "number"):
        return type(value) in (int, float)
    if type_name == "str":
        return isinstance(value, str)
    if type_name == "dict":
        return isinstance(value, dict)
    if type_name == "list":
        return isinstance(value, list)
    return False


def _matches_any_type(value: Any, allowed: tuple[str, ...]) -> bool:
    return any(_matches_type_name(value, name) for name in allowed)


def _infer_template_type(template_value: Any) -> str | None:
    if template_value is None:
        return None
    if type(template_value) is bool:
        return "bool"
    if type(template_value) is int:
        return "int"
    if type(template_value) is float:
        return "number"
    if isinstance(template_value, str):
        return "str"
    if isinstance(template_value, dict):
        return "dict"
    if isinstance(template_value, list):
        return "list"
    return None


def _apply_patch(
    template: Any,
    patch: Any,
    *,
    strict: bool,
    path: str,
    rel_path: str = "",
    request_types: dict[str, tuple[str, ...]] | None = None,
) -> Any:
    if not isinstance(patch, dict):
        return deepcopy(patch)
    if not isinstance(template, dict):
        if strict:
            raise RequestContractError(f"契约字段类型不匹配，预期非对象：{path}")
        return deepcopy(patch)
    result = deepcopy(template)
    for key, value in patch.items():
        field_path = f"{path}.{key}" if path else str(key)
        field_rel = f"{rel_path}.{key}" if rel_path else str(key)
        if value is OMIT:
            if strict and key not in result:
                raise RequestContractError(f"契约中不存在可移除字段：{field_path}")
            result.pop(key, None)
            continue
        if strict and key not in result:
            raise RequestContractError(f"契约中未声明的字段：{field_path}（负向测试可传 strict=False）")

        current = result.get(key)
        if isinstance(value, dict) and isinstance(current, dict):
            result[key] = _apply_patch(
                current,
                value,
                strict=strict,
                path=field_path,
                rel_path=field_rel,
                request_types=request_types,
            )
            continue

        if strict:
            if request_types and field_rel in request_types:
                allowed = request_types[field_rel]
                if not _matches_any_type(value, allowed):
                    raise RequestContractError(
                        f"契约字段类型不匹配：{field_path}，期望 {'|'.join(allowed)}，"
                        f"实际 {type(value).__name__}（负向测试可传 strict=False）"
                    )
            else:
                expected = _infer_template_type(current)
                if expected is not None and not _matches_type_name(value, expected):
                    raise RequestContractError(
                        f"契约字段类型不匹配：{field_path}，期望 {expected}，"
                        f"实际 {type(value).__name__}（负向测试可传 strict=False）"
                    )

        result[key] = deepcopy(value)
    return result


def _resolve_path_values(body: Any, path_expr: str) -> tuple[list[tuple[str, Any]], list[str]]:
    """解析点路径与列表路径（如 'data.order.id'、'items[].sku'），返回匹配值列表与缺失路径列表。"""
    segments = [seg for seg in path_expr.split(".") if seg]
    missing: list[str] = []
    matches: list[tuple[str, Any]] = []

    def walk(node: Any, idx: int, trace: str) -> None:
        if idx >= len(segments):
            matches.append((trace, node))
            return
        seg = segments[idx]
        is_list_seg = seg.endswith("[]")
        key = seg[:-2] if is_list_seg else seg
        if not isinstance(node, dict) or key not in node:
            missing.append(f"{trace}.{seg}" if trace else seg)
            return
        nxt = node[key]
        nxt_trace = f"{trace}.{key}" if trace else key
        if is_list_seg:
            if not isinstance(nxt, list):
                missing.append(f"{nxt_trace} (期望数组)")
                return
            for i, elem in enumerate(nxt):
                walk(elem, idx + 1, f"{nxt_trace}[{i}]")
        else:
            walk(nxt, idx + 1, nxt_trace)

    walk(body, 0, "")
    return matches, missing


def validate_pydantic(model_cls: type, body: Any) -> Any:
    """可选 Pydantic 响应校验辅助（需安装 xat[schema]）；校验失败抛 ResponseContractError。"""
    try:
        from pydantic import ValidationError
    except ImportError as exc:
        raise RequestContractError("使用 Pydantic 校验需要安装可选依赖：pip install xat[schema]") from exc
    try:
        return model_cls.model_validate(body)
    except ValidationError as exc:
        raise ResponseContractError(f"Pydantic 响应契约校验失败：{exc}") from exc


class JsonTemplateProvider:
    """基于 JSON 基准模板的零外部依赖契约提供方。

    支持：
    - 差异 Patch + OMIT 显式缺参 + strict=True 未知字段与标量/结构类型拦截；
    - response_required：顶层、嵌套点路径（data.order.id）与数组项路径（items[].sku）必填校验；
    - response_types / request_types：零依赖字段类型校验；
    - response_schema：可选 JSON Schema 校验（需安装 xat[schema]）。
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
            if not isinstance(required, (list, tuple)) or any(
                not isinstance(field, str) or not field.strip() for field in required
            ):
                raise ValueError("response_required 必须是非空字符串列表")

        for type_field in ("request_types", "response_types"):
            mapping = spec.get(type_field)
            if mapping is not None:
                if not isinstance(mapping, dict):
                    raise ValueError(f"{type_field} 必须是字典")
                for field_path, type_spec in mapping.items():
                    if not isinstance(field_path, str) or not field_path.strip():
                        raise ValueError(f"{type_field} 的字段路径必须是非空字符串")
                    _normalize_type_names(type_spec)

        schema = spec.get("response_schema")
        if schema is not None and not isinstance(schema, dict):
            raise ValueError("response_schema 必须是字典")

        self._contracts[(module, api)] = deepcopy(spec)

    @classmethod
    def from_file(cls, path: str | Path) -> "JsonTemplateProvider":
        """从单个 JSON 文件加载契约。"""
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise RequestContractError("契约文件根节点必须是 JSON 对象")
        provider = cls()
        for module, apis in raw.items():
            if not isinstance(apis, dict):
                raise RequestContractError(f"模块 {module} 下的接口定义必须是对象")
            for api, spec in apis.items():
                try:
                    provider.register(module, api, spec)
                except ValueError as exc:
                    raise RequestContractError(f"契约 {module}.{api} 注册失败：{exc}") from exc
        return provider

    @classmethod
    def from_directory(cls, directory: str | Path) -> "JsonTemplateProvider":
        """递归加载目录下所有 *.json 契约文件并合并（重复接口报错）。"""
        root = Path(directory)
        if not root.is_dir():
            raise RequestContractError(f"契约目录不存在：{root}")
        provider = cls()
        defined_sources: dict[tuple[str, str], Path] = {}
        for file in sorted(root.rglob("*.json")):
            loaded = cls.from_file(file)
            for key, spec in loaded._contracts.items():
                if key in provider._contracts:
                    prev_file = defined_sources[key]
                    raise RequestContractError(
                        f"重复的契约定义 {key[0]}.{key[1]}：同时存在于 {prev_file} 和 {file}"
                    )
                provider._contracts[key] = spec
                defined_sources[key] = file
        return provider

    def get_spec(self, module: str, api: str) -> dict[str, Any]:
        key = (module, api)
        if key not in self._contracts:
            raise RequestContractError(f"未找到契约：{module}.{api}")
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
        raw_types = spec.get("request_types") or {}
        parsed_types = {k: _normalize_type_names(v) for k, v in raw_types.items()}
        return _apply_patch(
            base,
            patch,
            strict=strict,
            path=f"{module}.{api}.request",
            request_types=parsed_types,
        )

    def validate_response(self, module: str, api: str, body: Any) -> None:
        spec = self.get_spec(module, api)

        # 1. 必填路径校验（支持嵌套点路径与数组项路径）
        required = spec.get("response_required")
        if required:
            if not isinstance(body, dict):
                raise ResponseContractError(f"{module}.{api} 响应体不是 JSON 对象，无法校验必填字段")
            all_missing: list[str] = []
            for path_expr in required:
                _, missing = _resolve_path_values(body, path_expr)
                all_missing.extend(missing)
            if all_missing:
                raise ResponseContractError(
                    f"{module}.{api} 响应缺少契约必填字段：{', '.join(all_missing)}"
                )

        # 2. 字段类型校验（零外部依赖）
        response_types = spec.get("response_types")
        if response_types:
            if not isinstance(body, dict):
                raise ResponseContractError(f"{module}.{api} 响应体不是 JSON 对象，无法校验字段类型")
            type_errors: list[str] = []
            for path_expr, expected_spec in response_types.items():
                allowed = _normalize_type_names(expected_spec)
                matches, missing = _resolve_path_values(body, path_expr)
                if missing and not matches:
                    # 仅在字段存在时做类型校验；是否必填由 response_required 决定
                    continue
                for trace, val in matches:
                    if not _matches_any_type(val, allowed):
                        type_errors.append(
                            f"{trace} 期望 {'|'.join(allowed)}，实际 {type(val).__name__} ({val!r})"
                        )
            if type_errors:
                raise ResponseContractError(
                    f"{module}.{api} 响应字段类型不符合契约：{'; '.join(type_errors)}"
                )

        # 3. 可选 JSON Schema 校验（按需安装 xat[schema]）
        schema = spec.get("response_schema")
        if schema is not None:
            try:
                import jsonschema
            except ImportError as exc:
                raise RequestContractError(
                    "使用 response_schema 需要安装可选依赖：pip install xat[schema]"
                ) from exc
            try:
                jsonschema.validate(instance=body, schema=schema)
            except jsonschema.ValidationError as exc:
                loc = ".".join(str(p) for p in exc.absolute_path) or "<root>"
                raise ResponseContractError(
                    f"{module}.{api} 响应不符合 JSON Schema（{loc}）：{exc.message}"
                ) from exc

    def export_manifest(self) -> dict[str, Any]:
        """导出机器可读契约清单，供 ai-test-workflow 等上层工具读取。"""
        modules: dict[str, dict[str, Any]] = {}
        for (module, api), spec in sorted(self._contracts.items()):
            modules.setdefault(module, {})[api] = deepcopy(spec)
        return {"schema_version": 2, "provider": "json_template", "contracts": modules}
