"""xat 错误类型。

分类原则（对应 ADR-006 的失败类型）：
- ExpectationError 继承 AssertionError，被 unittest/pytest 当作“断言失败”。
- TransportError、ConfigError、CleanupError、HookError 不是断言，会被当作 error 并带各自类别。
"""


class XatError(Exception):
    """框架错误基类。"""


class ConfigError(XatError):
    """配置缺失或不合法（如缺少 base_url、缺少环境变量）。"""


class TransportError(XatError):
    """没有拿到 HTTP 响应。kind 表示“请求是否可能已被服务端处理”：

    connect  确认请求尚未送达（DNS、建立连接失败或连接超时）。只有这一类默认可以安全重试。
    timeout  已发出请求后等待响应超时。服务端可能已经处理。
    tls      证书校验或握手失败。
    aborted  连接已建立后中断（服务端读到请求后断开、连接被重置、响应读取中断等）。执行结果未知。
    invalid  请求本身不合法（地址、头不合法），没有发出。
    """

    #: 确认请求未送达的类别；不确定时一律不在此列。
    NOT_DELIVERED = ("connect",)

    def __init__(self, message, kind="connect"):
        super().__init__(message)
        self.kind = kind


class ExpectationError(AssertionError):
    """响应不符合期望（状态码、业务码、等待超时等），消息自带请求/响应摘要。"""


class CleanupError(XatError):
    """清理动作失败。与主失败分开记录，不覆盖主失败。"""


class HookError(XatError):
    """关键钩子（会改变执行的钩子，如 request_before）失败。继续执行可能测到错误的对象，因此终止当前操作。"""
