"""xatrun 命令行；数字退出码只在入口返回。"""
import argparse

# 导出发现与加载辅助函数，供调用方按需导入。
from xat._discovery import collect, collect_files, discover, load_module, test_files


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("并发数必须是正整数")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(prog="xatrun", description="HTTP 业务测试运行器")
    parser.add_argument("paths", nargs="+", help="一个或多个测试目录或 .py 文件")
    parser.add_argument("-c", "--concurrent", type=positive_int, default=1,
                        help="最大并发任务数，默认 1（默认按单个测试方法调度）")
    parser.add_argument("--case-timeout", type=float, default=300.0,
                        help="每方法执行时限（秒），默认 300，必须大于 0")
    parser.add_argument("--parallel-scope", choices=["case", "file"], default="case",
                        help="并发调度粒度：默认 case（按方法隔离），file（按文件隔离并保留文件内串行与共享 fixture）")
    parser.add_argument("-p", "--pattern", default="test*.py", help="目录发现模式，默认 test*.py")
    parser.add_argument("-v", "--verbose", action="store_true", help="详细输出模式（默认已显示场景说明和执行阶段）")
    parser.add_argument("--log-level", default="INFO",
                     choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
                     help="xat 日志级别，默认 INFO；执行边界和异常详情始终显示")
    parser.add_argument("--log-style", default="standard", choices=["standard", "simple"],
                     help="日志格式，默认 standard")
    parser.add_argument("--color", default="auto", choices=["auto", "always", "never"],
                     help="日志颜色，默认 auto；重定向时自动使用纯文本")
    parser.add_argument("--http-log", choices=["full", "summary", "off"], default="full",
                        help="HTTP 日志：默认 full，summary 仅摘要，off 关闭")
    parser.add_argument("--redact-http", action="store_true",
                        help="开启控制台 HTTP 日志自动脱敏（JSON 报告中的失败 HTTP 摘要始终脱敏）")
    parser.add_argument("--json-report", help="将结构化运行结果写入 JSON 文件")
    parser.add_argument("--junit-xml", help="将运行结果导出为标准 JUnit XML（便于接入 CI/每日回归）")
    parser.add_argument("-k", "--keyword", default=None,
                        help="按用例名或 playbook_id 关键字过滤执行")
    parser.add_argument("--tag", action="append", default=[],
                        help="按 @case_meta 标签过滤执行，可重复指定（需同时满足）")
    args = parser.parse_args(argv)
    tags = []
    for raw in args.tag:
        for item in raw.split(","):
            item = item.strip()
            if item and item not in tags:
                tags.append(item)
    from xat.runner import RunRequest, run
    return run(RunRequest(paths=args.paths, concurrent=args.concurrent, pattern=args.pattern,
                          verbose=args.verbose, log_level=args.log_level, log_style=args.log_style,
                          color=args.color, json_report=args.json_report, http_log=args.http_log,
                          parallel_scope=args.parallel_scope, case_timeout=args.case_timeout,
                          junit_xml=args.junit_xml, redact_http=args.redact_http,
                          keyword=args.keyword, tags=tuple(tags))).exit_code


if __name__ == "__main__":
    raise SystemExit(main())
