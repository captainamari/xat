"""将 RunResult 导出为标准 JUnit XML，便于接入 CI 与每日回归看板。"""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET

from xat.result import CaseRunState, RunResult


def _split_case_id(case_id: str) -> tuple[str, str]:
    if "." in case_id:
        classname, name = case_id.rsplit(".", 1)
        return classname, name
    return "xat", case_id


def to_junit_xml(result: RunResult, *, suite_name: str = "xat") -> str:
    """将 RunResult 转换为标准 JUnit XML 字符串。"""
    failures = 0
    errors = 0
    skipped = 0
    total = 0

    suite = ET.Element("testsuite", name=suite_name)

    for case in result.cases:
        total += 1
        classname, name = _split_case_id(case.case_id)
        node = ET.SubElement(
            suite,
            "testcase",
            classname=classname,
            name=name,
            time=f"{case.duration:.6f}",
        )
        if case.meta:
            props = ET.SubElement(node, "properties")
            for key, value in sorted(case.meta.items()):
                text = ",".join(str(x) for x in value) if isinstance(value, (list, tuple)) else str(value)
                ET.SubElement(props, "property", name=str(key), value=text)

        if case.state is None:
            skipped += 1
            reason = case.issues[0].message if case.issues else case.execution
            ET.SubElement(node, "skipped", message=reason or case.execution)
        elif case.state == CaseRunState.ASSERT_ERROR:
            failures += 1
            first = case.issues[0] if case.issues else None
            msg = first.message if first else "assertion failed"
            elem = ET.SubElement(node, "failure", type=first.exception_type if first else "AssertionError", message=msg)
            elem.text = "\n\n".join(i.traceback.rstrip() or i.message for i in case.issues)
        elif case.state != CaseRunState.SUCCESS:
            errors += 1
            first = case.issues[0] if case.issues else None
            msg = first.message if first else case.state.name
            elem = ET.SubElement(node, "error", type=case.state.name, message=msg)
            elem.text = "\n\n".join(i.traceback.rstrip() or i.message for i in case.issues)

    # 运行级/导入级/fixture 级错误一并体现在 JUnit XML 中，避免 CI 看板漏报。
    for issue in result.issues:
        if issue.state is None or issue.state == CaseRunState.SUCCESS:
            continue
        total += 1
        errors += 1
        target = issue.target or issue.source_file or "run"
        node = ET.SubElement(suite, "testcase", classname=f"xat.{issue.scope}", name=target, time="0.000000")
        elem = ET.SubElement(node, "error", type=issue.code, message=issue.message)
        elem.text = issue.traceback.rstrip() or issue.message

    suite.set("tests", str(total))
    suite.set("failures", str(failures))
    suite.set("errors", str(errors))
    suite.set("skipped", str(skipped))
    suite.set("time", f"{result.duration:.6f}")

    ET.indent(suite, space="  ")
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(suite, encoding="unicode") + "\n"


def write_junit_xml(result: RunResult, path: str | os.PathLike, *, suite_name: str = "xat") -> None:
    content = to_junit_xml(result, suite_name=suite_name)
    target = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=".xatrun-junit-", suffix=".xml", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
