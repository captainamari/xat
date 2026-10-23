"""unittest 用例骨架、独立上下文与用例日志。"""
from collections.abc import Mapping
from copy import deepcopy
import os
import unittest

from xat.log import get_logger


class XCaseContext(dict):
    """字典上下文；get_global 依次读取环境变量、当前字典、默认值。"""

    def get_global(self, name, default=None):
        if not isinstance(name, str):
            raise TypeError("上下文变量名必须是字符串")
        if name in os.environ:
            return os.environ[name]
        return self.get(name, default)


class XBaseCase(unittest.TestCase):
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
        self.context = XCaseContext(deepcopy(dict(context)) if context is not None else {})
        self.log = get_logger(self.id())

    @classmethod
    def x_name(cls):
        """类标识；单条测试方法的标识继续使用 self.id()。"""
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


def check_is_case(obj):
    """判断框架用例类，包括间接子类，排除 XBaseCase 自身及实例。"""
    return isinstance(obj, type) and obj is not XBaseCase and issubclass(obj, XBaseCase)
