# 最小实现的范围

当前目标：运行 HTTP 业务测试的最小单元，不建设管理平台。

| 范围 | 约定 |
| --- | --- |
| Python | 声明最低 3.11；已执行的版本和环境见实现记录，其他环境未宣称验证 |
| HTTP | 使用 requests；请求体和响应体保持业务自己的格式 |
| 用例 | unittest.TestCase 的子类；支持 setup/teardown 便利方法及原生 setUp/tearDown |
| 执行 | 单进程串行；一个命令运行一个目录或 Python 文件 |
| 判定 | 使用 unittest 原生结果，保留跳过、subTest、预期失败和清理错误语义 |
| 输出 | 终端用例结果、断言信息、traceback；不额外抓取请求体、响应体或凭证 |
| 清理 | 普通失败仍执行 tearDown；setup 失败执行已登记的 addCleanup，强杀无保证 |
| 会话 | 默认无框架共享 Session；需要 cookie 或连接复用时显式传入并关闭 Session |
| 许可 | 沿用仓库 LICENSE 中的专有评估许可 |

所有用例都 skip 时沿用 unittest 的 `OK (skipped=N)` 和成功退出码；这不代表业务执行通过。
expectedFailure 不计入失败，unexpectedSuccess 判为失败。没有用例则退出 3。
如流水线要求禁止 skip，请在业务侧制定策略，本版不增加第二套门禁配置。

不提供：Service/Endpoint 抽象、自定义中间件、自动登录与 token 缓存、自动业务重试、
异步等待封装、JSON/JUnit 报告、链路采集、配置中心、管理平台、任务调度、分布式执行。
需要某项能力时，先在业务 Python 函数中实现，确认有重复需求再考虑抽入内核。

框架不会自动脱敏你自己的 print、断言消息或异常文本。请不要主动输出凭证。
网络请求的代理、证书等行为遵循 requests；HTTP 超时可以在每次调用时覆盖。

历史 `prototype/` 的 API、退出码、schema 和评审关闭状态不能直接套用到这个新实现。
