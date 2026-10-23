"""验证业务 JSON 的访问、修改、复制和框架组合行为。"""
import copy
import json
import unittest

from xat import BaseCase, JsonView, memoize


class JsonViewTests(unittest.TestCase):
    def test_nested_attribute_index_and_iteration_agree(self):
        body = JsonView({"data": {"orders": [{"amount": 100}, {"amount": 200}]}})
        self.assertEqual(body.data.orders[0].amount, 100)
        self.assertEqual(body["data"]["orders"][1]["amount"], 200)
        self.assertEqual([order.amount for order in body.data.orders], [100, 200])
        self.assertEqual(list(body), ["data"])
        self.assertEqual(body.get("data").orders[-1].amount, 200)
        self.assertEqual(dict(body.items())["data"].orders[0].amount, 100)
        self.assertEqual(next(iter(body.values())).orders[0].amount, 100)
        self.assertEqual(list(body.keys()), ["data"])

    def test_scalar_values_preserve_types_and_null(self):
        raw = {"zero": 0, "flag": False, "null": None, "text": "中文"}
        body = JsonView(raw)
        for key, value in raw.items():
            self.assertIs(body[key], value)
        self.assertIsNone(body.get("null", "default"))
        self.assertFalse(JsonView([]))
        self.assertFalse(JsonView({}))

    def test_missing_keys_are_strict_and_not_case_converted(self):
        body = JsonView({"orderId": 3})
        with self.assertRaises(AttributeError): _ = body.order_id
        with self.assertRaises(KeyError): _ = body["order_id"]
        with self.assertRaises(IndexError): _ = JsonView([])[0]
        self.assertNotIn("order_id", body)
        self.assertIn("orderId", body)
        sentinel = object()
        self.assertIs(body.get("missing", sentinel), sentinel)
        self.assertEqual(body.to_raw(), {"orderId": 3})

    def test_reserved_and_special_keys_use_brackets(self):
        body = JsonView({"items": [{"id": 1}], "to_raw": "business", "_data": 2,
                         "user-name": "alice", "": 4})
        self.assertTrue(callable(body.items))
        self.assertEqual(body["items"][0].id, 1)
        self.assertEqual(body["to_raw"], "business")
        self.assertEqual(body["_data"], 2)
        self.assertEqual(body["user-name"], "alice")
        self.assertEqual(body[""], 4)
        for name in ("items", "to_raw", "_data"):
            with self.assertRaises(AttributeError): setattr(body, name, 99)
            with self.assertRaises(AttributeError): delattr(body, name)
            body[name] = 99
            self.assertEqual(body[name], 99)

    def test_assignment_and_deletion_update_original(self):
        raw = {"order": {"qty": 1}}
        body = JsonView(raw)
        body.order.qty = 2
        body.new = JsonView({"ok": True})
        body["other"] = JsonView([1])
        self.assertEqual(raw, {"order": {"qty": 2}, "new": {"ok": True}, "other": [1]})
        del body.order.qty
        del body["other"]
        with self.assertRaises(AttributeError): del body.missing
        self.assertEqual(raw, {"order": {}, "new": {"ok": True}})
        self.assertIs(body.to_raw(), raw)
        self.assertIs(JsonView(body).to_raw(), raw)

    def test_list_mutation_slices_and_membership(self):
        raw = [{"qty": 1}]
        body = JsonView(raw)
        body.append(JsonView({"qty": 2}))
        body[0] = JsonView({"qty": 3})
        body[1:] = [JsonView({"qty": 4}), {"qty": 5}]
        self.assertIn(JsonView({"qty": 4}), body)
        self.assertEqual(body[1:].to_raw(), [{"qty": 4}, {"qty": 5}])
        self.assertEqual(len(body), 3)
        del body[::2]
        self.assertEqual(raw, [{"qty": 4}])

    def test_copy_is_shallow_and_deepcopy_is_independent(self):
        source = JsonView({"nested": {"qty": 1}})
        shallow = copy.copy(source)
        shallow.added = True
        self.assertNotIn("added", source)
        shallow.nested.qty = 2
        self.assertEqual(source.nested.qty, 2)
        deep = copy.deepcopy(source)
        deep.nested.qty = 3
        self.assertEqual(source.nested.qty, 2)
        array = JsonView([{"qty": 1}])
        copied = copy.copy(array)
        copied.append(2)
        self.assertEqual(len(array), 1)
        copied[0].qty = 5
        self.assertEqual(array[0].qty, 5)

    def test_deepcopy_preserves_aliases_and_memo(self):
        child = {"qty": 1}
        view = JsonView({"a": child, "b": child})
        copied = copy.deepcopy([view, view])
        self.assertIs(copied[0], copied[1])
        self.assertIs(copied[0].a.to_raw(), copied[0].b.to_raw())
        self.assertIsNot(copied[0].a.to_raw(), child)
        circular = []; circular.append(circular)
        deep = copy.deepcopy(JsonView(circular)).to_raw()
        self.assertIs(deep[0], deep)

    def test_serialization_requires_explicit_raw_and_keeps_strings(self):
        view = JsonView({"name": "中文", "value": "@b64(YQ==)"})
        encoded = json.dumps(view.to_raw(), ensure_ascii=False)
        self.assertIn("中文", encoded)
        self.assertEqual(json.loads(encoded), view.to_raw())
        with self.assertRaises(TypeError): json.dumps(view)

    def test_equality_works_with_unittest_and_views_are_unhashable(self):
        body = JsonView({"a": [1]})
        self.assertEqual(body, {"a": [1]})
        self.assertEqual({"a": [1]}, body)
        self.assertEqual(body, JsonView({"a": [1]}))
        self.assertNotEqual(body, {"a": [2]})
        with self.assertRaises(TypeError): hash(body)

    def test_context_and_memoize_copy_views(self):
        @memoize
        def template(): return JsonView({"order": {"qty": 1}})
        first = template()
        first.order.qty = 9
        self.assertEqual(template().order.qty, 1)
        case = BaseCase(context={"template": first})
        case.context["template"].order.qty = 3
        self.assertEqual(first.order.qty, 9)

    def test_invalid_root_and_operations_fail_clearly(self):
        for value in (None, True, 1, "{}", (1, 2)):
            with self.assertRaises(TypeError): JsonView(value)
        with self.assertRaises(TypeError): JsonView({}).append(1)
        for method in ("get", "keys", "values", "items"):
            with self.assertRaises(TypeError):
                getattr(JsonView([]), method)("key") if method == "get" else getattr(JsonView([]), method)()
