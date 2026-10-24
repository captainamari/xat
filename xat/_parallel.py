"""限制并发的独立 Python 子进程；默认一个 test_* 方法一个执行任务。"""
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

from xat.result import COUNTERS, CaseRunState, CaseResult, ErrorInfo, RunResult


def run_parallel(files, options, *, report, stream):
    started = time.perf_counter()
    level, style, color = options.log_level, options.log_style, options.color
    if color == "auto":
        color = "always" if (sys.stderr.isatty() and "NO_COLOR" not in os.environ
                             and os.environ.get("TERM") != "dumb") else "never"
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    active, lock, stopped = set(), threading.Lock(), threading.Event()
    pending = {}
    sequence = 0

    def execute(path, report_path, output, mode, case_id):
        with output.open("wb") as log_stream:
            with lock:
                if stopped.is_set():
                    return None
                process = subprocess.Popen(
                    [sys.executable, "-m", "xat._worker", str(path), str(report_path),
                     "1" if options.verbose else "0", level, style, color, options.http_log, mode, case_id],
                    stdout=log_stream, stderr=subprocess.STDOUT, env=env)
                active.add(process)
            try:
                return process.wait()
            finally:
                with lock:
                    active.discard(process)

    def print_log(path, output, mode, case_id):
        title = str(path) if mode == "file" else f'{path} :: {case_id}' if mode == "case" else f'发现 {path}'
        print(f'\n=== {title} ===', file=stream, flush=True)
        if output.exists():
            with output.open(encoding="utf-8", errors="replace") as log_stream:
                shutil.copyfileobj(log_stream, stream)
        stream.flush()

    def worker_error(path, case_id, message, code="worker_error"):
        report.complete = False
        issue = ErrorInfo(code, message, CaseRunState.SYSTEM_ERROR,
                          target=case_id, scope="worker", source_file=str(path))
        report.issues.append(issue)
        if code == "worker_error": report.counts["worker_errors"] += 1
        if case_id:
            # 已发现但未返回结果的方法有明确身份，记录系统失败，不伪造通过。
            report.cases.append(CaseResult(case_id, CaseRunState.SYSTEM_ERROR, str(path), execution="interrupted"))
            report.counts["collected"] += 1
            report.counts["tests"] += 1
        print(f'执行进程失败：{path} {case_id}：{message}', file=stream)

    with TemporaryDirectory(prefix="xatrun-") as temp:
        pool = ThreadPoolExecutor(max_workers=options.concurrent)

        def submit(path, mode, case_id=""):
            nonlocal sequence
            report_path = Path(temp) / f"{sequence}.json"
            output = Path(temp) / f"{sequence}.log"
            sequence += 1
            future = pool.submit(execute, path, report_path, output, mode, case_id)
            pending[future] = (path, report_path, output, mode, case_id)

        try:
            tasks = []
            if options.parallel_scope == "case":
                for path in files:
                    submit(path, "discover")
                # 发现过程不在父进程导入业务模块；先冻结清单再启动测试。
                for future in as_completed(list(pending)):
                    path, report_path, output, mode, case_id = pending[future]
                    try:
                        code = future.result()
                        if code != 0 or not report_path.exists():
                            raise ValueError(f"发现进程未正常返回结果，退出码 {code}")
                        data = json.loads(report_path.read_text(encoding="utf-8"))
                        if (not isinstance(data, dict) or set(data) != {"schema_version", "file", "case_ids", "error_report"}
                                or type(data["schema_version"]) is not int or data["schema_version"] != 1
                                or data["file"] != str(path) or not isinstance(data["case_ids"], list)
                                or any(not isinstance(i, str) or not i for i in data["case_ids"])
                                or len(set(data["case_ids"])) != len(data["case_ids"])):
                            raise ValueError("无效的方法发现清单")
                        if data["error_report"] is not None:
                            child = RunResult.from_dict(data["error_report"])
                            if child.files != [str(path)] or child.cases or child.exit_code != 1 or data["case_ids"]:
                                raise ValueError("发现错误与任务不一致")
                            print_log(path, output, mode, case_id)
                            report.merge(child)
                        else:
                            tasks.extend((path, "case", i) for i in data["case_ids"])
                    except Exception as exc:
                        print_log(path, output, mode, case_id)
                        worker_error(path, case_id, str(exc))
                    del pending[future]
            else:
                tasks = [(path, "file", "") for path in files]
            # 保持发现路径/方法的稳定提交顺序，输出按完成顺序。
            for path, mode, case_id in sorted(tasks, key=lambda task: (str(task[0]), task[2])):
                submit(path, mode, case_id)
            for future in as_completed(list(pending)):
                path, report_path, output, mode, case_id = pending[future]
                try:
                    returncode = future.result()
                    print_log(path, output, mode, case_id)
                    if returncode not in (0, 1, 3) or not report_path.exists():
                        raise RuntimeError(f"子进程未正常返回结果，退出码 {returncode}")
                    child = RunResult.from_dict(json.loads(report_path.read_text(encoding="utf-8")))
                    if (child.files != [str(path)] or not child.complete or child.exit_code != returncode
                            or any(c.source_file != str(path) for c in child.cases)):
                        raise ValueError("子进程结果与任务或退出码不一致")
                    if mode == "case":
                        if (child.counts['collected'] != 1 or len(child.cases) > 1
                                or any(c.case_id != case_id for c in child.cases)
                                or (not child.cases and not any(i.scope == 'fixture' for i in child.issues))):
                            raise ValueError("子进程方法结果与调度任务不一致")
                    report.merge(child)
                except Exception as exc:
                    worker_error(path, case_id, str(exc))
                del pending[future]
        except KeyboardInterrupt:
            report.exit_code = 130
            report.complete = False
            for path, _, _, _, case_id in pending.values():
                worker_error(path, case_id, "任务未返回完整结果", "interrupted")
            print("运行已中断", file=stream)
        finally:
            stopped.set()
            with lock:
                for process in active:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
            pool.shutdown(wait=True, cancel_futures=True)

    report.duration = time.perf_counter() - started
    report.refresh_result()
    print(f'\n=== 总计：{len(files)} 个文件，调度粒度={options.parallel_scope}，耗时 {report.duration:.3f}s ===', file=stream)
    print(" ".join(f"{key}={report.counts[key]}" for key in COUNTERS if key != "collected"), file=stream)
    print("OK" if report.exit_code == 0 else "未发现测试用例" if report.exit_code == 3 else
          "运行已中断" if report.exit_code == 130 else "FAILED", file=stream)
    return report
