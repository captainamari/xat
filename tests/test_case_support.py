"""用例描述、上下文及原生清理语义。"""
import unittest
from unittest.mock import patch

from xat import XBaseCase, XCaseContext, check_is_case


class CaseSupportTests(unittest.TestCase):
    def test_context_is_dict_with_live_environment_precedence(self):
        context = XCaseContext(XAT_TEST_VALUE="local")
        self.assertIsInstance(context, dict)
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(context.get_global("XAT_TEST_VALUE"), "local")
            self.assertEqual(context.get_global("MISSING", "default"), "default")
            self.assertIsNone(context.get_global("MISSING"))
            with patch.dict("os.environ", XAT_TEST_VALUE="environment"):
                self.assertEqual(context.get_global("XAT_TEST_VALUE"), "environment")
            with patch.dict("os.environ", XAT_TEST_VALUE=""):
                self.assertEqual(context.get_global("XAT_TEST_VALUE"), "")
            self.assertEqual(context.get_global("XAT_TEST_VALUE"), "local")
        with self.assertRaises(TypeError):
            context.get_global(123)

    def test_injected_nested_context_is_independent(self):
        class Case(XBaseCase):
            def test_value(self): pass
        initial = {"nested": {"values": []}}
        first = Case("test_value", context=initial)
        second = Case("test_value", context=initial)
        first.context["nested"]["values"].append(1)
        self.assertEqual(second.context["nested"]["values"], [])
        self.assertEqual(initial["nested"]["values"], [])
        self.assertIsInstance(first.context, XCaseContext)
        with self.assertRaises(TypeError):
            Case("test_value", context=[])

    def test_metadata_preserves_method_identity_and_description(self):
        class Case(XBaseCase):
            name = "订单测试"
            desc = "创建订单的业务校验"
            def test_plain(self): pass
            def test_documented(self):
                """具体场景说明。"""
        plain = Case("test_plain")
        self.assertEqual(plain.shortDescription(), Case.desc)
        self.assertEqual(Case("test_documented").shortDescription(), "具体场景说明。")
        self.assertEqual(plain.id(), Case.x_name() + ".test_plain")
        self.assertEqual(plain.log.extra["prefix"], plain.id())
        Case.desc = ""
        self.assertEqual(plain.shortDescription(), Case.name)

    def test_case_detection_includes_indirect_subclasses(self):
        class Parent(XBaseCase): pass
        class Child(Parent): pass
        for value in (Parent, Child):
            self.assertTrue(check_is_case(value))
        for value in (XBaseCase, unittest.TestCase, object, None, {}, Parent()):
            self.assertFalse(check_is_case(value))

    def test_failed_cleanup_keeps_other_cleanup_and_original_failure(self):
        events = []
        class Case(XBaseCase):
            def setup(self, context):
                self.addCleanup(events.append, "last cleanup")
                self.addCleanup(self.fail, "cleanup failed")
            def test_business(self): self.fail("business failed")
            def teardown(self, context): events.append("teardown")
        result = unittest.TestResult()
        Case("test_business").run(result)
        self.assertEqual(events, ["teardown", "last cleanup"])
        self.assertEqual(len(result.failures), 2)
        self.assertIn("business failed", result.failures[0][1])
        self.assertIn("cleanup failed", result.failures[1][1])
