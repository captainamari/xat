"""逐方法边界与执行结果清单。"""
from contextvars import ContextVar
from datetime import datetime
from xat.result import CaseRunState

case_context = ContextVar('xat_case_context', default=None)


def label(case):
    return case.state.name if case.state is not None else case.execution


def case_start(stream, case, description=None):
    stream.writeln(f'\n[CASE START] {datetime.now().astimezone().isoformat(timespec="milliseconds")} | {case.case_id}')
    stream.writeln(f'  run_id={case.case_run_id}')
    if description:
        stream.writeln(f'  场景：{description}')
    stream.flush()


def case_end(stream, case):
    stream.writeln(f'[CASE END] {label(case)} | {case.case_id} | {case.duration:.3f}s')
    stream.writeln(f'  run_id={case.case_run_id}')
    stream.flush()


def print_summary(report, stream):
    print(f'\n[运行汇总] exit_code={report.exit_code} '
          f'complete={str(report.complete).lower()} duration={report.duration:.3f}s', file=stream)
    groups = [('成功用例', report.successful_cases), ('失败用例', report.failed_cases),
              ('执行备注（跳过/expectedFailure，不计成功）', [c for c in report.cases if c.state is None])]
    for title, cases in groups:
        print(f'{title}（{len(cases)}）', file=stream)
        for case in cases:
            print(f'  [{label(case)}] {case.case_id} | {case.duration:.3f}s | run_id={case.case_run_id}', file=stream)
            print(f'    文件：{case.source_file}', file=stream)
            for issue in case.issues:
                print(f'    {issue.code}: ' + ' '.join(issue.message.splitlines()), file=stream)
    if report.issues:
        print(f'运行级事件（{len(report.issues)}）', file=stream)
        for issue in report.issues:
            print(f'  [{issue.state.name if issue.state is not None else "备注"}/{issue.scope}/{issue.code}] '
                  f'{issue.source_file or issue.target or "run"}: ' + ' '.join(issue.message.splitlines()), file=stream)
    if not report.complete:
        print('结果不完整：未返回结果的文件/方法不计入成功清单。', file=stream)
    print(f'文件汇总（{len(report.files)}，不计入方法数量）', file=stream)
    for path, state in report.file_states.items():
        print(f'  [{state.name if state is not None else "未全部执行通过"}] {path}', file=stream)
    stream.flush()
