"""结构化用例执行结果与状态定义；业务预期由断言决定。"""
from dataclasses import asdict, dataclass, field
from enum import IntEnum
import json
import math
import os
from pathlib import Path
import tempfile
from uuid import uuid4


class CaseRunState(IntEnum):
    SUCCESS = 0
    ASSERT_ERROR = 1
    SCRIPT_ERROR = 2
    SYSTEM_ERROR = 3
    TIMEOUT_ERROR = 4


COUNTERS = ("collected", "tests", "failures", "errors", "skipped",
            "expected_failures", "unexpected_successes", "worker_errors")
_EVENTS = {"failure": "failures", "error": "errors", "skip": "skipped",
           "expected_failure": "expected_failures", "unexpected_success": "unexpected_successes"}


@dataclass
class ErrorInfo:
    code: str
    message: str
    state: CaseRunState | None = CaseRunState.SYSTEM_ERROR
    exception_type: str = ""
    traceback: str = ""
    target: str = ""
    scope: str = "case"
    source_file: str = ""
    event: str = ""


@dataclass
class CaseResult:
    case_id: str
    state: CaseRunState | None
    source_file: str = ""
    duration: float = 0.0
    issues: list[ErrorInfo] = field(default_factory=list)
    case_run_id: str = field(default_factory=lambda: str(uuid4()))
    # 执行状态备注（completed/skipped/expected_failure/interrupted/timed_out）；跳过与 expectedFailure 不计成功。
    execution: str = "completed"
    # 可选业务元数据（如 playbook_id、kb_refs、tags）与失败时的脱敏 HTTP 现场摘要。
    meta: dict = field(default_factory=dict)
    http_exchanges: list[dict] = field(default_factory=list)


@dataclass
class RunResult:
    run_id: str = field(default_factory=lambda: str(uuid4()))
    files: list[str] = field(default_factory=list)
    cases: list[CaseResult] = field(default_factory=list)
    issues: list[ErrorInfo] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(COUNTERS, 0))
    complete: bool = True
    duration: float = 0.0
    # 命令退出信息，不是 case 状态。
    exit_code: int = 0

    @property
    def successful_cases(self):
        return [c for c in self.cases if c.state == CaseRunState.SUCCESS and c.execution == "completed"]

    @property
    def failed_cases(self):
        return [c for c in self.cases if c.state is not None and c.state != CaseRunState.SUCCESS]

    @property
    def file_states(self):
        """文件完整通过才成功；加载/fixture/worker 错误仍可使文件失败。"""
        rank = {CaseRunState.ASSERT_ERROR: 1, CaseRunState.SCRIPT_ERROR: 2,
                CaseRunState.TIMEOUT_ERROR: 3, CaseRunState.SYSTEM_ERROR: 4}
        results = {}
        for path in self.files:
            cases = [c for c in self.cases if c.source_file == path]
            issues = [i for i in self.issues if i.source_file == path]
            failures = [item.state for item in [*cases, *issues]
                        if item.state is not None and item.state != CaseRunState.SUCCESS]
            if not self.complete and any(not i.source_file and i.scope == "run" for i in self.issues):
                failures.append(CaseRunState.SYSTEM_ERROR)
            if failures:
                results[path] = max(failures, key=rank.get)
            else:
                results[path] = CaseRunState.SUCCESS if cases and all(
                    c.state == CaseRunState.SUCCESS and c.execution == "completed" for c in cases
                ) and not any(i.event in ("skip", "expected_failure") for i in issues) else None
        return results

    def refresh_result(self):
        if self.exit_code in (2, 130):
            return
        if (not self.complete or self.failed_cases or
                any(self.counts[k] for k in ("failures", "errors", "unexpected_successes", "worker_errors")) or
                any(i.state is not None and i.state != CaseRunState.SUCCESS for i in self.issues)):
            self.exit_code = 1
        else:
            self.exit_code = 0 if self.counts["collected"] else 3

    def merge(self, other):
        self.cases.extend(other.cases)
        self.issues.extend(other.issues)
        for name in COUNTERS:
            self.counts[name] += other.counts[name]
        self.complete = self.complete and other.complete
        if other.exit_code == 130:
            self.exit_code = 130
        self.refresh_result()

    def to_dict(self):
        def encode(value):
            if isinstance(value, CaseRunState):
                return value.name
            if isinstance(value, dict):
                return {key: encode(item) for key, item in value.items()}
            if isinstance(value, list):
                return [encode(item) for item in value]
            return value
        return {"schema_version": 2, **encode(asdict(self))}

    def write_json(self, path):
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2, allow_nan=False)
        target = Path(path)
        fd, temporary = tempfile.mkstemp(prefix=".xatrun-", suffix=".json", dir=target.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(payload + "\n")
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @classmethod
    def from_dict(cls, data):
        """严格解析 JSON 报告（schema_version=2），校验字段、方法身份、事件计数与退出码一致性。"""
        def keys(value, expected, optional=()):
            if not isinstance(value, dict):
                raise ValueError("无效的结果字段")
            actual = set(value)
            req = set(expected)
            allowed = req | set(optional)
            if not (req <= actual <= allowed):
                raise ValueError("无效的结果字段")

        def string(value):
            if not isinstance(value, str):
                raise ValueError("结果文本必须是字符串")
            return value

        def duration(value):
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError("无效的耗时")
            return value

        def sequence(value):
            if not isinstance(value, list):
                raise ValueError("结果字段必须是列表")
            return value

        def state(value):
            if value is None:
                return None
            if not isinstance(value, str) or value not in CaseRunState.__members__:
                raise ValueError("无效的用例结果")
            return CaseRunState[value]

        def issue(value):
            keys(value, ErrorInfo.__dataclass_fields__)
            for name in ErrorInfo.__dataclass_fields__:
                if name != "state": string(value[name])
            if value["event"] not in ("", *_EVENTS):
                raise ValueError("无效的 unittest 事件")
            parsed = state(value["state"])
            allowed = {"failure": (CaseRunState.ASSERT_ERROR,), "unexpected_success": (CaseRunState.ASSERT_ERROR,),
                       "error": (CaseRunState.SCRIPT_ERROR, CaseRunState.TIMEOUT_ERROR, CaseRunState.SYSTEM_ERROR),
                       "skip": (None,), "expected_failure": (None,)}
            if value["event"] in allowed and parsed not in allowed[value["event"]]:
                raise ValueError("事件与结果分类不一致")
            return ErrorInfo(**{**value, "state": parsed})

        keys(data, {*cls.__dataclass_fields__, "schema_version"})
        if type(data["schema_version"]) is not int or data["schema_version"] != 2:
            raise ValueError("不支持的结果版本，需要 schema_version=2")
        keys(data["counts"], COUNTERS)
        if any(type(v) is not int or v < 0 for v in data["counts"].values()):
            raise ValueError("无效的结果计数")
        if type(data["complete"]) is not bool:
            raise ValueError("complete 必须是布尔值")
        if type(data["exit_code"]) is not int or data["exit_code"] not in (0, 1, 2, 3, 130):
            raise ValueError("无效的退出码")
        result = cls(run_id=string(data["run_id"]), files=[string(f) for f in sequence(data["files"])],
                     issues=[issue(i) for i in sequence(data["issues"])], counts=dict(data["counts"]),
                     complete=data["complete"], duration=duration(data["duration"]), exit_code=data["exit_code"])
        required_case_fields = ("case_id", "state", "source_file", "duration", "issues", "case_run_id", "execution")
        optional_case_fields = ("meta", "http_exchanges")
        for value in sequence(data["cases"]):
            keys(value, required_case_fields, optional_case_fields)
            meta = value.get("meta", {})
            if not isinstance(meta, dict):
                raise ValueError("用例元数据必须是字典")
            exchanges = value.get("http_exchanges", [])
            if not isinstance(exchanges, list) or any(not isinstance(item, dict) for item in exchanges):
                raise ValueError("HTTP 诊断摘要必须是字典列表")
            case = CaseResult(case_id=string(value["case_id"]), state=state(value["state"]),
                              source_file=string(value["source_file"]), duration=duration(value["duration"]),
                              issues=[issue(i) for i in sequence(value["issues"])],
                              case_run_id=string(value["case_run_id"]), execution=string(value["execution"]),
                              meta=dict(meta), http_exchanges=list(exchanges))
            if case.execution not in ("completed", "skipped", "expected_failure", "interrupted", "timed_out"):
                raise ValueError("无效的执行备注")
            if (case.state is None) != (case.execution in ("skipped", "expected_failure")):
                raise ValueError("执行备注与结果不一致")
            if case.state == CaseRunState.SUCCESS and any(i.state not in (None, CaseRunState.SUCCESS) for i in case.issues):
                raise ValueError("失败事件不能出现在成功用例中")
            failures = [i.state for i in case.issues if i.state not in (None, CaseRunState.SUCCESS)]
            if case.execution == "completed":
                rank = {CaseRunState.ASSERT_ERROR: 1, CaseRunState.SCRIPT_ERROR: 2,
                        CaseRunState.TIMEOUT_ERROR: 3, CaseRunState.SYSTEM_ERROR: 4}
                expected_state = max(failures, key=rank.get) if failures else CaseRunState.SUCCESS
                if case.state != expected_state or (not failures and case.issues):
                    raise ValueError("方法结果与事件明细不一致")
            elif case.execution in ("skipped", "expected_failure"):
                expected_event = "skip" if case.execution == "skipped" else "expected_failure"
                if failures or not any(i.event == expected_event for i in case.issues):
                    raise ValueError("执行备注与事件明细不一致")
            if case.execution == "interrupted" and (result.complete or case.state != CaseRunState.SYSTEM_ERROR):
                raise ValueError("中断不能标记为完整或成功结果")
            if case.execution == "timed_out" and (result.complete or case.state != CaseRunState.TIMEOUT_ERROR
                    or not any(i.code == "case_timeout" and i.state == CaseRunState.TIMEOUT_ERROR for i in case.issues)):
                raise ValueError("超时执行备注与结果不一致")
            result.cases.append(case)
        ids = [(c.source_file, c.case_id) for c in result.cases]
        if len(set(ids)) != len(ids) or len({c.case_run_id for c in result.cases}) != len(ids):
            raise ValueError("重复的方法结果或运行 ID")
        if result.counts["tests"] != len(result.cases):
            raise ValueError("方法计数与明细不一致")
        events = [i for c in result.cases for i in c.issues] + result.issues
        for event, counter in _EVENTS.items():
            if sum(i.event == event for i in events) != result.counts[counter]:
                raise ValueError("事件明细与 unittest 计数不一致")
        if result.counts["collected"] < result.counts["tests"]:
            raise ValueError("方法结果超过已收集数量")
        if result.counts["worker_errors"] != sum(i.code == "worker_error" for i in result.issues):
            raise ValueError("worker 错误计数与明细不一致")
        expected = result.exit_code
        result.refresh_result()
        if result.exit_code != expected:
            raise ValueError("结果与退出码不一致")
        return result
