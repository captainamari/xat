"""端到端集成测试：验证 pytest11 插件、新五态归因、xdist 并发、超时区分、cleanup 恢复、极简 xatrun CLI 与 Python API。"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import threading
import time
import pytest

from demo.server import make_server
from xat import CaseRunState, RunRequest, RunResult, run
from xat.cli import build_pytest_args

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def slow_and_demo_server():
    """提供一个含慢接口的本地 HTTP 服务，验证 HTTP 读超时与挂起超时归入 CONNECT_ERROR。"""
    class SlowHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/ok":
                body = json.dumps({"ok": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/slow":
                time.sleep(2.5)
                body = b'{"slow": true}'
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except BrokenPipeError:
                    pass
                return
            self.send_response(404)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_five_states_classification_and_xdist_aggregation(tmp_path, slow_and_demo_server):
    test_file = tmp_path / "test_states.py"
    test_file.write_text(
        textwrap.dedent(
            """
            import os
            import time
            import pytest
            from xat import JsonTemplateProvider, case_meta, request, wait_until

            URL = os.environ["TEST_SVC_URL"]
            CONTRACTS = JsonTemplateProvider({
                ("svc", "ok"): {"request": {"a": 1}, "response_required": ["ok", "missing_field"]}
            })

            @case_meta(playbook_id="PB-001", tags=("smoke",))
            def test_pass_clears_http_exchanges():
                r = request("GET", URL + "/ok", headers={"Authorization": "Bearer pass-token"})
                assert r.status_code == 200

            @case_meta(playbook_id="PB-002", tags=("assert_case",))
            def test_assert_failure_keeps_raw_http():
                r = request("GET", URL + "/ok", headers={"Authorization": "Bearer fail-token"})
                assert r.status_code == 201

            def test_response_contract_error_is_assert_error():
                r = request("GET", URL + "/ok")
                CONTRACTS.validate_response("svc", "ok", r.json())

            def test_wait_until_timeout_is_assert_error():
                wait_until(lambda: False, timeout=0.03, interval=0.01, description="状态收敛")

            def test_connection_refused_is_connect_error():
                request("GET", "http://127.0.0.1:1/unreachable", timeout=1)

            def test_http_read_timeout_is_connect_error():
                request("GET", URL + "/slow", timeout=0.1)

            def test_http_hang_case_timeout_is_connect_error():
                request("GET", URL + "/slow", timeout=5)

            def test_script_infinite_loop_timeout_is_script_error():
                while True:
                    time.sleep(0.05)

            def test_key_error_is_script_error():
                _ = {}["missing"]

            def test_request_contract_error_is_script_error():
                CONTRACTS.build_request("svc", "ok", {"a": "bad-type"}, strict=True)

            @pytest.mark.skip(reason="intentional skip")
            def test_skipped_case():
                pass
            """
        ),
        encoding="utf-8",
    )

    out_json = tmp_path / "report.json"
    out_junit = tmp_path / "junit.xml"
    env = {**os.environ, "TEST_SVC_URL": slow_and_demo_server}

    # 使用极简 xatrun CLI + xdist 并发(-n 2) + 超时(-t 1.0) + JSON/JUnit 输出 + --strict-markers
    proc = subprocess.run(
        [
            sys.executable, "-m", "xat",
            str(test_file),
            "-n", "2",
            "-t", "1.0",
            "-o", str(out_json),
            "--http", "off",
            "--xat-junit", str(out_junit),
            "--strict-markers",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert out_json.exists() and out_junit.exists()

    parsed = RunResult.from_dict(json.loads(out_json.read_text(encoding="utf-8")))
    by_name = {c.case_id.split("::")[-1]: c for c in parsed.cases}

    assert by_name["test_pass_clears_http_exchanges"].state == CaseRunState.SUCCESS
    assert by_name["test_pass_clears_http_exchanges"].http_exchanges == []
    assert by_name["test_pass_clears_http_exchanges"].meta["playbook_id"] == "PB-001"

    assert by_name["test_assert_failure_keeps_raw_http"].state == CaseRunState.ASSERT_ERROR
    # 原样保留请求头（内部使用不脱敏）
    assert by_name["test_assert_failure_keeps_raw_http"].http_exchanges[0]["headers"]["Authorization"] == "Bearer fail-token"

    assert by_name["test_response_contract_error_is_assert_error"].state == CaseRunState.ASSERT_ERROR
    assert by_name["test_response_contract_error_is_assert_error"].issues[0].code == "response_contract_error"

    assert by_name["test_wait_until_timeout_is_assert_error"].state == CaseRunState.ASSERT_ERROR
    assert by_name["test_wait_until_timeout_is_assert_error"].issues[0].code == "wait_timeout"

    assert by_name["test_connection_refused_is_connect_error"].state == CaseRunState.CONNECT_ERROR
    assert by_name["test_http_read_timeout_is_connect_error"].state == CaseRunState.CONNECT_ERROR
    assert by_name["test_http_read_timeout_is_connect_error"].issues[0].code == "http_timeout"

    # 挂起在 HTTP 请求期间触发 pytest-timeout → CONNECT_ERROR (http_hang_timeout)
    assert by_name["test_http_hang_case_timeout_is_connect_error"].state == CaseRunState.CONNECT_ERROR
    assert by_name["test_http_hang_case_timeout_is_connect_error"].issues[0].code == "http_hang_timeout"
    assert by_name["test_http_hang_case_timeout_is_connect_error"].http_exchanges[0]["pending"] is True

    # 非 HTTP 死循环触发 pytest-timeout → SCRIPT_ERROR (script_timeout)
    assert by_name["test_script_infinite_loop_timeout_is_script_error"].state == CaseRunState.SCRIPT_ERROR
    assert by_name["test_script_infinite_loop_timeout_is_script_error"].issues[0].code == "script_timeout"

    assert by_name["test_key_error_is_script_error"].state == CaseRunState.SCRIPT_ERROR
    assert by_name["test_request_contract_error_is_script_error"].state == CaseRunState.SCRIPT_ERROR
    assert by_name["test_request_contract_error_is_script_error"].issues[0].code == "request_contract_error"

    assert by_name["test_skipped_case"].state is None
    assert by_name["test_skipped_case"].execution == "skipped"


def test_xdist_worker_crash_classified_as_system_error(tmp_path):
    test_file = tmp_path / "test_crash.py"
    test_file.write_text(
        textwrap.dedent(
            """
            import os

            def test_hard_crash():
                os._exit(99)

            def test_survivor():
                assert 1 + 1 == 2
            """
        ),
        encoding="utf-8",
    )
    out_json = tmp_path / "crash.json"
    proc = subprocess.run(
        [sys.executable, "-m", "xat", str(test_file), "-n", "2", "-o", str(out_json)],
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert proc.returncode == 1
    parsed = RunResult.from_dict(json.loads(out_json.read_text(encoding="utf-8")))
    assert parsed.complete is False
    by_name = {c.case_id.split("::")[-1]: c for c in parsed.cases}
    assert by_name["test_hard_crash"].state == CaseRunState.SYSTEM_ERROR
    assert by_name["test_hard_crash"].issues[0].code == "worker_crash"
    assert by_name["test_survivor"].state == CaseRunState.SUCCESS


def test_boolean_marker_and_playbook_filtering_without_unknown_mark_warning(tmp_path):
    test_file = tmp_path / "test_filter.py"
    test_file.write_text(
        textwrap.dedent(
            """
            from xat import case_meta

            @case_meta(playbook_id="PB-ORD-001", tags=("orders", "smoke"))
            def test_one():
                assert True

            @case_meta(playbook_id="PB-ORD-002", tags=("orders", "negative"))
            def test_two():
                assert True

            @case_meta(playbook_id="PB-PAY-003", tags=("pay", "smoke"))
            def test_three():
                assert True
            """
        ),
        encoding="utf-8",
    )
    out_json = tmp_path / "filtered.json"
    proc = subprocess.run(
        [
            sys.executable, "-m", "xat",
            str(test_file),
            "-m", "smoke and not pay",
            "-o", str(out_json),
            "--strict-markers",
            "-W", "error",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    parsed = RunResult.from_dict(json.loads(out_json.read_text(encoding="utf-8")))
    assert [c.case_id.split("::")[-1] for c in parsed.cases] == ["test_one"]

    # 按 playbook_id 过滤（支持连字符转下划线关键字）
    out_pb = tmp_path / "pb.json"
    proc2 = subprocess.run(
        [sys.executable, "-m", "xat", str(test_file), "-k", "PB_ORD_002", "-o", str(out_pb)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc2.returncode == 0, proc2.stdout + proc2.stderr
    parsed2 = RunResult.from_dict(json.loads(out_pb.read_text(encoding="utf-8")))
    assert [c.case_id.split("::")[-1] for c in parsed2.cases] == ["test_two"]


def test_cleanup_runs_lifo_on_failure_and_monkeypatch_isolates_env(tmp_path):
    log_file = tmp_path / "events.log"
    test_file = tmp_path / "test_cleanup.py"
    test_file.write_text(
        textwrap.dedent(
            f"""
            import os
            from pathlib import Path

            LOG = Path({str(log_file)!r})

            def record(msg):
                with LOG.open("a", encoding="utf-8") as f:
                    f.write(msg + "\\n")

            def test_partial_fail_still_runs_cleanups_lifo(cleanup, monkeypatch):
                monkeypatch.setenv("XAT_TMP_FLAG", "dirty")
                cleanup.add(record, "clean-1")
                cleanup.add(record, "clean-2")
                assert False, "boom"

            def test_env_restored_in_same_worker():
                assert os.environ.get("XAT_TMP_FLAG") is None
            """
        ),
        encoding="utf-8",
    )
    out_json = tmp_path / "clean.json"
    proc = subprocess.run(
        [sys.executable, "-m", "xat", str(test_file), "-o", str(out_json)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 1
    assert log_file.read_text(encoding="utf-8").splitlines() == ["clean-2", "clean-1"]
    parsed = RunResult.from_dict(json.loads(out_json.read_text(encoding="utf-8")))
    by_name = {c.case_id.split("::")[-1]: c for c in parsed.cases}
    assert by_name["test_partial_fail_still_runs_cleanups_lifo"].state == CaseRunState.ASSERT_ERROR
    assert by_name["test_env_restored_in_same_worker"].state == CaseRunState.SUCCESS


def test_cli_arg_translation_and_python_run_api(tmp_path):
    pytest_args = build_pytest_args(["tests/demo", "-n", "4", "-m", "smoke", "-t", "30", "-o", "r.json", "--http", "full", "-v", "--lf"])
    assert pytest_args == [
        "-n", "4", "-m", "smoke", "--timeout", "30", "--xat-out", "r.json", "--xat-http", "full", "tests/demo", "-v", "--lf"
    ]
    # -n 1 不启用 xdist 子进程开销
    assert "-n" not in build_pytest_args(["tests", "-n", "1"])

    # Python API run()
    case_file = tmp_path / "test_api_run.py"
    case_file.write_text("def test_simple():\n    assert 2 * 2 == 4\n", encoding="utf-8")
    out = tmp_path / "api.json"
    res = run(RunRequest(paths=[case_file], json_report=out, http_log="off"))
    assert res.exit_code == 0
    assert res.counts["passed"] == 1
    assert out.exists()


def test_demo_and_contract_examples_end_to_end_parallel(tmp_path):
    server = make_server(0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        out = tmp_path / "e2e.json"
        proc = subprocess.run(
            [
                sys.executable, "-m", "xat",
                str(ROOT / "demo"),
                str(ROOT / "examples" / "contract_onboarding"),
                "-n", "2",
                "-o", str(out),
                "--http", "off",
            ],
            env={**os.environ, "XAT_DEMO_URL": url},
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        parsed = RunResult.from_dict(json.loads(out.read_text(encoding="utf-8")))
        # demo: 2 + 7 = 9 条；contract_onboarding: 3 条；共 12 条全部通过
        assert parsed.counts["total"] == 12
        assert parsed.counts["passed"] == 12
        # 验证所有订单均被 cleanup 自动回收
        assert server.orders == {}
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
