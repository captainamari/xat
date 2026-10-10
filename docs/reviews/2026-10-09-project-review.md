# XAT 全项目评审：研发总监视角

- 评审日期：2026-10-09。
- 整理入库日期：2026-10-10。
- 评审仓库：`captainamari/xat`。
- 评审基线：`main@9acde897c4bbe3081f986a992ded1c3ebc11d2e7`。
- 评审范围：该提交的全部 29 个文件，包括 4 份设计文档、Python 内核原型、测试、两个业务样例、打包配置；结合项目提供的 11 张原架构背景图。
- 本文性质：上一轮评审意见的归档，供项目 Owner 制定优化方案。建议不代表已批准的新需求，也不表示问题已修复或阶段已验收。
- 入库前复核：2026-10-10 远端 main 仍为上述提交；本次只新增评审文档，不重新执行上一轮测试，不修改业务代码。
- 补充复核：2026-10-10 增补第 10 节，对本文合理性做二次评估；事前验尸分析另见 [项目事前验尸](./2026-10-10-project-premortem.md)。

## 1. 评审结论

**方向通过，原型需要整改后再进入平台闭环开发。**

项目值得继续投入：已经把业务封装、执行、清理和诊断分开，具备沉淀为可迁移技术资产的基础。但当前仍有影响测试结论可信度的缺陷，尚不能作为团队发布门禁使用。

不建议推翻重写。下一阶段应优先交付一个结果可信、失败可诊断、第三方能独立接入的测试骨架，再扩大平台与执行能力。

当前成熟度需要明确：仓库是“设计文档＋Python 内核原型”；平台和 worker 尚未实现，完整闭环仍是设计目标。

## 2. 验证证据与限制

### 2.1 原有测试

上一轮在 Linux、Python 3.12.14 下安装原型声明的 requests 依赖后运行：

```bash
cd prototype
python -m unittest discover -s tests -v
```

结果：

```text
Ran 53 tests in 21.314s
OK (skipped=1)
```

即 52 个通过、1 个 pytest 兼容测试按项目决定默认跳过。本次解析的依赖版本为 requests 2.34.2、urllib3 2.8.0。该结果是本地验证，不是 GitHub Actions 结果。

评审时 GitHub Actions 查询返回 0 次运行。现有测试通过，只说明已有断言成立，不代表下面的补充场景已覆盖。

### 2.2 补充探针

以下结果来自上一轮临时探针，未加入仓库正式测试套件：

| 场景 | 实测结果 |
| --- | --- |
| 服务端读取 POST 后断开连接，调用方使用 `@xat.retry(tries=3, delay=0)` | 服务端收到 3 次 POST；错误被分类为 connect |
| 不加装饰器，GET 返回 `503 + Retry-After: 0` | 服务端收到 2 次 GET，最终返回 503 |
| `expectedFailure` 用例发生预期失败 | 记录为 passed，退出码 0 |
| `expectedFailure` 用例意外成功 | 记录为 passed，退出码 0 |
| `setUpClass()` 抛 `unittest.SkipTest` | 退出码 1；TypeError；无结果 JSON；事件仅有 run_start |
| `-k '['` 非法正则 | 退出码 1；无结果 JSON；事件文件为空 |
| TOML 配置为 `default=1` | 退出码 1；AttributeError；无结果 JSON |
| `wait_until(lambda: self.assertEqual(1, 1))` | 断言一直成立，仍最终超时失败 |
| URL 中有 token、params 中有 password | 两者原值进入请求记录 |
| 使用 `data=` 发送原始请求体 | 请求记录的 body 为 null |
| 服务 A 设置 Cookie，随后访问同主机另一端口的服务 B | B 收到 A 设置的 Cookie |
| `request_before` 钩子抛异常 | hook_errors 有记录，但请求仍发送并成功 |

探针中的凭证字符串是虚构标记，未使用真实业务凭证。上述实测不等于已完成修复回归；优化实施时应将反例转为仓库内可重复执行的测试。

### 2.3 验证边界

- 未运行平台和 worker 的集成测试，因为对应代码尚不存在。
- 未验证真实业务环境、并发调度、完整取消语义及跨平台矩阵。
- 11 张背景图作为历史设计参考，不代表旧系统代码已在本次评审中重新审计。
- 本文代码链接固定在评审提交，避免后续代码更新使证据位置失去含义。

## 3. 值得保留的设计

1. **业务包与内核分离。** `Service + Endpoint + Auth` 已支持订单、登录签名两种业务接入方式。
2. **复用 unittest 生命周期和清理机制。** `defer` 基于 `addCleanup`，主失败与清理失败分别记录，比自建生命周期更容易维护。
3. **本地执行不依赖平台。** 平台通过进程、文件和协议调用运行器，有利于部署、调试和日后拆分。
4. **已有缺陷注入测试。** 验证了业务金额错误、响应字段缺失、鉴权失效等情形，具备验证失败检测能力的意识。

这些基础应保留。整改重点是行为可靠性、契约完整性和接入成本，不是更换框架或堆叠新组件。

## 4. 实际缺陷与优先级

P1：进入团队试用或稳定平台对接前必须解决。P2：随后完善，不代表可以忽略。以下验收要点是供优化方案采用的建议。

| 编号 | 优先级 | 问题 | 主要位置 |
| --- | --- | --- | --- |
| F-01 | P1 | 已送达请求被误判为连接失败并重试；底层重试超出设计承诺 | client.py、retrying.py |
| F-02 | P1 | unittest 的预期失败和意外成功被错误记录为 passed | runner.py |
| F-03 | P1 | 类级跳过、发现错误、配置结构错误导致结构化报告丢失 | runner.py、config.py |
| F-04 | P1 | 凭证脱敏覆盖不完整 | client.py、redact.py、结果与日志出口 |
| F-05 | P1 | 原始请求体未留痕，签名样例诊断证据不完整 | client.py、biz_users/api.py |
| F-06 | P2 | 同一用例内不同服务／身份的会话边界不明确 | client.py、context.py |
| F-07 | P2 | wait_until 与断言式写法不匹配 | case.py |

### F-01：重试可能重复执行有副作用请求

**证据：** [HttpTransport.send](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/xat/client.py#L96-L110) 将除超时、TLS 外的 `requests.RequestException` 统一归为 `connect`；[retry 默认策略](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/xat/retrying.py#L27-L30) 默认重试该类别。

服务端已经读取 POST 后断开连接，异常仍被归为 connect；装饰器实际发送了 3 次 POST。这里的缺陷不是“允许使用者显式开启重试”，而是默认错误策略将“执行结果未知”误认为“尚未送达”。

**影响：** 创建订单、扣款或修改资源等操作可能被重复执行。没有收到响应，无法证明服务端没有执行。

另一个实测问题是：不加装饰器时，GET 收到 `503 + Retry-After: 0`，底层也自动请求了两次。[HTTPAdapter 的整数配置](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/xat/client.py#L65-L78) 没有精确表达文档中的“只重试建立连接”。

**建议：**

- 区分连接前失败、请求发送后失败、读取失败、TLS 失败及执行结果未知。
- 只对确认安全的错误默认重试；不能确认时默认停止。
- 显式配置底层 Retry 的各错误类别及 Retry-After 行为，关闭未授权的读取与状态码重试。
- 对有副作用操作的显式重试，要求业务方说明幂等机制或接受的语义。
- 保留用户已决定的重试能力，使实际行为与其承诺一致。

**建议验收：** 已处理但丢失响应的 POST 默认错误策略不得重发；默认状态码策略不得因 Retry-After 隐式重试；连接前失败、超时、TLS、响应中断分别有测试。

官方参考：[urllib3 Retry](https://urllib3.readthedocs.io/en/stable/reference/urllib3.util.html#urllib3.util.Retry) 明确区分连接前错误和发送后的读取错误，后者可能已有副作用。

### F-02：运行器错误报告 unittest 结果

**证据：** [XatResult](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/xat/runner.py#L45-L113) 默认创建 passed 记录，没有处理 `addExpectedFailure` 和 `addUnexpectedSuccess`。两种探针结果都为 passed、退出码 0。

**影响：** 测试报告无法区分真正通过与已知问题；意外成功也没有继承 unittest 的失败判定。

**建议：**

- 建立完整的“unittest 事件 → xat 结果 → JUnit → 退出码”映射。
- 预期失败可以按团队策略放行，但必须保留真实状态或明确标记，不能直接写成普通 passed。
- 意外成功应采用明确策略，至少不得无声违背 unittest 语义。
- 检查普通失败、错误、跳过、预期失败、意外成功以及多问题组合。

**建议验收：** 每一种回调有独立反例，JSON、JUnit 与退出码一致。

官方参考：[unittest TestResult](https://docs.python.org/3/library/unittest.html#unittest.TestResult)；其 `wasSuccessful()` 在存在 unexpectedSuccesses 时返回 False。

### F-03：异常路径没有可靠报告

**证据：**

- [addSkip](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/xat/runner.py#L96-L99) 假定当前用例存在，类级 SkipTest 时访问 None。
- [run](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/xat/runner.py#L244-L285) 只捕获配置加载中的 ConfigError，没有统一处理发现阶段和配置结构错误。
- 非法正则、`default=1` 配置都导致无结果文档的异常退出。

**影响：** 调用方缺少结构化错误；退出码 1 容易被解释为业务断言失败。文档承诺“任何路径都写报告”，目前未兑现。

**建议：**

- 将配置、发现、运行、写报告作为明确阶段，分别保留错误来源。
- 校验配置结构，将非法用户输入归为配置错误。
- 正确处理模块／类级跳过，避免依赖 startTest 已发生的假设。
- 结果 JSON 采用临时文件写完后替换。
- 工件写入失败必须非成功退出，并让外部 worker 能明确识别；不能承诺不可写磁盘上仍一定生成报告。

**建议验收：** 类级／模块级跳过、非法正则、非法配置结构、发现异常和不可写输出路径均有明确结果，不被误判为业务通过。

### F-04：脱敏未覆盖全部输出通道

**证据：** [请求摘要](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/xat/client.py#L275-L291) 直接保留 req.params 和 req.url；实测 token 查询串和 password 查询参数原样进入请求记录。

**影响：** 一旦报告上传平台或作为 CI 工件保存，敏感内容会被长期保留。已有 Authorization 头脱敏测试不足以证明所有通道安全。

**建议：** 为 URL 用户信息和查询串、params、请求体、异常消息、调用链及日志建立统一脱敏出口；允许业务扩展敏感字段规则。避免以遗漏整段数据代替脱敏。

**建议验收：** 使用虚构敏感标记扫描 JSON、JUnit、事件文件及捕获日志；同时确认普通诊断字段仍被保留。

### F-05：实际请求体缺少诊断记录

**证据：** [摘要构造](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/xat/client.py#L275-L279) 只处理 req.json，忽略 req.data。[第二业务样例](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/examples/biz_users/api.py) 签名时将 JSON 转成 bytes 并清空 req.json，因此关键请求体不在报告中。

**影响：** 签名、序列化或业务入参错误难以定位。“密码没有出现在报告中”的断言不能充分证明这条路径正确脱敏，因为整个请求体都没有记录。

**建议：** 对实际发送体生成摘要，区分 JSON、文本、表单和二进制；定义类型、长度、截断与脱敏规则。保留足够诊断信息，无需无条件记录全部二进制内容。

**建议验收：** 签名请求既记录普通业务字段，又隐藏密码；data 路径不再无条件显示 null。

### F-06：会话共享范围不足以支持多服务／多身份测试

**证据：** [HttpTransport](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/xat/client.py#L96-L103) 统一使用 `ctx.scoped("http.session", ...)`。同一用例中服务 A 设置的 Cookie 被同主机另一端口的服务 B 收到。

这符合 Cookie 自身的作用域行为；评审关注的是框架没有提供明确的服务／身份会话隔离策略，并非认为 Cookie 必须天然按端口隔离。

**影响：** 多服务、切换账号和鉴权负向用例可能携带意外登录态。仅设置 `auth=None` 也不等于清除了所有认证状态。

**建议：** 明确会话作用域；默认隔离不同服务／身份，需要共享登录态时显式共享。同时说明业务 token 缓存与 HTTP 会话分别在哪一层复用。

**建议验收：** 同用例不同服务／身份默认互不污染；显式共享与跨用例隔离各有测试。

### F-07：wait_until 无法直接识别断言成功

**证据：** [wait_until](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/xat/case.py#L70-L86) 只把真值返回视为成功；unittest 断言成功返回 None，导致 `lambda: self.assertEqual(1, 1)` 最终超时。

**建议：** 区分布尔条件等待与“断言不抛异常即成功”的等待，或选择单一语义并明确文档。不要让合法条件的 False 与断言式成功的 None 被混为一谈。

**建议验收：** 条件真假、断言先败后过、断言持续失败、脚本异常分别有测试。

## 5. 架构建议

### A-01：让可迁移性成为可验证交付指标

两个 HTTP 样例证明了扩展点的初步可用性，但均由框架作者设计，尚不能证明陌生团队容易接入。

建议由未参与框架设计的人，仅根据文档接入第三个业务，记录首次运行耗时、新增接口和业务场景的修改范围、是否修改内核、失败定位耗时及多环境切换成本。

主要价值应是降低新团队接入与维护成本，不宜只用封装代码减少多少行作为成果。

### A-02：区分改变执行与观察执行的钩子

[hooks.emit](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/xat/hooks.py#L34-L41) 对所有钩子异常统一记录后继续执行。实测 request_before 抛异常，请求仍发送并成功。

对于采集链路的观察钩子，可允许失败并标记诊断能力降级；对于修改路由、请求参数或前置状态的钩子，失败后继续执行可能测试了错误对象。

建议执行前置／请求修改钩子失败时终止；观测钩子采用可配置且明确的失败策略。同时落实已批准的关键字参数兼容方案，明确顺序、注册范围和释放时机。这是对现有统一容错设计的改进建议。

### A-03：资源实现可外置，生命周期仍属于骨架责任

同意不搬入公司账号池和 mock 平台。资源生命周期的责任边界仍需说明：

- 资源所有者与作用域；
- 创建成功后的清理登记；
- 幂等释放和部分初始化失败；
- 进程被强杀后的过期回收与恢复方式。

defer 只能在进程仍能运行清理代码时发挥作用，不能保证强杀后释放外部资源。用一个虚构资源示例证明上述约定即可，不必先实现完整账号池。

状态隔离也不能只依赖 contextvars；HTTP 会话、模块级 token 缓存等共享状态需要各自明确边界。

### A-04：平台协议承认重复执行的现实

[平台设计](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/docs/portability/TARGET_ARCHITECTURE.md) 已有租约、心跳、终态不可回退，方向合理；仍需补充：

- 拒绝旧 attempt 的迟到结果，不等于旧进程已停止。
- 租约过期重投时，旧进程可能仍在访问被测系统。
- 上传响应丢失后，worker 重传相同结果应安全。
- 取消与完成同时发生时，需要唯一且可测试的裁决规则。

建议区分 attempt_id 的唯一身份与 attempt 的重试序号，固定 repository、revision 和工件归属；结果重复提交定义幂等键与内容一致性校验。不要把任务领取互斥等同于业务副作用只发生一次。

### A-05：结果契约必须包含语义校验

JSON Schema 必须做，但字段类型检查不能替代：

- 用例身份去重；
- 汇总数与用例结果一致性；
- 配置失败、中断、取消不得判通过；
- 文件结果与进程退出码冲突的裁决；
- 未知状态采用保守的非通过结果；
- fixture 问题与业务用例统计分离。

已有测试将“两条用例＋一条 fixture 错误”统计为 total=3。建议将运行／fixture 问题单独建模，避免平台通过率和覆盖情况失真。

[ADR-009](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/docs/portability/ADR.md) 同时提出生产方严格 schema 与消费方忽略未知字段，需要明确各自的校验策略，避免服务端直接用旧版严格 schema 拒绝合法的新增可选字段。

## 6. 产品与工程管理建议

### M-01：明确当前产品定位

当前实现主要覆盖 HTTP API 场景测试、业务断言、执行和诊断。被测 API 的 schema 校验尚未实现；跨服务消费者／提供者兼容验证也未建立。

建议对外准确描述已交付能力，区分：

- 框架组件之间的执行契约；
- 被测 API 的结构约束；
- 跨服务契约兼容验证。

不将规划能力写成已实现能力。原型中的非 HTTP 模拟 Transport 也不代表完整非 HTTP 协议支持已经验证。

### M-02：收敛文档真源，降低交接成本

四份设计文档依赖文首说明和日期补丁解决冲突：

- 旧包名与 xat 混用；
- G2 范围与闭环骨架范围不同；
- pytest 在旧范围中仍是必做，新决策已暂缓；
- 重试有些章节写未实现，后文写已完成；
- 引用仓库中不存在的计划和迁移文档。

建议保留 ADR 历史，另建立简短的“当前实施基线”，写明唯一有效的范围、状态、实现位置和验收标准，避免开发者或 AI 在多个历史版本之间猜测。

补充根目录 README、安装命令、运行示例和 CI。CI 除已有测试外，应覆盖本轮反例、打包安装、契约一致性与明确支持的环境。当前使用源码和 PYTHONPATH 运行的测试不能单独替代干净环境安装验收。

## 7. 推荐实施顺序

下表是评审建议，供 Owner 制定优化方案；不是本次已批准或已实施的开发计划。

| 阶段 | 工作重点 | 建议完成标准 |
| --- | --- | --- |
| 1. 稳定内核 | 重试、结果映射、异常报告、脱敏、请求留痕；建立 CI | 原有测试与本轮反例纳入回归并通过 |
| 2. 固定执行契约 | collect、结果／事件 schema、身份、钩子兼容、退出码裁决 | 真实输出通过契约测试，异常路径行为明确 |
| 3. 打通平台骨架 | 最薄任务模型、领取、心跳、取消、回传、查询 | REDESIGN 4.7.6 的六条闭环验收真实运行通过 |
| 4. 验证可迁移性 | 第三业务独立接入、干净环境安装、跨平台验证 | 有接入成本与内核改动量的实测证据 |
| 5. 完成首版发行 | 已确认的定时调度、保留期清理、运维文档 | 发布门禁完整，部署与维护可重复 |

P2 缺陷与资源／会话隔离建议应根据后续场景依赖安排，不建议拖到相关业务接入后再明确语义。

## 8. 制定优化方案时的追踪方式

建议沿用本文的 F-01～F-07、A-01～A-05、M-01～M-02 编号，为每条意见记录：

| 字段 | 内容 |
| --- | --- |
| 决策 | 采纳、调整后采纳、暂缓或不采纳，并记录原因 |
| 目标行为 | 修复后或调整后的可观察行为 |
| 实现范围 | 模块、契约、示例与文档 |
| 验收证据 | 测试名称、执行命令、结果与提交 SHA |
| 状态 | 待实施、进行中、待验收、完成 |

评审中“已实测”与优化方案中的“已修复”必须分别记录；不能因测试总数增加或原有测试全绿而自动关闭问题。

## 9. 来源索引

- [评审基线](https://github.com/captainamari/xat/tree/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/)
- [REDESIGN.md](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/docs/portability/REDESIGN.md)
- [ADR.md](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/docs/portability/ADR.md)
- [SCOPE_AND_GATES.md](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/docs/portability/SCOPE_AND_GATES.md)
- [TARGET_ARCHITECTURE.md](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/docs/portability/TARGET_ARCHITECTURE.md)
- [原型测试](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/tests/test_prototype.py)
- [请求层测试](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/tests/test_request_layer.py)
- [重试测试](https://github.com/captainamari/xat/blob/9acde897c4bbe3081f986a992ded1c3ebc11d2e7/prototype/tests/test_retry.py)
- [unittest 官方文档](https://docs.python.org/3/library/unittest.html)
- [urllib3 Retry 官方文档](https://urllib3.readthedocs.io/en/stable/reference/urllib3.util.html#urllib3.util.Retry)

外部技术资料用于核对库的语义；本项目缺陷结论以固定基线代码和上一轮本地探针为依据。本文没有修改既有 ADR 决策，也没有代替 Owner 制定最终优化方案。

## 10. 补充：对本评审文档的合理性复核（2026-10-10）

本节是对第 1～9 节的二次评估，不改变上文结论。复核方式：对照本地 `prototype/xat` 源码核对关键证据；未运行测试。

### 10.1 总体评价

作为代码级评审，结论可信、整体合理，适合作为整改输入。作为项目级评审，偏重技术正确性，缺少产品价值、成本和治理视角（见 10.4）。

### 10.2 已对照本地源码核实的结论

| 编号 | 核对结果 |
| --- | --- |
| F-01 | 成立。`client.py` 的 `send` 把除超时、TLS 外的 `RequestException` 一律归为 `connect`；`retrying.py` 的默认策略重试 `connect`。`HTTPAdapter(max_retries=1)` 使用整数配置，未显式限定错误类别，也未关闭 Retry-After 行为。 |
| F-02 | 成立。`XatResult` 未实现 `addExpectedFailure`、`addUnexpectedSuccess`，`_new_record` 默认记录为 `passed`。 |
| F-03 | 成立。类级 `SkipTest` 时 `_cur` 为 `None`，`addSkip` 直接写入 `self._cur`，会触发 `TypeError`；`_issue` 对此有 orphan 处理，`addSkip` 没有。 |
| A-02 | 成立。`hooks.emit` 对所有钩子异常统一记录后继续；源码文档字符串显示这是有意设计，评审提出的是设计改进，而非实现笔误。 |

F-04～F-07、A-01、A-03～A-05 本次未逐项复核源码，仍以第 2 节的上一轮探针为依据。

### 10.3 本文做得好的地方

- 基线 SHA 与代码链接固定，证据可追溯。
- 区分“已实测”和“已修复”，并写明验证边界（2.3、第 8 节）。
- 不主张推翻重写；反例可转为回归测试。
- 缺陷均配有影响和验收要点。

### 10.4 不够合理或有遗漏之处

| 类别 | 问题 | 建议 |
| --- | --- | --- |
| 优先级依赖 | F-05（请求体留痕）与 F-04（脱敏）强依赖：开始记录请求体而未完成脱敏，会扩大泄露面。第 4 节把二者并列，未说明交付顺序。 | F-04 与 F-05 合并交付，或 F-04 先行。 |
| 严重度 | F-07 更接近 API 易用性问题，列为 P2 偏高；F-06 列为 P2 合理。 | 评估是否降为 P3，由 Owner 决定。 |
| 验证面 | 仅在 Linux、Python 3.12.14、单一依赖版本上验证；源码注释显示作者在 Windows 上开发。重试行为依赖 requests/urllib3 版本，文中未提出依赖与操作系统矩阵。 | CI 覆盖操作系统 × Python × 依赖版本，并显式配置底层 `Retry`。 |
| 证据留存 | 2.2 的探针是临时脚本，未入库，他人无法复现。53 个测试耗时 21 秒，其中真实等待占比未分析。 | 探针转为仓库内回归测试；分析测试耗时来源。 |
| 战略论证 | “方向通过”缺少论证：未做自建与采用现有方案（pytest 加报告工具、契约测试工具、现有 CI 做执行器）的比较；pytest 兼容被暂缓，其对生态和接入的影响未评估。 | 增加 build vs buy 的 ADR，并评估 pytest 适配层。 |
| 范围与成本 | 第 7 节阶段 3 要自建任务模型、租约、心跳、取消、回传，本质是分布式系统，文中没有人力、工期或砍范围的触发条件。 | 为各阶段设定闸门与终止或降级条件。 |
| 安全 | 未涉及 worker 执行用例代码的隔离，也未涉及误打生产环境的防护。 | 增加环境白名单、默认只读或写操作确认，以及 worker 隔离要求。 |
| 度量 | A-01 只定义了要记录什么，没有成功阈值（如新团队接入耗时、内核改动量）。 | 事先约定阈值，并作为进入平台阶段的闸门。 |
| 治理 | 未指定 Owner、容量与评估节点。 | 按第 8 节的追踪表指定负责人，并设定定期复盘。 |

### 10.5 复核结论

代码级结论可作为整改依据，按本文 F 系列推进即可，但需先处理 F-04 与 F-05 的依赖关系。项目级风险（范围、采用、治理）不在原文覆盖范围内，已单独整理为 [项目事前验尸](./2026-10-10-project-premortem.md)。该文同样是建议，不代表已批准的方案。
