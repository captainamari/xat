"""验证库接入和 CLI 日志，不依赖第三方日志服务。"""
import io
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from xat import JsonView, configure_logging, get_logger
import xat.log as log_module


class LoggingTests(unittest.TestCase):
    def setUp(self):
        self.logger = logging.getLogger("xat")
        old = (self.logger.handlers[:], self.logger.level, self.logger.propagate,
               log_module._console_handler)
        def restore():
            self.logger.handlers, level, self.logger.propagate, log_module._console_handler = old
            self.logger.setLevel(level)
        self.addCleanup(restore)
        self.output = io.StringIO()

    def test_styles_custom_format_and_date_format(self):
        configure_logging(stream=self.output, style="simple", color="never")
        get_logger("orders").info("created")
        self.assertEqual(self.output.getvalue(), "[orders] [INFO] created\n")
        self.output.seek(0); self.output.truncate()
        configure_logging(stream=self.output, fmt="%(asctime)s|%(prefix)s|%(message)s",
                          datefmt="YEAR=%Y", color="never")
        get_logger("orders").info("custom")
        self.assertRegex(self.output.getvalue(), r"^YEAR=\d{4}\|orders\|custom\n$")

    def test_auto_color_respects_stream_and_environment(self):
        class Terminal(io.StringIO):
            def isatty(self): return True
        with patch.dict(os.environ, {}, clear=True):
            for stream, expected in ((Terminal(), True), (io.StringIO(), False)):
                configure_logging(stream=stream)
                get_logger().warning("color")
                self.assertEqual("\033[33m" in stream.getvalue(), expected)
            for setting in ({"NO_COLOR": ""}, {"TERM": "dumb"}):
                with patch.dict(os.environ, setting):
                    stream = Terminal()
                    configure_logging(stream=stream)
                    get_logger().error("plain")
                    self.assertNotIn("\033[", stream.getvalue())

    def test_forced_color_levels_override_and_plain_handler(self):
        plain = io.StringIO()
        self.logger.addHandler(logging.StreamHandler(plain))
        configure_logging("DEBUG", stream=self.output, style="simple", color="always")
        log = get_logger("orders")
        for level, code in (("debug", 36), ("info", 32), ("warning", 33),
                            ("error", 31), ("critical", 35)):
            getattr(log, level)(level)
            self.assertIn(f"\033[{code}m", self.output.getvalue())
        log.info("highlight %s", "order", extra={"color": "blue"})
        self.assertIn("\033[34m[orders] [INFO] highlight order\033[0m", self.output.getvalue())
        self.assertNotIn("\033[", plain.getvalue())
        configure_logging(stream=self.output, color="never")
        self.output.seek(0); self.output.truncate()
        log.info("plain", extra={"color": "red"})
        self.assertNotIn("\033[", self.output.getvalue())
        with self.assertRaises(ValueError): log.info("bad", extra={"color": "unknown"})

    def test_json_view_logging_and_invalid_config_preserves_handler(self):
        configure_logging(stream=self.output, color="never")
        log = get_logger("orders")
        log.info(JsonView({"订单": [{"amount": 100}]}))
        log.info("response: %s", JsonView({"ok": True}))
        self.assertIn("订单", self.output.getvalue())
        self.assertIn("100", self.output.getvalue())
        self.assertIn("response: JsonView", self.output.getvalue())
        old = log_module._console_handler
        for kwargs in ({"style": "unknown"}, {"color": True}, {"fmt": "%(invalid"},
                       {"level": "invalid"}):
            with self.assertRaises((ValueError, TypeError)):
                configure_logging(stream=self.output, **kwargs)
            self.assertIs(log_module._console_handler, old)
        log.info("still configured")
        self.assertIn("still configured", self.output.getvalue())

    def test_cli_styles_and_color_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "test_style.py"
            file.write_text('''from xat import BaseCase, get_logger
get_logger("import").info("loaded")
class Case(BaseCase):
    def test_log(self): self.log.warning("business warning")
''')
            for mode in ("auto", "always", "never"):
                p = subprocess.run([sys.executable, "-m", "xat", "run", str(file),
                                    "--log-style", "simple", "--color", mode],
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn("[import] [INFO] loaded", p.stderr)
                self.assertEqual("\033[" in p.stderr, mode == "always")
            p = subprocess.run([sys.executable, "-m", "xat", "run", str(file),
                                "--color", "invalid"], capture_output=True, text=True)
            self.assertEqual(p.returncode, 2)

    def test_import_does_not_reconfigure_host_logging(self):
        code = """
import logging
root = logging.getLogger()
handler = logging.StreamHandler()
root.addHandler(handler)
root.setLevel(logging.ERROR)
other = logging.getLogger('business')
other.setLevel(logging.DEBUG)
import xat
assert root.handlers == [handler]
assert root.level == logging.ERROR
assert not other.disabled and other.level == logging.DEBUG
assert not any(isinstance(h, logging.StreamHandler) for h in logging.getLogger('xat').handlers)
"""
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_configuration_is_idempotent_and_preserves_other_handlers(self):
        external = logging.NullHandler()
        self.logger.addHandler(external)
        root_handlers = logging.getLogger().handlers[:]
        configure_logging("INFO", stream=self.output)
        configure_logging("INFO", stream=self.output)
        get_logger("orders").info("one record")
        self.assertEqual(self.output.getvalue().count("one record"), 1)
        self.assertIn(external, self.logger.handlers)
        self.assertEqual(logging.getLogger().handlers, root_handlers)

    def test_all_levels_structured_values_and_exception_trace(self):
        configure_logging("DEBUG", stream=self.output)
        log = get_logger("订单")
        for level in ("debug", "info", "warning", "error", "critical"):
            getattr(log, level)({"阶段": level, "values": [1, 2]})
        log.info("订单 %s", "A-1")
        log.info(["中文", {"ok": True}])
        log.info(("tuple", 1))
        try:
            raise ValueError("example failure")
        except ValueError:
            log.exception("failed")
        output = self.output.getvalue()
        for text in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "订单 A-1",
                     "中文", "tuple", "Traceback", "ValueError: example failure"):
            self.assertIn(text, output)

    def test_caller_location_extra_and_plain_logger_are_supported(self):
        configure_logging("INFO", stream=self.output)
        records = []
        class Collector(logging.Handler):
            def emit(self, record): records.append(record)
        self.logger.addHandler(Collector())
        line = sys._getframe().f_lineno + 1
        get_logger("scope").info("record", extra={"order_id": 12})
        self.assertEqual(records[0].pathname, __file__)
        self.assertEqual(records[0].lineno, line)
        self.assertEqual(records[0].order_id, 12)
        self.assertEqual(records[0].prefix, "scope")
        get_logger("scope").info("no extra fields", extra=None)
        self.assertIn("no extra fields", self.output.getvalue())
        logging.getLogger("xat.worker").warning("plain standard logger")
        self.assertIn("plain standard logger", self.output.getvalue())

    def test_cli_configures_logs_before_import_and_respects_level(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "test_log.py"
            file.write_text('''from xat import BaseCase, logger
logger.info("IMPORT_INFO")
class Case(BaseCase):
    desc = "业务说明"
    def setup(self, context): self.log.info("SETUP_INFO")
    def test_logging(self): self.log.debug("BODY_DEBUG")
    def teardown(self, context): self.log.info("TEARDOWN_INFO")
''')
            for level in ("INFO", "DEBUG", "ERROR"):
                p = subprocess.run([sys.executable, "-m", "xat", "run", str(file), "-v",
                                    "--log-level", level], cwd=tmp,
                                   env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                                   capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual("BODY_DEBUG" in p.stderr, level == "DEBUG")
                self.assertEqual("IMPORT_INFO" in p.stderr, level != "ERROR")
                self.assertEqual("SETUP_INFO" in p.stderr, level != "ERROR")
                self.assertEqual("TEARDOWN_INFO" in p.stderr, level != "ERROR")
                self.assertIn("业务说明", p.stderr)
