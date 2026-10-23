"""父进程调度独立 Python 子进程；按文件汇总输出与 unittest 计数。"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time


_COUNTERS = ("collected", "tests", "failures", "errors", "skipped",
             "expected_failures", "unexpected_successes")


def run_parallel(files, concurrent, verbose, level, style, color):
    started = time.perf_counter()
    totals = dict.fromkeys(_COUNTERS, 0)
    worker_errors = 0
    if color == "auto":
        color = "always" if (sys.stderr.isatty() and "NO_COLOR" not in os.environ
                             and os.environ.get("TERM") != "dumb") else "never"
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    active, lock, stopped = set(), threading.Lock(), threading.Event()

    def execute(path, report, output):
        with output.open("wb") as stream:
            with lock:
                if stopped.is_set():
                    return None
                process = subprocess.Popen(
                    [sys.executable, "-m", "xat._worker", str(path), str(report),
                     "1" if verbose else "0", level, style, color],
                    stdout=stream, stderr=subprocess.STDOUT, env=env)
                active.add(process)
            try:
                return process.wait()
            finally:
                with lock:
                    active.discard(process)

    with TemporaryDirectory(prefix="xatrun-") as temp:
        pool = ThreadPoolExecutor(max_workers=min(concurrent, len(files)))
        futures = {}
        try:
            for index, path in enumerate(files):
                report = Path(temp) / f"{index}.json"
                output = Path(temp) / f"{index}.log"
                future = pool.submit(execute, path, report, output)
                futures[future] = (path, report, output)
            for future in as_completed(futures):
                path, report, output = futures[future]
                print(f"\n=== {path} ===", file=sys.stderr, flush=True)
                try:
                    returncode = future.result()
                    with output.open(encoding="utf-8", errors="replace") as stream:
                        shutil.copyfileobj(stream, sys.stderr)
                    if returncode not in (0, 1) or not report.exists():
                        raise RuntimeError(f"子进程未正常返回结果，退出码 {returncode}")
                    counts = json.loads(report.read_text(encoding="utf-8"))
                    if (set(counts) != set(_COUNTERS) or
                            any(type(value) is not int or value < 0 for value in counts.values())):
                        raise ValueError("无效的执行结果")
                    failed = bool(counts["failures"] or counts["errors"] or counts["unexpected_successes"])
                    if returncode != int(failed):
                        raise ValueError(f"子进程异常退出：{returncode}")
                except Exception as exc:
                    worker_errors += 1
                    print(f"执行进程失败：{path}：{exc}", file=sys.stderr)
                else:
                    for key in _COUNTERS:
                        totals[key] += counts[key]
                sys.stderr.flush()
        finally:
            # 中断或父进程异常时停止排队任务，杀死并回收本运行器创建的活动进程。
            stopped.set()
            with lock:
                for process in active:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
            pool.shutdown(wait=True, cancel_futures=True)

    elapsed = time.perf_counter() - started
    print(f"\n=== 总计：{len(files)} 个文件，耗时 {elapsed:.3f}s ===", file=sys.stderr)
    print(" ".join(f"{key}={totals[key]}" for key in _COUNTERS if key != "collected") +
          f" worker_errors={worker_errors}", file=sys.stderr)
    if worker_errors or totals["failures"] or totals["errors"] or totals["unexpected_successes"]:
        print("FAILED", file=sys.stderr)
        return 1
    if not totals["collected"]:
        print("未发现测试用例", file=sys.stderr)
        return 3
    print("OK", file=sys.stderr)
    return 0
