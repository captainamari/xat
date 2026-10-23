# Initial 基线实现与验证记录

- 日期：2026-10-23。
- 版本：0.1.0。
- 目标：提供通用 HTTP 请求、unittest 用例骨架和命令行批量执行的最小流程。
- 本页保留 initial 基线的验证证据；当前迭代见 [用例、日志与缓存](CASE_LOG_CACHE.md)。

## 实现范围

| 能力 | 实现 |
| --- | --- |
| HTTP/HTTPS 请求 | `xat/http.py`：request 返回原生 requests.Response；请求与响应结构由业务决定 |
| 用例生命周期 | `xat/case.py`：BaseCase 复用 unittest 的准备、断言、收尾和 cleanup，每个测试方法拥有独立 context |
| 文件发现 | `xat/cli.py`：目录递归查找 test*.py，单文件精确加载，同次按规范化绝对路径去重 |
| 用例选择 | 仅当前模块定义的 BaseCase 子类及 test_* 方法，支持间接继承，排除导入类和重复别名 |
| 业务示例 | `demo/`：9 个场景覆盖创建、查询、清理、必填、类型、负数、零和单笔限购边界 |
| 独立安装 | 根目录 pyproject.toml；wheel 只包含 xat 包及分发元数据和许可证 |

普通嵌套目录无需 __init__.py；包内相对导入遵循标准 Python 包结构。
不同目录的同名脚本分别加载；符号链接按实际路径去重，并避免目录循环。
去重状态限于本次扫描，每次 CLI 调用重新执行用例。
文件发现由 xat 管理，测试生命周期与结果由 unittest 管理。
导入错误显示文件路径和异常，使运行失败，同时继续执行其他正常用例。

## 回归验证

环境：Linux / Python 3.12.14 / requests 2.34.2 / urllib3 2.8.0。

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
```

29 项回归全部通过、无跳过。覆盖 HTTP 参数和错误响应、超时、不自动重试、
上下文隔离、准备失败后的 cleanup、断言与清理错误、skip/expectedFailure，
以及单文件范围、多层目录、同名脚本、类过滤、符号链接去重和跨运行重新执行。

## 安装与业务流程验证

代码验证基线为 `167ecaa`。构建 wheel 并安装到独立虚拟环境，
将 tests/demo 复制到仓库外、清除 PYTHONPATH 后，29 项回归再次全部通过。
确认 xat 从 site-packages 导入，wheel 中运行器与源码一致。

| 仓库外、wheel 安装后的入口 | 结果 |
| --- | --- |
| `xat run demo -v` | 9 个场景通过，退出 0，订单为空 |
| `xat run demo/test_rules.py -v` | 7 个场景通过，退出 0，订单为空 |
| `python -m xat run demo/test.py -v` | 1 个场景通过，退出 0，订单为空 |
| `python -m unittest discover -s demo -t . -v` | 9 个场景通过，退出 0，订单为空 |
| `python demo/test.py` | 1 个场景通过，退出 0，订单为空 |
| 错误总价服务下 `xat run demo -v` | 执行 9 个场景，检出总价断言失败，退出 1，订单为空 |

未运行远端 CI，未验证 Windows/macOS、其他 Python/依赖版本或真实公司接口。
符号链接回归在上述 Linux 环境实际执行，没有跳过。

现行用法见 [接入说明](INTEGRATION.md)，支持边界见 [支持范围](SUPPORT.md)。

本页示例名称已同步到当前 API；初始版本的历史验证记录保持原结果。命名迁移见 [0.3.0 说明](NAMING_JSON_LOGGING.md)。

当前命令与并发行为见 [0.4.0 运行器说明](RUNNER.md)。上面的历史验证记录保留原版本结果。
