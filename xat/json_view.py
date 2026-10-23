"""dict/list 的可变访问视图；字段名保持原样，不改变 JSON 编解码。"""
from copy import copy, deepcopy


class JsonView:
    """包装 dict/list，嵌套容器仍返回视图，标量保留原类型。

    修改会作用于原数据。方法名及下划线开头的字段使用下标访问。
    to_raw() 返回原数据引用；copy/deepcopy 分别复制一层/完整数据。
    """

    __slots__ = ("_data",)
    __hash__ = None

    def __init__(self, data):
        if isinstance(data, JsonView):
            data = data.to_raw()
        if not isinstance(data, (dict, list)):
            raise TypeError("JsonView 需要 dict 或 list")
        object.__setattr__(self, "_data", data)

    @staticmethod
    def _wrap(value):
        return JsonView(value) if isinstance(value, (dict, list)) else value

    @staticmethod
    def _unwrap(value):
        return value.to_raw() if isinstance(value, JsonView) else value

    def _mapping(self):
        if not isinstance(self._data, dict):
            raise TypeError("此操作需要字典视图")
        return self._data

    def __getattr__(self, name):
        data = object.__getattribute__(self, "_data")
        if not name.startswith("_") and isinstance(data, dict) and name in data:
            return self._wrap(data[name])
        raise AttributeError(f"不存在字段：{name}")

    def __setattr__(self, name, value):
        if name.startswith("_") or hasattr(type(self), name):
            raise AttributeError(f"保留名称请使用下标赋值：{name}")
        self._mapping()[name] = self._unwrap(value)

    def __delattr__(self, name):
        if name.startswith("_") or hasattr(type(self), name):
            raise AttributeError(f"保留名称请使用下标删除：{name}")
        data = self._mapping()
        if name not in data:
            raise AttributeError(f"不存在字段：{name}")
        del data[name]

    def __getitem__(self, key):
        return self._wrap(self._data[key])

    def __setitem__(self, key, value):
        if isinstance(self._data, list) and isinstance(key, slice):
            value = [self._unwrap(item) for item in value]
        self._data[key] = self._unwrap(value)

    def __delitem__(self, key):
        del self._data[key]

    def __iter__(self):
        if isinstance(self._data, dict):
            return iter(self._data)
        return (self._wrap(item) for item in self._data)

    def __len__(self):
        return len(self._data)

    def __contains__(self, value):
        return self._unwrap(value) in self._data

    def __eq__(self, other):
        return self._data == self._unwrap(other)

    def __repr__(self):
        return f"JsonView({self._data!r})"

    def __copy__(self):
        return JsonView(copy(self._data))

    def __deepcopy__(self, memo):
        result = object.__new__(JsonView)
        memo[id(self)] = result
        object.__setattr__(result, "_data", deepcopy(self._data, memo))
        return result

    def get(self, key, default=None):
        data = self._mapping()
        return self._wrap(data[key]) if key in data else default

    def keys(self):
        return self._mapping().keys()

    def values(self):
        return (self._wrap(value) for value in self._mapping().values())

    def items(self):
        return ((key, self._wrap(value)) for key, value in self._mapping().items())

    def append(self, value):
        if not isinstance(self._data, list):
            raise TypeError("append 需要列表视图")
        self._data.append(self._unwrap(value))

    def to_raw(self):
        """返回底层 dict/list 的引用，供 requests 或 json 使用。"""
        return self._data
