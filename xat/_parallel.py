"""限制并发的独立 Python 子进程；默认一个 test_* 方法一个执行任务。"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
import codecs
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time

from xat._console import case_end, issue_detail, event
from xat._deadline import read_progress, timeout_report, mark_timeout
from xat.result import CaseRunState, CaseResult, ErrorInfo, RunResult


def run_parallel(files, options, *, report, stream, redactor_spec=""):
    started = time.perf_counter()
    level, style, color = options.log_level, options.log_style, options.color
    if color == "auto":
        color = "always" if (bool(getattr(stream, "isatty", lambda: False)()) and "NO_COLOR" not in os.environ
                             and os.environ.get("TERM") != "dumb") else "never"
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1",
               XAT_WORKER_CASE_TIMEOUT=str(options.case_timeout),
               XAT_WORKER_REDACT_HTTP="1" if options.redact_http else "0",
               XAT_WORKER_REDACTOR=redactor_spec or "",
               XAT_WORKER_KEYWORD=options.keyword or "",
               XAT_WORKER_TAGS=json.dumps(list(options.tags), ensure_ascii=False))
    active, lock, stopped = set(), threading.Lock(), threading.Event()
    pending = {}
    sequence = 0
    unscheduled = deque()

    def execute(path, report_path, output, mode, case_id):
        live = options.concurrent == 1 and mode != "discover"
        if live:
            title = str(path) if mode == "file" else f'{path} :: {case_id}'
            print(f'\n=== {title} ===', file=stream, flush=True)
        offset = 0
        decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')

        def drain(final=False):
            nonlocal offset
            if live:
                with output.open('rb') as source:
                    source.seek(offset)
                    data = source.read()
                    offset = source.tell()
                chunk = decoder.decode(data, final=final)
                if chunk:
                    stream.write(chunk)
                    stream.flush()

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
                progress_path = str(report_path) + ".progress"
                observed_key = None
                observed_started = None
                while True:
                    try:
                        code = process.wait(timeout=0.02)
                    except subprocess.TimeoutExpired:
                        code = None
                    drain()
                    progress = read_progress(progress_path, path, mode, case_id) if mode != "discover" else None
                    current = progress['active'] if progress else None
                    if code is not None:
                        drain(final=True)
                        return code, None, progress
                    if current is None:
                        observed_key = None
                        observed_started = None
                        continue
                    current_key = (current['case_id'], current['run_id'])
                    if current_key != observed_key:
                        observed_key = current_key
                        observed_started = time.monotonic()
                    if time.monotonic() - observed_started >= options.case_timeout:
                        # 再读取一次原子检查点，避免用上一方法的已过期进度终止新方法，并获取最新诊断摘要。
                        latest = read_progress(progress_path, path, mode, case_id)
                        latest_active = latest['active'] if latest else None
                        if (latest_active is None
                                or (latest_active['case_id'], latest_active['run_id']) != current_key):
                            continue
                        elapsed = time.monotonic() - observed_started
                        process.kill()
                        process.wait()
                        drain(final=True)
                        return process.returncode, (latest, elapsed), latest
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                with lock:
                    active.discard(process)

    def print_log(path, output, mode, case_id):
        if options.concurrent == 1 and mode != 'discover':
            return
        title = str(path) if mode == "file" else f'{path} :: {case_id}' if mode == "case" else f'发现 {path}'
        print(f'\n=== {title} ===', file=stream, flush=True)
        if output.exists():
            with output.open(encoding="utf-8", errors="replace") as log_stream:
                shutil.copyfileobj(log_stream, stream)
        stream.flush()

    def worker_error(path, case_id, message, code="worker_error", progress_path=None, mode="case"):
        report.complete = False
        issue = ErrorInfo(code, message, CaseRunState.SYSTEM_ERROR,
                          target=case_id, scope="worker", source_file=str(path))
        report.issues.append(issue)
        if code == "worker_error": report.counts["worker_errors"] += 1
        if case_id:
            # 已发现但未返回结果的方法有明确身份，记录系统失败，不伪造通过。
            case = CaseResult(case_id, CaseRunState.SYSTEM_ERROR, str(path), execution="interrupted")
            if progress_path is not None:
                try:
                    snapshot = read_progress(progress_path, path, mode, case_id)
                    if snapshot is not None:
                        checkpoint = RunResult.from_dict(snapshot['report'])
                        matching = [c for c in checkpoint.cases if c.case_id == case_id and c.source_file == str(path)]
                        if matching: case.case_run_id = matching[0].case_run_id
                        elif snapshot['active'] is not None: case.case_run_id = snapshot['active']['run_id']
                except (OSError, ValueError, KeyError, TypeError):
                    pass  # 损坏进度不能冒充可信的用例身份。
            report.cases.append(case)
            report.counts["collected"] += 1
            report.counts["tests"] += 1
        issue_detail(stream, issue, case=report.cases[-1] if case_id else None)
        if case_id:
            case_end(stream, report.cases[-1])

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
                        code, _, _ = future.result()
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
            # 每槽只提交一个任务；父进程打印结束后才补位，串行日志不跨用例穿插。
            def execution_results():
                unscheduled.extend(sorted(tasks, key=lambda task: (str(task[0]), task[2])))
                for _ in range(options.concurrent):
                    task = unscheduled.popleft() if unscheduled else None
                    if task is None: break
                    submit(*task)
                while pending:
                    yield next(as_completed(list(pending)))
                    task = unscheduled.popleft() if unscheduled else None
                    if task is not None: submit(*task)

            for future in execution_results():
                path, report_path, output, mode, case_id = pending[future]
                try:
                    returncode, expired, progress = future.result()
                    print_log(path, output, mode, case_id)
                    if expired is not None:
                        snapshot, elapsed = expired
                        child, case = timeout_report(snapshot, path, mode, case_id, options.case_timeout, elapsed)
                        issue_detail(stream, case.issues[-1], case=case, phase='TIMEOUT')
                        event(stream, '超时进程已终止，teardown/cleanup 不保证完成')
                        case_end(stream, case)
                        report.merge(child)
                        del pending[future]
                        continue
                    if returncode not in (0, 1, 3, 130) or not report_path.exists():
                        raise RuntimeError(f"子进程未正常返回结果，退出码 {returncode}")
                    child = RunResult.from_dict(json.loads(report_path.read_text(encoding="utf-8")))
                    if (child.files != [str(path)] or (not child.complete and returncode != 130) or child.exit_code != returncode
                            or any(c.source_file != str(path) for c in child.cases)):
                        raise ValueError("子进程结果与任务或退出码不一致")
                    if mode == "case":
                        if (child.counts['collected'] != 1 or len(child.cases) > 1
                                or any(c.case_id != case_id for c in child.cases)
                                or (not child.cases and not any(i.scope == 'fixture' for i in child.issues))):
                            raise ValueError("子进程方法结果与调度任务不一致")
                    # 正常退出也核对实际耗时，覆盖两个轮询之间恰好执行结束的边界。
                    for case in child.cases:
                        elapsed = case.duration
                        if mode == 'case' and progress is not None:
                            elapsed = max(elapsed, progress['task_duration'])
                        if elapsed > options.case_timeout:
                            if not case.http_exchanges and progress is not None:
                                saved = (progress.get('case_exchanges') or {}).get(case.case_id)
                                if saved:
                                    case.http_exchanges = list(saved)
                            mark_timeout(child, case, options.case_timeout, elapsed)
                            issue_detail(stream, case.issues[-1], case=case, phase='CASE DEADLINE')
                    for case in child.cases:
                        if mode == "case" or case.execution == "timed_out":
                            case_end(stream, case)
                    report.merge(child)
                    if returncode == 130:
                        del pending[future]
                        raise KeyboardInterrupt
                except Exception as exc:
                    worker_error(path, case_id, str(exc), progress_path=str(report_path)+".progress", mode=mode)
                del pending[future]
        except KeyboardInterrupt:
            report.exit_code = 130
            report.complete = False
            for path, _, case_id in unscheduled:
                worker_error(path, case_id, "任务未返回完整结果", "interrupted")
            for path, report_path, _, mode, case_id in pending.values():
                worker_error(path, case_id, "任务未返回完整结果", "interrupted", progress_path=str(report_path)+".progress", mode=mode)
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
    return report
