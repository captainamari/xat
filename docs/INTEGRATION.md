# 接入你自己的业务

目标：复制一个示例业务包，改几个地方，跑通你的第一个接口。**不需要改 `xat/` 内核。**

## 接入表

| 公司差异 | 修改的位置 | 示例 |
| --- | --- | --- |
| 服务地址、测试环境 | 配置：环境变量 `XAT_<服务名>_BASE_URL`，或 `--config` + `--env` | `examples/xat.example.toml` |
| token、登录和鉴权 | `Auth` 子类，赋给 `Service.auth` | 固定 token：`examples/biz_orders/api.py`；先登录换 token：`examples/biz_users/api.py` 的 `LoginAuth` |
| 签名、公共请求头 | `Service.prepare(req)` | `examples/biz_users/api.py` 的 HMAC 签名 |
| 业务响应格式 | `Service.parse(resp)`，返回 `xat.Parsed(ok, code, message, data)` | `examples/biz_orders/api.py`（`code/msg/data` 信封） |
| 接口路径与方法 | `xat.Endpoint("方法", "/路径/{参数}")` | 两个示例的 `api.py` |
| 数据准备、业务断言、清理 | 测试用例（`xat.TestCase`） | `examples/biz_orders/test_orders.py` |

## 步骤

1. **复制业务包。** 复制 `prototype/examples/biz_orders` 为 `prototype/examples/biz_myservice`（目录里的 `__init__.py` 必须保留，用例按包导入）。业务包放在哪里都行，只要 `xat run <目录>` 能指到它。
2. **改 `api.py`。**
   - `name = "myservice"`：决定配置键 `myservice.base_url` 和环境变量 `XAT_MYSERVICE_BASE_URL`。
   - `auth`：选一种。固定 token 用 `xat.Bearer(env="MY_TOKEN")`；其他方式继承 `xat.Auth`，在 `apply(req, ctx)` 里设置请求头。**凭证只从环境变量读取**，不要写进代码或配置文件。
   - `prepare`：需要签名或公共头时覆盖。若在这里把 `req.json` 转成 `req.data`，**同时把 `req.json` 置为 `None`**（两者并存会报错）。
   - `parse`：公司响应有统一信封时覆盖。不覆盖时，2xx 为成功，响应体按 JSON 解析。
   - `Endpoint`：一个接口一行。`GET`/`DELETE`/`HEAD` 的参数作查询参数，其他方法作 JSON 体；路径里的 `{id}` 由同名参数填充。
3. **改 `test_*.py`。** 创建数据后**立刻** `self.defer(清理函数, ...)`；业务预期写在断言里，不要放进 API 层。
4. **运行。**

   ```bash
   export XAT_MYSERVICE_BASE_URL=http://你的测试环境
   export MY_TOKEN=...
   xat run examples/biz_myservice --result-json result.json --junit junit.xml
   ```

## 常用写法

| 需求 | 写法 |
| --- | --- |
| 断言 HTTP 状态码 | `resp.expect_status(201)` |
| 断言业务码 | `self.assertEqual(resp.code, 40001)` 或 `resp.expect_code(0)` |
| 取业务数据，业务失败时直接报错 | `resp.data.字段`（点号访问；键名与方法名冲突时用 `resp.data["get"]`） |
| 等条件成立 | `self.wait_until(lambda: 表达式为真, timeout=5, desc="说明")` |
| 等一组断言通过 | `self.wait_assert(lambda: self.assertEqual(a(), 1), timeout=5)` |
| 清理 | `self.defer(f, ...)`；资源可能已被用例自己删除时用 `self.defer_quiet(f, ...)` |
| 生成不冲突的数据名 | `self.ctx.uid("user")` |
| 鉴权负向用例 | `api.using(auth=None).create(...)`，换另一套身份：`api.using(auth=OtherAuth())` |
| 对不稳定的幂等请求加重试 | 装饰在**只发一次请求**的小函数上：`@xat.retry(tries=3)`，默认只重试"请求确认未送达"的连接失败 |
| 增加需要脱敏的字段名 | `xat.add_sensitive_keys("otp", "card_no")` |

## 多身份、多服务的用例

- 同一用例里访问**不同服务**或使用**不同 `Auth` 对象**时，HTTP 会话（含 cookie）默认互相隔离，不会把 A 的登录态带给 B。
- 需要共享登录态时，给这些 `Service` 设置相同的 `session_scope = "某个名字"`。
- 注意两层缓存：HTTP 会话按用例隔离、用例结束即关闭；`Auth` 里自己缓存的 token（如 `LoginAuth._token`）是进程级的，跨用例复用，由 `Auth` 自己负责过期与刷新。

## 排错

| 现象 | 处理 |
| --- | --- |
| 退出码 4，提示缺少配置 | 设置 `XAT_<服务名>_BASE_URL` 或用 `--config` |
| `Bearer` 报缺少 token | 设置 `Bearer(env=...)` 指向的环境变量 |
| 失败时请求链里 `ERR` | 没拿到响应；看 `error` 字段：`connect`（未送达）、`timeout`、`tls`、`aborted`（连接中断，结果未知）、`invalid` |
| 用例没被收集 | 文件名需匹配 `test*.py`（`--pattern` 可改），业务包目录要有 `__init__.py` |
| 报告里某字段是 `***` | 字段名命中脱敏规则；用 `xat.add_sensitive_keys` 只增不减，需要查看原值请在被测服务侧日志用 `trace_id` 对照 |
