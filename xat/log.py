"""项目日志：标准 logging 适配器，不污染 root logger。"""
from __future__ import annotations

import logging
import os
from pprint import pformat

_logger = logging.getLogger("xat")
_logger.addHandler(logging.NullHandler())
_console_handler: logging.Handler | None = None

_FORMATS = {
    "standard": "[%(prefix)s] %(asctime)s [%(filename)s:%(lineno)d] [%(levelname)s] %(message)s",
    "simple": "[%(prefix)s] [%(levelname)s] %(message)s",
}
_COLORS = {
    "red": "\033[31m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "blue": "\033[34m",
    "magenta": "\033[35m",
    "cyan": "\033[36m",
}
_LEVEL_COLORS = {
    logging.DEBUG: "cyan",
    logging.INFO: "green",
    logging.WARNING: "yellow",
    logging.ERROR: "red",
    logging.CRITICAL: "magenta",
}


class _ColorFormatter(logging.Formatter):
    def __init__(self, fmt: str, datefmt: str | None, use_color: bool):
        super().__init__(fmt, datefmt=datefmt, defaults={"prefix": "xat"})
        self.use_color = use_color

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        color = _COLORS.get(getattr(record, "color", _LEVEL_COLORS.get(record.levelno)))
        return f"{color}{text}\033[0m" if self.use_color and color else text


class _LoggerAdapter(logging.LoggerAdapter):
    def process(self, msg, kwargs):
        from xat.http_capture import case_context

        context = case_context.get()
        if context and self.extra.get("prefix") != "http":
            msg = f"{msg} | case={context[0]}"
        extra = kwargs.get("extra")
        kwargs["extra"] = {**self.extra, **({} if extra is None else extra)}
        if "color" in kwargs["extra"] and kwargs["extra"]["color"] not in _COLORS:
            raise ValueError("color 必须是 red/green/yellow/blue/magenta/cyan")
        return msg, kwargs

    def log(self, level, msg, *args, **kwargs):
        if not self.isEnabledFor(level):
            return
        if isinstance(msg, (dict, list, tuple)):
            msg = pformat(msg, width=100, sort_dicts=False)
        kwargs["stacklevel"] = kwargs.get("stacklevel", 1) + 1
        super().log(level, msg, *args, **kwargs)


def get_logger(prefix: str = "case") -> logging.LoggerAdapter:
    """返回带业务前缀的 LoggerAdapter。"""
    return _LoggerAdapter(_logger, {"prefix": prefix or "case"})


def configure_logging(
    level: int | str = logging.INFO,
    *,
    stream=None,
    style: str = "standard",
    fmt: str | None = None,
    datefmt: str | None = None,
    color: str = "auto",
) -> logging.Logger:
    """配置 xat 控制台日志，不修改 root logger。"""
    global _console_handler
    if style not in _FORMATS:
        raise ValueError("style 必须是 standard 或 simple")
    if color not in ("auto", "always", "never"):
        raise ValueError("color 必须是 auto、always 或 never")
    handler = logging.StreamHandler(stream)
    use_color = color == "always" or (
        color == "auto"
        and bool(getattr(handler.stream, "isatty", lambda: False)())
        and "NO_COLOR" not in os.environ
        and os.environ.get("TERM") != "dumb"
    )
    handler.setFormatter(_ColorFormatter(_FORMATS[style] if fmt is None else fmt, datefmt, use_color))
    _logger.setLevel(level)
    if _console_handler is not None:
        _logger.removeHandler(_console_handler)
        _console_handler.close()
    _logger.addHandler(handler)
    _logger.propagate = False
    _console_handler = handler
    return _logger


logger = get_logger()
