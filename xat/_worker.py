"""并发运行器内部入口：一个新解释器只执行一个文件。"""
from pathlib import Path
import signal
import sys

from xat.log import configure_logging
from xat._http_log import configure_http_logging
from xat.runner import RunRequest, _execute_files


def main():
    path, report, verbose, level, style, color, http_log = sys.argv[1:]
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    configure_http_logging(http_log)
    configure_logging(level, style=style, color=color)
    result = _execute_files([Path(path)], RunRequest(paths=[path], verbose=verbose == "1", http_log=http_log))
    result.write_json(report)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
