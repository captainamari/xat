"""项目日志：标准 logging 适配器，显式配置 xat 自己的控制台输出。"""
import logging
import os
from pprint import pformat

from xat.json_view import JsonView

_logger = logging.getLogger("xat")
_logger.addHandler(logging.NullHandler())
_console_handler = None
_FORMATS = {
    "standard": "[%(prefix)s] %(asctime)s [%(filename)s:%(lineno)d] [%(process)d] [%(levelname)s] %(message)s",
    "simple": "[%(prefix)s] [%(levelname)s] %(message)s",
}
_COLORS = {"red": "\033[31m", "green": "\033[32m", "yellow": "\033[33m",
           "blue": "\033[34m", "magenta": "\033[35m", "cyan": "\033[36m"}
_LEVEL_COLORS = {logging.DEBUG: "cyan", logging.INFO: "green", logging.WARNING: "yellow",
                 logging.ERROR: "red", logging.CRITICAL: "magenta"}


class _ColorFormatter(logging.Formatter):
    def __init__(self, fmt, datefmt, use_color):
        super().__init__(fmt, datefmt=datefmt, defaults={"prefix": "xat"})
        self.use_color = use_color

    def format(self, record):
        text = super().format(record)
        color = _COLORS.get(getattr(record, "color", _LEVEL_COLORS.get(record.levelno)))
        return color + text + "\033[0m" if self.use_color and color else text


class _LoggerAdapter(logging.LoggerAdapter):
    def process(self, msg, kwargs):
        from xat._console import case_context
        context = case_context.get()
        if context and self.extra.get('prefix') != 'http':
            msg = f'{msg} | case={context[0]} | run_id={context[1]}'
        extra = kwargs.get("extra")
        kwargs["extra"] = {**self.extra, **({} if extra is None else extra)}
        if "color" in kwargs["extra"] and kwargs["extra"]["color"] not in _COLORS:
            raise ValueError("color 必须是 red/green/yellow/blue/magenta/cyan")
        return msg, kwargs

    def log(self, level, msg, *args, **kwargs):
        if not self.isEnabledFor(level):
            return
        if isinstance(msg, JsonView):
            msg = msg.to_raw()
        if isinstance(msg, (dict, list, tuple)):
            msg = pformat(msg, width=100, sort_dicts=False)
        kwargs["stacklevel"] = kwargs.get("stacklevel", 1) + 1
        super().log(level, msg, *args, **kwargs)


def get_logger(prefix="case"):
    """返回带业务前缀的 LoggerAdapter；支持标准日志方法与 extra。"""
    return _LoggerAdapter(_logger, {"prefix": prefix or "case"})


def configure_logging(level=logging.INFO, *, stream=None, style="standard", fmt=None,
                      datefmt=None, color="auto"):
    """配置 xat 控制台；fmt 覆盖内置 style，datefmt 使用标准 logging 语义。

    color 为 auto/always/never；auto 仅在终端、无 NO_COLOR 且 TERM 非 dumb 时着色。
    重复调用替换自有 handler，不修改 root、其他 logger 或 stdout/stderr。
    """
    global _console_handler
    if style not in _FORMATS:
        raise ValueError("style 必须是 standard 或 simple")
    if color not in ("auto", "always", "never"):
        raise ValueError("color 必须是 auto、always 或 never")
    handler = logging.StreamHandler(stream)
    use_color = color == "always" or (color == "auto" and
        bool(getattr(handler.stream, "isatty", lambda: False)()) and
        "NO_COLOR" not in os.environ and os.environ.get("TERM") != "dumb")
    handler.setFormatter(_ColorFormatter(_FORMATS[style] if fmt is None else fmt,
                                        datefmt, use_color))
    _logger.setLevel(level)
    if _console_handler is not None:
        _logger.removeHandler(_console_handler)
        _console_handler.close()
    _logger.addHandler(handler)
    _logger.propagate = False
    _console_handler = handler
    return _logger


logger = get_logger()
