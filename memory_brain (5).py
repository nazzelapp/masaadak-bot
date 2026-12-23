"""التعلّم: بيستخرج حقائق دائمة من المحادثة على دفعات، وبيعمل تلخيص يومي.

مش بيكلف توكنز زيادة على كل رسالة: بيلخّص كل 6 رسايل مرة واحدة، والبروفايل اليومي مرة كل 24 ساعة.
"""
import datetime
import json

import brain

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
    obj = brain.extract_json_block(text or "")
    return obj if isinstance(obj, dict) else {}


def distill(store, model, chat_id, batch=8):
    """ياخد الرسايل اللي لسه ماتلخصتش، ويحوّلها لحقائق. بيرجع عدد التغييرات."""
    rows = store.undistilled(chat_id, batch)
    if not rows:
        return 0
    facts = store.facts_active(chat_id)
    facts_txt = "\n".join("(%d) %s" % (fid, t) for fid, t in facts) or "(فاضي)"
    msgs_txt = "\n".join(("أنا" if r["role"] == "user" else "المساعد") + ": " + r["content"][:400] for r in rows)
    prompt = DISTILL_PROMPT.format(facts=facts_txt, messages=msgs_txt)
    try:
        raw = model.reply(prompt, [{"role": "user", "content": "طلّع الحقائق."}])
    except brain.ModelError:
        return 0
    ops = _parse(raw).get("ops") or []
    changed = 0
    for op in ops[:10]:
        if not isinstance(op, dict):
            continue
        kind = op.get("op")
        text = (op.get("text") or "").strip()
        if kind == "add" and text:
            store.add_fact(chat_id, text)
            changed += 1
        elif kind == "replace" and text:
            try:
                new_id = store.add_fact(chat_id, text)
                store.supersede(chat_id, int(op.get("id")), new_id)
                changed += 1
            except (TypeError, ValueError):
                continue
        elif kind == "drop":
            try:
                store.forget(chat_id, int(op.get("id")))
                changed += 1
            except (TypeError, ValueError):
                continue
    store.mark_distilled([r["id"] for r in rows])
    return changed


def consolidate(store, model, chat_id):
    """تلخيص يومي: يدمج المكرر، يشيل القديم، ويكتب بروفايل قصير."""
    facts = store.facts_active(chat_id)
    if not facts:
        return False
    facts_txt = "\n".join("(%d) %s" % (fid, t) for fid, t in facts)
    try:
        raw = model.reply(PROFILE_PROMPT.format(facts=facts_txt), [{"role": "user", "content": "لخّص."}])
    except brain.ModelError:
        return False
    obj = _parse(raw)
    profile = (obj.get("profile") or "").strip()
    if profile:
        store.set_setting("profile", profile[:900])
    for fid in (obj.get("drop") or [])[:20]:
        try:
            store.forget(chat_id, int(fid))
        except (TypeError, ValueError):
            continue
    store.set_setting("last_consolidation", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    return True


def due_for_consolidation(store, hours=24):
    last = store.get_setting("last_consolidation")
    if not last:
        return True
    try:
        then = datetime.datetime.strptime(last, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True
    return datetime.datetime.now() - then > datetime.timedelta(hours=hours)
