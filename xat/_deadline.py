"""worker 发布方法执行进度，父进程在业务线程卡住时仍能实施时限。"""
import json
import os
from pathlib import Path
import tempfile
import time
from uuid import uuid4

from xat.result import CaseResult, CaseRunState, ErrorInfo, RunResult


class ProgressReporter:
    def __init__(self, path, source_file, mode, case_id):
        self.path = Path(path)
        self.source_file, self.mode, self.case_id = source_file, mode, case_id
        self.active = None
        self.task_duration = 0.0
        self.task_started = None
        self.case_exchanges = {}

    def record_exchanges(self, case_id, exchanges):
        self.case_exchanges[case_id] = list(exchanges)

    def start_task(self, report, test=None):
        if self.mode == 'case':
            self.task_started = time.monotonic()
            test._xat_run_id = str(uuid4())
            self.active = dict(case_id=self.case_id, run_id=test._xat_run_id, started=self.task_started)
        self.write(report)

    def update(self, collector, phase):
        collector.update_counts()
        if self.mode == 'file':
            if phase == 'start' and collector._case is not None:
                case = collector._case
                self.active = dict(case_id=case.case_id, run_id=case.case_run_id, started=time.monotonic())
            elif phase == 'stop':
                self.active = None
        self.write(collector.report)

    def finish_task(self, report):
        if self.task_started is not None:
            self.task_duration = time.monotonic() - self.task_started
        self.active = None
        self.write(report)

    def write(self, report):
        # 检查点不是最终报告；正在执行的用例不能提前算成功。
        snapshot = report.to_dict()
        snapshot.update(complete=False, exit_code=1)
        data = dict(schema_version=1, file=self.source_file, mode=self.mode,
                    selected_case=self.case_id, active=self.active,
                    task_duration=self.task_duration, report=snapshot,
                    case_exchanges=self.case_exchanges)
        fd, temp = tempfile.mkstemp(prefix='.progress-', dir=self.path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                json.dump(data, out, ensure_ascii=False, allow_nan=False)
            os.replace(temp, self.path)
        finally:
            if os.path.exists(temp): os.unlink(temp)


def read_progress(path, source_file, mode, case_id):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    if (not isinstance(data, dict) or data.get('schema_version') != 1 or
            data.get('file') != str(source_file) or data.get('mode') != mode or
            data.get('selected_case') != case_id):
        raise ValueError('方法进度与任务身份不一致')
    active = data.get('active')
    if active is not None:
        import math
        if (not isinstance(active, dict) or set(active) != {'case_id', 'run_id', 'started'} or
                not isinstance(active['case_id'], str) or not active['case_id'] or
                not isinstance(active['run_id'], str) or not active['run_id'] or
                type(active['started']) not in (int, float) or not math.isfinite(active['started']) or
                (mode == 'case' and active['case_id'] != case_id)):
            raise ValueError('无效的方法时限进度')
    exchanges = data.get('case_exchanges')
    if exchanges is not None:
        if (not isinstance(exchanges, dict) or any(
                not isinstance(k, str) or not isinstance(v, list)
                or any(not isinstance(item, dict) for item in v)
                for k, v in exchanges.items())):
            raise ValueError('无效的进度 HTTP 诊断摘要')
    return data


def mark_timeout(report, case, limit, elapsed):
    case.state = CaseRunState.TIMEOUT_ERROR
    case.execution = 'timed_out'
    case.duration = max(case.duration, elapsed)
    case.issues.append(ErrorInfo('case_timeout', f'方法执行超过 {limit:g} 秒时限（默认 300 秒）',
                                CaseRunState.TIMEOUT_ERROR, target=case.case_id, scope='case',
                                source_file=case.source_file, event='error'))
    report.counts['errors'] += 1
    report.complete = False
    report.refresh_result()


def timeout_report(progress, source_file, mode, case_id, limit, elapsed):
    report = RunResult.from_dict(progress['report'])
    active = progress['active']
    if report.files != [str(source_file)] or active is None:
        raise ValueError('超时检查点与任务不一致')
    matches = [case for case in report.cases if case.case_id == active['case_id']]
    if not matches:
        if mode != 'case' or active['case_id'] != case_id or report.cases:
            raise ValueError('超时方法身份缺失')
        # 方法模式将类/模块初始化包含在时限中，可能尚未进入 startTest。
        case = CaseResult(case_id, CaseRunState.TIMEOUT_ERROR, str(source_file),
                          case_run_id=active['run_id'])
        report.cases.append(case)
        report.counts['tests'] += 1
    else:
        case, = matches
        if case.source_file != str(source_file) or case.case_run_id != active['run_id']:
            raise ValueError('超时方法与进度身份不一致')
    mark_timeout(report, case, limit, elapsed)
    if mode == 'file':
        report.issues.append(ErrorInfo('file_stopped_after_timeout',
                            '方法超时，文件进程已终止；该文件后续方法未执行', None,
                            scope='worker', source_file=str(source_file)))
    return report, case
