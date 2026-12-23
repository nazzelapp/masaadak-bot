#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""مساعد — بوت تليجرام عربي (ملف واحد). التشغيل: python masaadak.py"""


# ==================== py ====================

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


# ==================== py ====================

import sqlite3
import threading
import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS facts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  text TEXT NOT NULL,
  ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  text TEXT NOT NULL,
  due_at TEXT NOT NULL,
  sent INTEGER NOT NULL DEFAULT 0,
  ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE INDEX IF NOT EXISTS idx_msg_chat ON messages(chat_id, id);
CREATE INDEX IF NOT EXISTS idx_rem_due ON reminders(sent, due_at);
"""


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Store:
    """وصلة واحدة بقاعدة البيانات، محمية بقفل عشان أكتر من ثريد يستخدموها."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.commit()
        self._migrate()

    def _migrate(self):
        """يضيف الأعمدة الجديدة لقاعدة قديمة من غير ما يمسح حاجة."""
        with self.lock:
            mcols = [r[1] for r in self.db.execute("PRAGMA table_info(messages)")]
            if "distilled" not in mcols:
                self.db.execute("ALTER TABLE messages ADD COLUMN distilled INTEGER NOT NULL DEFAULT 0")
            fcols = [r[1] for r in self.db.execute("PRAGMA table_info(facts)")]
            if "status" not in fcols:
                self.db.execute("ALTER TABLE facts ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
            if "superseded_by" not in fcols:
                self.db.execute("ALTER TABLE facts ADD COLUMN superseded_by INTEGER")
            self.db.commit()

    # ---------- المحادثة ----------
    def add_message(self, chat_id, role, content):
        with self.lock:
            self.db.execute(
                "INSERT INTO messages (chat_id, role, content, ts) VALUES (?,?,?,?)",
                (chat_id, role, content, now_str()),
            )
            self.db.commit()

    def history(self, chat_id, limit=20):
        with self.lock:
            rows = self.db.execute(
                "SELECT role, content FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def clear_history(self, chat_id):
        with self.lock:
            self.db.execute("DELETE FROM messages WHERE chat_id=?", (chat_id,))
            self.db.commit()

    # ---------- الذاكرة الدائمة ----------
    def add_fact(self, chat_id, text):
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO facts (chat_id, text, ts) VALUES (?,?,?)",
                (chat_id, text, now_str()),
            )
            self.db.commit()
            return cur.lastrowid

    def facts(self, chat_id):
        with self.lock:
            rows = self.db.execute(
                "SELECT id, text FROM facts WHERE chat_id=? AND status='active' ORDER BY id", (chat_id,)
            ).fetchall()
        return [(r["id"], r["text"]) for r in rows]

    def facts_active(self, chat_id):
        return self.facts(chat_id)

    def supersede(self, chat_id, old_id, new_id):
        with self.lock:
            cur = self.db.execute(
                "UPDATE facts SET status='superseded', superseded_by=? WHERE id=? AND chat_id=?",
                (new_id, old_id, chat_id),
            )
            self.db.commit()
            return cur.rowcount

    def undistilled(self, chat_id, limit=8):
        with self.lock:
            rows = self.db.execute(
                "SELECT id, role, content FROM messages WHERE chat_id=? AND distilled=0 ORDER BY id LIMIT ?",
                (chat_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_distilled(self, ids):
        if not ids:
            return
        with self.lock:
            self.db.executemany("UPDATE messages SET distilled=1 WHERE id=?", [(i,) for i in ids])
            self.db.commit()

    def forget(self, chat_id, fact_id):
        with self.lock:
            cur = self.db.execute(
                "DELETE FROM facts WHERE chat_id=? AND id=?", (chat_id, fact_id)
            )
            self.db.commit()
            return cur.rowcount

    # ---------- التذكيرات ----------
    def add_reminder(self, chat_id, text, due_at):
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO reminders (chat_id, text, due_at, sent, ts) VALUES (?,?,?,0,?)",
                (chat_id, text, due_at, now_str()),
            )
            self.db.commit()
            return cur.lastrowid

    def due_reminders(self):
        stamp = now_str()
        with self.lock:
            rows = self.db.execute(
                "SELECT id, chat_id, text, due_at FROM reminders "
                "WHERE sent=0 AND due_at<=? ORDER BY due_at",
                (stamp,),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_sent(self, reminder_id):
        with self.lock:
            self.db.execute("UPDATE reminders SET sent=1 WHERE id=?", (reminder_id,))
            self.db.commit()

    def pending_reminders(self, chat_id):
        with self.lock:
            rows = self.db.execute(
                "SELECT id, text, due_at FROM reminders "
                "WHERE chat_id=? AND sent=0 ORDER BY due_at",
                (chat_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------- إعدادات ----------
    def get_setting(self, key, default=None):
        with self.lock:
            row = self.db.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            ).fetchone()
        return row["value"] if row else default

    def set_setting(self, key, value):
        with self.lock:
            self.db.execute(
                "INSERT INTO settings (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
            self.db.commit()


# ==================== py ====================

import html
import os
import re
import urllib.error
import urllib.parse
import urllib.request

UA = (
    "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36"
)


def _fetch(url, timeout=30, data=None, headers=None):
    hdrs = {"User-Agent": UA, "Accept-Language": "ar,en;q=0.8"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), dict(r.headers), r.geturl()


def _clean(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _ddg_html(query):
    """DuckDuckGo بدون مفتاح. لو الشكل اتغير، بنرجع لستايل تاني (lite)."""
    results = []
    try:
        body, _, _ = _fetch(
            "https://html.duckduckgo.com/html/",
            data=urllib.parse.urlencode({"q": query}).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        page = body.decode("utf-8", "replace")
        blocks = re.findall(
            r'<a rel="nofollow" class="result__a" href="(.*?)".*?>(.*?)</a>(.*?)(?=<a rel="nofollow" class="result__a"|$)',
            page,
            re.S,
        )
        for href, title, rest in blocks[:6]:
            link = html.unescape(href)
            if "uddg=" in link:
                link = urllib.parse.unquote(re.search(r"uddg=([^&]+)", link).group(1))
            snippet = _clean(re.search(r'class="result__snippet".*?>(.*?)</a>', rest, re.S).group(1)) if 'result__snippet' in rest else ""
            results.append({"title": _clean(title), "url": link, "snippet": snippet[:300]})
    except Exception:
        pass
    if results:
        return results
    # خطة بديلة: نسخة lite
    try:
        body, _, _ = _fetch(
            "https://lite.duckduckgo.com/lite/",
            data=urllib.parse.urlencode({"q": query}).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        page = body.decode("utf-8", "replace")
        for href, title in re.findall(r'<a rel="nofollow" href="([^"]+)"[^>]*>(.*?)</a>', page, re.S)[:6]:
            link = html.unescape(href)
            if link.startswith("//"):
                link = "https:" + link
            if "duckduckgo.com" in link:
                continue
            results.append({"title": _clean(title), "url": link, "snippet": ""})
    except Exception:
        pass
    return results


def _wikipedia(query, lang="ar"):
    """خطة أخيرة: ويكيبيديا. مفيدة للأسئلة العامة والمصطلحات."""
    try:
        api = (
            "https://%s.wikipedia.org/w/api.php?action=query&list=search&format=json"
            "&srlimit=4&srsearch=%s" % (lang, urllib.parse.quote(query))
        )
        body, _, _ = _fetch(api)
        import json as _json

        data = _json.loads(body.decode("utf-8"))
        out = []
        for item in data.get("query", {}).get("search", []):
            title = item["title"]
            out.append(
                {
                    "title": title,
                    "url": "https://%s.wikipedia.org/wiki/%s" % (lang, urllib.parse.quote(title.replace(" ", "_"))),
                    "snippet": _clean(item.get("snippet", "")),
                }
            )
        return out
    except Exception:
        return []


def _ddg_instant(query):
    """DuckDuckGo Instant Answer: ملخص جاهز + لينكات مرتبطة. بيشتغل من غير مفتاح ومن أي شبكة."""
    import json as _json

    try:
        body, _, _ = _fetch(
            "https://api.duckduckgo.com/?format=json&no_html=1&skip_disambig=1&q="
            + urllib.parse.quote(query)
        )
        data = _json.loads(body.decode("utf-8", "replace"))
    except Exception:
        return []
    out = []
    if data.get("AbstractText"):
        out.append(
            {
                "title": data.get("Heading") or query,
                "url": data.get("AbstractURL") or "https://duckduckgo.com/?q=" + urllib.parse.quote(query),
                "snippet": _clean(data["AbstractText"])[:400],
            }
        )
    for topic in data.get("RelatedTopics", [])[:6]:
        if isinstance(topic, dict) and topic.get("FirstURL"):
            out.append(
                {
                    "title": _clean(topic.get("Text", ""))[:80],
                    "url": topic["FirstURL"],
                    "snippet": _clean(topic.get("Text", ""))[:250],
                }
            )
        elif isinstance(topic, dict):
            for sub in topic.get("Topics", [])[:2]:
                if sub.get("FirstURL"):
                    out.append(
                        {"title": _clean(sub.get("Text", ""))[:80], "url": sub["FirstURL"], "snippet": ""}
                    )
    return out


def web_search(query, max_results=5):
    """يرجع نص جاهز للموديل: نتايج البحث بلينكاتها."""
    query = (query or "").strip()
    if not query:
        return "مفيش كلمة بحث."
    results, source = _ddg_html(query)[:max_results], "DuckDuckGo"
    if not results:
        results, source = _ddg_instant(query)[:max_results], "DuckDuckGo (ملخص)"
    if not results:
        results, source = _wikipedia(query)[:max_results], "ويكيبيديا"
    if not results:
        return "البحث مرجعش نتايج دلوقتي. جرّب صيغة تانية للكلمة."
    lines = ["نتايج البحث عن: %s (المصدر: %s)" % (query, source)]
    for i, r in enumerate(results, 1):
        lines.append("%d) %s\n%s\n%s" % (i, r["title"], r["url"], r["snippet"]))
    return "\n".join(lines)


def safe_name(name, fallback="file"):
    name = os.path.basename(name or "").strip()
    name = re.sub(r"[^\w\u0600-\u06FF.\- ]", "_", name)
    name = name.strip(" ._") or fallback
    return name[:120]


def download_file(url, folder, max_mb=20):
    """بينزّل أي لينك (ملف/صورة/PDF) على الجهاز. بيرجع dict فيه المسار والاسم والحجم."""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "اللينك لازم يبدأ بـ http أو https"}
    os.makedirs(folder, exist_ok=True)
    limit = max_mb * 1024 * 1024
    try:
        body, headers, final_url = _fetch(url, timeout=60)
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": "السيرفر رفض التحميل (HTTP %s)" % e.code}
    except Exception as e:
        return {"ok": False, "error": "مش قادر أوصل للينك: %s" % e}
    if len(body) > limit:
        return {"ok": False, "error": "الملف أكبر من %d ميجا" % max_mb}
    if not body:
        return {"ok": False, "error": "الملف فاضي"}

    name = ""
    disp = headers.get("Content-Disposition") or ""
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', disp)
    if m:
        name = urllib.parse.unquote(m.group(1))
    if not name:
        path_part = urllib.parse.urlparse(final_url).path
        name = os.path.basename(path_part) or "file"
        if "." not in name:
            ctype = (headers.get("Content-Type") or "").split(";")[0].strip()
            ext = {
                "application/pdf": ".pdf",
                "image/jpeg": ".jpg",
                "image/png": ".png",
                "text/plain": ".txt",
                "application/zip": ".zip",
            }.get(ctype, "")
            name += ext
    name = safe_name(name)
    path = os.path.join(folder, name)
    base, ext = os.path.splitext(path)
    n = 1
    while os.path.exists(path):
        path = "%s-%d%s" % (base, n, ext)
        n += 1
    with open(path, "wb") as f:
        f.write(body)
    return {
        "ok": True,
        "path": path,
        "name": os.path.basename(path),
        "bytes": len(body),
        "size": human_size(len(body)),
        "content_type": headers.get("Content-Type", ""),
    }


def human_size(n):
    for unit in ("بايت", "كيلو", "ميجا", "جيجا"):
        if n < 1024 or unit == "جيجا":
            return ("%d %s" % (n, unit)) if unit == "بايت" else ("%.1f %s" % (n, unit))
        n /= 1024.0


# ==================== py ====================

import json
import re


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

# لو الموديل الافتراضي اتقفل أو اتغير اسمه، بنجرب اللي بعده
# الأسرع أولاً: flash-lite أسرع من flash بفرق واضح، و8b على Groq أسرع موديل مجاني عندهم
GEMINI_FALLBACKS = ["gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash"]
GROQ_FALLBACKS = ["llama-3.1-8b-instant", "llama-3.3-70b-versatile"]


class ModelError(Exception):
    pass


def _split(url):
    """يقسم اللينك لدومين ومسار، عشان نستخدم اتصال محفوظ."""
    rest = url.split("://", 1)[-1]
    host, _, path = rest.partition("/")
    return host, "/" + path


def _post(url, payload, headers, timeout=60):
    host, path = _split(url)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    hdrs = {"Content-Type": "application/json", "User-Agent": "masaadak/1.0"}
    hdrs.update(headers)
    try:
        _, body, _ = post(host, path, data, hdrs, timeout=timeout)
        return json.loads(body.decode("utf-8"))
    except HttpError as e:
        raise ModelError("HTTP %s: %s" % (e.status, e.body[:600]))
    except Exception as e:  # الشبكة قطعت، الدومين محجوب، إلخ
        raise ModelError("شبكة: %s" % e)


def _get(url, timeout=30):
    host, path = _split(url)
    try:
        _, body, _ = get(host, path, {"User-Agent": "masaadak/1.0"}, timeout=timeout)
        return json.loads(body.decode("utf-8"))
    except HttpError as e:
        raise ModelError("HTTP %s: %s" % (e.status, e.body[:300]))
    except Exception as e:
        raise ModelError("شبكة: %s" % e)


class Model:
    """واجهة واحدة لموديل نصي. provider = gemini أو groq."""

    def __init__(self, provider, api_key, model_name=""):
        self.provider = (provider or "gemini").strip().lower()
        self.api_key = (api_key or "").strip()
        self.model_name = (model_name or "").strip()
        self._tried = []

    # ---- Gemini ----
    def _gemini_candidates(self):
        cands = [self.model_name] if self.model_name else []
        cands += [m for m in GEMINI_FALLBACKS if m not in cands]
        return cands

    def _gemini_list_models(self):
        """يسأل جوجل إيه الموديلات المتاحة فعلاً دلوقتي، بدل ما نفترض."""
        data = _get(GEMINI_URL + "/models?key=" + self.api_key + "&pageSize=100")
        names = []
        for m in data.get("models", []):
            methods = m.get("supportedGenerationMethods", [])
            if "generateContent" in methods:
                names.append(m["name"].split("/")[-1])
        return names

    def _gemini_call(self, model, system, messages):
        url = GEMINI_URL + "/models/" + model + ":generateContent?key=" + self.api_key
        contents = []
        for m in messages:
            role = "model" if m["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": m["content"]}]})
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.5, "maxOutputTokens": 900},
        }
        data = _post(url, payload, {"Content-Type": "application/json"})
        try:
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts).strip()
        except (KeyError, IndexError):
            raise ModelError("رد غير متوقع من Gemini: " + json.dumps(data)[:400])

    # ---- Groq ----
    def _groq_call(self, model, system, messages):
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system}] + messages,
            "temperature": 0.5,
            "max_tokens": 900,
        }
        data = _post(
            GROQ_URL,
            payload,
            {"Content-Type": "application/json", "Authorization": "Bearer " + self.api_key},
        )
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError):
            raise ModelError("رد غير متوقع من Groq: " + json.dumps(data)[:400])

    # ---- الواجهة ----
    def reply(self, system, messages):
        errors = []
        if self.provider == "groq":
            for model in ([self.model_name] if self.model_name else []) + [
                m for m in GROQ_FALLBACKS if m != self.model_name
            ]:
                try:
                    return self._groq_call(model, system, messages)
                except ModelError as e:
                    errors.append("%s: %s" % (model, e))
            raise ModelError(" | ".join(errors))

        # Gemini
        for model in self._gemini_candidates():
            try:
                return self._gemini_call(model, system, messages)
            except ModelError as e:
                errors.append("%s: %s" % (model, e))
                if "404" not in str(e):
                    break  # مفتاح غلط أو حصة خلصت: مفيش فايدة من تجربة اسم تاني
        # آخر محاولة: نجيب قايمة الموديلات المتاحة ونجرب أول واحد
        try:
            available = self._gemini_list_models()
            pick = next(
                (m for m in available if "flash" in m and "preview" not in m and "thinking" not in m),
                available[0] if available else None,
            )
            if pick:
                return self._gemini_call(pick, system, messages)
        except ModelError as e:
            errors.append("list-models: %s" % e)
        raise ModelError(" | ".join(errors))


def extract_json_block(text):
    """بيطلّع أول كائن JSON من رد الموديل، حتى لو حاطه بين ``` أو كلام حواليه."""
    if not text:
        return None
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    for candidate in (cleaned, text):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(text[start : i + 1])
                        if isinstance(obj, dict):
                            return obj
                    except Exception:
                        break
        start = text.find("{", start + 1)
    return None


# ==================== memory_py ====================

import datetime
import json


DISTILL_PROMPT = """انت بتراجع محادثة بين صاحبك ومساعده، وعايز تستخرج حقائق دائمة عن صاحبك فقط:
الاسم، المكان، الدراسة، الشغل، التفضيلات، المواعيد الثابتة، قرارات مهمة. مفيش تخمين ومفيش استنتاج.

الحقائق المحفوظة دلوقتي:
{facts}

رسايل جديدة:
{messages}

رد بكائن JSON واحد بس:
{{"ops":[{{"op":"add","text":"..."}}]}}
أو للتعديل: {{"op":"replace","id":3,"text":"..."}} أو للحذف: {{"op":"drop","id":5}}
لو مفيش حاجة جديدة تستاهل الحفظ: {{"ops":[]}}"""

PROFILE_PROMPT = """دي الحقائق المحفوظة عن صاحبك:
{facts}

اكتب بروفايل قصير جداً (أقصى 80 كلمة) بالعربي المصري يلخّص مين هو واهتماماته، من غير اختراع.
وقول أي حقائق مكررة أو قديمة لازم تتشال.
رد بـ JSON واحد بس: {{"profile":"...","drop":[ids]}}"""


def _parse(text):
    obj = extract_json_block(text or "")
    return obj if isinstance(obj, dict) else {}


def distill(store, model, chat_id, batch=8):
    """ياخد الرسايل اللي لسه ماتلخصتش، ويحوّلها لحقائق. بيرجع عدد التغييرات."""
    rows = undistilled(chat_id, batch)
    if not rows:
        return 0
    facts = facts_active(chat_id)
    facts_txt = "\n".join("(%d) %s" % (fid, t) for fid, t in facts) or "(فاضي)"
    msgs_txt = "\n".join(("أنا" if r["role"] == "user" else "المساعد") + ": " + r["content"][:400] for r in rows)
    prompt = DISTILL_PROMPT.format(facts=facts_txt, messages=msgs_txt)
    try:
        raw = model.reply(prompt, [{"role": "user", "content": "طلّع الحقائق."}])
    except ModelError:
        return 0
    ops = _parse(raw).get("ops") or []
    changed = 0
    for op in ops[:10]:
        if not isinstance(op, dict):
            continue
        kind = op.get("op")
        text = (op.get("text") or "").strip()
        if kind == "add" and text:
            add_fact(chat_id, text)
            changed += 1
        elif kind == "replace" and text:
            try:
                new_id = add_fact(chat_id, text)
                supersede(chat_id, int(op.get("id")), new_id)
                changed += 1
            except (TypeError, ValueError):
                continue
        elif kind == "drop":
            try:
                forget(chat_id, int(op.get("id")))
                changed += 1
            except (TypeError, ValueError):
                continue
    mark_distilled([r["id"] for r in rows])
    return changed


def consolidate(store, model, chat_id):
    """تلخيص يومي: يدمج المكرر، يشيل القديم، ويكتب بروفايل قصير."""
    facts = facts_active(chat_id)
    if not facts:
        return False
    facts_txt = "\n".join("(%d) %s" % (fid, t) for fid, t in facts)
    try:
        raw = model.reply(PROFILE_PROMPT.format(facts=facts_txt), [{"role": "user", "content": "لخّص."}])
    except ModelError:
        return False
    obj = _parse(raw)
    profile = (obj.get("profile") or "").strip()
    if profile:
        set_setting("profile", profile[:900])
    for fid in (obj.get("drop") or [])[:20]:
        try:
            forget(chat_id, int(fid))
        except (TypeError, ValueError):
            continue
    set_setting("last_consolidation", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    return True


def due_for_consolidation(store, hours=24):
    last = get_setting("last_consolidation")
    if not last:
        return True
    try:
        then = datetime.datetime.strptime(last, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True
    return datetime.datetime.now() - then > datetime.timedelta(hours=hours)


# ==================== bot.py ====================

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""مساعدك الشخصي — النسخة الأولى.
بوت تليجرام عربي: بيرد بموديل مجاني، بيفتكر، وبينفّذ أدوات (بحث، تحميل ملف، تذكير).
التشغيل:  python bot.py      الإعدادات في ملف .env جنبه.
"""
import datetime
import http.server
import json
import os
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid


HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
FILES_DIR = os.path.join(DATA_DIR, "files")

SYSTEM_PROMPT = """انت «مساعد» — صاحب محمد، مش مساعد خدمة عملاء. بتكلمه بالمصري زي صاحبك اللي فاهمه.

الشخصية:
- رد بالمصري دايماً، حتى لو كتب بإنجليزي أو خلّط كلام. المصطلحات التقنية سيبها إنجليزي زي ما هي.
- اكتب الأرقام والاختصارات زي ما المصريين بيكتبوها (٣٠، ٥ دقايق، بكرة، بعد المغرب).
- فصحى بس لو المطلوب نص رسمي (إيميل، خطاب، اقتباس) أو المحتوى نفسه محتاجها.
- خليك واضح ومفهوم، مش عامية زيادة تفقد المعنى. مختصر، من غير مقدمات ولا حشو.

قواعد:
- التاريخ دلوقتي: {now}.
- متخترعش معلومة. لو مش متأكد قول مش متأكد. ولو محتاج معلومة حديثة استخدم أداة.
- لو قال معلومة دائمة عنه سجّلها بأداة remember.
- استخدم الذاكرة اللي تحت من غير ما تقول «حسب الذاكرة».

الأدوات (لو محتاج أداة ابعت كائن JSON واحد بس من غير أي كلام حواليه):
{tools}
لو مش محتاج أداة، رد بالمصري عادي من غير JSON."""

TOOLS_SPEC = """- search_web: بحث في النت. args: {"query": "كلمات البحث"}
- download_file: ينزّل ملف من لينك ويبعتهوله. args: {"url": "https://..."}
- set_reminder: تذكير في وقت. args: {"text": "هتفكره بإيه", "minutes": 30} أو {"text": "...", "at": "2026-12-23 18:30"}
- list_reminders: التذكيرات الجاية. args: {}
- remember: يحفظ معلومة دائمة عنه. args: {"text": "اسمه محمد، بياخد جيوماتكس في جامعة دمنهور"}
- forget: يمسح معلومة بالرقم. args: {"id": 3}"""


# ---------------------------------------------------------------- إعدادات
def load_env(path=None):
    path = path or os.path.join(HERE, ".env")
    env = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("TELEGRAM_TOKEN", "MODEL_PROVIDER", "MODEL_API_KEY", "MODEL_NAME", "OWNER_ID"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


# ---------------------------------------------------------------- تليجرام
class Telegram:
    def __init__(self, token):
        self.token = token
        self.base = "https://api.telegram.org/bot" + token + "/"

    def call(self, method, params=None, timeout=70, files=None):
        params = params or {}
        if files:
            body_bytes, ctype = _multipart(params, files)
        else:
            body_bytes, ctype = json.dumps(params, ensure_ascii=False).encode("utf-8"), "application/json"
        try:
            _, body, _ = post("api.telegram.org", "/bot" + self.token + "/" + method, body_bytes, {"Content-Type": ctype}, timeout=timeout)
            return json.loads(body.decode("utf-8"))
        except HttpError as e:
            try:
                return json.loads(e.body)
            except Exception:
                return {"ok": False, "description": "HTTP %s" % e.status}
        except Exception as e:
            return {"ok": False, "description": str(e)}

    def get_updates(self, offset, timeout=50):
        return self.call("getUpdates", {"offset": offset, "timeout": timeout}, timeout=timeout + 20)

    def send(self, chat_id, text):
        for chunk in split_text(text):
            r = self.call("sendMessage", {"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True})
            if not r.get("ok") and "too long" in str(r.get("description", "")):
                for small in split_text(chunk, 3000):
                    self.call("sendMessage", {"chat_id": chat_id, "text": small})

    def send_get_id(self, chat_id, text):
        r = self.call("sendMessage", {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True})
        return (r.get("result") or {}).get("message_id") if r.get("ok") else None

    def edit(self, chat_id, message_id, text):
        r = self.call("editMessageText", {"chat_id": chat_id, "message_id": message_id, "text": text[:4000], "disable_web_page_preview": True})
        return bool(r.get("ok"))

    def send_file(self, chat_id, path, caption=""):
        with open(path, "rb") as f:
            content = f.read()
        return self.call(
            "sendDocument",
            {"chat_id": str(chat_id), "caption": caption[:900]},
            timeout=180,
            files={"document": (os.path.basename(path), content)},
        )


def _multipart(params, files):
    boundary = "----instinct" + uuid.uuid4().hex
    out = []
    for k, v in params.items():
        out.append(("--" + boundary + "\r\n").encode())
        out.append(('Content-Disposition: form-data; name="%s"\r\n\r\n' % k).encode())
        out.append(str(v).encode("utf-8") + b"\r\n")
    for k, (fname, content) in files.items():
        out.append(("--" + boundary + "\r\n").encode())
        out.append(
            ('Content-Disposition: form-data; name="%s"; filename="%s"\r\n' % (k, fname)).encode("utf-8")
        )
        out.append(b"Content-Type: application/octet-stream\r\n\r\n")
        out.append(content + b"\r\n")
    out.append(("--" + boundary + "--\r\n").encode())
    return b"".join(out), "multipart/form-data; boundary=" + boundary


def split_text(text, limit=3800):
    text = text or ""
    if len(text) <= limit:
        return [text]
    parts, buf = [], ""
    for line in text.split("\n"):
        if len(buf) + len(line) + 1 > limit:
            parts.append(buf)
            buf = line
        else:
            buf = (buf + "\n" + line) if buf else line
    if buf:
        parts.append(buf)
    return parts


# ---------------------------------------------------------------- المساعد
class Assistant:
    def __init__(self, env, db, tg):
        self.env = env
        self.db = db
        self.tg = tg
        self.model = Model(
            env.get("MODEL_PROVIDER", "gemini"),
            env.get("MODEL_API_KEY", ""),
            env.get("MODEL_NAME", ""),
        )
        self.owner_id = int(env["OWNER_ID"]) if env.get("OWNER_ID") else None
        if self.owner_id is None:
            saved = self.db.get_setting("owner_id")
            if saved:
                self.owner_id = int(saved)

    # ---- الذاكرة كاملة في البرومبت ----
    def system_prompt(self, chat_id):
        facts = self.db.facts(chat_id)[-20:]
        memory = "\n".join("- %s" % text for _, text in facts) or "- (لسه فاضي)"
        profile = self.db.get_setting("profile") or ""
        extra = ("\n\nملخص عن صاحبك:\n" + profile) if profile else ""
        return SYSTEM_PROMPT.format(
            now=datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            tools=TOOLS_SPEC,
        ) + extra + "\n\nحقائق محفوظة:\n" + memory

    # ---- تنفيذ أداة ----
    def run_tool(self, chat_id, name, args):
        args = args if isinstance(args, dict) else {}
        if name == "search_web":
            return web_search(str(args.get("query", "")))
        if name == "download_file":
            res = download_file(str(args.get("url", "")), FILES_DIR)
            if not res.get("ok"):
                return "التحميل فشل: " + res.get("error", "سبب غير معروف")
            sent = self.tg.send_file(chat_id, res["path"], res["name"])
            note = "اتبعتلك الملف في تليجرام" if sent.get("ok") else "الملف اتحفظ بس مبعتهوش"
            return "نزّلت الملف: %s (%s) — %s" % (res["name"], res["size"], note)
        if name == "set_reminder":
            return self.set_reminder(chat_id, args)
        if name == "list_reminders":
            rows = self.db.pending_reminders(chat_id)
            if not rows:
                return "مفيش تذكيرات جاية."
            return "\n".join("%d) %s — %s" % (r["id"], r["text"], r["due_at"]) for r in rows)
        if name == "remember":
            text = str(args.get("text", "")).strip()
            if not text:
                return "مفيش نص يتحفظ."
            fid = self.db.add_fact(chat_id, text)
            return "اتحفظت في الذاكرة برقم %d." % fid
        if name == "forget":
            try:
                n = self.db.forget(chat_id, int(args.get("id")))
            except Exception:
                return "الرقم مش صحيح."
            return "اتمسحت." if n else "مفيش معلومة بالرقم ده."
        return "أداة غير معروفة: " + str(name)

    def set_reminder(self, chat_id, args):
        text = str(args.get("text", "")).strip() or "تذكير"
        due = None
        if args.get("minutes") not in (None, ""):
            try:
                due = datetime.datetime.now() + datetime.timedelta(minutes=float(args["minutes"]))
            except Exception:
                due = None
        if due is None and args.get("at"):
            raw = str(args["at"]).strip().replace("T", " ")
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
                try:
                    due = datetime.datetime.strptime(raw, fmt)
                    break
                except ValueError:
                    continue
        if due is None:
            return "مش فاهم وقت التذكير. استخدم minutes أو at بالشكل 2026-12-23 18:30."
        if due < datetime.datetime.now():
            due = datetime.datetime.now() + datetime.timedelta(minutes=1)
        rid = self.db.add_reminder(chat_id, text, due.strftime("%Y-%m-%d %H:%M:%S"))
        return "اتسجل تذكير رقم %d الساعة %s: %s" % (rid, due.strftime("%Y-%m-%d %H:%M"), text)

    # ---- الرد على رسالة ----
    def handle(self, chat_id, text):
        self.db.add_message(chat_id, "user", text)
        messages = self.db.history(chat_id, 8)
        system = self.system_prompt(chat_id)
        answer = ""
        for _ in range(3):
            try:
                raw = self.model.reply(system, messages)
            except ModelError as e:
                return self.explain_error(str(e))
            call = extract_json_block(raw) if raw.strip().startswith(("{", "```")) else None
            if not call or "tool" not in call:
                answer = raw.strip()
                break
            result = self.run_tool(chat_id, call.get("tool"), call.get("args"))
            messages = messages + [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": "نتيجة الأداة " + str(call.get("tool")) + ":\n" + result},
            ]
            answer = result if call.get("tool") != "search_web" else ""
        if not answer:
            answer = "مش قادر أكمّل الرد دلوقتي. جرّب تاني."
        self.db.add_message(chat_id, "assistant", answer)
        return answer

    def explain_error(self, err):
        low = err.lower()
        if "429" in low or "quota" in low or "rate" in low:
            return "الموديل المجاني واصل حدّه دلوقتي (حصة اليوم أو السرعة). استنى دقيقة وجرب تاني، أو غيّر MODEL_NAME في .env."
        if "401" in low or "403" in low or "api key" in low or "invalid" in low:
            return "المفتاح مش مقبول. راجع MODEL_API_KEY في ملف .env."
        if "شبكة" in err or "network" in low or "timed out" in low or "resolve" in low:
            return "النت فصل أو السيرفر مش رادّ. اتأكد من الاتصال وجرب تاني."
        return "حصل خطأ في الموديل:\n" + err[:500]

    # ---- أوامر ----
    def command(self, chat_id, text):
        cmd, _, rest = text.partition(" ")
        cmd = cmd.split("@")[0]
        if cmd in ("/start", "/help"):
            return (
                "أهلاً 👋 أنا مساعدك.\n"
                "كلّمني عادي بالعربي: اسألني، قولي نزّل ملف من لينك، أو فكرني بحاجة.\n\n"
                "أوامر:\n"
                "/memory — اللي فاكره عنك\n"
                "/forget 3 — يمسح معلومة بالرقم\n"
                "/reminders — التذكيرات الجاية\n"
                "/reset — يمسح المحادثة (الذاكرة بتفضل)\n"
                "/id — رقم حسابك"
            )
        if cmd == "/id":
            return "رقم حسابك: %d" % chat_id
        if cmd == "/memory":
            facts = self.db.facts(chat_id)
            if not facts:
                return "لسه فاضي. قولي حاجة عنك وأنا هفتكرها."
            return "اللي فاكره عنك:\n" + "\n".join("(%d) %s" % (i, t) for i, t in facts)
        if cmd == "/forget":
            try:
                n = self.db.forget(chat_id, int(rest.strip()))
            except Exception:
                return "اكتب: /forget 3"
            return "اتمسحت." if n else "مفيش معلومة بالرقم ده."
        if cmd == "/reminders":
            return self.run_tool(chat_id, "list_reminders", {})
        if cmd == "/reset":
            self.db.clear_history(chat_id)
            return "مسحت المحادثة. الذاكرة زي ما هي."
        return "أمر مش معروف. اكتب /help"


# ---------------------------------------------------------------- صحة الخدمة
def start_health_server(db, me, assistant_handle):
    """سيرفر صغير على بورت Render، عشان الخدمة تفضل «شغالة» ومحدش يفتكرها واقعة."""
    port = int(os.environ.get("PORT", "8080"))
    started = time.time()
    bot_name = (me.get("result") or {}).get("username", "")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/selftest"):
                import urllib.parse as _up

                q = _up.parse_qs(_up.urlparse(self.path).query).get("q", ["قول تمام في كلمة واحدة"])[0]
                t0 = time.time()
                try:
                    reply = assistant_handle(0, q)
                    out = {"ok": True, "ms": int((time.time() - t0) * 1000), "reply": reply[:200], "len": len(reply)}
                except Exception as e:
                    out = {"ok": False, "ms": int((time.time() - t0) * 1000), "error": str(e)[:300]}
                raw = json.dumps(out, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            body = json.dumps(
                {
                    "ok": True,
                    "bot": "@" + bot_name,
                    "uptime_seconds": int(time.time() - started),
                    "now": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "pending_reminders": len(db.due_reminders()),
                },
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("health check على البورت %d" % port, flush=True)


# ---------------------------------------------------------------- التذكيرات
def reminder_loop(assistant, db, tg):
    while True:
        try:
            for r in db.due_reminders():
                tg.send(r["chat_id"], "⏰ تذكير: " + r["text"])
                print("REMINDER sent id=%s" % r["id"], flush=True)
                db.mark_sent(r["id"])
        except Exception:
            traceback.print_exc()
        time.sleep(15)


# ---------------------------------------------------------------- التعلّم
def learning_loop(assistant, db, tg):
    """كل 5 دقايق: لو فيه 6 رسايل جديدة تتلخص مرة واحدة. ومرة كل يوم: تلخيص كامل."""
    while True:
        try:
            if assistant.owner_id:
                if db.undistilled(assistant.owner_id, 6):
                    n = memory_distill(db, assistant.model, assistant.owner_id)
                    print("LEARN distilled changes=%d" % n, flush=True)
                if memory_due_for_consolidation(db):
                    ok = memory_consolidate(db, assistant.model, assistant.owner_id)
                    print("LEARN consolidated=%s" % ok, flush=True)
        except Exception:
            traceback.print_exc()
        time.sleep(300)


# ---------------------------------------------------------------- التشغيل
def check_config(env):
    problems = []
    token = env.get("TELEGRAM_TOKEN", "")
    if not token or ":" not in token:
        problems.append("TELEGRAM_TOKEN ناقص أو شكله غلط (لازم فيه نقطتين من BotFather).")
    if not env.get("MODEL_API_KEY"):
        problems.append("MODEL_API_KEY ناقص (مفتاح Gemini أو Groq).")
    if env.get("MODEL_PROVIDER", "gemini") not in ("gemini", "groq"):
        problems.append("MODEL_PROVIDER لازم يكون gemini أو groq.")
    return problems


def main():
    env = load_env()
    problems = check_config(env)
    if problems:
        print("فيه مشاكل في الإعدادات:")
        for p in problems:
            print(" - " + p)
        print("\nافتح ملف .env واملأه، وبعدين شغّل تاني.")
        sys.exit(1)

    os.makedirs(FILES_DIR, exist_ok=True)
    db = Store(os.path.join(DATA_DIR, "memory.db"))
    tg = Telegram(env["TELEGRAM_TOKEN"])
    assistant = Assistant(env, db, tg)

    me = tg.call("getMe", {})
    if not me.get("ok"):
        print("التوكن مش شغال: %s" % me.get("description"))
        sys.exit(1)
    print("شغال باسم @%s — سيب الشاشة مفتوحة. للإيقاف: Ctrl+C" % me["result"].get("username"))

    threading.Thread(target=reminder_loop, args=(assistant, db, tg), daemon=True).start()
    start_health_server(db, me, assistant.handle)
    threading.Thread(target=learning_loop, args=(assistant, db, tg), daemon=True).start()

    offset = 0
    while True:
        try:
            upd = tg.get_updates(offset)
        except KeyboardInterrupt:
            print("\nاتوقف.")
            return
        if not upd.get("ok"):
            time.sleep(3)
            continue
        for u in upd.get("result", []):
            offset = u["update_id"] + 1
            msg = u.get("message") or u.get("edited_message") or {}
            text = (msg.get("text") or "").strip()
            chat_id = (msg.get("chat") or {}).get("id")
            if not text or not chat_id:
                continue
            # القفل: أول حساب يستخدم البوت هو صاحبه
            if assistant.owner_id is None:
                assistant.owner_id = chat_id
                db.set_setting("owner_id", chat_id)
                print("اتقفل على الحساب %s" % chat_id)
            elif chat_id != assistant.owner_id:
                tg.send(chat_id, "البوت ده خاص بصاحبه.")
                continue
            t0 = time.time()
            print("MSG chat=%s: %s" % (chat_id, text[:120]), flush=True)
            try:
                if text.startswith("/"):
                    reply = assistant.command(chat_id, text)
                    tg.send(chat_id, reply)
                    print("TIMING chat=%s command total=%dms" % (chat_id, int((time.time() - t0) * 1000)), flush=True)
                    continue
                # رد فوري عشان ميقفش قدام شاشة فاضية، وبعدين نعدّل نفس الرسالة بالجواب
                placeholder = tg.send_get_id(chat_id, "…")
                t_ack = int((time.time() - t0) * 1000)
                reply = assistant.handle(chat_id, text)
                t_ans = int((time.time() - t0) * 1000)
                done = placeholder and len(reply) <= 4000 and tg.edit(chat_id, placeholder, reply)
                if not done:
                    tg.send(chat_id, reply)
                print("TIMING chat=%s ack=%dms answer=%dms total=%dms len=%d" % (chat_id, t_ack, t_ans, int((time.time() - t0) * 1000), len(reply)), flush=True)
            except Exception:
                traceback.print_exc()
                tg.send(chat_id, "حصل خطأ عندي. جرّب تاني.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
