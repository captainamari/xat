"""面向 pytest 底座的新五态结果模型与精简 JSON 报告（schema_version=3）。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import IntEnum
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any
from uuid import uuid4


class CaseRunState(IntEnum):
    """按根因责任主体严格正交划分的五态用例结果。"""

    SUCCESS = 0        # 通过
    ASSERT_ERROR = 1   # 断言失败 / 响应契约不符 / wait_until 未收敛（服务端业务 Bug）
    CONNECT_ERROR = 2  # 网络不可达 / DNS / SSL / HTTP 请求超时 / HTTP 挂起超时（环境与网络问题）
    SCRIPT_ERROR = 3   # 测试代码异常 / 请求契约构造错 / Fixture 异常 / 脚本死循环超时（脚本缺陷）
    SYSTEM_ERROR = 4   # Worker 崩溃 / 中断 / 执行器故障（基础设施问题）


SCHEMA_VERSION = 3

COUNT_KEYS = (
    "total",
    "passed",
    "assert_error",
    "connect_error",
    "script_error",
    "system_error",
    "skipped",
)

_STATE_TO_COUNT = {
    CaseRunState.SUCCESS: "passed",
    CaseRunState.ASSERT_ERROR: "assert_error",
    CaseRunState.CONNECT_ERROR: "connect_error",
    CaseRunState.SCRIPT_ERROR: "script_error",
    CaseRunState.SYSTEM_ERROR: "system_error",
}


@dataclass
class ErrorInfo:
    code: str
    message: str
    state: CaseRunState | None = CaseRunState.SYSTEM_ERROR
    phase: str = "call"  # setup | call | teardown | collect | run
    exception_type: str = ""
    traceback: str = ""
    target: str = ""


@dataclass
class CaseResult:
    case_id: str  # 标准 pytest nodeid，如 tests/test_orders.py::test_create[qty=3]
    state: CaseRunState | None
    source_file: str = ""
    duration: float = 0.0
    execution: str = "completed"  # completed | skipped | xfail | interrupted
    case_run_id: str = field(default_factory=lambda: str(uuid4()))
    meta: dict[str, Any] = field(default_factory=dict)
    issues: list[ErrorInfo] = field(default_factory=list)
    http_exchanges: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class RunResult:
    run_id: str = field(default_factory=lambda: str(uuid4()))
    cases: list[CaseResult] = field(default_factory=list)
    issues: list[ErrorInfo] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(COUNT_KEYS, 0))
    complete: bool = True
    duration: float = 0.0
    exit_code: int = 0

    @property
    def successful_cases(self) -> list[CaseResult]:
        return [c for c in self.cases if c.state == CaseRunState.SUCCESS and c.execution == "completed"]

    @property
    def failed_cases(self) -> list[CaseResult]:
        return [c for c in self.cases if c.state is not None and c.state != CaseRunState.SUCCESS]

    @property
    def skipped_cases(self) -> list[CaseResult]:
        return [c for c in self.cases if c.state is None]

    def recompute_counts(self) -> None:
        counts = dict.fromkeys(COUNT_KEYS, 0)
        counts["total"] = len(self.cases)
        for case in self.cases:
            if case.state is None:
                counts["skipped"] += 1
            else:
                counts[_STATE_TO_COUNT[case.state]] += 1
        self.counts = counts

    def to_dict(self) -> dict[str, Any]:
        self.recompute_counts()

        def encode(value: Any) -> Any:
            if isinstance(value, CaseRunState):
                return value.name
            if isinstance(value, dict):
                return {k: encode(v) for k, v in value.items()}
            if isinstance(value, list):
                return [encode(v) for v in value]
            return value

        return {"schema_version": SCHEMA_VERSION, **encode(asdict(self))}

    def write_json(self, path: str | os.PathLike) -> None:
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2, allow_nan=False)
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".xat-", suffix=".json", dir=target.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(payload + "\n")
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RunResult":
        """严格解析并校验 schema_version=3 JSON 报告。"""
        if not isinstance(data, dict):
            raise ValueError("报告根节点必须是字典")
        if type(data.get("schema_version")) is not int or data["schema_version"] != SCHEMA_VERSION:
            raise ValueError(f"不支持的报告版本，需要 schema_version={SCHEMA_VERSION}")

        def require_str(val: Any, field_name: str) -> str:
            if not isinstance(val, str):
                raise ValueError(f"{field_name} 必须是字符串")
            return val

        def require_duration(val: Any) -> float:
            if type(val) not in (int, float) or not math.isfinite(val) or val < 0:
                raise ValueError("无效的 duration")
            return float(val)

        def parse_state(val: Any) -> CaseRunState | None:
            if val is None:
                return None
            if not isinstance(val, str) or val not in CaseRunState.__members__:
                raise ValueError(f"无效的 CaseRunState：{val!r}")
            return CaseRunState[val]

        def parse_issue(raw: Any) -> ErrorInfo:
            if not isinstance(raw, dict):
                raise ValueError("issue 必须是字典")
            expected = set(ErrorInfo.__dataclass_fields__)
            if set(raw) != expected:
                raise ValueError("issue 字段不完整或包含未知字段")
            return ErrorInfo(
                code=require_str(raw["code"], "issue.code"),
                message=require_str(raw["message"], "issue.message"),
                state=parse_state(raw["state"]),
                phase=require_str(raw["phase"], "issue.phase"),
                exception_type=require_str(raw["exception_type"], "issue.exception_type"),
                traceback=require_str(raw["traceback"], "issue.traceback"),
                target=require_str(raw["target"], "issue.target"),
            )

        if type(data.get("complete")) is not bool:
            raise ValueError("complete 必须是布尔值")
        if type(data.get("exit_code")) is not int:
            raise ValueError("exit_code 必须是整数")
        raw_counts = data.get("counts")
        if not isinstance(raw_counts, dict) or set(raw_counts) != set(COUNT_KEYS):
            raise ValueError("counts 字段不合法")
        if any(type(v) is not int or v < 0 for v in raw_counts.values()):
            raise ValueError("counts 必须为非负整数")

        raw_cases = data.get("cases")
        raw_issues = data.get("issues")
        if not isinstance(raw_cases, list) or not isinstance(raw_issues, list):
            raise ValueError("cases 与 issues 必须是列表")

        cases: list[CaseResult] = []
        seen_ids: set[str] = set()
        for item in raw_cases:
            if not isinstance(item, dict):
                raise ValueError("case 必须是字典")
            req = {"case_id", "state", "source_file", "duration", "execution", "case_run_id"}
            opt = {"meta", "issues", "http_exchanges"}
            if not (req <= set(item) <= (req | opt)):
                raise ValueError("case 字段不合法")
            case_id = require_str(item["case_id"], "case.case_id")
            if case_id in seen_ids:
                raise ValueError(f"重复的 case_id：{case_id}")
            seen_ids.add(case_id)
            execution = require_str(item["execution"], "case.execution")
            if execution not in ("completed", "skipped", "xfail", "interrupted"):
                raise ValueError(f"无效的 execution：{execution}")
            st = parse_state(item["state"])
            if (st is None) != (execution in ("skipped", "xfail")):
                raise ValueError("state 与 execution 不一致")
            meta = item.get("meta", {})
            exchanges = item.get("http_exchanges", [])
            if not isinstance(meta, dict):
                raise ValueError("meta 必须是字典")
            if not isinstance(exchanges, list) or any(not isinstance(x, dict) for x in exchanges):
                raise ValueError("http_exchanges 必须是字典列表")
            cases.append(
                CaseResult(
                    case_id=case_id,
                    state=st,
                    source_file=require_str(item["source_file"], "case.source_file"),
                    duration=require_duration(item["duration"]),
                    execution=execution,
                    case_run_id=require_str(item["case_run_id"], "case.case_run_id"),
                    meta=dict(meta),
                    issues=[parse_issue(i) for i in item.get("issues", [])],
                    http_exchanges=list(exchanges),
                )
            )

        result = cls(
            run_id=require_str(data.get("run_id"), "run_id"),
            cases=cases,
            issues=[parse_issue(i) for i in raw_issues],
            counts=dict(raw_counts),
            complete=data["complete"],
            duration=require_duration(data.get("duration")),
            exit_code=data["exit_code"],
        )
        expected_counts = dict(result.counts)
        result.recompute_counts()
        if result.counts != expected_counts:
            raise ValueError("counts 与 cases 明细不一致")
        return result
