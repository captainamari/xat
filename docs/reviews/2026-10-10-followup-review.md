# XAT 整改后复评：结果可信度仍需收尾

- 日期：2026-10-10。
- 代码基线：[main@5112cbc2f6c5fe2dcf83cb6e389f6f691b999936](https://github.com/captainamari/xat/tree/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936)，提交说明为 `feat: implement F-01~07`。
- 对比基线：上次评审归档提交 `6f616be13e264473adf6a76613772e8690353626`。本轮代码提交修改 13 个文件；固定快照共有 32 个文件。
- 范围：核对项目文件清单、设计与实施范围，重点复核全部改动、已有测试、样例和打包入口；运行全量测试及独立反例。原平台和 worker 尚未实现，不能作运行级验收。
- 本文与[首轮评审](./2026-10-09-project-review.md)、[事前验尸](./2026-10-10-project-premortem.md)配套阅读。本文记录最新代码状态，历史评审保留原基线。
- 本次只归档报告和诊断探针，不修改框架实现。建议供 Owner 制定方案，不自动增加已批准范围。

## 1. 研发总监评审结论

**整改有效，值得继续投入；仍不建议将当前版本作为团队发布门禁，也不建议宣布“F-01～F-07 全部验收完成”。**

最明显的进步是把原先的临时反例固化成 44 项新增测试，并修正了重试、预期失败、异常收尾、请求摘要、会话范围和钩子策略。改动集中在已有边界内，不需要推翻架构。

当前问题已从“主要功能缺失”转为“多个机制组合时，结论和证据是否可靠”。本轮确认 4 项 P1、3 项 P2：两条路径仍会假绿，一条会输出相互冲突的终态，另有脱敏出口遗漏。优先用一轮内核收尾解决这些问题，再冻结执行契约、接入 CI 和独立业务试用。

这里的 P1 指影响结果可信度或敏感信息处理、应在团队门禁使用前解决；P2 指边界行为和诊断完整性，需在对应功能对外承诺前解决或明确限制。它们不是生产事故或可利用漏洞的断言。

## 2. 实测证据与边界

### 2.1 全量回归

环境：Linux，Python 3.12.14，requests 2.34.2，urllib3 2.8.0。安装声明依赖后，从 `prototype/` 执行：

```bash
python -m unittest discover -s tests -v
```

结果：

```text
Ran 97 tests in 28.639s
OK (skipped=1)
```

即 **96 通过、1 跳过**。相比上次 53 项，新增 44 项。跳过的是按项目既定决定暂不验证的 pytest 兼容测试，不能据此评价 pytest 已兼容或要求本轮恢复支持。

测试通过说明已有断言成立，并不证明组合路径完整。本轮独立探针发现的问题均未被这 97 项测试拦住。

### 2.2 打包冒烟

通过 `pip wheel ./prototype --no-deps` 成功构建 `xat-0.0.1-py3-none-any.whl`，在另一独立虚拟环境安装，在源码目录外清除 `PYTHONPATH` 后调用已安装的 `xat`：

- 确认模块从该环境的 `site-packages/xat` 导入。
- 一个最小用例通过，退出码 0，JSON、JUnit、事件文件均生成。

这只证明本环境的 wheel 和 CLI 基础入口可用，不等于离线安装、完整发行或第三方业务接入已验收。

### 2.3 独立探针

[复评探针](./probes/2026-10-10-rereview.py)保存了 8 个诊断场景。在仓库根目录、安装 requests 依赖的 Python 环境执行：

```bash
python docs/reviews/probes/2026-10-10-rereview.py
```

脚本在临时目录生成样例、原始工件与 `summary.json`，打印证据目录。它是诊断脚本：正常退出表示探针运行结束，不表示项目通过验收；应将下文预期行为转成正式回归断言。

| 探针 | 本轮实际结果 |
| --- | --- |
| failure_then_skip | 已断言失败的用例变为 skipped；混合另一通过用例后，整体退出 0 |
| discovery_filtered | 目录内存在导入错误，使用 `-k test_good` 后错误消失，退出 0 |
| junit_write_failed | 实际退出 7、结果 JSON 为 7，事件 `run_end.exit_code` 为 0 |
| redaction_exits | `extra.password` 原文进入 JSON/JSONL；skip reason 中 token 原文进入 JSON/JSONL/JUnit |
| both_critical_hooks | 开始与结束关键钩子同时失败，退出 6，但结果 total=0，原用例记录丢失 |
| subtest_skipped | 所有 subTest 均跳过，父用例仍记录 passed；作为范围边界单列，见 4.8 |
| header_identity | 同一 Service 换 Authorization 请求头，第二身份收到第一身份会话的 cookie |
| both_body_inputs | requests 实际准备发送 `source=DATA`，框架摘要却记录 JSON 的 `source=JSON` |

### 2.4 未验证项

本轮未运行 Windows/Python 3.11 等其他环境，未运行真实业务或 CI、真实代理网关、生产环境、并发 worker。查询到的 GitHub Actions 运行数为 0；快照没有 workflow。不能把本地测试结果写成 CI 已通过。

之前提供的 11 张背景图当前本地路径不可读，本轮未重新核对图片，结论基于仓库文档、代码与实测。未用图片缺失推断设计缺陷。

## 3. 上轮问题关闭情况

“原反例关闭”仅指上轮具体场景已修复，不扩大为整个主题完全正确。

| 上轮编号 | 本轮判定 | 依据及剩余工作 |
| --- | --- | --- |
| F-01 重试 | 原反例可关闭 | 显式 Retry 仅重试建连；已发送后断开不再按 connect 重试；Retry-After 不触发隐藏重试；对应真实 HTTP 测试通过。多环境依赖验证仍待 CI。 |
| F-02 预期失败映射 | 原反例可关闭；结果聚合主题仍未完成 | expected_failure 与 unexpected_success 已独立表达，后者退出非零；组合状态另有 R-01。 |
| F-03 异常收尾 | 部分关闭 | 类/模块 SkipTest、非法正则、错误 TOML、工件写入失败已有处理；收集过滤与终态一致性仍有 R-02、R-03。 |
| F-04 脱敏 | 部分关闭 | URL、params、普通异常等已覆盖；扩展字段和跳过原因仍漏出，见 R-04。 |
| F-05 data 请求体 | 原反例可关闭；边界待补 | 签名后 JSON 转 bytes 的请求已有非空脱敏摘要；双输入冲突见 R-06。 |
| F-06 会话隔离 | 原反例可关闭；身份边界待明确 | 不同目标源、不同 Auth 对象、跨用例隔离及显式共享测试通过；手工身份头见 R-07。 |
| F-07 等待断言 | 可关闭 | 新增 wait_assert，断言成功返回 None 不再被当作未满足；脚本异常立即抛出；相关测试通过。 |
| A-02 钩子 | 主要策略已落实，尚未完整关闭 | request_before 默认失败即中止；观察钩子失败可见；双关键钩子失败丢记录见 R-05；新增事件参数兼容策略仍待落实。 |
| A-01 可迁移性 | 未完成 | 本轮补了 wheel 基础冒烟，仍缺独立使用者接入与耗时/改动量证据。 |
| A-03 资源生命周期 | 后续事项仍有效 | 本轮没有补强杀后外部资源回收方案；不要求最小原型立刻建设完整资源平台。 |
| A-04 平台执行语义 | 尚无实现可验收 | 租约、重复执行、迟到结果、取消竞争仍需在 worker 开发前明确。 |
| A-05 执行契约 | 未完成 | 没有 contracts/schema/黄金样例；结果语义还在变化，不宜先固定外部消费者。 |
| M-01 定位、M-02 文档基线 | 未完成 | 风险文档有所补充，但当前实施基线、入口 README、契约对应文档与 CI 仍待补齐。 |

## 4. 本轮发现

### R-01 / P1：后续 SkipTest 覆盖已有失败，仍会假绿

位置：[runner.py L117–125](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/prototype/xat/runner.py#L117-L125)。

最小触发方式：用例体 `self.fail("business defect")`，随后 `tearDown()` 调用 `self.skipTest("cleanup unavailable")`，另加一个正常通过用例。

实测退出 0，summary 为 passed=1、skipped=1、failed=0、error=0。失败 issue 实际还在记录中；JUnit 根节点却写 failures=0/errors=0，同一 testcase 同时含 skipped 和 error。

原因是 `addSkip()` 无条件覆盖 outcome，而退出码与计数只按 outcome 判定。修复 expectedFailure 的单一回调映射，没有解决同一用例多事件的聚合规则。

建议：明确状态优先级和转换表，失败/错误不可被后续 skip 降级；skip 作为附加事实保留。所有输出从同一最终记录计算，不各自猜测结论。

验收：覆盖断言失败/脚本错误之后 tearDown 或 cleanup 跳过、跳过之后 cleanup 失败等组合；保证进程退出非零，JSON、JUnit 的状态与计数一致。该场景与参数化功能是否首期支持无关。

### R-02 / P1：选择过滤会吞掉已经发生的收集错误

位置：[runner.py L217–245](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/prototype/xat/runner.py#L217-L245)。

目录中放一个正常 `test_good`，另一个测试模块导入不存在的依赖，然后按目录运行并传 `-k test_good`。实测只保留通过用例，退出 0，没有导入失败证据。

原因：unittest 将导入错误包装成失败占位用例，当前代码把占位用例也按 ID 正则过滤。没有过滤时的新增导入失败测试通过，因此未覆盖此路径。

建议：将收集诊断与可选择用例分开；过滤只筛选正常用例，不删除本次实际收集范围内已发生的错误。若产品允许部分收集继续执行，也要显式报告不完整和非成功运行级状态。

验收：目录发现错误分别叠加 `-k`、`--case` 选择，错误均可追踪且不能退出 0。直接指定一个正常文件、未收集其他目录的场景不应误报其他文件错误。

### R-03 / P1：run_end 早于最终写入结果，终态相互矛盾

位置：[runner.py L340–363](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/prototype/xat/runner.py#L340-L363)。

通过用例指定一个父目录不存在的 JUnit 路径，同时正常写结果 JSON 与事件文件。实测：

| 输出 | 值 |
| --- | --- |
| 进程退出码 | 7 |
| result.json / run.exit_code | 7 |
| events.jsonl / run_end.exit_code | 0 |
| run_end.error | null |

原因：JUnit 失败已经被捕获，但 `run_end` 在汇总该错误之前发出；结果 JSON 写入又发生在此之后。

建议：定义统一的结束协议，必需工件写入结果纳入终态，再发布成功的终止事件。任一必需出口失败时，仍可写的出口应报告失败；无法写事件时不能伪造成功事件。多文件写入不具备整体事务性，消费者还需对照进程状态、工件存在性和身份，按既定 ADR 对冲突保守判定。

验收：分别注入 JUnit、JSON、事件流写入失败，检查所有仍可读出口；不能只断言进程返回 7。成功的 run_end 应意味着约定的必需工件已经完成。

### R-04 / P1：跳过原因和扩展字段绕过脱敏

位置：[runner.py L117–125](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/prototype/xat/runner.py#L117-L125)、[L154–166](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/prototype/xat/runner.py#L154-L166)。

用两个虚构标记验证：

```python
self.ctx.extra["password"] = "REVIEW_EXTRA_SECRET"
self.skipTest("token=REVIEW_SKIP_SECRET")
```

分别放在两个用例中。第一个标记原样进入 JSON/事件；第二个原样进入 JSON/事件/JUnit。字段名与 token= 格式本身都属于当前脱敏规则可识别的形式，遗漏发生在输出链路，而非无法识别秘密。

建议：结构化扩展数据递归处理敏感键，自由文本字段统一脱敏；在输出记录的公共边界执行，确保 case_end 事件不会先于脱敏发出。定义 extra 允许的数据类型、大小和业务扩展规则。自由文本启发式脱敏不能承诺识别任意秘密，文档应说明这层限制。

验收：除请求链和异常外，覆盖用例级/类级 skip、extra、配置/收集错误、钩子与收尾错误；对 JSON、JSONL、JUnit、终端进行人工标记扫描，并确认普通诊断信息仍保留。本轮已实测的是 extra 和用例 skip，其他出口属于建议补测项。

### R-05 / P2：开始和结束关键钩子同时失败时，原用例记录丢失

位置：[case.py L45–52](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/prototype/xat/case.py#L45-L52)。

将 case_start 与 case_end 都注册为 `critical=True` 并抛异常。实测运行退出 6，但 summary.total=0、cases=[]；原开始失败没有作为用例 issue 保存，运行级主要错误只剩结束钩子错误。

原因：`_abort_start()` 在 finally 中先调用可能抛异常的 `_finish()`，随后才调用 `result.stopTest()`。后者一旦未执行，当前记录不会进入 records。该路径不是假绿，但破坏失败归因与 case_start/case_end 配对。

建议：结束钩子错误追加到同一记录，保留主错误；确保 stopTest 恰好执行一次、上下文注册项被回收。观察钩子与关键钩子仍按既定策略处理。

验收：同时失败时一个用例记录内保留两个问题、用例体未运行、资源已关闭，后续用例按既定运行策略处理。不能把扩展钩子故障误报成“0 个用例”。

### R-06 / P2：json 与 data 同时传入时，摘要与实际请求体不一致

位置：[redact.py L153–161](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/prototype/xat/redact.py#L153-L161)、[client.py L310–333](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/prototype/xat/client.py#L310-L333)。

本地用 requests.PreparedRequest 验证 `json={"source": "JSON"}, data="source=DATA"`：准备发送的 body 是 `source=DATA`；框架摘要函数优先选择 json，记录 `{"source": "JSON"}`。此探针核对序列化行为，没有发送外网请求。

业务签名 prepare 只设置 data、忘记清空 json 时尤其容易发生，报告会引导使用者排查错误的请求体。

建议优先选简单约束：明确二者互斥，在 prepare 与 request_before 执行后、真正发送前再次校验；或者从统一准备完成的请求体生成摘要。不要维护两套冲突的优先级。

验收：直接双输入、prepare 后产生双输入都有明确行为；实际发送字节与摘要描述相符，原签名样例继续通过。

### R-07 / P2：会话身份仅由 Auth 对象推断，手工切换身份头仍串 cookie

位置：[client.py L302–320](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/prototype/xat/client.py#L302-L320)。

同一 Service、同一用例中，先用 Authorization=A 调用下发 cookie 的端点，再用 Authorization=B 调用回显端点。实测 B 请求同时带着 A 会话的 `sid=abc123`。

当前 key 由服务名、目标源、`id(self.auth)` 构成；直接传 headers 时两个请求的 auth 都是 None。因此 F-06 对 Auth 对象和不同端口的原反例已修复，但“不同鉴权身份默认隔离”不能覆盖所有公开入口。

建议：明确且稳定的身份/会话范围；可以要求多身份用例使用不同 Auth 或显式不同 session_scope，并文档化手工鉴权头的限制，或提供安全的显式身份参数。不要把原始 token 放进可输出的 key。只有用户显式要求时才跨身份共享会话。

验收：Auth、手工 Authorization/API key、证书身份各自明确支持或限制；至少为当前公开支持的换身份路径补测试。证书切换本轮没有实测，不据此断言其握手或连接复用有缺陷。

### 4.8 subTest：记录边界，但不强行扩大本轮范围

独立探针显示：两个 subTest 都调用 skipTest，父用例仍输出 passed，子项跳过原因未保存。因为子项 ID 不同，addSkip 将其加入类似 fixture 的列表，收尾又不能匹配。

当前文档把参数化能力留到后续，不能据此要求立即实现完整子项模型。但运行器已覆盖 addSubTest 的失败回调，应写清支持边界：如暂不支持，显式说明或提示，避免用户误以为 passed 代表所有子项均执行成功；正式支持时再定义子项汇总语义并测试。不把此项重复计入上面的 4 个 P1。

## 5. 文档与项目级评审

### 5.1 风险分析进步，但当前实施基线仍缺失

新增事前验尸覆盖采用、成本、治理和运营，是对第一轮偏重代码正确性的有效补充。它明确属于建议、基于旧 SHA、未运行测试，这种证据边界应保留。

本轮四份 portability 设计文档没有更新。最新代码已经增加 outcome、退出码 6/7、phase、session_scope、wait_assert 和钩子失败策略，但外部执行契约仍分散在旧文档与源码注释里。例如：

- TARGET_ARCHITECTURE 的结果示例仍有 status 等旧字段与旧 summary。
- ADR-007 仍记述退出码 0—5、27 项原型测试；这些可以保留为历史，但要指向现行契约。
- SCOPE_AND_GATES 仍将 pytest 放在阶段门禁；后补决策已明确暂不考虑，应标注当前不适用。

建议补一个短小的 README/当前实施基线：安装、运行、支持范围、输出契约入口、阶段状态、证据 SHA、已知限制。历史文件用“已被何处替代”指向现行定义，减少继续堆日期补丁。

### 5.2 先建立结果不变量，再冻结 schema

新增两个 outcome 和两个退出码是合理的演进。当前尚无已发布 schema 或真实消费者证据，不应机械要求立刻升主版本；应先选定当前契约，再正式冻结。

契约验收不能只校验字段类型，至少还应约束：

- 已出现失败/错误不能被后续状态降级为成功。
- case 计数与 fixture 诊断计数分开，summary 可由明确集合重算。
- collection 不完整、必需工件失败、未知状态均不能成为成功运行。
- 同一运行的终态、身份和必需工件可互相校对。
- 对 expected_failure/unexpected_success、未知字段/枚举，生产方和消费方规则分别明确。

这直接对应本轮缺陷，比先扩大 schema 字段数量更有价值。

### 5.3 按真实目标裁剪事前验尸建议

自建与采用现有工具的比较、第三方试接、工期上限值得保留；但不应把“至少两名维护者、企业级运营、默认只读、pytest 生态适配”全变成当前个人原型的阻断项。已有 unittest 决策继续有效。创建和清理资源本就是端到端测试的正常行为，环境隔离与权限应服务真实使用场景。

建议先确定一个使用者、一个有价值的业务闭环，以及可接受的接入和维护成本。平台投资的依据应是实际执行需求，不能仅因目标架构列出了调度器、租约和认证就同时开工。

## 6. 建议的下一轮交付与验收

| 顺序 | 交付 | 通过依据 |
| --- | --- | --- |
| 1 | 结果与输出收尾 | 修复 R-01～R-04，并把探针转换成正式回归；同批处理 R-05，明确 R-06/R-07 的 API 行为。所有已有测试继续通过。 |
| 2 | 当前契约与 CI | 同步 README/现行契约，补 schema、黄金样例与语义断言。先跑作者环境与 CI 环境、最低支持 Python 与常用版本，再按需要扩大依赖矩阵；不必一开始跑完整笛卡尔积。 |
| 3 | 独立试接后决定平台投入 | 由非作者按 wheel/文档接入一个业务，记录首次跑通、内核改动量、失败定位时间。达到 Owner 事先约定的成本后，再开始最薄 worker 闭环。 |

Owner 可以据此制定优化方案，不需要重做所有设计。下一次复评应能拿到“问题编号 → 目标行为 → 回归名称 → CI 链接 → 代码 SHA”的闭环记录，而不只是测试数量继续增加。

## 7. 代码与文档索引

- [本轮完整 diff](https://github.com/captainamari/xat/compare/6f616be13e264473adf6a76613772e8690353626...5112cbc2f6c5fe2dcf83cb6e389f6f691b999936)
- [新增整改回归测试](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/prototype/tests/test_review_fixes.py)
- [ADR](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/docs/portability/ADR.md)
- [目标架构](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/docs/portability/TARGET_ARCHITECTURE.md)
- [范围与门禁](https://github.com/captainamari/xat/blob/5112cbc2f6c5fe2dcf83cb6e389f6f691b999936/docs/portability/SCOPE_AND_GATES.md)
- [本轮可运行诊断探针](./probes/2026-10-10-rereview.py)

本轮缺陷结论均以固定提交、代码路径和本地探针为依据；改进建议不冒充已实现能力或已完成验收。
