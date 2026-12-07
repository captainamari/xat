"""xat pytest11 原生插件入口：注册 CLI 选项、Marker 映射、内置 Fixture 与五态聚合器。"""
from __future__ import annotations

from pathlib import Path
import pytest

from xat.http_capture import configure_http_logging
from xat.log import configure_logging
from xat.meta import extract_case_meta
from xat.pytest_plugin.collector import XatCollector
from xat.pytest_plugin.fixtures import cleanup, xat_client, xat_session_client

__all__ = ["cleanup", "xat_client", "xat_session_client"]


def _validate_report_path(path_value: str | None, label: str) -> None:
    if not path_value:
        return
    resolved = Path(path_value).resolve()
    if resolved.is_dir():
        raise pytest.UsageError(f"{label} 路径不能是目录：{path_value}")
    if resolved.suffix == ".py":
        raise pytest.UsageError(f"{label} 路径不能覆盖 Python 源码：{path_value}")


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("xat", "xat 契约与 HTTP 业务测试选项")
    group.addoption(
        "--xat-out",
        action="store",
        default=None,
        dest="xat_out",
        metavar="PATH",
        help="将 xat 五态结构化运行结果写入 JSON 文件（失败自动附带原样 HTTP 现场）",
    )
    group.addoption(
        "--xat-junit",
        action="store",
        default=None,
        dest="xat_junit",
        metavar="PATH",
        help="导出 xat 增强 JUnit XML 报告（保留五态错误分类与 @case_meta 属性）",
    )
    group.addoption(
        "--xat-http",
        action="store",
        default="brief",
        choices=("full", "brief", "off"),
        dest="xat_http",
        help="控制台 HTTP 日志档位：brief（默认摘要）/ full（完整报文）/ off（关闭日志，仍保留失败抓包）",
    )
    group.addoption(
        "--xat-log-level",
        action="store",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
        dest="xat_log_level",
        help="xat 业务与 HTTP 日志级别，默认 INFO",
    )


def pytest_configure(config: pytest.Config) -> None:
    _validate_report_path(config.getoption("xat_out", default=None), "--xat-out")
    _validate_report_path(config.getoption("xat_junit", default=None), "--xat-junit")

    config.addinivalue_line(
        "markers",
        "xat_meta(playbook_id=None, kb_refs=(), tags=(), **extra): xat 用例业务元数据",
    )
    configure_http_logging(config.getoption("xat_http", default="brief"))
    configure_logging(config.getoption("xat_log_level", default="INFO"))

    collector = XatCollector(config)
    config._xat_collector = collector  # type: ignore[attr-defined]
    config.pluginmanager.register(collector, name="xat_collector")


def pytest_unconfigure(config: pytest.Config) -> None:
    collector = getattr(config, "_xat_collector", None)
    if collector is not None:
        config.pluginmanager.unregister(collector)
        delattr(config, "_xat_collector")


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """在 pytest 执行 -k/-m 过滤前，将 @case_meta 的 tags 映射为合法 marker 并把 playbook_id 加入关键字匹配。"""
    registered = {
        line.split(":", 1)[0].split("(", 1)[0].strip()
        for line in config.getini("markers")
    }
    for item in items:
        meta = extract_case_meta(item)
        if not meta:
            continue
        playbook_id = meta.get("playbook_id")
        if isinstance(playbook_id, str) and playbook_id:
            item.extra_keyword_matches.add(playbook_id)
            if "-" in playbook_id:
                item.extra_keyword_matches.add(playbook_id.replace("-", "_"))
        for tag in meta.get("tags", ()):
            if not isinstance(tag, str) or not tag:
                continue
            if tag not in registered:
                config.addinivalue_line("markers", f"{tag}: xat @case_meta 标签")
                registered.add(tag)
            item.add_marker(tag)
