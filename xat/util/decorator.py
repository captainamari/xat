"""同步函数/方法的有界内存缓存；只有显式装饰的函数使用缓存。"""
from copy import deepcopy
from functools import lru_cache, wraps
import inspect


class _InstanceKey:
    """方法接收者按身份区分，避免 TestCase 的值相等导致跨用例共享。"""
    def __init__(self, value):
        self.value = value

    def __hash__(self):
        return id(self.value)

    def __eq__(self, other):
        return isinstance(other, _InstanceKey) and self.value is other.value


def memoize(function=None, *, maxsize=128):
    """按完整参数缓存，同义调用归一化；结果存入及返回时均 deepcopy。

    支持 @memoize、@memoize()、@memoize(maxsize=N)，memorize 为同义入口。
    普通参数必须可哈希，返回值必须可 deepcopy；异常不缓存。
    self/cls 按身份区分，缓存最多保留 maxsize 项；0 表示不保存缓存。
    提供 cache_clear/cache_info；不提供 TTL 或跨进程持久化。
    """
    if type(maxsize) is not int or maxsize < 0:
        raise ValueError("maxsize 必须是非负整数")

    def decorate(func):
        if (inspect.iscoroutinefunction(func) or inspect.isgeneratorfunction(func)
                or inspect.isasyncgenfunction(func)):
            raise TypeError("memoize 仅支持同步非生成器函数")
        signature = inspect.signature(func)
        parameters = list(signature.parameters.values())
        receiver = parameters[0].name if (parameters and parameters[0].name in ("self", "cls")
            and parameters[0].kind in (inspect.Parameter.POSITIONAL_ONLY,
                                      inspect.Parameter.POSITIONAL_OR_KEYWORD)) else None

        @lru_cache(maxsize=maxsize, typed=True)
        def cached(*args, **kwargs):
            if receiver:
                args = (args[0].value, *args[1:])
            return deepcopy(func(*args, **kwargs))

        @wraps(func)
        def wrapper(*args, **kwargs):
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            if receiver:
                bound.arguments[receiver] = _InstanceKey(bound.arguments[receiver])
            return deepcopy(cached(*bound.args, **dict(sorted(bound.kwargs.items()))))

        wrapper.cache_clear = cached.cache_clear
        wrapper.cache_info = cached.cache_info
        return wrapper

    return decorate if function is None else decorate(function)


memorize = memoize
