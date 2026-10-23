"""可序列化的运行结果；状态与进程退出码、HTTP 状态码分别建模。"""
from dataclasses import asdict, dataclass, field
from enum import StrEnum
import json
import math
import os
from pathlib import Path
import tempfile
from uuid import uuid4


class CaseStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    SKIPPED = "skipped"
    EXPECTED_FAILURE = "expected_failure"
    UNEXPECTED_SUCCESS = "unexpected_success"
    INTERRUPTED = "interrupted"


class RunStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    INVALID_INPUT = "invalid_input"
    NO_TESTS = "no_tests"
    INTERRUPTED = "interrupted"


COUNTERS = ("collected", "tests", "failures", "errors", "skipped",
            "expected_failures", "unexpected_successes", "worker_errors")
_EXIT_CODES = {RunStatus.PASSED: 0, RunStatus.FAILED: 1, RunStatus.INVALID_INPUT: 2,
               RunStatus.NO_TESTS: 3, RunStatus.INTERRUPTED: 130}


@dataclass
class ErrorInfo:
    """失败、异常或跳过等事件；scope 区分 case/subtest/fixture/import/worker/run。"""
    code: str
    message: str
    status: CaseStatus = CaseStatus.ERROR
    exception_type: str = ""
    traceback: str = ""
    target: str = ""
    scope: str = "case"
    source_file: str = ""


@dataclass
class CaseResult:
    case_id: str
    status: CaseStatus
    source_file: str = ""
    duration: float = 0.0
    issues: list[ErrorInfo] = field(default_factory=list)
    case_run_id: str = field(default_factory=lambda: str(uuid4()))


@dataclass
class RunResult:
    run_id: str = field(default_factory=lambda: str(uuid4()))
    status: RunStatus = RunStatus.NO_TESTS
    files: list[str] = field(default_factory=list)
    cases: list[CaseResult] = field(default_factory=list)
    issues: list[ErrorInfo] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(COUNTERS, 0))
    complete: bool = True
    duration: float = 0.0

    @property
    def exit_code(self):
        return _EXIT_CODES[self.status]

    def refresh_status(self):
        if self.status in (RunStatus.INTERRUPTED, RunStatus.INVALID_INPUT):
            return
        if (not self.complete or any(self.counts[k] for k in
                ("failures", "errors", "unexpected_successes", "worker_errors"))
                or any(i.status in (CaseStatus.ERROR, CaseStatus.FAILED,
                                    CaseStatus.UNEXPECTED_SUCCESS) for i in self.issues)):
            self.status = RunStatus.FAILED
        else:
            self.status = RunStatus.PASSED if self.counts["collected"] else RunStatus.NO_TESTS

    def merge(self, other):
        self.cases.extend(other.cases)
        self.issues.extend(other.issues)
        for name in COUNTERS:
            self.counts[name] += other.counts[name]
        self.complete = self.complete and other.complete
        if other.status == RunStatus.INTERRUPTED:
            self.status = RunStatus.INTERRUPTED
        self.refresh_status()

    def to_dict(self):
        return {"schema_version": 1, **asdict(self), "exit_code": self.exit_code}

    def write_json(self, path):
        """同目录临时文件 + 原子替换；失败时不留下半份报告，不创建父目录。"""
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
        """严格读取 v1 报告；未知版本、缺字段和无效计数不能被当成成功。"""
        def keys(value, expected):
            if not isinstance(value, dict) or set(value) != set(expected):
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

        def issue(value):
            keys(value, ErrorInfo.__dataclass_fields__)
            for name in ErrorInfo.__dataclass_fields__:
                string(value[name])
            return ErrorInfo(**{**value, "status": CaseStatus(value["status"])})

        keys(data, {*cls.__dataclass_fields__, "schema_version", "exit_code"})
        if type(data["schema_version"]) is not int or data["schema_version"] != 1:
            raise ValueError("不支持的结果版本")
        keys(data["counts"], COUNTERS)
        if any(type(v) is not int or v < 0 for v in data["counts"].values()):
            raise ValueError("无效的结果计数")
        if type(data["complete"]) is not bool:
            raise ValueError("complete 必须是布尔值")
        result = cls(run_id=string(data["run_id"]), status=RunStatus(data["status"]),
                     files=[string(f) for f in sequence(data["files"])],
                     issues=[issue(i) for i in sequence(data["issues"])],
                     counts=dict(data["counts"]), complete=data["complete"],
                     duration=duration(data["duration"]))
        for value in sequence(data["cases"]):
            keys(value, CaseResult.__dataclass_fields__)
            result.cases.append(CaseResult(
                case_id=string(value["case_id"]), status=CaseStatus(value["status"]),
                source_file=string(value["source_file"]), duration=duration(value["duration"]),
                issues=[issue(i) for i in sequence(value["issues"])],
                case_run_id=string(value["case_run_id"])))
        expected_status = result.status
        result.refresh_status()
        if result.status != expected_status or type(data["exit_code"]) is not int or data["exit_code"] != result.exit_code:
            raise ValueError("结果状态、计数与退出码不一致")
        # case 是方法结果的子集（导入占位和 fixture 不伪装成方法）。
        if len(result.cases) > result.counts["tests"]:
            raise ValueError("方法结果数超过 testsRun")
        if result.status == RunStatus.PASSED and any(
                c.status in (CaseStatus.FAILED, CaseStatus.ERROR, CaseStatus.UNEXPECTED_SUCCESS,
                             CaseStatus.INTERRUPTED) for c in result.cases):
            raise ValueError("失败方法不能出现在成功结果中")
        native_events = [i for c in result.cases for i in c.issues]
        native_events.extend(i for i in result.issues if i.scope in ("fixture", "import"))
        for key, status in (("failures", CaseStatus.FAILED), ("errors", CaseStatus.ERROR),
                            ("skipped", CaseStatus.SKIPPED),
                            ("expected_failures", CaseStatus.EXPECTED_FAILURE),
                            ("unexpected_successes", CaseStatus.UNEXPECTED_SUCCESS)):
            if sum(i.status == status for i in native_events) != result.counts[key]:
                raise ValueError("事件明细与 unittest 计数不一致")
        if result.complete and any(c.status == CaseStatus.INTERRUPTED for c in result.cases):
            raise ValueError("未完成的方法不能标记为完整结果")
        if result.complete and result.counts["tests"] != len(result.cases) + sum(
                i.scope == "import" for i in result.issues):
            raise ValueError("已执行方法或导入错误明细缺失")
        return result
