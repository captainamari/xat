"""契约层、@case_meta、脱敏 HTTP 诊断摘要、JUnit XML、筛选与轮询回归测试。"""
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

    def test_contract_register_rejects_invalid_response_required(self):
        for bad_required in ("id", 123, [""], [1], ["  "]):
            with self.assertRaises(ValueError):
                JsonTemplateProvider({("m", "op"): {"request": {}, "response_required": bad_required}})
        bad_file = self.folder / "bad_contract.json"
        bad_file.write_text(json.dumps({"m": {"op": {"request": {}, "response_required": "id"}}}), encoding="utf-8")
        with self.assertRaises(ContractError):
            JsonTemplateProvider.from_file(bad_file)

    def test_default_redactor_masks_url_query_userinfo_and_error_urls(self):
        payload = {
            "url": "https://alice:topsecret@api.example.com:8443/v1/orders?page=1&token=tok123&API_KEY=k456",
            "response_url": "https://api.example.com/v1/orders?access_token=resp-tok&ok=true",
            "headers": {"X-Auth-Token": "hdr-tok", "X-Trace": "t-1"},
            "body": {"secret_key": "sk-1", "session_id": "sid-1"},
            "error": "ConnectionError: failed GET https://bob:pw99@api.example.com/x?api_key=leak1&x=2",
        }
        redacted = default_redactor(payload)
        self.assertNotIn("topsecret", redacted["url"])
        self.assertNotIn("tok123", redacted["url"])
        self.assertNotIn("k456", redacted["url"])
        self.assertIn("page=1", redacted["url"])
        self.assertIn("alice:***@api.example.com:8443", redacted["url"])
        self.assertNotIn("resp-tok", redacted["response_url"])
        self.assertIn("ok=true", redacted["response_url"])
        self.assertEqual(redacted["headers"]["X-Auth-Token"], "***")
        self.assertEqual(redacted["headers"]["X-Trace"], "t-1")
        self.assertEqual(redacted["body"]["secret_key"], "***")
        self.assertEqual(redacted["body"]["session_id"], "***")
        self.assertNotIn("pw99", redacted["error"])
        self.assertNotIn("leak1", redacted["error"])
        self.assertIn("x=2", redacted["error"])

    def test_failed_case_keeps_most_recent_twenty_http_exchanges(self):
        self.write(
            "test_many_http.py",
            """
            import os
            from xat import BaseCase, request

            class ManyHttpTests(BaseCase):
                def test_twenty_five_requests_then_fail(self):
                    url = os.environ["DEMO_URL"]
                    for i in range(1, 26):
                        request("GET", f"{url}/health?seq={i}&token=secret-{i}")
                    self.fail("boom after 25 requests")
            """,
        )
        json_out = self.folder / "many.json"
        proc = subprocess.run(
            [
                sys.executable, "-m", "xat", str(self.folder / "test_many_http.py"),
                "--redact-http", "--color", "never", "--json-report", str(json_out),
            ],
            env={**os.environ, "DEMO_URL": self.url},
            capture_output=True, text=True, timeout=25,
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        # 控制台首行 URL 与日志体均不泄露查询参数里的 token
        for i in range(1, 26):
            self.assertNotIn(f"secret-{i}", proc.stderr)
        parsed = RunResult.from_dict(json.loads(json_out.read_text(encoding="utf-8")))
        failed, = parsed.failed_cases
        self.assertEqual(len(failed.http_exchanges), 20)
        urls = [ex["url"] for ex in failed.http_exchanges]
        self.assertIn("seq=6", urls[0])
        self.assertIn("seq=25", urls[-1])
        self.assertTrue(all("secret-" not in u for u in urls))

    def test_timeout_case_preserves_http_exchanges_on_kill_and_post_exit(self):
        killed_file = self.write(
            "test_timeout_http.py",
            """
            import os, time
            from xat import BaseCase, request

            class TimeoutHttpTests(BaseCase):
                def test_http_then_hang(self):
                    request("GET", os.environ["DEMO_URL"] + "/health?token=hang-secret",
                            headers={"Authorization": "Bearer hang-auth"})
                    time.sleep(5)
            """,
        )
        json_out = self.folder / "timeout.json"
        proc = subprocess.run(
            [
                sys.executable, "-m", "xat", str(killed_file),
                "--case-timeout", "0.25", "--color", "never", "--json-report", str(json_out),
            ],
            env={**os.environ, "DEMO_URL": self.url},
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        parsed = RunResult.from_dict(json.loads(json_out.read_text(encoding="utf-8")))
        failed, = parsed.failed_cases
        self.assertEqual(failed.state, CaseRunState.TIMEOUT_ERROR)
        self.assertEqual(len(failed.http_exchanges), 1)
        self.assertEqual(failed.http_exchanges[0]["status_code"], 404)
        self.assertEqual(failed.http_exchanges[0]["headers"]["Authorization"], "***")
        self.assertNotIn("hang-secret", failed.http_exchanges[0]["url"])

        # 用例主体很快完成但超过极小时限时（退出后核对），同样保留 HTTP 现场
        post_exit_file = self.write(
            "test_post_exit_timeout.py",
            """
            import os
            from xat import BaseCase, request

            class PostExitTests(BaseCase):
                def test_fast_http(self):
                    r = request("GET", os.environ["DEMO_URL"] + "/health")
                    self.assertEqual(r.status_code, 200)
            """,
        )
        json_out2 = self.folder / "timeout2.json"
        proc2 = subprocess.run(
            [
                sys.executable, "-m", "xat", str(post_exit_file),
                "--case-timeout", "0.000001", "--color", "never", "--json-report", str(json_out2),
            ],
            env={**os.environ, "DEMO_URL": self.url},
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(proc2.returncode, 1, proc2.stderr)
        parsed2 = RunResult.from_dict(json.loads(json_out2.read_text(encoding="utf-8")))
        failed2, = parsed2.failed_cases
        self.assertEqual(failed2.state, CaseRunState.TIMEOUT_ERROR)
        self.assertEqual(len(failed2.http_exchanges), 1)
        self.assertEqual(failed2.http_exchanges[0]["status_code"], 200)

    def test_custom_importable_redactor_propagates_to_worker_and_restores_state(self):
        import importlib
        import xat._http_log as http_log_mod

        self.write(
            "custom_redactor_helper.py",
            """
            def mask_id_card(value):
                if isinstance(value, dict):
                    return {k: ("***ID***" if k == "id_card" else mask_id_card(v)) for k, v in value.items()}
                if isinstance(value, list):
                    return [mask_id_card(item) for item in value]
                return value
            """,
        )
        test_file = self.write(
            "test_custom_redact.py",
            f"""
            from xat import BaseCase, request

            class CustomRedactTests(BaseCase):
                def test_fail_with_id_card(self):
                    request("POST", {self.url!r} + "/orders",
                            json={{"qty": 0, "id_card": "110101199001011234"}},
                            headers={{"Authorization": "Bearer bearer-secret"}})
                    self.fail("trigger report")
            """,
        )
        sys.path.insert(0, str(self.folder))
        self.addCleanup(lambda: sys.path.remove(str(self.folder)) if str(self.folder) in sys.path else None)
        helper_mod = importlib.import_module("custom_redactor_helper")
        self.addCleanup(lambda: sys.modules.pop("custom_redactor_helper", None))

        prev_redactor = http_log_mod._redactor
        self.addCleanup(lambda: configure_http_redactor(prev_redactor))
        configure_http_redactor(helper_mod.mask_id_card)

        old_pythonpath = os.environ.get("PYTHONPATH")
        new_pythonpath = str(self.folder) + (os.pathsep + old_pythonpath if old_pythonpath else "")
        os.environ["PYTHONPATH"] = new_pythonpath
        try:
            out = io.StringIO()
            result = run(RunRequest(paths=[test_file], redact_http=True, color="never"), stream=out)
        finally:
            if old_pythonpath is None:
                os.environ.pop("PYTHONPATH", None)
            else:
                os.environ["PYTHONPATH"] = old_pythonpath

        self.assertEqual(result.exit_code, 1)
        self.assertNotIn("110101199001011234", out.getvalue())
        self.assertNotIn("bearer-secret", out.getvalue())
        self.assertIn("***ID***", out.getvalue())
        ex = result.failed_cases[0].http_exchanges[0]
        self.assertEqual(ex["request_body"]["id_card"], "***ID***")
        self.assertEqual(ex["headers"]["Authorization"], "***")
        # run() 结束后应恢复调用前配置的脱敏器
        self.assertIs(http_log_mod._redactor, helper_mod.mask_id_card)

        # 局部 lambda 无法跨进程导入时给出明确提示，不崩溃
        configure_http_redactor(lambda v: v)
        warn_out = io.StringIO()
        run(RunRequest(paths=[test_file], color="never"), stream=warn_out)
        self.assertIn("无法跨 worker 进程导入", warn_out.getvalue())

    def test_junit_xml_sanitizes_illegal_xml_control_characters(self):
        from xat import CaseResult, ErrorInfo

        result = RunResult(
            cases=[
                CaseResult(
                    "pkg.Case.test_ctrl",
                    CaseRunState.ASSERT_ERROR,
                    issues=[
                        ErrorInfo(
                            "assertion_failed",
                            "bad\x00value\x1b[31mred\x0b",
                            CaseRunState.ASSERT_ERROR,
                            traceback="Traceback:\nAssertionError: \x00\x0c\x1f",
                        )
                    ],
                    meta={"note": "ctrl\x00ok"},
                )
            ],
            issues=[ErrorInfo("fixture_error", "err\x00\x1b", CaseRunState.SCRIPT_ERROR, scope="fixture")],
        )
        xml_text = to_junit_xml(result, suite_name="xat\x00suite")
        root = ET.fromstring(xml_text)
        self.assertEqual(root.attrib["tests"], "2")
        self.assertEqual(root.attrib["failures"], "1")
        self.assertEqual(root.attrib["errors"], "1")
        self.assertIn("\\x00", xml_text)
        self.assertIn("\\x1b", xml_text)

    def test_case_meta_strips_whitespace_and_rejects_non_json_extra(self):
        @case_meta(tags=(" orders ",), owner="qa")
        class Parent(BaseCase):
            pass

        @case_meta(tags=(" smoke ",))
        class Child(Parent):
            @case_meta(playbook_id=" PB-STRIP ", kb_refs=(" KB-01 ",))
            def test_one(self):
                pass

        meta = get_case_meta(Child("test_one"))
        self.assertEqual(meta["playbook_id"], "PB-STRIP")
        self.assertEqual(meta["kb_refs"], ["KB-01"])
        self.assertEqual(meta["tags"], ["orders", "smoke"])
        self.assertEqual(meta["owner"], "qa")
        # 子类自身 __dict__ 不重复拷贝父类 owner 字段
        self.assertNotIn("owner", Child.__dict__["_xat_meta"])

        for bad_extra in ({1, 2}, float("nan"), float("inf"), object()):
            with self.assertRaises(ValueError):
                case_meta(bad=bad_extra)

        test_file = self.write(
            "test_strip_tag.py",
            """
            from xat import BaseCase, case_meta

            class StripTests(BaseCase):
                @case_meta(tags=(" smoke ",))
                def test_match(self):
                    pass
            """,
        )
        res = run(RunRequest(paths=[test_file], tags=(" smoke ",)), stream=io.StringIO())
        self.assertEqual(res.exit_code, 0)
        self.assertEqual(len(res.successful_cases), 1)


if __name__ == "__main__":
    unittest.main()
