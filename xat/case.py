"""unittest 用例骨架、独立上下文与用例日志。"""
from collections.abc import Mapping
from copy import deepcopy
import json
import os
import unittest

from xat.log import get_logger


class CaseContext(dict):
    """字典上下文；get_global 依次读取环境变量、当前字典、默认值。"""

    def get_global(self, name, default=None):
        if not isinstance(name, str):
            raise TypeError("上下文变量名必须是字符串")
        if name in os.environ:
            return os.environ[name]
        return self.get(name, default)


class BaseCase(unittest.TestCase):
    """每个 test_* 方法一份 context，使用原生 unittest 生命周期与清理机制。

    可覆盖 setup(context)/teardown(context)，或使用原生 setUp()/tearDown()。
    setup 失败时仍执行已登记的 addCleanup；不要覆盖 unittest 的 run()。
    context 注入值须可 deepcopy；连接等资源在 setup 中创建并登记清理。
    """

    name = ""
    desc = ""

    def __init__(self, methodName="runTest", *, context=None):
        super().__init__(methodName)
        if context is not None and not isinstance(context, Mapping):
            raise TypeError("context 必须是映射或 None")
        self.context = CaseContext(deepcopy(dict(context)) if context is not None else {})
        self.log = get_logger("case")

    def _run_phase(self, phase, call, *args, **kwargs):
        result = getattr(self, '_xat_result', None)
        if result is None:
            return call(*args, **kwargs)
        result.phase_start(phase)
        before = len(result._case.issues)
        try:
            value = call(*args, **kwargs)
        except unittest.SkipTest:
            result.phase_end(phase, '跳过')
            raise
        except BaseException:
            result.phase_end(phase, '异常退出')
            raise
        else:
            result.phase_end(phase, '结束（有执行备注或失败）' if len(result._case.issues) > before else '完成')
            return value

    def _callSetUp(self):
        return self._run_phase('SETUP', super()._callSetUp)

    def _callTestMethod(self, method):
        return self._run_phase('TEST', super()._callTestMethod, method)

    def _callTearDown(self):
        return self._run_phase('TEARDOWN', super()._callTearDown)

    def _callCleanup(self, function, /, *args, **kwargs):
        return self._run_phase('CLEANUP', super()._callCleanup, function, *args, **kwargs)

    @classmethod
    def class_id(cls):
        """返回类的完整标识（模块名.限定类名）；单条测试方法标识使用 self.id()。"""
        return cls.__module__ + "." + cls.__qualname__

    def shortDescription(self):
        return super().shortDescription() or self.desc or self.name or None

    def setUp(self):
        self.setup(self.context)

    def tearDown(self):
        self.teardown(self.context)

    def setup(self, context):
        """在每个测试方法执行前准备条件。"""

    def teardown(self, context):
        """setup 成功后，无论测试通过或失败都执行。"""


def is_case_class(obj):
    """判断框架用例类，包括间接子类，排除 BaseCase 自身及实例。"""
    return isinstance(obj, type) and obj is not BaseCase and issubclass(obj, BaseCase)


def _normalize_meta_seq(values, field_name):
    if values is None:
        return ()
    if isinstance(values, str):
        values = (values,)
    if not isinstance(values, (list, tuple, set, frozenset)):
        raise TypeError(f"{field_name} 必须是字符串序列")
    seen = []
    for item in values:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{field_name} 中的每一项必须是非空字符串")
        cleaned = item.strip()
        if cleaned not in seen:
            seen.append(cleaned)
    return tuple(seen)


def case_meta(*, playbook_id=None, kb_refs=(), tags=(), **extra):
    """为 BaseCase 子类或 test_* 方法附加结构化业务元数据（供报告与 AI 诊断关联）。"""
    meta = {}
    if playbook_id is not None:
        if not isinstance(playbook_id, str) or not playbook_id.strip():
            raise ValueError("playbook_id 必须是非空字符串")
        meta["playbook_id"] = playbook_id.strip()
    refs = _normalize_meta_seq(kb_refs, "kb_refs")
    if refs:
        meta["kb_refs"] = list(refs)
    tag_list = _normalize_meta_seq(tags, "tags")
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

    def decorate(target):
        existing = target.__dict__.get("_xat_meta") if isinstance(target, type) else getattr(target, "_xat_meta", None)
        merged = _merge_meta(existing or {}, meta)
        setattr(target, "_xat_meta", merged)
        return target

    return decorate


def _merge_meta(base, override):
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


def get_case_meta(test):
    """读取测试实例的类级与方法级元数据并合并；未声明时返回空字典。"""
    merged = {}
    for cls in reversed(type(test).__mro__):
        cls_meta = cls.__dict__.get("_xat_meta")
        if isinstance(cls_meta, dict):
            merged = _merge_meta(merged, cls_meta)
    method_name = getattr(test, "_testMethodName", None)
    if method_name:
        method = getattr(test, method_name, None)
        method_meta = getattr(method, "_xat_meta", None)
        if isinstance(method_meta, dict):
            merged = _merge_meta(merged, method_meta)
    return merged

