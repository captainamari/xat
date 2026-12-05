# 支持范围与能力边界

xat 定位为轻量、可扩展的 HTTP 与契约业务测试执行内核，不建设重量级测试管理平台。

| 范围 | 约定 |
| --- | --- |
| Python | 要求 Python 3.11+ |
| HTTP | 基于 `requests`；请求体和响应体保持业务自有格式，提供函数式 `request()` 与可扩展 `HttpClient` |
| 契约层 | 提供 `ContractProvider` 协议与内置 `JsonTemplateProvider`（支持差异 Patch、`OMIT` 缺参负向与响应必填校验） |
| 用例 | CLI 仅收集当前模块定义的 `BaseCase` 子类（含间接继承）；支持 `setup`/`teardown` 及原生 `setUp`/`tearDown`，支持 `@case_meta` 业务元数据 |
| 执行 | 默认串行独立 worker；`-c N` 默认按方法级独立进程并发，`--parallel-scope file` 按文件级并发并保留文件内串行；多入口按规范化绝对路径去重，支持 `-k`/`--tag` 筛选 |
| 超时监督 | 每方法默认 300 秒执行时限（`--case-timeout` 可调），父进程监控并强制终止超限 worker |
| 判定 | 基于 `unittest` 原生结果语义，保留跳过、`subTest`、预期失败和清理错误语义；另提供 `wait_until` 有界轮询 |
| 输出与报告 | 逐例执行阶段日志、终端分类汇总表、结构化 JSON 报告（`schema_version=2`，失败用例自动附带脱敏 HTTP 摘要）和标准 JUnit XML |
| 日志与脱敏 | 支持 `standard`/`simple` 样式、自定义 `fmt`/`datefmt`、`auto`/`always`/`never` 着色（`auto` 尊重 `NO_COLOR` 与 `TERM=dumb`）；HTTP 日志支持 `full`/`summary`/`off` 及 `--redact-http` / `configure_http_redactor` |
| 上下文 | 每方法独立 `CaseContext`；`get_global` 按环境变量、当前上下文、默认值顺序读取 |
| 方法缓存 | 显式 `memoize` 装饰器；同步函数、有界内存缓存、完整可哈希参数、存取深拷贝，可手动清空 |
| JSON 视图 | 可选 `JsonView`；支持点访问、下标和遍历包装嵌套容器、直接修改原数据、严格字段名匹配及 `to_raw()` 还原 |
| 清理 | 普通失败仍执行 `teardown`；`setup` 失败仍执行已登记的 `addCleanup`；进程被强杀时不保证执行清理 |
| 会话 | 默认无框架共享 Session；需要 cookie 或连接复用时显式创建、传入并关闭 Session（或使用 `HttpClient`） |
| 许可 | [MIT License](../LICENSE) |

## 执行与判定边界

- 所有用例均被跳过（`skip`）时保留退出码 0，并在执行备注中展示，成功方法数为 0；这不代表业务验证通过。
- `expectedFailure` 不计入失败，`unexpectedSuccess` 判定为 `ASSERT_ERROR`（失败）。未收集到用例时退出码为 3。
- 若流水线需要禁止跳过用例，可在业务侧读取 JSON 报告的 `counts.skipped` 制定门禁规则。
- 控制台 HTTP 日志默认不脱敏，可通过 `--redact-http` 或 `configure_http_redactor` 开启常见凭证字段、URL 查询参数/凭据及错误消息中 URL 的脱敏；写入 JSON 报告的失败 HTTP 摘要默认脱敏。业务 `print` 和自定义断言消息仍由业务侧控制。
- 网络请求的代理、证书等行为遵循 `requests`；HTTP 超时可在每次调用时覆盖，未处理的网络超时归类为 `SCRIPT_ERROR`，与父进程实施的方法执行时限（`TIMEOUT_ERROR`）明确区分。
- 普通多层目录无需 `__init__.py`；使用相对导入的业务代码应采用标准 Python 包结构。原生 `unittest.TestCase` 类不在 xat CLI 收集范围内，可直接用 `unittest` 运行。
- 目录扫描支持文件及目录符号链接，按实际路径去重并避免目录循环；去重仅限于单次扫描。
- 包和模块的 `setUpModule`/`tearDownModule`、`setUpClass`/`tearDownClass` 与 `test_*` 生命周期由 `unittest` 执行。方法级调度下，各 worker 进程独立运行类/模块初始化；外部业务资源隔离由业务负责。
- 导入 `xat` 不会重配 root logger；直接作为 Python 库使用时由调用方按需调用 `configure_logging` 或挂载标准 `logging` handler。
- `memoize` 不会自动应用于 `request()`，不提供 TTL、分布式缓存或异步函数缓存。

## 不在内核范围的能力

以下能力不由框架内核内置，建议由业务项目或上层工程按需组合：
- 自动登录与 token 缓存
- 自动业务写请求重试
- 数据驱动框架
- HTML 测试报告
- 分布式链路采集、配置中心、测试管理平台、分布式任务调度

相关详细文档：
- [契约模板、诊断与 AI 工作流接入](CONTRACT_AND_AI_WORKFLOW.md)
- [xatrun 使用说明](RUNNER.md)
- [结果与 HTTP 客户端](RESULTS_HTTP_CLIENT.md)
- [用例、日志与缓存](CASE_LOG_CACHE.md)
- [JSON 视图与日志配置](JSON_VIEW_AND_LOGGING.md)
- [执行日志与终端汇总](EXECUTION_LOGGING.md)
