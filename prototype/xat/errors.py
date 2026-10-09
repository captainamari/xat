"""xat 错误类型。

分类原则（对应 ADR-006 的失败类型）：
- ExpectationError 继承 AssertionError，被 unittest/pytest 当作“断言失败”。
- TransportError、ConfigError、CleanupError 不是断言，会被当作 error 并带各自类别。
"""


class XatError(Exception):
    """框架错误基类。"""


class ConfigError(XatError):
    """配置缺失或不合法（如缺少 base_url、缺少环境变量）。"""


class TransportError(XatError):
    """没有拿到 HTTP 响应：连接失败、超时等。kind 取值：connect、timeout。"""

    def __init__(self, message, kind="connect"):
        super().__init__(message)
        self.kind = kind


class ExpectationError(AssertionError):
    """响应不符合期望（状态码、业务码、等待超时等），消息自带请求/响应摘要。"""


class CleanupError(XatError):
    """清理动作失败。与主失败分开记录，不覆盖主失败。"""
