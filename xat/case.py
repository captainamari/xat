"""unittest 用例骨架；业务仅需准备、测试、收尾。"""
import unittest


class XBaseCase(unittest.TestCase):
    """每个 test_* 方法一份 context，复用标准 unittest 断言及 addCleanup。

    可以覆盖 setup(context)/teardown(context)，也可以直接使用原生
    setUp()/tearDown()；请选择一种风格，不要覆盖 unittest 的 run()。
    setup 失败时 unittest 不调用 teardown，但仍执行已登记的 addCleanup。
    """

    def __init__(self, methodName="runTest"):
        super().__init__(methodName)
        self.context = {}

    def setUp(self):
        self.setup(self.context)

    def tearDown(self):
        self.teardown(self.context)

    def setup(self, context):
        """在每个测试方法执行前准备条件。"""

    def teardown(self, context):
        """setup 成功后，无论测试通过或失败都执行。"""
