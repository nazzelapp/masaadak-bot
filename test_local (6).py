#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""اختبار محلي من غير تليجرام ومن غير مفتاح موديل: بنحط موديل وهمي ونتأكد إن
الذاكرة والأدوات والتذكيرات بتشتغل، وإنها بتفضل موجودة بعد «إعادة التشغيل».
التشغيل:  python test_local.py
"""
import datetime
import http.server
import os
import shutil
import socketserver
import tempfile
import threading

import bot
import brain
import memory_brain
import store
import tools_impl

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + (("  -> " + str(detail)) if detail and not cond else ""))


class StubTelegram:
    """بيسجّل اللي كان هيتبعت بدل ما يبعته بجد."""

    def __init__(self):
        self.sent = []
        self.files = []

    def send(self, chat_id, text):
        self.sent.append((chat_id, text))
        return {"ok": True}

    def send_file(self, chat_id, path, caption=""):
        self.files.append((chat_id, path, os.path.getsize(path)))
        return {"ok": True}


class StubModel:
    """بيرد بترتيب جاهز: أول مرة أداة، تاني مرة كلام."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def reply(self, system, messages):
        self.calls.append((system, list(messages)))
        if not self.script:
            return "خلصت."
        return self.script.pop(0)


def make_assistant(tmp, script):
    db = store.Store(os.path.join(tmp, "memory.db"))
    tg = StubTelegram()
    env = {"MODEL_PROVIDER": "gemini", "MODEL_API_KEY": "stub", "OWNER_ID": "111"}
    a = bot.Assistant(env, db, tg)
    a.model = StubModel(script)
    return a, db, tg


def test_memory_and_tool_call(tmp):
    a, db, tg = make_assistant(
        tmp,
        [
            '{"tool":"remember","args":{"text":"اسمه محمد، طالب في جامعة دمنهور"}}',
            "تمام، هفتكر إنك محمد وبتدرس في دمنهور.",
        ],
    )
    out = a.handle(111, "أنا محمد وبدرس في دمنهور")
    check("الموديل اتنادى مرتين (أداة + رد)", len(a.model.calls) == 2, len(a.model.calls))
    check("الحقيقة اتحفظت في الذاكرة", len(db.facts(111)) == 1, db.facts(111))
    check("الرد النهائي رجع للمستخدم", "هفتكر" in out, out)
    check("المحادثة اتسجلت (سؤال + جواب)", len(db.history(111)) == 2, db.history(111))
    return db


def test_restart(tmp):
    """«إعادة تشغيل»: نفتح القاعدة من جديد ونشوف الذاكرة والتذكيرات موجودة."""
    db2 = store.Store(os.path.join(tmp, "memory.db"))
    check("بعد إعادة التشغيل: الذاكرة لسه موجودة", len(db2.facts(111)) == 1, db2.facts(111))
    check("بعد إعادة التشغيل: المحادثة لسه موجودة", len(db2.history(111)) >= 4, len(db2.history(111)))
    pending = db2.pending_reminders(111)
    check("بعد إعادة التشغيل: التذكير لسه مستني", len(pending) == 1, pending)
    return db2


def test_reminder_tool(tmp):
    a, db, tg = make_assistant(
        tmp,
        ['{"tool":"set_reminder","args":{"text":"مذاكرة الجيوماتكس","minutes":90}}', "هفكرك بعد ساعة ونص."],
    )
    a.handle(111, "فكرني بعد ساعة ونص أذاكر")
    rows = db.pending_reminders(111)
    check("التذكير اتسجل بالوقت الصح", len(rows) == 1, rows)
    if rows:
        due = datetime.datetime.strptime(rows[0]["due_at"], "%Y-%m-%d %H:%M:%S")
        delta = (due - datetime.datetime.now()).total_seconds() / 60
        check("وقت التذكير ~90 دقيقة", 88 <= delta <= 92, delta)
    # تذكير مستحق دلوقتي المفروض يتبعت
    db.add_reminder(111, "تذكير فات", (datetime.datetime.now() - datetime.timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S"))
    due = db.due_reminders()
    check("التذكيرات المستحقة بتتلقط", len(due) == 1, due)
    if due:
        db.mark_sent(due[0]["id"])
        check("التذكير المستحق مبيتكررش", len(db.due_reminders()) == 0)


def test_search_live():
    res = tools_impl.web_search("Geomatics علم الجيوماتكس", max_results=3)
    ok = ("http" in res) and ("نتايج البحث" in res or "ويكيبيديا" in res)
    check("البحث بيرجع نتايج حقيقية من النت", ok, res[:200])
    if ok:
        print("      أول سطرين من نتيجة البحث الحقيقية:")
        for line in res.split("\n")[:4]:
            print("      " + line[:120])


def test_download(tmp):
    """سيرفر محلي بيوزّع ملف، والبوت بينزّله ويبعته."""
    root = os.path.join(tmp, "srv")
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "lecture.pdf"), "wb") as f:
        f.write(b"%PDF-1.4\n" + b"x" * 5000)
    handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=root, **k)
    srv = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    a, db, tg = make_assistant(tmp, ['{"tool":"download_file","args":{"url":"http://127.0.0.1:%d/lecture.pdf"}}' % port, "خد الملف."])
    a.handle(111, "نزّللي المحاضرة")
    check("الملف اتحمّل على الجهاز", len(tg.files) == 1, tg.files)
    if tg.files:
        check("حجم الملف صح", tg.files[0][2] > 5000, tg.files[0][2])
    srv.shutdown()
    bad = tools_impl.download_file("not-a-url", tmp)
    check("لينك غلط بيرجع رسالة واضحة", bad.get("ok") is False and "http" in bad.get("error", ""), bad)


def test_commands(tmp):
    a, db, tg = make_assistant(tmp, [])
    check("/memory بيرجع الحقائق", "محمد" in a.command(111, "/memory"), a.command(111, "/memory"))
    check("/forget بيمسح", "اتمسحت" in a.command(111, "/forget 1"), a.command(111, "/forget 1"))
    check("/help شغال", "أهلاً" in a.command(111, "/help"))
    long = "سطر\n" * 2000
    check("النص الطويل بيتقسم", len(bot.split_text(long)) > 1, len(bot.split_text(long)))
    check("رد الموديل بينضّف من ```", brain.extract_json_block('```json\n{"tool":"x"}\n```') == {"tool": "x"})


def test_learning(tmp):
    """التعلّم: استخراج حقائق، تصحيح حقيقة قديمة، وبروفايل يومي."""
    import json as _json

    db = store.Store(os.path.join(tmp, "memory.db"))
    db.add_message(111, "user", "أنا ساكن في شبين الكوم وبدأت جيوماتكس")
    db.add_message(111, "assistant", "تمام يا محمد")
    stub = StubModel(['{"ops":[{"op":"add","text":"ساكن في شبين الكوم"}]}'])
    n = memory_brain.distill(db, stub, 111)
    check("التلخيص حفظ حقيقة جديدة", n == 1 and len(db.facts(111)) >= 1, db.facts(111))
    check("الرسايل اتعلّمت إنها متلخصة", db.undistilled(111, 10) == [], db.undistilled(111, 10))

    # تصحيح: صاحبك قال إن المعلومة غلط
    old_id = db.facts(111)[0][0]
    stub2 = StubModel(['{"ops":[{"op":"replace","id":%d,"text":"ساكن في دمنهور"}]}' % old_id])
    db.add_message(111, "user", "لأ أنا ساكن في دمنهور مش شبين")
    memory_brain.distill(db, stub2, 111)
    active = [t for _, t in db.facts(111)]
    check("التصحيح استبدل الحقيقة بدل ما يكررها", "ساكن في دمنهور" in active and "ساكن في شبين الكوم" not in active, active)
    with db.lock:
        row = db.db.execute("SELECT status, superseded_by FROM facts WHERE id=?", (old_id,)).fetchone()
    check("القديمة اتعلّمت superseded", row["status"] == "superseded" and row["superseded_by"], dict(row))

    stub3 = StubModel(['{"profile":"محمد، طالب جيوماتكس من دمنهور.","drop":[]}'])
    ok = memory_brain.consolidate(db, stub3, 111)
    check("البروفايل اليومي اتكتب", ok and "دمنهور" in (db.get_setting("profile") or ""), db.get_setting("profile"))
    check("مش هيحاول تاني قبل 24 ساعة", memory_brain.due_for_consolidation(db) is False)

    db2 = store.Store(os.path.join(tmp, "memory.db"))
    check("البروفايل عاش بعد إعادة التشغيل", "دمنهور" in (db2.get_setting("profile") or ""))
    check("الحقائق عاشت بعد إعادة التشغيل", any("دمنهور" in t for _, t in db2.facts(111)))


def test_persona(tmp):
    """الشخصية: مصري افتراضي، وتحويل للفصحى لما المطلوب نص رسمي."""
    a, db, tg = make_assistant(tmp, ["تمام يا محمد، هقولك ببساطة.", "إلى السيد الأستاذ الدكتور، تحية طيبة وبعد،"])
    sp = a.system_prompt(111)
    check("البرومبت فيه شخصية مصرية", "بالمصري" in sp and "صاحبك" in sp, sp[:120])
    check("البرومبت فيه قاعدة التحويل للفصحى", "فصحى" in sp and "رسمي" in sp)
    casual = a.handle(111, "ايه اخبار الجيوماتكس معايا؟")
    formal = a.handle(111, "اكتبلي خطاب رسمي للدكتور")
    check("رد عادي رجع زي ما هو", "هقولك ببساطة" in casual, casual)
    check("طلب رسمي رجع بصيغة رسمية", "تحية طيبة" in formal, formal)


def main():
    tmp = tempfile.mkdtemp(prefix="assistant-test-")
    print("مجلد الاختبار:", tmp)
    try:
        test_memory_and_tool_call(tmp)
        test_reminder_tool(tmp)
        test_restart(tmp)
        test_search_live()
        test_download(tmp)
        test_commands(tmp)
        test_learning(tmp)
        test_persona(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\nنجح %d، فشل %d" % (len(PASS), len(FAIL)))
    if FAIL:
        print("فشل:", ", ".join(FAIL))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
