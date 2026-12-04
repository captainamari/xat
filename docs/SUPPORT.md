# 最小实现的范围

当前目标：运行 HTTP 业务测试的最小单元，不建设管理平台。

| 范围 | 约定 |
| --- | --- |
| Python | 声明最低 3.11；已执行的版本和环境见实现记录，其他环境未宣称验证 |
| HTTP | 使用 requests；请求体和响应体保持业务自己的格式 |
| 用例 | CLI 仅收集当前模块定义的 BaseCase 子类（含间接继承）；支持 setup/teardown 及原生 setUp/tearDown |
| 执行 | 默认串行 worker；-c N 默认按方法启用独立子进程并发，file 模式保留文件内串行；多目录/文件入口按规范化绝对路径统一去重 |
| 判定 | 使用 unittest 原生结果，保留跳过、subTest、预期失败和清理错误语义 |
| 输出 | 逐例开始/结束、分类用例清单、unittest traceback；HTTP 默认 INFO 展示请求与响应，可用 --http-log full/summary/off 调整 |
| 上下文 | 每方法独立 CaseContext；get_global 按环境变量、上下文、默认值读取 |
| 方法缓存 | 显式 memoize；同步函数、有界内存缓存、完整可哈希参数、返回深拷贝，可手动清空 |
| JSON 视图 | 可选 JsonView；点访问、下标和遍历包装嵌套容器；修改原数据、严格字段名、显式取出原始数据 |
| 日志样式 | standard/simple、Python API 自定义 fmt/datefmt；auto/always/never 颜色模式，auto 尊重 NO_COLOR 与 TERM=dumb |
| 清理 | 普通失败仍执行 tearDown；setup 失败执行已登记的 addCleanup，强杀无保证 |
| 会话 | 默认无框架共享 Session；需要 cookie 或连接复用时显式传入并关闭 Session |
| 许可 | 沿用仓库 LICENSE 中的专有评估许可 |

所有用例都 skip 时保留成功退出码，在执行备注中展示，成功方法数为 0；这不代表业务执行通过。
expectedFailure 不计入失败，unexpectedSuccess 判为失败。没有用例则退出 3。
如流水线要求禁止 skip，请在业务侧制定策略，本版不增加第二套门禁配置。

不提供：自动登录与 token 缓存、自动业务写请求重试、HTML 报告、分布式链路采集、配置中心、管理平台、任务调度、分布式执行。
0.7.0 新增轻量契约层（`xat.contract`）、`@case_meta` 元数据、失败脱敏 HTTP 摘要、有界轮询 `wait_until`、`-k`/`--tag` 筛选和 `--junit-xml` 导出；详见 [契约与 AI 工作流接入](CONTRACT_AND_AI_WORKFLOW.md)。
需要其他团队专属能力时，先在业务 Python 函数中实现，确认有重复需求再考虑抽入内核。

控制台日志默认不脱敏，可通过 `--redact-http` 或 `configure_http_redactor` 开启常见凭证字段脱敏；写入 JSON v2 报告的失败 HTTP 摘要默认启用脱敏。业务 print、断言消息和异常文本仍由业务控制。
网络请求的代理、证书等行为遵循 requests；HTTP 超时可以在每次调用时覆盖。

普通多层目录无需声明包。使用相对导入的业务代码应采用标准 Python 包结构。
原生 unittest.TestCase 类不属于 xat CLI 的收集范围，仍可用原生 unittest 命令执行。
目录扫描支持文件及目录符号链接，按实际路径去重并避免目录循环；去重状态只在本次扫描有效。
包和模块的 setUpModule/tearDownModule、setUpClass/tearDownClass、test_* 生命周期仍由 unittest 执行。

当前许可证保持专有评估许可；对外开源发布前需由维护者明确许可证，不能将当前版本宣称为已采用开源许可。

日志不会在 import xat 时重配 root logger。直接作为 Python 库使用时，由应用调用 configure_logging 或配置自己的 logging handler。
缓存不会自动应用于 request，不提供 TTL、分布式缓存或异步函数缓存。详细约定见 [用例、日志与缓存](CASE_LOG_CACHE.md)。

0.3.0 进行了公开 API 改名，不保留旧名称别名。迁移与 JSON/日志详细规则见 [0.3.0 说明](NAMING_JSON_LOGGING.md)。

命令统一为 `xatrun` 或 `python -m xat`。0.6.0 默认方法级调度，`-c N` 限制同时运行的方法数；同文件方法也可并发。需要共享类/模块 fixture 时使用 `--parallel-scope file`。各 worker 为独立进程，类/模块初始化随各任务分别执行，外部业务资源隔离由业务负责。

结果统一为 CaseRunState 五种定义；JSON 报告升级为 v2。参数错误等作为运行诊断，不增加 case 状态。详见 [运行器](RUNNER.md) 和 [结果与 HTTP 客户端](RESULTS_HTTP_CLIENT.md)。

每方法默认 300 秒时限，可用 --case-timeout 调整；父进程监督并终止超时 worker，记录 TIMEOUT_ERROR。网络/业务自身抛出的超时异常未处理时归 SCRIPT_ERROR。
不提供数据驱动或自动重试；方法超时和 Ctrl+C 强制回收子进程，不保证外部业务资源清理。原 request 与可选 HttpClient 的响应/异常语义保持不变。

最终报告只展示批次概览、成功/失败方法表、可选执行备注/运行事件索引及文件汇总。原始错误消息、完整 traceback 只在执行详情中打印，JSON v2 仍保留完整 issues。标准日志包含进程 ID，self.log 使用 case 前缀并关联方法/运行 ID。
