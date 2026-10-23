"""通用 HTTP 请求；业务协议由调用方构造和断言。"""
import requests


def api_call(method, url, *, params=None, json=None, data=None, headers=None,
             timeout=10, allow_redirects=False, session=None, **kwargs):
    """返回 requests.Response；网络异常原样抛出，HTTP 4xx/5xx 原样返回。

    默认超时 10 秒、不跟随重定向，不增加自动重试或共享 cookie。
    params/json/data/headers 保持 requests 语义；json 与 data 不可同时指定。
    auth、files、verify、cert 等参数通过 kwargs 直接交给 requests。
    如需复用连接或登录 cookie，传入自己创建并负责关闭的 requests.Session。
    """
    if json is not None and data is not None:
        raise ValueError("json 与 data 只能二选一")
    request = requests.request if session is None else session.request
    return request(method, url, params=params, json=json, data=data,
                   headers=headers, timeout=timeout,
                   allow_redirects=allow_redirects, **kwargs)
