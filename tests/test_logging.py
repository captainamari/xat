"""验证库接入和 CLI 日志，不依赖第三方日志服务。"""
import io
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from xat import configure_logging, get_logger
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
            file.write_text('''from xat import XBaseCase, x_log
x_log.info("IMPORT_INFO")
class Case(XBaseCase):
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
