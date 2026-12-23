"""اتصالات HTTP محفوظة (keep-alive) بدل ما نفتح اتصال جديد كل مرة.

كل ثريد عنده اتصاله الخاص بكل دومين، عشان الـ long-polling ما يقفلش باقي الشغل.
لو السيرفر قفل الاتصال من ناحيته، بنعمل محاولة تانية باتصال جديد.
"""
import http.client
import ssl
import threading

_lock = threading.Lock()
_pool = {}


class HttpError(Exception):
    def __init__(self, status, body):
        self.status = status
        self.body = body
        super().__init__("HTTP %s: %s" % (status, body[:300]))


def _key(host):
    return (host, threading.get_ident())


def _conn(host, timeout):
    k = _key(host)
    c = _pool.get(k)
    if c is None:
        c = http.client.HTTPSConnection(host, timeout=timeout, context=ssl.create_default_context())
        _pool[k] = c
    return c


def _drop(host):
    k = _key(host)
    with _lock:
        c = _pool.pop(k, None)
    if c is not None:
        try:
            c.close()
        except Exception:
            pass


def post(host, path, body, headers=None, timeout=60, retries=1):
    """POST بيرجع (status, body_bytes, headers_dict). بيرفع HttpError لو الحالة >= 400."""
    hdrs = {"Connection": "keep-alive"}
    if headers:
        hdrs.update(headers)
    last = None
    for attempt in range(retries + 1):
        try:
            c = _conn(host, timeout)
            c.request("POST", path, body=body, headers=hdrs)
            r = c.getresponse()
            data = r.read()
            if r.status >= 400:
                raise HttpError(r.status, data.decode("utf-8", "replace"))
            return r.status, data, dict(r.getheaders())
        except HttpError:
            raise
        except Exception as e:  # اتصال ميت أو الشبكة قطعت
            last = e
            _drop(host)
            if attempt == retries:
                raise
    raise last


def get(host, path, headers=None, timeout=45, retries=1):
    hdrs = {"Connection": "keep-alive"}
    if headers:
        hdrs.update(headers)
    last = None
    for attempt in range(retries + 1):
        try:
            c = _conn(host, timeout)
            c.request("GET", path, headers=hdrs)
            r = c.getresponse()
            data = r.read()
            if r.status >= 400:
                raise HttpError(r.status, data.decode("utf-8", "replace"))
            return r.status, data, dict(r.getheaders())
        except HttpError:
            raise
        except Exception as e:
            last = e
            _drop(host)
            if attempt == retries:
                raise
    raise last
