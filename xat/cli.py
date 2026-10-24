"""xatrun 命令行；数字退出码只在入口返回。"""
import argparse

# 保留已有发现函数的导入路径。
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
                        help="最大并发任务数，默认 1；默认任务为一个测试方法，无固定上限 4")
    parser.add_argument("--case-timeout", type=float, default=300.0,
                        help="每方法执行时限（秒），默认 300，必须大于 0")
    parser.add_argument("--parallel-scope", choices=["case", "file"], default="case",
                        help="并发调度粒度：默认 case（方法），file 保留文件内串行与共享 fixture")
    parser.add_argument("-p", "--pattern", default="test*.py", help="目录发现模式，默认 test*.py")
    parser.add_argument("-v", "--verbose", action="store_true", help="兼容参数；当前默认已显示场景说明和执行阶段")
    parser.add_argument("--log-level", default="INFO",
                     choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
                     help="xat 日志级别，默认 INFO；执行边界和异常详情始终显示")
    parser.add_argument("--log-style", default="standard", choices=["standard", "simple"],
                     help="日志格式，默认 standard")
    parser.add_argument("--color", default="auto", choices=["auto", "always", "never"],
                     help="日志颜色，默认 auto；重定向时自动使用纯文本")
    parser.add_argument("--http-log", choices=["full", "summary", "off"], default="full",
                        help="HTTP 日志：默认 full，summary 仅摘要，off 关闭")
    parser.add_argument("--json-report", help="将结构化运行结果写入 JSON 文件")
    args = parser.parse_args(argv)
    from xat.runner import RunRequest, run
    return run(RunRequest(paths=args.paths, concurrent=args.concurrent, pattern=args.pattern,
                          verbose=args.verbose, log_level=args.log_level, log_style=args.log_style,
                          color=args.color, json_report=args.json_report, http_log=args.http_log, parallel_scope=args.parallel_scope, case_timeout=args.case_timeout)).exit_code


if __name__ == "__main__":
    raise SystemExit(main())
