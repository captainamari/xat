"""并发运行器内部入口：每个新 Python 进程只收集、运行一个文件。"""
import json
from pathlib import Path
import signal
import sys
import unittest

from xat.cli import collect
from xat.log import configure_logging


def main():
    path, report, verbose, level, style, color = sys.argv[1:]
    # 主进程统一响应 Ctrl+C、终止任务，避免子进程输出重复的中断堆栈。
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    configure_logging(level, style=style, color=color)
    suite = collect(path)
    collected = suite.countTestCases()
    result = unittest.TextTestRunner(verbosity=2 if verbose == "1" else 1).run(suite)
    counts = {
        "collected": collected, "tests": result.testsRun,
        "failures": len(result.failures), "errors": len(result.errors),
        "skipped": len(result.skipped), "expected_failures": len(result.expectedFailures),
        "unexpected_successes": len(result.unexpectedSuccesses),
    }
    Path(report).write_text(json.dumps(counts), encoding="utf-8")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
