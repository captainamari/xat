"""隔离发现或执行一个文件/方法；不跨进程传递 TestCase 或 Session。"""
import json
import os
from pathlib import Path
import signal
import sys
import unittest

from xat._discovery import collect_files
from xat._deadline import ProgressReporter
from xat.log import configure_logging
from xat._http_log import configure_http_logging
from xat.runner import RunRequest, _execute_files


def main():
    path, report, verbose, level, style, color, http_log, mode, case_id = sys.argv[1:]
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    configure_http_logging(http_log)
    configure_logging(level, style=style, color=color)
    options = RunRequest(paths=[path], verbose=verbose == "1", http_log=http_log,
                         case_timeout=float(os.environ.get("XAT_WORKER_CASE_TIMEOUT", "300")))
    if mode == "discover":
        suite = collect_files([Path(path)])
        errors = [test for test in suite if hasattr(test, "_xat_import_path")]
        if errors:
            result = _execute_files([Path(path)], options, suite=unittest.TestSuite(errors))
            manifest = {"schema_version": 1, "file": path, "case_ids": [], "error_report": result.to_dict()}
        else:
            ids = [test.id() for test in suite]
            if len(ids) != len(set(ids)):
                raise ValueError("测试方法标识重复")
            manifest = {"schema_version": 1, "file": path, "case_ids": ids, "error_report": None}
        Path(report).write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        return 0
    if mode not in ("case", "file"):
        raise ValueError("未知 worker 任务")
    progress = ProgressReporter(report + ".progress", path, mode, case_id)
    result = _execute_files([Path(path)], options, case_id=case_id if mode == "case" else None, progress=progress)
    result.write_json(report)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
