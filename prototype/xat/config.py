"""配置：默认值 < 配置文件（按环境分节）< 环境变量。

配置文件（TOML）：
    [default.orders]
    base_url = "http://localhost:8080"
    [env.test.orders]
    base_url = "http://test.example.com"

键用点号访问：config.get("orders.base_url")。
环境变量覆盖：XAT_ORDERS_BASE_URL（键转大写、点换下划线）。
凭证只从环境变量读取，不放配置文件（Bearer(env=...) 即是这样用的）。
"""
import os

import tomllib  # Python 3.11+

from .errors import ConfigError

_values = {}


def _flatten(prefix, node, out):
    for k, v in node.items():
        key = "%s.%s" % (prefix, k) if prefix else str(k)
        if isinstance(v, dict):
            _flatten(key, v, out)
        else:
            out[key] = v


def load(path=None, env=None):
    """加载配置文件；path 为 None 时只使用环境变量。返回加载的键数。"""
    _values.clear()
    if path is None:
        return 0
    if not os.path.exists(path):
        raise ConfigError("配置文件不存在：%s" % path)
    try:
        with open(path, "rb") as f:
            doc = tomllib.load(f)
    except OSError as e:
        raise ConfigError("配置文件无法读取：%s：%s" % (path, e))
    except Exception as e:  # noqa: BLE001
        raise ConfigError("配置文件解析失败：%s：%s" % (path, e))
    default = _section(path, doc, "default")
    envs = _section(path, doc, "env")
    _flatten("", default, _values)
    if env:
        sect = envs.get(env)
        if sect is None:
            raise ConfigError("配置文件中没有环境 %r" % env)
        if not isinstance(sect, dict):
            raise ConfigError("配置文件 %s：[env.%s] 必须是表（table），实际是 %s" % (path, env, type(sect).__name__))
        _flatten("", sect, _values)
    return len(_values)


def _section(path, doc, name):
    """顶层 default／env 必须是表；结构不对属于用户输入错误，按配置错误报告而不是崩溃。"""
    node = doc.get(name, {})
    if not isinstance(node, dict):
        raise ConfigError("配置文件 %s：顶层 %r 必须是表（table），实际是 %s" % (path, name, type(node).__name__))
    return node


def get(key, default=None):
    env_key = "XAT_" + key.upper().replace(".", "_")
    if env_key in os.environ:
        return os.environ[env_key]
    return _values.get(key, default)


def require(key):
    v = get(key)
    if v is None:
        raise ConfigError("缺少配置 %r（可在配置文件中设置，或设置环境变量 XAT_%s）" % (
            key, key.upper().replace(".", "_")))
    return v
