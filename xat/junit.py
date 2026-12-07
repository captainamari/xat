"""将 RunResult 导出为标准 JUnit XML，便于接入 CI 看板。"""
from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile
import xml.etree.ElementTree as ET

from xat.result import CaseRunState, RunResult

_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _xml_safe(value: object) -> str:
    text = str(value)
    return _ILLEGAL_XML_RE.sub(
        lambda m: f"\\x{ord(m.group(0)):02x}" if ord(m.group(0)) < 0x100 else "\ufffd",
        text,
    )


def _split_nodeid(case_id: str) -> tuple[str, str]:
    if "::" in case_id:
        prefix, name = case_id.split("::", 1)
        classname = prefix.removesuffix(".py").replace("/", ".").replace("\\", ".")
        return classname, name.replace("::", ".")
    if "." in case_id:
        return case_id.rsplit(".", 1)
    return "xat", case_id


def to_junit_xml(result: RunResult, *, suite_name: str = "xat") -> str:
    """将 RunResult 转换为标准 JUnit XML 字符串。"""
    failures = 0
    errors = 0
    skipped = 0
    total = 0

    suite = ET.Element("testsuite", name=_xml_safe(suite_name))

    for case in result.cases:
        total += 1
        classname, name = _split_nodeid(case.case_id)
        node = ET.SubElement(
            suite,
            "testcase",
            classname=_xml_safe(classname),
            name=_xml_safe(name),
            time=f"{case.duration:.6f}",
        )
        if case.meta:
            props = ET.SubElement(node, "properties")
            for key, value in sorted(case.meta.items()):
                text = ",".join(str(x) for x in value) if isinstance(value, (list, tuple)) else str(value)
                ET.SubElement(props, "property", name=_xml_safe(key), value=_xml_safe(text))

        if case.state is None:
            skipped += 1
            reason = case.issues[0].message if case.issues else case.execution
            ET.SubElement(node, "skipped", message=_xml_safe(reason or case.execution))
        elif case.state == CaseRunState.ASSERT_ERROR:
            failures += 1
            first = case.issues[0] if case.issues else None
            msg = first.message if first else "assertion failed"
            elem = ET.SubElement(
                node,
                "failure",
                type=_xml_safe(first.exception_type if first and first.exception_type else "ASSERT_ERROR"),
                message=_xml_safe(msg),
            )
            elem.text = _xml_safe("\n\n".join(i.traceback.rstrip() or i.message for i in case.issues))
        elif case.state != CaseRunState.SUCCESS:
            errors += 1
            first = case.issues[0] if case.issues else None
            msg = first.message if first else case.state.name
            elem = ET.SubElement(
                node,
                "error",
                type=_xml_safe(case.state.name),
                message=_xml_safe(msg),
            )
            elem.text = _xml_safe("\n\n".join(i.traceback.rstrip() or i.message for i in case.issues))

    for issue in result.issues:
        if issue.state is None or issue.state == CaseRunState.SUCCESS:
            continue
        total += 1
        errors += 1
        target = issue.target or "run"
        node = ET.SubElement(
            suite,
            "testcase",
            classname=_xml_safe(f"xat.{issue.phase}"),
            name=_xml_safe(target),
            time="0.000000",
        )
        elem = ET.SubElement(node, "error", type=_xml_safe(issue.code), message=_xml_safe(issue.message))
        elem.text = _xml_safe(issue.traceback.rstrip() or issue.message)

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
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".xat-junit-", suffix=".xml", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
