"""缓存键、结果隔离、失效和实例方法行为。"""
import unittest

from xat import XBaseCase, memoize, memorize


class MemoizeTests(unittest.TestCase):
    def test_complete_arguments_defaults_and_call_styles(self):
        calls = []
        @memoize()
        def build(a, b=2, *, mode="normal", **options):
            calls.append((a, b, mode, options))
            return [a, b, mode, options]
        build(1)
        build(a=1, b=2, mode="normal")
        self.assertEqual(build.cache_info().hits, 1)
        build(1, b=3)
        build(1, mode="other")
        build(1, x=4, y=5)
        build(a=1, y=5, x=4)
        self.assertEqual(len(calls), 4)
        self.assertEqual(build.__name__, "build")

    def test_types_and_string_boundaries_do_not_collide(self):
        @memorize
        def identify(a, b=""):
            return type(a).__name__, a, b
        self.assertNotEqual(identify(1), identify("1"))
        self.assertNotEqual(identify(1), identify(True))
        self.assertNotEqual(identify("a_b", "c"), identify("a", "b_c"))
        self.assertEqual(identify.cache_info().misses, 5)

    def test_cache_copies_on_store_and_on_every_return(self):
        source = {"nested": []}
        @memoize
        def template(): return source
        first = template()
        first["nested"].append("caller mutation")
        source["nested"].append("source mutation")
        self.assertEqual(template(), {"nested": []})
        template.cache_clear()
        self.assertEqual(template(), {"nested": ["source mutation"]})

    def test_exceptions_are_not_cached(self):
        calls = []
        @memoize
        def flaky():
            calls.append(1)
            if len(calls) == 1: raise RuntimeError("retry explicitly")
            return 42
        with self.assertRaises(RuntimeError): flaky()
        self.assertEqual(flaky(), 42)
        self.assertEqual(flaky(), 42)
        self.assertEqual(len(calls), 2)

    def test_lru_limit_clear_and_disable(self):
        @memoize(maxsize=2)
        def value(n): return n
        for n in (1, 2, 1, 3, 2): value(n)
        self.assertEqual(value.cache_info().currsize, 2)
        self.assertEqual(value.cache_info().misses, 4)
        value.cache_clear()
        self.assertEqual(value.cache_info().currsize, 0)
        self.assertEqual(value.cache_info().hits, 0)
        @memoize(maxsize=0)
        def uncached(n): return n
        uncached(1); uncached(1)
        self.assertEqual(uncached.cache_info().hits, 0)
        self.assertEqual(uncached.cache_info().currsize, 0)

    def test_equal_and_unhashable_instances_do_not_share_results(self):
        class Client:
            __hash__ = None
            def __eq__(self, other): return isinstance(other, Client)
            def __init__(self, name): self.name = name
            @memoize
            def read(self, key="name"): return self.name, key
        first, second = Client("first"), Client("second")
        self.assertEqual(first, second)
        self.assertEqual(first.read(), ("first", "name"))
        self.assertEqual(first.read(key="name"), ("first", "name"))
        self.assertEqual(second.read(), ("second", "name"))
        self.assertEqual(first.read.cache_info().hits, 1)
        class Case(XBaseCase):
            @memoize
            def read(self): return self.context["value"]
        a, b = Case(context={"value": 1}), Case(context={"value": 2})
        self.assertEqual(a, b)
        self.assertEqual(a.read(), 1)
        self.assertEqual(b.read(), 2)

    def test_classmethod_staticmethod_and_variadic_arguments(self):
        class Parent:
            @classmethod
            @memoize
            def owner(cls): return cls.__name__
            @staticmethod
            @memoize
            def total(*numbers): return sum(numbers)
        class Child(Parent): pass
        self.assertEqual(Parent.owner(), "Parent")
        self.assertEqual(Child.owner(), "Child")
        self.assertEqual(Parent.total(1, 2), 3)
        self.assertEqual(Parent.total(1, 2), 3)
        self.assertEqual(Parent.total.cache_info().hits, 1)

    def test_invalid_calls_fail_before_function_runs(self):
        calls = []
        @memoize
        def value(n): calls.append(n); return n
        for args, kwargs in (((), {}), ((1, 2), {}), ((1,), {"n": 2}), (([],), {})):
            with self.assertRaises(TypeError): value(*args, **kwargs)
        self.assertEqual(calls, [])
        for size in (-1, None, True, "128"):
            with self.assertRaises(ValueError): memoize(maxsize=size)

    def test_async_and_generator_functions_are_rejected(self):
        async def coroutine(): return 1
        def generator(): yield 1
        async def async_generator(): yield 1
        for function in (coroutine, generator, async_generator):
            with self.assertRaises(TypeError): memoize(function)
