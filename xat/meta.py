"""用例业务元数据装饰器：原生映射到 pytest.mark，支持 -m 布尔过滤与报告透传。"""
from __future__ import annotations

from copy import deepcopy
import json
from typing import Any

import pytest


def _normalize_str_seq(values: Any, field_name: str) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, str):
        values = (values,)
    if not isinstance(values, (list, tuple, set, frozenset)):
        raise TypeError(f"{field_name} 必须是字符串序列")
    seen: list[str] = []
    for item in values:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{field_name} 中的每一项必须是非空字符串")
        cleaned = item.strip()
        if cleaned not in seen:
            seen.append(cleaned)
    return tuple(seen)


def _merge_meta(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(base) if base else {}
    for key, value in (override or {}).items():
        if key in ("kb_refs", "tags") and isinstance(result.get(key), list) and isinstance(value, list):
            combined = list(result[key])
            for item in value:
                if item not in combined:
                    combined.append(item)
            result[key] = combined
        else:
            result[key] = deepcopy(value)
    return result


def case_meta(
    *,
    playbook_id: str | None = None,
    kb_refs: Any = (),
    tags: Any = (),
    **extra: Any,
):
    """为测试函数或测试类附加业务元数据（playbook_id / kb_refs / tags / 自定义字段）。

    原生挂载 pytest.mark.xat_meta；所有 tags 会在收集阶段自动映射为 pytest marker，
    可直接通过 `-m "smoke and not slow"` 过滤，无需重复注册即可避免未知 marker 警告。
    """
    meta: dict[str, Any] = {}
    if playbook_id is not None:
        if not isinstance(playbook_id, str) or not playbook_id.strip():
            raise ValueError("playbook_id 必须是非空字符串")
        meta["playbook_id"] = playbook_id.strip()

    refs = _normalize_str_seq(kb_refs, "kb_refs")
    if refs:
        meta["kb_refs"] = list(refs)

    tag_list = _normalize_str_seq(tags, "tags")
    if tag_list:
        meta["tags"] = list(tag_list)

    for key, value in extra.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("自定义元数据键名必须是非空字符串")
        cleaned_key = key.strip()
        try:
            json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"自定义元数据 {cleaned_key} 必须可 JSON 序列化且不含 NaN/Infinity") from exc
        meta[cleaned_key] = deepcopy(value)

    return pytest.mark.xat_meta(**meta)


def extract_case_meta(item: pytest.Item) -> dict[str, Any]:
    """从 pytest Item 提取并合并模块/类/函数多级 @case_meta 元数据。"""
    merged: dict[str, Any] = {}
    markers = list(item.iter_markers(name="xat_meta"))
    for mark in reversed(markers):
        merged = _merge_meta(merged, dict(mark.kwargs))
    return merged
