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


from xat.result import COUNTERS, CaseStatus, ErrorInfo, RunStatus, RunResult


def run_parallel(files, options, *, report, stream):
    started = time.perf_counter()
    concurrent, verbose = options.concurrent, options.verbose
    level, style, color = options.log_level, options.log_style, options.color
    completed = set()
    if color == "auto":
        color = "always" if (sys.stderr.isatty() and "NO_COLOR" not in os.environ
                             and os.environ.get("TERM") != "dumb") else "never"
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    active, lock, stopped = set(), threading.Lock(), threading.Event()

    def execute(path, report_path, output):
        with output.open("wb") as stream:
            with lock:
                if stopped.is_set():
                    return None
                process = subprocess.Popen(
                    [sys.executable, "-m", "xat._worker", str(path), str(report_path),
                     "1" if verbose else "0", level, style, color, options.http_log],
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
                report_path = Path(temp) / f"{index}.json"
                output = Path(temp) / f"{index}.log"
                future = pool.submit(execute, path, report_path, output)
                futures[future] = (path, report_path, output)
            for future in as_completed(futures):
                path, report_path, output = futures[future]
                print(f"\n=== {path} ===", file=stream, flush=True)
                try:
                    returncode = future.result()
                    with output.open(encoding="utf-8", errors="replace") as log_stream:
                        shutil.copyfileobj(log_stream, stream)
                    if returncode not in (0, 1, 3) or not report_path.exists():
                        raise RuntimeError(f"子进程未正常返回结果，退出码 {returncode}")
                    child = RunResult.from_dict(json.loads(report_path.read_text(encoding="utf-8")))
                    if child.files != [str(path)] or not child.complete or child.exit_code != returncode:
                        raise ValueError("子进程结果与任务或退出码不一致")
                except Exception as exc:
                    report.counts["worker_errors"] += 1
                    report.complete = False
                    report.issues.append(ErrorInfo("worker_error", str(exc), scope="worker", source_file=str(path)))
                    print(f"执行进程失败：{path}：{exc}", file=stream)
                else:
                    report.merge(child)
                completed.add(path)
                stream.flush()
        except KeyboardInterrupt:
            report.status = RunStatus.INTERRUPTED
            report.complete = False
            for path in files:
                if path not in completed:
                    report.issues.append(ErrorInfo("interrupted", "文件未返回完整结果", CaseStatus.INTERRUPTED,
                                                   scope="worker", source_file=str(path)))
            print("运行已中断", file=stream)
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

    report.duration = time.perf_counter() - started
    report.refresh_status()
    print(f"\n=== 总计：{len(files)} 个文件，耗时 {report.duration:.3f}s ===", file=stream)
    print(" ".join(f"{key}={report.counts[key]}" for key in COUNTERS if key != "collected"), file=stream)
    print("OK" if report.exit_code == 0 else "未发现测试用例" if report.exit_code == 3 else
          "运行已中断" if report.exit_code == 130 else "FAILED", file=stream)
    return report
