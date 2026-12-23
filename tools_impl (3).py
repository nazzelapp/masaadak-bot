"""أدوات البوت: بحث في النت، تنزيل ملف من لينك، وتذكيرات. كلها مجانية ومن غير مفاتيح."""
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
