"""逐方法执行日志和只含结果的批次汇总。"""
from contextvars import ContextVar
import logging
import os
from pathlib import Path
import sys

from xat.result import CaseRunState
from xat._table import clean, table

case_context = ContextVar('xat_case_context', default=None)


def label(case):
    return case.state.name if case.state is not None else case.execution


def event(stream, message, *, level=logging.INFO):
    # 结果边界/异常不受业务 log-level 过滤；与业务日志共用样式、颜色和进程字段。
    from xat.log import _ColorFormatter, _FORMATS, _console_handler
    caller = sys._getframe(1)
    record = logging.LogRecord('xat', level, caller.f_code.co_filename, caller.f_lineno,
                               message, (), None)
    record.prefix = 'xat'
    formatter = (_console_handler.formatter if _console_handler is not None else
                 _ColorFormatter(_FORMATS['standard'], None, False))
    print(formatter.format(record), file=stream, flush=True)


def relative_path(path):
    if not path: return '—'
    try:
        return os.path.relpath(path, Path.cwd())
    except (OSError, ValueError):
        return str(path)


def case_start(stream, case, description=None, timeout=300):
    message = (f'[CASE START] ---------- 开始运行测试用例 ----------\n'
               f'用例：{case.case_id}\n文件：{relative_path(case.source_file)}\n'
               f'run_id={case.case_run_id}\n执行时限：{timeout:g}s')
    if description:
        message += f'\n场景：{description}'
    event(stream, message)


def case_end(stream, case):
    event(stream, f'[CASE END] {label(case)} ---------- 测试用例运行结束 ----------\n'
          f'用例：{case.case_id}\n耗时：{case.duration:.3f}s\nrun_id={case.case_run_id}',
          level=logging.ERROR if case.state not in (None, CaseRunState.SUCCESS) else logging.INFO)


def issue_detail(stream, issue, *, case=None, phase=None):
    identity = f'run_id={case.case_run_id}' if case is not None else f'文件：{relative_path(issue.source_file)}'
    state = issue.state.name if issue.state is not None else issue.code
    detail = issue.traceback.rstrip() or issue.message
    event(stream, f'[{phase or issue.scope.upper()}] {state} | {issue.code}\n'
          f'{identity}\n目标：{issue.target or "run"}\n{detail}',
          level=logging.ERROR if issue.state not in (None, CaseRunState.SUCCESS) else logging.INFO)


def short_ids(cases):
    ids = [c.case_run_id for c in cases]
    result = {}
    for value in ids:
        size = 8
        while size < len(value) and any(other != value and other.startswith(value[:size]) for other in ids):
            size += 1
        result[value] = value if size >= len(value) else value[:size] + '…'
    return result


def print_summary(report, stream, *, options=None, width=None):
    outcome = ('成功' if report.exit_code == 0 else '未发现测试用例' if report.exit_code == 3 else
               '已中断' if report.exit_code == 130 else '输入错误' if report.exit_code == 2 else '失败')
    print(f'\n[运行汇总] xatrun 执行结果：{outcome}', file=stream)
    if options is not None:
        timeout = f"{options.case_timeout:g}" if type(options.case_timeout) in (int, float) else str(options.case_timeout)
        print(f'调度：{"方法级" if options.parallel_scope == "case" else "文件级（兼容）"} · '
              f'并发：{options.concurrent} · 每方法时限：{timeout}s', file=stream)
    notes = [c for c in report.cases if c.state is None]
    print(f'方法结果：{len(report.cases)} · 成功：{len(report.successful_cases)} · '
          f'失败：{len(report.failed_cases)} · 执行备注：{len(notes)}', file=stream)
    print(f'总耗时：{report.duration:.3f}s · exit_code={report.exit_code} · '
          f'complete={str(report.complete).lower()}', file=stream)
    if not report.complete:
        print('执行未完整结束：超时或中断等详情见前面的执行日志；缺失结果不计成功。', file=stream)
    ids = short_ids(report.cases)
    groups = [('成功用例', report.successful_cases, 'S'), ('失败用例', report.failed_cases, 'F')]
    if notes: groups.append(('执行备注（跳过/expectedFailure，不计成功）', notes, 'N'))
    for title, cases, prefix in groups:
        print(f'\n{title}（{len(cases)}）', file=stream)
        headers = ['编号', '测试方法 / 文件']
        if prefix != 'S': headers.append('失败类型' if prefix == 'F' else '执行备注')
        headers += ['耗时', '运行 ID']
        rows = []
        for index, case in enumerate(sorted(cases, key=lambda c: (c.source_file, c.case_id)), 1):
            # 文件定位＋类/方法保留完整；长内容换行，不裁去方法名。
            method = '.'.join(case.case_id.rsplit('.', 2)[-2:])
            row = [f'{prefix}{index}', method + '\n' + relative_path(case.source_file)]
            if prefix != 'S': row.append(label(case))
            rows.append(row + [f'{case.duration:.3f}s', ids[case.case_run_id]])
        table(headers, rows, stream, width=width)
    if report.issues:
        print(f'\n运行级事件（{len(report.issues)}，详情见执行日志）', file=stream)
        for issue in report.issues:
            print(f'  [{issue.state.name if issue.state is not None else "备注"}/{issue.scope}/{issue.code}] '
                  + clean(relative_path(issue.source_file) if issue.source_file else issue.target or 'run'), file=stream)
    print(f'\n文件汇总（{len(report.files)}，不计入方法数量）', file=stream)
    for path, state in sorted(report.file_states.items()):
        print(f'  [{state.name if state is not None else "未全部执行通过"}] {clean(relative_path(path))}', file=stream)
    stream.flush()
