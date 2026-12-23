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

import brain
import memory_brain
import net
import store
import tools_impl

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
            _, body, _ = net.post("api.telegram.org", "/bot" + self.token + "/" + method, body_bytes, {"Content-Type": ctype}, timeout=timeout)
            return json.loads(body.decode("utf-8"))
        except net.HttpError as e:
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
        self.model = brain.Model(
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
            return tools_impl.web_search(str(args.get("query", "")))
        if name == "download_file":
            res = tools_impl.download_file(str(args.get("url", "")), FILES_DIR)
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
            except brain.ModelError as e:
                return self.explain_error(str(e))
            call = brain.extract_json_block(raw) if raw.strip().startswith(("{", "```")) else None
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
                    n = memory_brain.distill(db, assistant.model, assistant.owner_id)
                    print("LEARN distilled changes=%d" % n, flush=True)
                if memory_brain.due_for_consolidation(db):
                    ok = memory_brain.consolidate(db, assistant.model, assistant.owner_id)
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
    db = store.Store(os.path.join(DATA_DIR, "memory.db"))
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
