"""JSON 数据的点号访问包装。

字典键与方法名冲突时（如键名为 get、raw），用下标访问：d["get"]。
"""


def wrap(value):
    if isinstance(value, (dict, list)):
        return Data(value)
    return value


class Data:
    __slots__ = ("_v",)

    def __init__(self, value):
        object.__setattr__(self, "_v", value)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        v = self._v
        if isinstance(v, dict) and name in v:
            return wrap(v[name])
        raise AttributeError("%r 中没有字段 %r（可用字段：%s）" % (
            type(v).__name__, name, ", ".join(map(str, v.keys())) if isinstance(v, dict) else "无"))

    def __getitem__(self, key):
        return wrap(self._v[key])

    def get(self, key, default=None):
        if isinstance(self._v, dict) and key in self._v:
            return wrap(self._v[key])
        return default

    def raw(self):
        return self._v

    def __contains__(self, key):
        return key in self._v

    def __iter__(self):
        for item in self._v:
            yield wrap(item)

    def __len__(self):
        return len(self._v)

    def __bool__(self):
        return bool(self._v)

    def __eq__(self, other):
        return self._v == (other._v if isinstance(other, Data) else other)

    __hash__ = None

    def __repr__(self):
        return "Data(%r)" % (self._v,)
