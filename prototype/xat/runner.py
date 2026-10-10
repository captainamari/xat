"""运行器：xat run <路径...> [选择] [身份] [输出]

选择：  -k 正则（按用例 ID 过滤）    --case 用例ID（精确，可重复；不存在则报配置错误）
身份：  --run-id 运行ID（缺省随机）    --attempt 第几次执行（缺省 1）
输出：  --result-json 文件   --junit 文件   --events 文件（逐条追加的 JSON Lines，被强杀后仍保留已完成的用例）
其他：  --config 文件   --env 名   --pattern 文件名模式

最小单元 = 一个用例的一次执行，身份为 (run_id, case_id, param_id, attempt)。param_id 预留给数据驱动，当前恒为 null。

退出码：0 全部通过  1 存在断言失败／意外成功  2 存在错误  3 没有收集到用例  4 配置错误  5 全部跳过
        6 发现／运行阶段的框架内部错误  7 结果工件写入失败（结果不可信，调用方不应把本次运行当作已有结论）
优先级：7 > 6 > 4 > 2 > 1 > 3 > 5 > 0。
没有执行的用例（如类级 fixture 失败）记为 error／not_run，不会被悄悄丢掉；类级／模块级 SkipTest 则把其下用例记为 skipped。

unittest 事件到结果的映射（JSON outcome → JUnit → 退出码）：
  成功                  passed              <testcase/>                        不影响退出码
  addFailure            failed              <failure>                          1
  addError              error               <error>                            2
  addSkip               skipped             <skipped>                          不影响（全部跳过为 5）
  addExpectedFailure    expected_failure    <skipped message="expected failure">  不影响（unittest 语义：已知问题放行，但报告里保留真实状态）
  addUnexpectedSuccess  unexpected_success  <failure type="unexpected_success">   1（unittest 的 wasSuccessful() 同样判为不成功）
  未知状态              按 error 处理，不会判为通过

运行分为 config → collect → run → report 四个阶段；run 对象里的 phase 记录失败发生在哪一阶段。
结果 JSON／JUnit 先写临时文件再原子替换，不会留下写了一半的文件；写入失败以退出码 7 非成功退出。
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time
import traceback
import unittest
import xml.etree.ElementTree as ET

from . import config
from .case import pop_ctx
from .context import configure_run, run_info
from .errors import CleanupError, ConfigError, TransportError
from .redact import redact_text

SCHEMA_VERSION = 1
(EXIT_OK, EXIT_FAILED, EXIT_ERROR, EXIT_NO_TESTS, EXIT_CONFIG, EXIT_ALL_SKIPPED,
 EXIT_INTERNAL, EXIT_ARTIFACT) = 0, 1, 2, 3, 4, 5, 6, 7
KNOWN_OUTCOMES = ("passed", "failed", "error", "skipped", "expected_failure", "unexpected_success")


def classify(exc):
    if isinstance(exc, CleanupError):
        return "cleanup"
    if isinstance(exc, ConfigError):
        return "configuration"
    if isinstance(exc, TransportError):
        return "timeout" if exc.kind == "timeout" else "transport"
    if isinstance(exc, AssertionError):
        return "assertion"
    return "script"


class XatResult(unittest.TestResult):
    def __init__(self, on_record=None):
        super().__init__()
        self.records = []
        self.skipped_scopes = []     # 类级／模块级 SkipTest：[(unittest 给出的描述, 原因)]
        self._cur = None
        self._on_record = on_record

    def _emit(self, rec):
        self.records.append(rec)
        if self._on_record:
            self._on_record(rec)

    def _new_record(self, case_id, **extra):
        rec = {"case_id": case_id, "param_id": None, "attempt": run_info()["attempt"],
               "outcome": "passed", "failure_class": None, "issues": []}
        rec.update(extra)
        return rec

    def startTest(self, test):
        super().startTest(test)
        self._cur = self._new_record(test.id(), _t0=time.perf_counter())

    # 同一个用例可能先后收到多个事件（如子测试失败后又 skipTest、用例体通过后清理出错）。
    # 结论只能“变得更严重”，不能被后来的较轻事件覆盖：失败之后的跳过不能把失败改写成 skipped。
    _SEVERITY = {"passed": 0, "expected_failure": 1, "skipped": 2, "unexpected_success": 3, "failed": 4, "error": 5}

    @classmethod
    def _escalate(cls, rec, outcome):
        if cls._SEVERITY.get(outcome, 99) > cls._SEVERITY.get(rec["outcome"], 99):
            rec["outcome"] = outcome

    def _issue(self, test, err, outcome):
        orphan = self._cur is None   # 没有对应的 startTest：类级／模块级 fixture 的错误
        cur = self._new_record(str(test), scope="fixture", duration_ms=0.0) if orphan else self._cur
        exc = err[1]
        cls = classify(exc)
        cur["issues"].append({
            "class": cls, "type": type(exc).__name__, "message": redact_text(str(exc)),
            "traceback": redact_text("".join(traceback.format_exception(*err))),
        })
        if cur["failure_class"] is None:    # 主失败 = 第一个问题；清理失败不覆盖它
            cur["failure_class"] = cls
        self._escalate(cur, outcome)
        if orphan:
            self._emit(cur)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._issue(test, err, "failed")

    def addError(self, test, err):
        super().addError(test, err)
        self._issue(test, err, "error")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self._issue(test, err, "failed" if issubclass(err[0], AssertionError) else "error")

    def _in_case(self, test):
        return self._cur is not None and self._cur["case_id"] == test.id()

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        reason = redact_text(reason)         # 跳过原因是自由文本，同样可能带出凭证
        if not self._in_case(test):
            # 类级／模块级跳过（setUpClass／setUpModule 抛 SkipTest）：此时没有 startTest，没有“当前用例”。
            # 其下用例在 run() 收尾时记为 skipped，见 _fill_unexecuted。
            self.skipped_scopes.append((str(test), reason))
            return
        self._escalate(self._cur, "skipped")
        self._cur["skip_reason"] = reason

    def addExpectedFailure(self, test, err):
        """预期失败：按 unittest 语义放行（不影响退出码），但报告里保留真实状态，不记为普通 passed。"""
        super().addExpectedFailure(test, err)
        if not self._in_case(test):
            return
        exc = err[1]
        self._cur["expected_failure"] = {
            "type": type(exc).__name__, "message": redact_text(str(exc)),
            "traceback": redact_text("".join(traceback.format_exception(*err))),
        }
        self._escalate(self._cur, "expected_failure")

    def addUnexpectedSuccess(self, test):
        """意外成功：与 unittest 一致，视为不成功（wasSuccessful() 为 False），记为失败类问题。"""
        super().addUnexpectedSuccess(test)
        if not self._in_case(test):
            return
        self._cur["issues"].append({
            "class": "unexpected_success", "type": "UnexpectedSuccess",
            "message": "用例标记为 expectedFailure，但执行成功了：预期的失败没有出现", "traceback": "",
        })
        if self._cur["failure_class"] is None:
            self._cur["failure_class"] = "unexpected_success"
        self._escalate(self._cur, "unexpected_success")

    def stopTest(self, test):
        super().stopTest(test)
        cur, self._cur = self._cur, None
        cur["duration_ms"] = round((time.perf_counter() - cur.pop("_t0")) * 1000, 1)
        ctx = pop_ctx(test.id())
        if ctx is not None:
            cur["trace_id"] = ctx.trace_id
            cur["requests"] = [c.to_dict() for c in ctx.calls]
            if ctx.extra:
                cur["extra"] = ctx.extra
            if ctx.hook_errors:
                cur["hook_errors"] = ctx.hook_errors
        self._emit(cur)


class Events:
    """逐条追加的 JSON Lines。每条写完立即 flush，进程被强杀时已完成的用例不丢。"""

    def __init__(self, path):
        self.f = None
        self.error = None        # 事件文件的写入问题；由 _finish 并入结果，使退出码非成功
        if path:
            try:
                self.f = open(path, "a", encoding="utf-8")
            except OSError as e:
                self.error = "事件文件无法打开：%s：%s" % (path, e)

    def write(self, obj):
        if self.f:
            try:
                self.f.write(json.dumps(obj, ensure_ascii=False) + "\n")
                self.f.flush()
            except OSError as e:
                self.error = self.error or "事件文件写入失败：%s" % e
                self.close()

    def close(self):
        if self.f:
            try:
                self.f.close()
            except OSError:
                pass
            self.f = None


def _flatten(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from _flatten(t)
        else:
            yield t


def _package_root(path):
    """向上找到最外层的包目录的父目录；返回（该父目录，path 相对它的点号路径）。"""
    d, base = os.path.split(path)
    parts = [os.path.splitext(base)[0]]
    while os.path.exists(os.path.join(d, "__init__.py")):
        d, pkg = os.path.split(d)
        parts.insert(0, pkg)
    return d, ".".join(parts)


def collect(paths, pattern="test*.py", k=None):
    """收集用例。同一个用例无论按目录还是按单个文件收集，用例 ID 都相同（含包名前缀）。
    非法的 -k 正则属于用户输入错误，抛 ConfigError；模块导入失败由 unittest 生成会报告为 error 的用例，不会丢失。"""
    rx = None
    if k:
        try:
            rx = re.compile(k)
        except re.error as e:
            raise ConfigError("-k 不是合法的正则表达式 %r：%s" % (k, e))
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for p in paths:
        p = os.path.abspath(p)
        if not os.path.exists(p):
            raise ConfigError("路径不存在：%s" % p)
        if os.path.isdir(p):
            top = _package_root(os.path.join(p, "_"))[0] if os.path.exists(os.path.join(p, "__init__.py")) else p
            if top not in sys.path:
                sys.path.insert(0, top)
            suite.addTests(loader.discover(p, pattern=pattern, top_level_dir=top))
        else:
            top, name = _package_root(p)
            if top not in sys.path:
                sys.path.insert(0, top)
            suite.addTests(loader.loadTestsFromName(name))
    tests = list(_flatten(suite))
    if rx is not None:
        # 加载失败（导入错误等）的占位用例不参与过滤：它们代表“该文件里的用例根本没能收集”，
        # 被 -k 悄悄滤掉会让一份坏文件变成绿色。
        tests = [t for t in tests if is_load_failure(t) or rx.search(t.id())]
    return tests


def is_load_failure(test):
    """unittest 为导入失败等收集错误生成的占位用例（运行时会报告为 error）。"""
    return type(test).__name__ == "_FailedTest"


def exit_code(records):
    if not records:
        return EXIT_NO_TESTS
    classes = [r["failure_class"] for r in records]
    if "configuration" in classes:
        return EXIT_CONFIG
    # 未知状态一律保守地按错误处理，绝不判为通过
    if any(r["outcome"] == "error" or r["outcome"] not in KNOWN_OUTCOMES for r in records):
        return EXIT_ERROR
    if any(r["outcome"] in ("failed", "unexpected_success") for r in records):
        return EXIT_FAILED
    if all(r["outcome"] == "skipped" for r in records):
        return EXIT_ALL_SKIPPED
    return EXIT_OK


def _atomic_write(path, write):
    """先写同目录临时文件再原子替换：读取方要么看到完整的新文件，要么看到旧文件，不会读到写了一半的内容。"""
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".xat-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            write(f)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def write_junit(path, records):
    def n(*outcomes):
        return str(sum(r["outcome"] in outcomes for r in records))

    unknown = [r for r in records if r["outcome"] not in KNOWN_OUTCOMES]
    suite = ET.Element("testsuite", name="xat", tests=str(len(records)),
                       failures=n("failed", "unexpected_success"),
                       errors=str(int(n("error")) + len(unknown)),
                       skipped=n("skipped", "expected_failure"))
    for r in records:
        mod, _, name = r["case_id"].rpartition(".")
        tc = ET.SubElement(suite, "testcase", classname=mod, name=name, time=str(r.get("duration_ms", 0) / 1000))
        outcome = r["outcome"]
        if outcome == "skipped":
            ET.SubElement(tc, "skipped", message=r.get("skip_reason", ""))
        elif outcome == "expected_failure":      # 保留真实状态：JUnit 里是带标记的 skipped，而不是普通通过
            ef = r.get("expected_failure", {})
            el = ET.SubElement(tc, "skipped", message="expected failure: %s" % ef.get("message", "")[:400],
                               type="expected_failure")
            el.text = ef.get("traceback", "")
        elif outcome not in KNOWN_OUTCOMES:
            ET.SubElement(tc, "error", message="未知结果状态 %r，按错误处理" % (outcome,), type="unknown_outcome")
        for i in r["issues"]:
            tag = "failure" if outcome in ("failed", "unexpected_success") and i is r["issues"][0] else "error"
            el = ET.SubElement(tc, tag, message=i["message"][:500], type="%s/%s" % (i["class"], i["type"]))
            el.text = i["traceback"]
    tree = ET.ElementTree(suite)
    _atomic_write(path, lambda f: tree.write(f, encoding="utf-8", xml_declaration=True))


def report(records, out=sys.stderr):
    for r in records:
        if r["outcome"] in ("passed", "skipped", "expected_failure"):
            continue
        out.write("\n[%s/%s] %s\n" % (r["outcome"].upper(), r["failure_class"], r["case_id"]))
        for i in r["issues"]:
            out.write("  - %s %s: %s\n" % (i["class"], i["type"], i["message"].splitlines()[0] if i["message"] else ""))
        if r.get("requests"):
            out.write("  请求链（trace_id=%s）：\n" % r.get("trace_id"))
            for c in r["requests"]:
                out.write("    #%d %s %s -> %s (%.0fms)%s\n" % (
                    c["seq"], c["method"], c["url"], c["status_code"] if c["status_code"] is not None else "ERR",
                    c["elapsed_ms"], " " + c["error"] if c.get("error") else ""))


def _summary(records):
    def n(outcome):
        return sum(r["outcome"] == outcome for r in records)

    known = sum(n(o) for o in KNOWN_OUTCOMES)
    return {
        "total": len(records), "passed": n("passed"), "failed": n("failed"),
        "error": n("error") + (len(records) - known),     # 未知状态按错误统计
        "skipped": n("skipped"), "expected_failure": n("expected_failure"),
        "unexpected_success": n("unexpected_success"),
    }


def _finish(records, code, started, error, result_json, junit, ev, phase=None):
    """写出全部工件并返回最终退出码。任何一份工件写不出来，退出码都是 EXIT_ARTIFACT，绝不当作成功。

    结束状态（退出码、错误原因）对外有三处出口：结果 JSON、事件文件的 run_end、进程退出码。
    它们必须一致，所以顺序是：JUnit → 结果 JSON → run_end 事件；任何一步失败都把最终状态改为 EXIT_ARTIFACT，
    并回头修正已写出的出口——JSON 已落盘则原子重写；重写也失败时删除它，宁可没有结果文件，也不留下与退出码矛盾的文件。
    """
    info = run_info()
    summary = _summary(records)
    state = {"code": code, "error": error, "phase": phase, "problems": []}

    def fail(msg):
        state["problems"].append(msg)
        state.update(code=EXIT_ARTIFACT, phase="report",
                     error="; ".join(filter(None, [error] + state["problems"])))

    def write_json():
        doc = {"schema_version": SCHEMA_VERSION,
               "run": {"run_id": info["run_id"], "attempt": info["attempt"], "started_at": started,
                       "finished_at": time.time(), "exit_code": state["code"], "error": state["error"],
                       "phase": state["phase"]},
               "summary": summary, "cases": records}
        _atomic_write(result_json, lambda f: f.write(json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8")))

    if junit:
        try:
            write_junit(junit, records)
        except Exception as e:  # noqa: BLE001
            fail("JUnit 写入失败：%s：%s" % (junit, e))
    json_written = False
    if result_json:
        try:
            write_json()
            json_written = True
        except Exception as e:  # noqa: BLE001
            fail("结果 JSON 写入失败：%s：%s" % (result_json, e))
    ev.write({"event": "run_end", "exit_code": state["code"], "summary": summary, "error": state["error"]})
    if ev.error and state["code"] != EXIT_ARTIFACT:
        fail(ev.error)
        if json_written:                      # JSON 里还是旧的退出码，必须同步
            try:
                write_json()
            except Exception as e:  # noqa: BLE001
                state["problems"].append("结果 JSON 重写失败：%s" % e)
                try:
                    os.remove(result_json)
                except OSError:
                    pass
    for msg in state["problems"]:
        sys.stderr.write("工件错误：%s\n" % msg)
    report(records)
    sys.stderr.write("\n%s  退出码=%d\n" % ("  ".join("%s=%d" % kv for kv in summary.items()), state["code"]))
    return state["code"]


def _fill_unexecuted(result, tests):
    """没有执行的用例不能悄悄消失。
    - 类级／模块级 SkipTest：其下用例记为 skipped，原因取自 unittest 给出的跳过原因；
    - 类级／模块级 fixture 失败：unittest 直接跳过其余用例，记为 error／not_run。"""
    skip_prefixes = []
    for desc, reason in result.skipped_scopes:
        m = re.match(r"(?:setUpClass|setUpModule) \((.+)\)$", desc)
        if m:
            skip_prefixes.append((m.group(1) + ".", reason))
    executed = {r["case_id"] for r in result.records}
    for t in tests:
        if t.id() in executed:
            continue
        reason = next((r for prefix, r in skip_prefixes if t.id().startswith(prefix)), None)
        if reason is not None:
            rec = result._new_record(t.id(), outcome="skipped", duration_ms=0.0, skip_reason=reason, scope="fixture")
        else:
            rec = result._new_record(t.id(), outcome="error", failure_class="not_run", duration_ms=0.0,
                                     issues=[{"class": "not_run", "type": "NotRun",
                                              "message": "未执行：所在类或模块的 fixture 失败（见同一次运行中的 fixture 错误）",
                                              "traceback": ""}])
        result._emit(rec)


def run(paths, k=None, cases=None, config_file=None, env=None, result_json=None, junit=None,
        pattern="test*.py", run_id=None, attempt=1, events=None):
    """四个阶段：config → collect → run → report。每个阶段的失败都有明确的来源（run.phase）与退出码，
    且尽可能写出结果文档：用户输入错误（配置、-k、路径、--case）为 EXIT_CONFIG；
    框架或发现阶段的意外异常为 EXIT_INTERNAL；工件写不出来为 EXIT_ARTIFACT。"""
    configure_run(run_id, attempt)
    started = time.time()
    ev = Events(events)
    try:
        try:
            config.load(config_file, env)
        except ConfigError as e:
            sys.stderr.write("配置错误：%s\n" % e)
            return _finish([], EXIT_CONFIG, started, str(e), result_json, junit, ev, phase="config")

        try:
            tests = collect(paths, pattern=pattern, k=k)
        except ConfigError as e:
            sys.stderr.write("配置错误：%s\n" % e)
            return _finish([], EXIT_CONFIG, started, str(e), result_json, junit, ev, phase="collect")
        except Exception as e:  # noqa: BLE001 - 发现阶段的意外异常也必须有结构化结果
            msg = redact_text("发现用例失败：%s: %s" % (type(e).__name__, e))
            sys.stderr.write("%s\n%s" % (msg, redact_text(traceback.format_exc())))
            return _finish([], EXIT_INTERNAL, started, msg, result_json, junit, ev, phase="collect")

        if cases:
            known = {t.id() for t in tests}
            missing = [c for c in cases if c not in known]
            if missing:
                msg = "指定的用例不存在：%s" % ", ".join(missing)
                sys.stderr.write("配置错误：%s\n" % msg)
                return _finish([], EXIT_CONFIG, started, msg, result_json, junit, ev, phase="collect")
            wanted = set(cases)
            tests = [t for t in tests if t.id() in wanted or is_load_failure(t)]

        info = run_info()
        ev.write({"event": "run_start", "run_id": info["run_id"], "attempt": info["attempt"],
                  "total": len(tests), "case_ids": [t.id() for t in tests]})
        result = XatResult(on_record=lambda rec: ev.write({"event": "case_end", "record": rec}))
        try:
            unittest.TestSuite(tests).run(result)
        except Exception as e:  # noqa: BLE001 - 运行器自身出错：保留已有记录，退出码标明是框架问题
            msg = redact_text("运行阶段框架错误：%s: %s" % (type(e).__name__, e))
            sys.stderr.write("%s\n%s" % (msg, redact_text(traceback.format_exc())))
            return _finish(result.records, EXIT_INTERNAL, started, msg, result_json, junit, ev, phase="run")

        _fill_unexecuted(result, tests)
        records = result.records
        return _finish(records, exit_code(records), started, None, result_json, junit, ev, phase="report")
    finally:
        ev.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="xat")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="运行用例")
    r.add_argument("paths", nargs="+")
    r.add_argument("-k", help="按用例 ID 过滤的正则")
    r.add_argument("--case", action="append", dest="cases", help="精确用例 ID，可重复；不存在则配置错误")
    r.add_argument("--run-id")
    r.add_argument("--attempt", type=int, default=1)
    r.add_argument("--config")
    r.add_argument("--env")
    r.add_argument("--result-json")
    r.add_argument("--junit")
    r.add_argument("--events", help="逐条追加的 JSON Lines 事件文件")
    r.add_argument("--pattern", default="test*.py")
    a = ap.parse_args(argv)
    return run(a.paths, k=a.k, cases=a.cases, config_file=a.config, env=a.env, result_json=a.result_json,
               junit=a.junit, pattern=a.pattern, run_id=a.run_id, attempt=a.attempt, events=a.events)


if __name__ == "__main__":
    sys.exit(main())
