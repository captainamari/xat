"""运行器：xat run <路径...> [选择] [身份] [输出]

选择：  -k 正则（按用例 ID 过滤）    --case 用例ID（精确，可重复；不存在则报配置错误）
身份：  --run-id 运行ID（缺省随机）    --attempt 第几次执行（缺省 1）
输出：  --result-json 文件   --junit 文件   --events 文件（逐条追加的 JSON Lines，被强杀后仍保留已完成的用例）
其他：  --config 文件   --env 名   --pattern 文件名模式

最小单元 = 一个用例的一次执行，身份为 (run_id, case_id, param_id, attempt)。param_id 预留给数据驱动，当前恒为 null。

退出码：0 全部通过  1 存在断言失败  2 存在错误  3 没有收集到用例  4 配置错误  5 全部跳过
优先级：4 > 2 > 1 > 3 > 5 > 0。
没有执行的用例（如类级 fixture 失败）记为 error／not_run，不会被悄悄丢掉。
"""
import argparse
import json
import os
import re
import sys
import time
import traceback
import unittest
import xml.etree.ElementTree as ET

from . import config
from .case import pop_ctx
from .context import configure_run, run_info
from .errors import CleanupError, ConfigError, TransportError

SCHEMA_VERSION = 1
EXIT_OK, EXIT_FAILED, EXIT_ERROR, EXIT_NO_TESTS, EXIT_CONFIG, EXIT_ALL_SKIPPED = 0, 1, 2, 3, 4, 5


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

    def _issue(self, test, err, outcome):
        orphan = self._cur is None   # 没有对应的 startTest：类级／模块级 fixture 的错误
        cur = self._new_record(str(test), scope="fixture", duration_ms=0.0) if orphan else self._cur
        exc = err[1]
        cls = classify(exc)
        cur["issues"].append({
            "class": cls, "type": type(exc).__name__, "message": str(exc),
            "traceback": "".join(traceback.format_exception(*err)),
        })
        if cur["failure_class"] is None:    # 主失败 = 第一个问题；清理失败不覆盖它
            cur["failure_class"] = cls
        if outcome == "error" or cur["outcome"] == "passed":
            cur["outcome"] = outcome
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

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._cur["outcome"] = "skipped"
        self._cur["skip_reason"] = reason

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
        self.f = open(path, "a", encoding="utf-8") if path else None

    def write(self, obj):
        if self.f:
            self.f.write(json.dumps(obj, ensure_ascii=False) + "\n")
            self.f.flush()

    def close(self):
        if self.f:
            self.f.close()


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
    """收集用例。同一个用例无论按目录还是按单个文件收集，用例 ID 都相同（含包名前缀）。"""
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for p in paths:
        p = os.path.abspath(p)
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
    if k:
        rx = re.compile(k)
        tests = [t for t in tests if rx.search(t.id())]
    return tests


def exit_code(records):
    if not records:
        return EXIT_NO_TESTS
    classes = [r["failure_class"] for r in records]
    if "configuration" in classes:
        return EXIT_CONFIG
    if any(r["outcome"] == "error" for r in records):
        return EXIT_ERROR
    if any(r["outcome"] == "failed" for r in records):
        return EXIT_FAILED
    if all(r["outcome"] == "skipped" for r in records):
        return EXIT_ALL_SKIPPED
    return EXIT_OK


def write_junit(path, records):
    suite = ET.Element("testsuite", name="xat", tests=str(len(records)),
                       failures=str(sum(r["outcome"] == "failed" for r in records)),
                       errors=str(sum(r["outcome"] == "error" for r in records)),
                       skipped=str(sum(r["outcome"] == "skipped" for r in records)))
    for r in records:
        mod, _, name = r["case_id"].rpartition(".")
        tc = ET.SubElement(suite, "testcase", classname=mod, name=name, time=str(r.get("duration_ms", 0) / 1000))
        if r["outcome"] == "skipped":
            ET.SubElement(tc, "skipped", message=r.get("skip_reason", ""))
        for i in r["issues"]:
            tag = "failure" if r["outcome"] == "failed" and i is r["issues"][0] else "error"
            el = ET.SubElement(tc, tag, message=i["message"][:500], type="%s/%s" % (i["class"], i["type"]))
            el.text = i["traceback"]
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)


def report(records, out=sys.stderr):
    for r in records:
        if r["outcome"] in ("passed", "skipped"):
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


def _finish(records, code, started, error, result_json, junit, ev):
    info = run_info()
    summary = {
        "total": len(records),
        "passed": sum(r["outcome"] == "passed" for r in records),
        "failed": sum(r["outcome"] == "failed" for r in records),
        "error": sum(r["outcome"] == "error" for r in records),
        "skipped": sum(r["outcome"] == "skipped" for r in records),
    }
    doc = {"schema_version": SCHEMA_VERSION,
           "run": {"run_id": info["run_id"], "attempt": info["attempt"], "started_at": started,
                   "finished_at": time.time(), "exit_code": code, "error": error},
           "summary": summary, "cases": records}
    if result_json:
        with open(result_json, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
    if junit:
        write_junit(junit, records)
    ev.write({"event": "run_end", "exit_code": code, "summary": summary, "error": error})
    report(records)
    sys.stderr.write("\n%s  退出码=%d\n" % ("  ".join("%s=%d" % kv for kv in summary.items()), code))
    return code


def run(paths, k=None, cases=None, config_file=None, env=None, result_json=None, junit=None,
        pattern="test*.py", run_id=None, attempt=1, events=None):
    configure_run(run_id, attempt)
    started = time.time()
    ev = Events(events)
    try:
        try:
            config.load(config_file, env)
        except ConfigError as e:
            sys.stderr.write("配置错误：%s\n" % e)
            return _finish([], EXIT_CONFIG, started, str(e), result_json, junit, ev)

        tests = collect(paths, pattern=pattern, k=k)
        if cases:
            known = {t.id() for t in tests}
            missing = [c for c in cases if c not in known]
            if missing:
                msg = "指定的用例不存在：%s" % ", ".join(missing)
                sys.stderr.write("配置错误：%s\n" % msg)
                return _finish([], EXIT_CONFIG, started, msg, result_json, junit, ev)
            wanted = set(cases)
            tests = [t for t in tests if t.id() in wanted]

        info = run_info()
        ev.write({"event": "run_start", "run_id": info["run_id"], "attempt": info["attempt"],
                  "total": len(tests), "case_ids": [t.id() for t in tests]})
        result = XatResult(on_record=lambda rec: ev.write({"event": "case_end", "record": rec}))
        unittest.TestSuite(tests).run(result)

        # 没有执行的用例不能悄悄消失：类级／模块级 fixture 失败时 unittest 会直接跳过其余用例
        executed = {r["case_id"] for r in result.records}
        for t in tests:
            if t.id() not in executed:
                rec = result._new_record(t.id(), outcome="error", failure_class="not_run", duration_ms=0.0,
                                         issues=[{"class": "not_run", "type": "NotRun",
                                                  "message": "未执行：所在类或模块的 fixture 失败（见同一次运行中的 fixture 错误）",
                                                  "traceback": ""}])
                result._emit(rec)
        records = result.records
        return _finish(records, exit_code(records), started, None, result_json, junit, ev)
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
