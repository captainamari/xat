# 最小单元重实现与验证记录

- 日期：2026-10-23。
- 开发分支：`codex/minimal-http-unittest-20261023`。
- 起点：`main@25c3ea89104b2cb3a89b7bc100d5d69839c0e704`。
- 范围依据：用户提供 apicall.py、case.py、xautotestrun.py、demo/test.py，要求新分支重做通用 HTTP 请求、unittest 用例骨架和命令行。
- 本文记录本地自动化验证，不代替用户业务验收，不宣称已运行远端 CI。

## 实现对应关系

| 需要的最小能力 | 实现 | 证据 |
| --- | --- | --- |
| 一个通用 HTTP 请求方法 | `xat/apicall.py` 的 `api_call(method, url, ...)`，返回 requests.Response | 本地真实 HTTP 覆盖 query、headers、JSON、form、bytes、错误状态、重定向、超时和响应丢失 |
| unittest 用例基本结构 | `xat/case.py` 的 XBaseCase，setup/teardown 映射到 setUp/tearDown；用例使用 test_* | 顺序、失败收尾、setup 部分失败的 cleanup、每方法 context 隔离、原生 setUp 方式 |
| 命令行发现与执行 | `xat/cmd/xatrun.py`，目录/单文件入口；复用 TestLoader/TextTestRunner | 相对导入、默认和自定义 pattern、导入错误、断言/清理错误、空目录/不存在路径 |
| 业务准备、调用、断言、恢复 | `demo/test.py`；另有负向业务测试 `demo/test1.py` | 正常与错误总价两种服务状态；均验证订单最终为空 |
| 可独立安装 | 根目录 pyproject.toml，包版本 0.1.0 | wheel 独立虚拟环境安装、仓库外业务目录运行 |

核心包共 105 行 Python（含注释和入口文件）；业务样例及回归测试不计入核心。
公司内部转发地址、协议结构和中间件未进入新实现。请求签名、登录、响应信封解释都由业务 Python 代码完成。

附件中的 `run(context)` 覆盖了 unittest 执行入口；新版改为 `test_*()`，避免重复实现生命周期。
保留熟悉的 `setup(context)`、`teardown(context)` 写法；上下文通过 `self.context` 访问。
附件中的内部 ApiCallResult 不保留，HTTP 返回值直接使用 requests.Response。

## 实测结果

环境：Linux、Python 3.12.14、requests 2.34.2、urllib3 2.8.0。

根目录安装后运行：

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
```

```text
Ran 22 tests in 3.119s
OK
```

测试范围包含：失败后 teardown 再跳过不会抹掉失败；主断言失败与收尾错误同时保留；
subTest 的跳过在 unittest 输出中可见；expectedFailure 放行、unexpectedSuccess 失败；
类 fixture 跳过与错误正确呈现；HTTP 已接收请求但丢失响应时不自动重发。

另构建并安装 `xat-0.1.0-py3-none-any.whl` 到独立虚拟环境，将 demo 复制到仓库外的 business 目录，清除 PYTHONPATH：

| 入口 | 正常服务 | 错误总价服务 |
| --- | --- | --- |
| `xat run business -v` | 2 项通过，退出 0，订单为空 | 检出 `100 != 200`，退出 1，订单为空 |
| `xat run business/test.py -v` | 1 项通过，退出 0，订单为空 | 由上行闭环与回归测试覆盖，未重复单独运行 |
| `python -m xat run business -v` | 2 项通过，退出 0，订单为空 | 未重复单独运行 |
| `python -m unittest discover -s business -v` | 2 项通过，退出 0，订单为空 | 未重复单独运行 |
| `python business/test.py` | 1 项通过，退出 0，订单为空 | 未重复单独运行 |

确认导入来自独立环境的 site-packages/xat。检查 wheel 内容：仅新 xat 包、分发元数据和现有 LICENSE，
不包含旧 prototype、demo、tests 或附件公司代码。

未验证 Windows、macOS、其他 Python/依赖版本和真实公司接口；未运行远端 GitHub Actions。
没有借用旧版 109 项测试的通过结果证明本次新实现。

## 取舍与后续使用

- 保留原生 unittest 的 skip/expectedFailure 语义，不增加 JSON/JUnit/事件流，也不重新映射结果状态。
- setup 失败时不调用 teardown；需要回收 setup 已创建的资源时立即 addCleanup。这是明确的生命周期约定。
- HTTP 默认不共享 Session；需要登录 cookie 时由业务显式创建、传入、关闭 Session。
- 旧 prototype 和历史设计保留，不作为新安装包的依赖；新文档取代根目录旧试用说明。
- 现有许可证保持不变。

下一步直接选一个业务接口，按 README 和 INTEGRATION 编写自己的 setup、test_* 和 teardown，
验证准备、断言与资源恢复是否满足真实场景，再决定是否需要提取共用业务工具。
