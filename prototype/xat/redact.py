"""脱敏与截断：请求链进入日志与结果工件之前必须经过这里。"""
import json

SENSITIVE_HEADERS = {
    "authorization", "proxy-authorization", "cookie", "set-cookie",
    "x-api-key", "x-auth-token",
}
SENSITIVE_KEY_PARTS = ("password", "passwd", "secret", "token", "authorization", "api_key", "apikey", "access_key")
MASK = "***"


def redact_headers(headers):
    return {k: (MASK if k.lower() in SENSITIVE_HEADERS else v) for k, v in (headers or {}).items()}


def redact_obj(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if any(p in str(k).lower() for p in SENSITIVE_KEY_PARTS):
                out[k] = MASK
            else:
                out[k] = redact_obj(v)
        return out
    if isinstance(obj, list):
        return [redact_obj(i) for i in obj]
    return obj


def truncate(text, limit=1000):
    if text is None:
        return None
    if len(text) <= limit:
        return text
    return text[:limit] + "...(截断，共 %d 字符)" % len(text)


def summarize_body(text, limit=1000):
    """响应或请求体摘要：能解析为 JSON 则按字段脱敏，否则只截断。"""
    if not text:
        return text
    try:
        return truncate(json.dumps(redact_obj(json.loads(text)), ensure_ascii=False), limit)
    except ValueError:
        return truncate(text, limit)
