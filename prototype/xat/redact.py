"""脱敏与截断：请求链进入日志、报告与结果工件之前必须经过这里。

出口一览（新增输出通道时请复用这里的函数，不要自行拼接）：
  redact_headers   请求头
  redact_url       URL（用户信息、查询串）
  redact_params    查询参数（dict、键值对列表或查询串）
  redact_obj       JSON 结构
  summarize_request_body / summarize_body   请求体／响应体摘要
  redact_text      任意文本（异常消息、日志、回溯）
业务可通过 add_sensitive_keys / add_sensitive_headers 扩展规则。
"""
import json
import re
from urllib.parse import unquote_plus, urlsplit, urlunsplit

SENSITIVE_HEADERS = {
    "authorization", "proxy-authorization", "cookie", "set-cookie",
    "x-api-key", "x-auth-token",
}
SENSITIVE_KEY_PARTS = ["password", "passwd", "secret", "token", "authorization", "api_key", "apikey", "access_key"]
MASK = "***"

_text_rules = None


def add_sensitive_keys(*parts):
    """追加敏感字段名片段（不区分大小写，按“包含”匹配），如 add_sensitive_keys("otp", "card_no")。"""
    global _text_rules
    for p in parts:
        p = str(p).lower()
        if p and p not in SENSITIVE_KEY_PARTS:
            SENSITIVE_KEY_PARTS.append(p)
    _text_rules = None


def add_sensitive_headers(*names):
    """追加敏感请求头名（不区分大小写，整名匹配）。"""
    SENSITIVE_HEADERS.update(str(n).lower() for n in names)


def is_sensitive_key(key):
    k = str(key).lower()
    return any(p in k for p in SENSITIVE_KEY_PARTS)


def redact_headers(headers):
    return {k: (MASK if str(k).lower() in SENSITIVE_HEADERS else v) for k, v in (headers or {}).items()}


def redact_obj(obj):
    if isinstance(obj, dict):
        return {k: (MASK if is_sensitive_key(k) else redact_obj(v)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact_obj(i) for i in obj]
    return obj


def redact_query_string(qs):
    """k=v&k2=v2：敏感键的值替换为 ***，其余原样保留（含原有编码）。"""
    out = []
    for part in qs.split("&"):
        k, sep, _ = part.partition("=")
        out.append("%s=%s" % (k, MASK) if sep and is_sensitive_key(unquote_plus(k)) else part)
    return "&".join(out)


def redact_params(params):
    """requests 的 params 可以是 dict、(键, 值) 序列或查询串。"""
    if params is None:
        return None
    if isinstance(params, dict):
        return redact_obj(params)
    if isinstance(params, (str, bytes)):
        text = params.decode("utf-8", "replace") if isinstance(params, bytes) else params
        return redact_query_string(text)
    try:
        return [[k, MASK if is_sensitive_key(k) else redact_obj(v)] for k, v in params]
    except (TypeError, ValueError):
        return redact_text(repr(params))


def redact_url(url):
    """隐藏 URL 中的用户信息与敏感查询参数；主机、路径和普通参数保留，便于诊断。"""
    if not url:
        return url
    try:
        u = urlsplit(url)
        netloc = u.netloc
        if "@" in netloc:
            netloc = MASK + "@" + netloc.rsplit("@", 1)[1]
        return urlunsplit((u.scheme, netloc, u.path, redact_query_string(u.query) if u.query else "", u.fragment))
    except ValueError:
        return redact_text(url)


def _get_text_rules():
    global _text_rules
    if _text_rules is None:
        keys = "|".join(re.escape(p) for p in SENSITIVE_KEY_PARTS)
        _text_rules = (
            re.compile(r"(\w+://)[^/\s@]*@"),
            re.compile(r"(?i)\b(bearer\s+[A-Za-z0-9._~+/=-]{6,}|basic\s+[A-Za-z0-9+/=]{16,})"),
            re.compile(r"""(?i)([\w.-]*(?:%s)[\w.-]*["']?[=:]\s*)("[^"]*"|'[^']*'|[^\s&,;"']+)""" % keys),
        )
    return _text_rules


def redact_text(text):
    """自由文本脱敏（异常消息、日志、回溯）：URL 用户信息、Bearer/Basic 凭证、敏感名=值。"""
    if not text:
        return text
    userinfo, bearer, pair = _get_text_rules()
    text = userinfo.sub(lambda m: m.group(1) + MASK + "@", text)
    text = bearer.sub(lambda m: m.group(1).split()[0] + " " + MASK, text)

    def mask_value(m):
        v = m.group(2)
        return m.group(1) + (v[0] + MASK + v[0] if v[0] in "\"'" and len(v) >= 2 else MASK)

    return pair.sub(mask_value, text)


def truncate(text, limit=1000):
    if text is None:
        return None
    if len(text) <= limit:
        return text
    return text[:limit] + "...(截断，共 %d 字符)" % len(text)


def summarize_body(text, limit=1000):
    """响应体摘要：能解析为 JSON 则按字段脱敏，否则按文本脱敏；最后截断。"""
    if not text:
        return text
    try:
        return truncate(json.dumps(redact_obj(json.loads(text)), ensure_ascii=False), limit)
    except ValueError:
        return truncate(redact_text(text), limit)


def _summarize_text(text, content_type, limit):
    try:
        parsed = json.loads(text)
        if isinstance(parsed, (dict, list)):
            return truncate(json.dumps(redact_obj(parsed), ensure_ascii=False), limit), "json"
    except ValueError:
        pass
    if "x-www-form-urlencoded" in (content_type or "").lower():
        return truncate(redact_query_string(text), limit), "form"
    return truncate(redact_text(text), limit), "text"


def summarize_request_body(json_obj, data, headers=None, limit=1000):
    """实际发送的请求体摘要，返回（摘要, 类型）。类型：json、form、text、binary、stream；无请求体为（None, None）。

    json_obj 与 data 都为空时没有请求体。二进制只记录长度；其余类型按规则脱敏后再截断。
    """
    if json_obj is not None:
        return truncate(json.dumps(redact_obj(json_obj), ensure_ascii=False, default=str), limit), "json"
    if data is None:
        return None, None
    ctype = next((v for k, v in (headers or {}).items() if str(k).lower() == "content-type"), None)
    if isinstance(data, (bytes, bytearray, memoryview)):
        raw = bytes(data)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return "<binary %d bytes>" % len(raw), "binary"
        if "\x00" in text:
            return "<binary %d bytes>" % len(raw), "binary"
        return _summarize_text(text, ctype, limit)
    if isinstance(data, str):
        return _summarize_text(data, ctype, limit)
    if isinstance(data, dict) or (isinstance(data, (list, tuple)) and all(
            isinstance(i, (list, tuple)) and len(i) == 2 for i in data)):
        return truncate(json.dumps(redact_params(data), ensure_ascii=False, default=str), limit), "form"
    return "<%s>" % type(data).__name__, "stream"
