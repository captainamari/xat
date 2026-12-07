"""契约模板与请求/响应校验单元测试。"""
from __future__ import annotations

import json
import pytest

from xat import (
    OMIT,
    JsonTemplateProvider,
    RequestContractError,
    ResponseContractError,
    validate_pydantic,
)


def test_patch_strict_checks_unknown_keys_and_scalar_types():
    provider = JsonTemplateProvider({
        ("orders", "create"): {
            "method": "POST",
            "path": "/orders",
            "request": {
                "sku": "A-1",
                "qty": 1,
                "price": 10.5,
                "vip": False,
                "coupon": None,
                "meta": {"channel": "app"},
            },
            "request_types": {"coupon": ["str", "null"]},
        }
    })

    # 正向差异 patch，返回深拷贝不污染模板
    built = provider.build_request("orders", "create", {"qty": 3, "meta": {"channel": "web"}})
    assert built["qty"] == 3
    assert built["meta"]["channel"] == "web"
    built["meta"]["channel"] = "mutated"
    assert provider.build_request("orders", "create")["meta"]["channel"] == "app"

    # strict=True 拦截未知字段
    with pytest.raises(RequestContractError, match="未声明"):
        provider.build_request("orders", "create", {"unknown": 1})

    # strict=True 拦截标量类型不匹配（int vs str, int vs bool, bool vs int）
    with pytest.raises(RequestContractError, match="类型不匹配"):
        provider.build_request("orders", "create", {"qty": "2"})
    with pytest.raises(RequestContractError, match="类型不匹配"):
        provider.build_request("orders", "create", {"qty": True})
    with pytest.raises(RequestContractError, match="类型不匹配"):
        provider.build_request("orders", "create", {"vip": 1})

    # request_types 约束可空字段
    assert provider.build_request("orders", "create", {"coupon": "SAVE10"})["coupon"] == "SAVE10"
    with pytest.raises(RequestContractError, match="类型不匹配"):
        provider.build_request("orders", "create", {"coupon": 123})

    # strict=False 放行负向测试非法类型与未知字段
    neg = provider.build_request("orders", "create", {"qty": "2", "extra": "x"}, strict=False)
    assert neg["qty"] == "2"
    assert neg["extra"] == "x"

    # OMIT 显式删除必填字段
    omitted = provider.build_request("orders", "create", {"qty": OMIT})
    assert "qty" not in omitted
    with pytest.raises(RequestContractError, match="不存在可移除字段"):
        provider.build_request("orders", "create", {"nope": OMIT})


def test_validate_response_nested_paths_list_items_and_types():
    provider = JsonTemplateProvider({
        ("orders", "detail"): {
            "request": {"id": "1"},
            "response_required": ["code", "data.order.id", "data.items[].sku"],
            "response_types": {
                "code": "int",
                "data.order.id": "str",
                "data.order.total": ["int", "float"],
                "data.items[].qty": "int",
            },
        }
    })

    valid_body = {
        "code": 0,
        "data": {
            "order": {"id": "ORD-1", "total": 200},
            "items": [{"sku": "A-1", "qty": 2}, {"sku": "B-2", "qty": 1}],
        },
    }
    provider.validate_response("orders", "detail", valid_body)

    # 缺失嵌套字段 → ResponseContractError (AssertionError 子类)
    bad_missing = {
        "code": 0,
        "data": {"order": {}, "items": [{"sku": "A-1", "qty": 2}]},
    }
    with pytest.raises(ResponseContractError, match="data.order.id") as exc_info:
        provider.validate_response("orders", "detail", bad_missing)
    assert isinstance(exc_info.value, AssertionError)

    # 数组项缺失字段
    bad_item = {
        "code": 0,
        "data": {"order": {"id": "ORD-1"}, "items": [{"sku": "A-1"}, {}]},
    }
    with pytest.raises(ResponseContractError, match=r"data\.items\[1\]\.sku"):
        provider.validate_response("orders", "detail", bad_item)

    # 响应字段类型错误（含 bool 冒充 int）
    bad_type = {
        "code": True,
        "data": {"order": {"id": "ORD-1", "total": "200"}, "items": [{"sku": "A-1", "qty": "2"}]},
    }
    with pytest.raises(ResponseContractError, match="类型不符合契约"):
        provider.validate_response("orders", "detail", bad_type)


def test_from_directory_and_duplicate_rejected(tmp_path):
    (tmp_path / "a.json").write_text(
        json.dumps({"m": {"op": {"request": {"x": 1}}}}), encoding="utf-8"
    )
    provider = JsonTemplateProvider.from_directory(tmp_path)
    assert provider.list_contracts() == [("m", "op")]
    manifest = provider.export_manifest()
    assert manifest["schema_version"] == 2
    assert "m" in manifest["contracts"]

    (tmp_path / "b.json").write_text(
        json.dumps({"m": {"op": {"request": {"x": 2}}}}), encoding="utf-8"
    )
    with pytest.raises(RequestContractError, match="重复的契约定义"):
        JsonTemplateProvider.from_directory(tmp_path)


def test_optional_pydantic_validation_helper():
    pydantic = pytest.importorskip("pydantic")

    class OrderOut(pydantic.BaseModel):
        id: str
        qty: int

    ok = validate_pydantic(OrderOut, {"id": "o1", "qty": 3})
    assert ok.qty == 3

    with pytest.raises(ResponseContractError, match="Pydantic"):
        validate_pydantic(OrderOut, {"id": "o1", "qty": "not-an-int"})
