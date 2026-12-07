"""新五态结果模型、schema_version=3 JSON 序列化与 JUnit XML 导出测试。"""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
import pytest

from xat import CaseResult, CaseRunState, ErrorInfo, RunResult, to_junit_xml, write_junit_xml


def test_run_result_v3_roundtrip_and_counts(tmp_path):
    result = RunResult(
        cases=[
            CaseResult("tests/test_a.py::test_ok", CaseRunState.SUCCESS, source_file="tests/test_a.py", duration=0.1),
            CaseResult(
                "tests/test_a.py::test_assert",
                CaseRunState.ASSERT_ERROR,
                source_file="tests/test_a.py",
                duration=0.2,
                meta={"playbook_id": "PB-1", "tags": ["smoke"]},
                issues=[ErrorInfo("assertion_failed", "1 != 2", CaseRunState.ASSERT_ERROR, phase="call")],
                http_exchanges=[{"method": "POST", "url": "http://svc/orders", "status_code": 200}],
            ),
            CaseResult(
                "tests/test_a.py::test_conn",
                CaseRunState.CONNECT_ERROR,
                source_file="tests/test_a.py",
                duration=0.3,
                issues=[ErrorInfo("http_timeout", "Read timed out", CaseRunState.CONNECT_ERROR, phase="call")],
            ),
            CaseResult(
                "tests/test_a.py::test_script",
                CaseRunState.SCRIPT_ERROR,
                source_file="tests/test_a.py",
                duration=0.05,
                issues=[ErrorInfo("script_error", "KeyError: 'x'", CaseRunState.SCRIPT_ERROR, phase="call")],
            ),
            CaseResult(
                "tests/test_a.py::test_skip",
                None,
                source_file="tests/test_a.py",
                execution="skipped",
                issues=[ErrorInfo("skipped", "not ready", None, phase="setup")],
            ),
        ],
        complete=True,
        duration=0.65,
        exit_code=1,
    )

    out_json = tmp_path / "sub" / "report.json"
    result.write_json(out_json)
    raw = json.loads(out_json.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 3
    assert raw["counts"] == {
        "total": 5,
        "passed": 1,
        "assert_error": 1,
        "connect_error": 1,
        "script_error": 1,
        "system_error": 0,
        "skipped": 1,
    }

    parsed = RunResult.from_dict(raw)
    assert len(parsed.successful_cases) == 1
    assert len(parsed.failed_cases) == 3
    assert len(parsed.skipped_cases) == 1
    assert parsed.cases[1].state == CaseRunState.ASSERT_ERROR
    assert parsed.cases[2].state == CaseRunState.CONNECT_ERROR
    assert parsed.cases[3].state == CaseRunState.SCRIPT_ERROR

    # 篡改 counts 会被严格校验拦截
    raw["counts"]["passed"] = 99
    with pytest.raises(ValueError, match="counts"):
        RunResult.from_dict(raw)


def test_junit_xml_export_with_nodeid_and_meta(tmp_path):
    result = RunResult(
        cases=[
            CaseResult(
                "tests/orders/test_api.py::test_create[qty=3]",
                CaseRunState.SUCCESS,
                meta={"playbook_id": "PB-9", "tags": ["orders", "smoke"]},
                duration=0.12,
            ),
            CaseResult(
                "tests/orders/test_api.py::test_bad_connect",
                CaseRunState.CONNECT_ERROR,
                issues=[ErrorInfo("connection_error", "Connection refused", CaseRunState.CONNECT_ERROR)],
                duration=0.05,
            ),
        ],
        duration=0.17,
        exit_code=1,
    )
    xml_path = tmp_path / "junit.xml"
    write_junit_xml(result, xml_path)
    root = ET.fromstring(xml_path.read_text(encoding="utf-8"))
    assert root.tag == "testsuite"
    assert root.attrib["tests"] == "2"
    assert root.attrib["errors"] == "1"
    assert root.attrib["failures"] == "0"
    tc0 = root.findall("testcase")[0]
    assert tc0.attrib["classname"] == "tests.orders.test_api"
    assert tc0.attrib["name"] == "test_create[qty=3]"
    props = {p.attrib["name"]: p.attrib["value"] for p in tc0.findall("properties/property")}
    assert props["playbook_id"] == "PB-9"
    assert props["tags"] == "orders,smoke"
    assert "CONNECT_ERROR" in to_junit_xml(result)
