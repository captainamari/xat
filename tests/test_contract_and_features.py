"""0.7.0 新增能力回归：契约层、@case_meta、脱敏 HTTP 诊断摘要、JUnit XML、筛选与轮询。"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
import xml.etree.ElementTree as ET

from demo.server import make_server
from xat import (
    BaseCase,
    CaseRunState,
    ContractError,
    JsonTemplateProvider,
    OMIT,
    RunRequest,
    RunResult,
    case_meta,
    configure_http_redactor,
    default_redactor,
    get_case_meta,
    run,
    to_junit_xml,
    wait_until,
)

ROOT = Path(__file__).resolve().parents[1]


class ContractTests(unittest.TestCase):
    def test_json_template_provider_patch_strict_omit_and_immutability(self):
        provider = JsonTemplateProvider({
            ("orders", "create"): {
                "method": "POST",
                "path": "/orders",
                "request": {"sku": "A-1", "qty": 1, "meta": {"channel": "app", "coupon": None}},
                "response_required": ["id", "total"],
            }
        })
        first = provider.build_request("orders", "create", {"qty": 3, "meta": {"channel": "web"}})
        self.assertEqual(first, {"sku": "A-1", "qty": 3, "meta": {"channel": "web", "coupon": None}})
        first["meta"]["channel"] = "mutated"
        # 模板不被上游修改污染
        second = provider.build_request("orders", "create")
        self.assertEqual(second["meta"]["channel"], "app")

        # OMIT 删除必填字段用于负向测试
        omitted = provider.build_request("orders", "create", {"qty": OMIT})
        self.assertNotIn("qty", omitted)

        # strict=True 拦截未声明字段；strict=False 放行负向字段
        with self.assertRaises(ContractError):
            provider.build_request("orders", "create", {"unknown": 1})
        raw = provider.build_request("orders", "create", {"unknown": 1}, strict=False)
        self.assertEqual(raw["unknown"], 1)

        # 响应必填字段校验
        provider.validate_response("orders", "create", {"id": "1", "total": 100})
        with self.assertRaises(ContractError):
            provider.validate_response("orders", "create", {"id": "1"})

        manifest = provider.export_manifest()
        self.assertEqual(manifest["schema_version"], 1)
        self.assertIn("orders", manifest["contracts"])

    def test_load_from_directory_and_duplicate_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.json").write_text(json.dumps({"m": {"op": {"request": {"x": 1}}}}), encoding="utf-8")
            provider = JsonTemplateProvider.from_directory(root)
            self.assertEqual(provider.list_contracts(), [("m", "op")])
            (root / "b.json").write_text(json.dumps({"m": {"op": {"request": {"x": 2}}}}), encoding="utf-8")
            with self.assertRaises(ContractError):
                JsonTemplateProvider.from_directory(root)


class WaitAndRedactorTests(unittest.TestCase):
    def test_wait_until_returns_value_or_raises_assertion_error(self):
        ticks = iter([False, 0, {"ready": True}])
        self.assertEqual(wait_until(lambda: next(ticks), timeout=1.0, interval=0.01), {"ready": True})

        with self.assertRaisesRegex(AssertionError, "等待超时"):
            wait_until(lambda: False, timeout=0.05, interval=0.01, description="异步单据落库")

        with self.assertRaises(ValueError):
            wait_until(lambda: True, timeout=0)

    def test_default_redactor_masks_sensitive_keys_recursively(self):
        payload = {
            "headers": {"Authorization": "Bearer secret", "X-Trace": "t-1", "Cookie": "sid=abc"},
            "body": {"user": "alice", "password": "p1", "nested": [{"access_token": "tok"}]},
        }
        redacted = default_redactor(payload)
        self.assertEqual(redacted["headers"]["Authorization"], "***")
        self.assertEqual(redacted["headers"]["Cookie"], "***")
        self.assertEqual(redacted["headers"]["X-Trace"], "t-1")
        self.assertEqual(redacted["body"]["password"], "***")
        self.assertEqual(redacted["body"]["nested"][0]["access_token"], "***")
        # 原对象不被修改
        self.assertEqual(payload["headers"]["Authorization"], "Bearer secret")
        with self.assertRaises(TypeError):
            configure_http_redactor("not-callable")


class MetaRedactionJunitAndFilterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.server = make_server(0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()

        def close():
            self.server.shutdown()
            thread.join()
            self.server.server_close()

        self.addCleanup(close)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def write(self, name, source):
        path = self.folder / name
        path.write_text(textwrap.dedent(source), encoding="utf-8")
        return path

    def test_case_meta_merges_class_and_method_metadata(self):
        @case_meta(tags=("orders",), kb_refs=("KB-01",), owner="qa")
        class Sample(BaseCase):
            @case_meta(playbook_id="PB-01", kb_refs=("KB-02", "KB-01"), tags=("smoke",))
            def test_one(self):
                pass

        meta = get_case_meta(Sample("test_one"))
        self.assertEqual(meta["playbook_id"], "PB-01")
        self.assertEqual(meta["kb_refs"], ["KB-01", "KB-02"])
        self.assertEqual(meta["tags"], ["orders", "smoke"])
        self.assertEqual(meta["owner"], "qa")

    def test_failed_case_captures_redacted_http_and_passes_keep_empty(self):
        self.write(
            "test_diag.py",
            """
            import os
            from xat import BaseCase, case_meta, request

            @case_meta(tags=("diag",))
            class DiagTests(BaseCase):
                @case_meta(playbook_id="PB-OK", kb_refs=("R01",), tags=("smoke",))
                def test_pass_with_http(self):
                    r = request("GET", os.environ["DEMO_URL"] + "/health",
                                headers={"Authorization": "Bearer super-secret-pass"})
                    self.assertEqual(r.status_code, 200)

                @case_meta(playbook_id="PB-FAIL", kb_refs=("R02",), tags=("regression",))
                def test_fail_with_http(self):
                    r = request("POST", os.environ["DEMO_URL"] + "/orders",
                                json={"qty": 0, "token": "body-secret"},
                                headers={"Authorization": "Bearer super-secret-fail"})
                    self.assertEqual(r.status_code, 201)
            """,
        )
        json_out = self.folder / "report.json"
        junit_out = self.folder / "junit.xml"
        proc = subprocess.run(
            [
                sys.executable, "-m", "xat", str(self.folder),
                "-c", "2", "--redact-http", "--color", "never",
                "--json-report", str(json_out),
                "--junit-xml", str(junit_out),
            ],
            env={**os.environ, "DEMO_URL": self.url},
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        # 控制台开启 --redact-http 后不泄露凭证
        self.assertNotIn("super-secret-pass", proc.stderr)
        self.assertNotIn("super-secret-fail", proc.stderr)
        self.assertNotIn("body-secret", proc.stderr)

        data = json.loads(json_out.read_text(encoding="utf-8"))
        parsed = RunResult.from_dict(data)
        by_name = {c.case_id.rsplit(".", 1)[-1]: c for c in parsed.cases}

        passed_case = by_name["test_pass_with_http"]
        self.assertEqual(passed_case.state, CaseRunState.SUCCESS)
        self.assertEqual(passed_case.meta["playbook_id"], "PB-OK")
        self.assertEqual(passed_case.http_exchanges, [])

        failed_case = by_name["test_fail_with_http"]
        self.assertEqual(failed_case.state, CaseRunState.ASSERT_ERROR)
        self.assertEqual(failed_case.meta["playbook_id"], "PB-FAIL")
        self.assertEqual(failed_case.meta["kb_refs"], ["R02"])
        self.assertEqual(len(failed_case.http_exchanges), 1)
        ex = failed_case.http_exchanges[0]
        self.assertEqual(ex["status_code"], 400)
        self.assertEqual(ex["headers"]["Authorization"], "***")
        self.assertEqual(ex["request_body"]["token"], "***")

        # 验证 JUnit XML 导出
        tree = ET.fromstring(junit_out.read_text(encoding="utf-8"))
        self.assertEqual(tree.attrib["tests"], "2")
        self.assertEqual(tree.attrib["failures"], "1")
        self.assertEqual(tree.attrib["errors"], "0")
        self.assertIn("PB-FAIL", junit_out.read_text(encoding="utf-8"))

    def test_keyword_and_tag_filtering_in_case_and_file_modes(self):
        self.write(
            "test_filter.py",
            """
            from xat import BaseCase, case_meta

            @case_meta(tags=("orders",))
            class FilterTests(BaseCase):
                @case_meta(playbook_id="PB-001", tags=("smoke",))
                def test_alpha(self):
                    pass

                @case_meta(playbook_id="PB-002", tags=("negative",))
                def test_beta(self):
                    pass
            """,
        )
        for scope in ("case", "file"):
            res_tag = run(
                RunRequest(paths=[self.folder], concurrent=2, parallel_scope=scope, tags=("orders", "smoke")),
                stream=io.StringIO(),
            )
            self.assertEqual(res_tag.exit_code, 0)
            self.assertEqual([c.case_id.rsplit(".", 1)[-1] for c in res_tag.cases], ["test_alpha"])

            res_kw = run(
                RunRequest(paths=[self.folder], concurrent=2, parallel_scope=scope, keyword="PB-002"),
                stream=io.StringIO(),
            )
            self.assertEqual(res_kw.exit_code, 0)
            self.assertEqual([c.case_id.rsplit(".", 1)[-1] for c in res_kw.cases], ["test_beta"])

    def test_junit_cannot_overwrite_python_source(self):
        path = self.write("test_ok.py", "from xat import BaseCase\nclass Case(BaseCase):\n    def test_ok(self): pass\n")
        before = path.read_bytes()
        result = run(RunRequest(paths=[path], junit_xml=path), stream=io.StringIO())
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(path.read_bytes(), before)

    def test_onboarding_contract_example_runs_end_to_end(self):
        example_file = ROOT / "examples" / "contract_onboarding" / "test_orders_contract.py"
        json_out = self.folder / "onboarding.json"
        junit_out = self.folder / "onboarding.xml"
        proc = subprocess.run(
            [
                sys.executable, "-m", "xat", str(example_file),
                "-c", "2", "--redact-http",
                "--json-report", str(json_out),
                "--junit-xml", str(junit_out),
            ],
            env={**os.environ, "XAT_DEMO_URL": self.url},
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("demo-secret-token", proc.stderr)
        parsed = RunResult.from_dict(json.loads(json_out.read_text(encoding="utf-8")))
        self.assertEqual(len(parsed.successful_cases), 3)
        self.assertEqual(self.server.orders, {})
        self.assertIn("PB-ORD-001", to_junit_xml(parsed))


if __name__ == "__main__":
    unittest.main()
