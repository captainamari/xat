"""一键演示：启动示例订单服务，依次完成“跑通 → 故意制造失败看诊断 → 查看结果文件”。

    python examples/demo.py

不依赖 pip 安装（直接用源码目录），也不需要手动启动服务。完整的手动步骤见仓库根目录 README.md。
退出码：0 表示两个阶段都符合预期（正常版本全绿，带缺陷版本被检出）；1 表示不符合预期。
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROTOTYPE = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from order_service import make_server  # noqa: E402

TOKEN = "demo-token"
BIZ = os.path.join(HERE, "biz_orders")


def run_tests(url, out_dir, label):
    result_json = os.path.join(out_dir, label + ".result.json")
    junit = os.path.join(out_dir, label + ".junit.xml")
    env = dict(os.environ, ORDER_TOKEN=TOKEN, XAT_ORDERS_BASE_URL=url,
               PYTHONPATH=os.pathsep.join(filter(None, [PROTOTYPE, os.environ.get("PYTHONPATH")])))
    cmd = [sys.executable, "-m", "xat", "run", BIZ, "--result-json", result_json, "--junit", junit]
    print("$ " + " ".join(cmd), flush=True)
    code = subprocess.run(cmd, env=env).returncode
    with open(result_json, encoding="utf-8") as f:
        return code, json.load(f), result_json, junit


def main():
    out_dir = tempfile.mkdtemp(prefix="xat-demo-")
    ok = True

    print("\n===== 阶段 1：被测服务正常，期望全部通过 =====", flush=True)
    server, url = make_server(token=TOKEN)
    code, doc, result_json, junit = run_tests(url, out_dir, "green")
    left = len(server.orders)
    server.shutdown()
    server.server_close()
    print("\n退出码=%d；汇总=%s；测试结束后服务端剩余订单=%d（清理已执行）" % (code, doc["summary"], left))
    ok &= code == 0 and left == 0

    print("\n===== 阶段 2：服务端注入缺陷（订单总价算错），期望检出失败 =====", flush=True)
    server, url = make_server(defect="wrong_total", token=TOKEN)
    code, doc, result_json_bad, junit_bad = run_tests(url, out_dir, "defect")
    left = len(server.orders)
    server.shutdown()
    server.server_close()
    failed = [c for c in doc["cases"] if c["outcome"] != "passed"]
    print("\n退出码=%d；失败用例=%s；服务端剩余订单=%d（失败后也清理了）" % (
        code, [c["case_id"].rsplit(".", 1)[-1] for c in failed], left))
    print("上面 stderr 里的“请求链”就是失败诊断：每一步请求的方法、路径、状态码、耗时都在，trace_id 可用于查服务端日志。")
    ok &= code == 1 and len(failed) == 1 and left == 0

    print("\n===== 结果文件 =====")
    for p in (result_json, junit, result_json_bad, junit_bad):
        print("  " + p)
    print("\n演示%s。下一步：把 examples/biz_orders 复制一份改成你自己的接口，见 docs/INTEGRATION.md。"
          % ("符合预期" if ok else "不符合预期，请检查上面的输出"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
