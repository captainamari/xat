"""运行终端视图：逐例边界和基于结构化结果的分类清单。"""
from contextvars import ContextVar
from datetime import datetime

from xat.result import CaseStatus

case_context = ContextVar('xat_case_context', default=None)
_LABELS = {CaseStatus.PASSED: 'PASS', CaseStatus.FAILED: 'FAIL', CaseStatus.ERROR: 'ERROR',
           CaseStatus.SKIPPED: 'SKIP', CaseStatus.EXPECTED_FAILURE: 'XFAIL',
           CaseStatus.UNEXPECTED_SUCCESS: 'XPASS', CaseStatus.INTERRUPTED: 'INTERRUPTED'}


def case_start(stream, case, description=None):
    stream.writeln(f'\n[CASE START] {datetime.now().astimezone().isoformat(timespec="milliseconds")} | {case.case_id}')
    stream.writeln(f'  run_id={case.case_run_id}')
    if description:
        stream.writeln(f'  场景：{description}')
    stream.flush()


def case_end(stream, case):
    stream.writeln(f'[CASE END] {_LABELS[case.status]} | {case.case_id} | {case.duration:.3f}s')
    stream.writeln(f'  run_id={case.case_run_id}')
    stream.flush()


def print_summary(report, stream):
    print(f'\n[运行汇总] status={report.status.value} exit_code={report.exit_code} '
          f'complete={str(report.complete).lower()} duration={report.duration:.3f}s', file=stream)
    groups = [('成功用例', (CaseStatus.PASSED,)),
              ('失败用例', (CaseStatus.FAILED, CaseStatus.ERROR, CaseStatus.UNEXPECTED_SUCCESS)),
              ('跳过用例', (CaseStatus.SKIPPED,)),
              ('预期失败用例', (CaseStatus.EXPECTED_FAILURE,)),
              ('中断用例', (CaseStatus.INTERRUPTED,))]
    for title, statuses in groups:
        cases = [case for case in report.cases if case.status in statuses]
        print(f'{title}（{len(cases)}）', file=stream)
        for case in cases:
            print(f'  [{_LABELS[case.status]}] {case.case_id} | {case.duration:.3f}s | run_id={case.case_run_id}', file=stream)
            if case.source_file:
                print(f'    文件：{case.source_file}', file=stream)
            for issue in case.issues:
                # 每条事件只在清单中显示简要原因；完整 traceback 由 unittest 和 JSON 保留。
                reason = ' '.join(issue.message.splitlines())
                print(f'    {issue.code}: {reason}', file=stream)
    if report.issues:
        print(f'运行级事件（{len(report.issues)}）', file=stream)
        for issue in report.issues:
            print(f'  [{issue.scope}/{issue.code}] {issue.source_file or issue.target or "run"}: '
                  + ' '.join(issue.message.splitlines()), file=stream)
    if not report.complete:
        print('结果不完整：未返回结果的文件/方法不计入成功清单。', file=stream)
    stream.flush()
