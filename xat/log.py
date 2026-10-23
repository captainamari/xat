"""项目日志：标准 logging 适配器，显式配置 xat 自己的控制台输出。"""
import logging
from pprint import pformat

_logger = logging.getLogger("xat")
_logger.addHandler(logging.NullHandler())
_console_handler = None


class _XLogger(logging.LoggerAdapter):
    def process(self, msg, kwargs):
        extra = kwargs.get("extra")
        kwargs["extra"] = {**self.extra, **({} if extra is None else extra)}
        return msg, kwargs

    def log(self, level, msg, *args, **kwargs):
        if not self.isEnabledFor(level):
            return
        if isinstance(msg, (dict, list, tuple)):
            msg = pformat(msg, width=100, sort_dicts=False)
        kwargs["stacklevel"] = kwargs.get("stacklevel", 1) + 1
        super().log(level, msg, *args, **kwargs)


def get_logger(prefix="case"):
    """返回带业务前缀的 LoggerAdapter；支持标准日志方法与 extra。"""
    return _XLogger(_logger, {"prefix": prefix or "case"})


def configure_logging(level=logging.INFO, *, stream=None):
    """配置 xat 控制台日志；重复调用替换自有 handler，不修改 root 或其他 logger。"""
    global _console_handler
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter(
        "[%(prefix)s] %(asctime)s [%(filename)s:%(lineno)d] [%(levelname)s] %(message)s",
        defaults={"prefix": "xat"}))
    _logger.setLevel(level)
    if _console_handler is not None:
        _logger.removeHandler(_console_handler)
        _console_handler.close()
    _logger.addHandler(handler)
    _logger.propagate = False
    _console_handler = handler
    return _logger


x_log = get_logger()
