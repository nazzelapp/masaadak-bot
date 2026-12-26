#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ملف واحد: كل الكود في ملف واحد عشان يشتغل من أي مكان.


# الملفات بقت ملف واحد: الأسماء دي بتشاور على نفس الموديول عشان الكود القديم يشتغل زي ما هو
import sys as _sys
_self = _sys.modules[__name__]
brain = memory_brain = net = store = games = games2 = whatsapp = tools_impl = webui = media = _self


# ======================================================================
# من الملف: net.py
# ======================================================================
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

# ======================================================================
# من الملف: store.py
# ======================================================================
"""الذاكرة: SQLite محلي + نسخة على Turso عشان البيانات تعيش بعد كل تحديث."""
import datetime
import json
import os
import queue as _queue
import sqlite3
import threading
import time
import urllib.request


SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS answer_cache (
  chat_key TEXT NOT NULL,
  q TEXT NOT NULL,
  answer TEXT NOT NULL,
  ts TEXT,
  PRIMARY KEY (chat_key, q)
);
CREATE TABLE IF NOT EXISTS group_style (
  chat_id INTEGER NOT NULL,
  trait TEXT NOT NULL,
  value TEXT NOT NULL,
  updated TEXT,
  PRIMARY KEY (chat_id, trait)
);
CREATE TABLE IF NOT EXISTS knowledge (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entry TEXT NOT NULL,
  source TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  created_by INTEGER,
  created_at TEXT,
  approved_by INTEGER,
  approved_at TEXT
);
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  user_id INTEGER,
  message_id INTEGER,
  rating TEXT,
  note TEXT,
  answer TEXT,
  created_at TEXT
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
CREATE TABLE IF NOT EXISTS explicit_reminders (
    update_id INTEGER PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    due_at TEXT NOT NULL,
    claimed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_explicit_due ON explicit_reminders(claimed, due_at);
CREATE TABLE IF NOT EXISTS web_convs (
    conv_id TEXT PRIMARY KEY,
    title TEXT,
    updated TEXT
);
CREATE TABLE IF NOT EXISTS chats (
    chat_id INTEGER PRIMARY KEY,
    kind TEXT,
    last_seen TEXT,
    muted_updates INTEGER NOT NULL DEFAULT 0,
    announced TEXT
);
CREATE TABLE IF NOT EXISTS game_badges (
  chat_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  badge TEXT NOT NULL,
  earned_at TEXT,
  PRIMARY KEY (chat_id, user_id, badge)
);
CREATE TABLE IF NOT EXISTS daily_answers (
  chat_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  day TEXT NOT NULL,
  correct INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (chat_id, user_id, day)
);
CREATE TABLE IF NOT EXISTS game_scores (
  chat_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  name TEXT,
  points INTEGER NOT NULL DEFAULT 0,
  plays INTEGER NOT NULL DEFAULT 0,
  wins INTEGER NOT NULL DEFAULT 0,
  updated TEXT,
  PRIMARY KEY (chat_id, user_id)
);
CREATE TABLE IF NOT EXISTS game_settings (
  chat_id INTEGER PRIMARY KEY,
  enabled INTEGER NOT NULL DEFAULT 1,
  who TEXT NOT NULL DEFAULT 'all',
  answer_secs INTEGER NOT NULL DEFAULT 30
);
CREATE TABLE IF NOT EXISTS game_sessions (
  chat_id INTEGER PRIMARY KEY,
  game TEXT,
  state TEXT,
  updated TEXT
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS corpus (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  doc TEXT,
  page TEXT,
  chunk INTEGER,
  body TEXT
);
CREATE TABLE IF NOT EXISTS group_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  msg_id INTEGER,
  user_id INTEGER,
  name TEXT,
  text TEXT NOT NULL,
  reply_to INTEGER,
  reply_name TEXT,
  is_bot INTEGER NOT NULL DEFAULT 0,
  ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_glog_chat ON group_log(chat_id, id);
CREATE TABLE IF NOT EXISTS group_notes (
  chat_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  key TEXT NOT NULL,
  value TEXT NOT NULL,
  updated TEXT,
  PRIMARY KEY (chat_id, kind, key)
);
CREATE TABLE IF NOT EXISTS person_notes (
  chat_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  name TEXT,
  gender TEXT,
  gscore INTEGER NOT NULL DEFAULT 0,
  msgs INTEGER NOT NULL DEFAULT 0,
  topics TEXT,
  last_said TEXT,
  told TEXT,
  note TEXT,
  last_seen TEXT,
  updated TEXT,
  PRIMARY KEY (chat_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_corpus_doc ON corpus(doc, chunk);
CREATE INDEX IF NOT EXISTS idx_msg_chat ON messages(chat_id, id);
CREATE INDEX IF NOT EXISTS idx_rem_due ON reminders(sent, due_at);
"""


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")




def _cell(cell):
    t = (cell or {}).get("type")
    v = (cell or {}).get("value")
    if t == "null":
        return None
    if t == "integer":
        return int(v)
    if t == "float":
        return float(v)
    if t == "blob":
        return v
    return v


class Turso:
    """عميل صغير على HTTP API بتاع Turso — من غير أي مكتبة خارجية."""

    def __init__(self, url, token):
        self.base = (url or "").replace("libsql://", "https://").rstrip("/")
        self.token = token or ""

    def execute(self, sql, params=()):
        args = []
        for p in params or ():
            if p is None:
                args.append({"type": "null"})
            elif isinstance(p, bool):
                args.append({"type": "integer", "value": "1" if p else "0"})
            elif isinstance(p, int):
                args.append({"type": "integer", "value": str(p)})
            elif isinstance(p, float):
                args.append({"type": "float", "value": repr(p)})
            else:
                args.append({"type": "text", "value": str(p)})
        body = json.dumps(
            {"requests": [{"type": "execute", "stmt": {"sql": sql, "args": args, "want_rows": True}}]}
        ).encode("utf-8")
        req = urllib.request.Request(
            self.base + "/v2/pipeline",
            data=body,
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=25) as r:
            data = json.loads(r.read().decode("utf-8"))
        res = (data.get("results") or [{}])[0]
        if res.get("type") == "error":
            raise RuntimeError(str(res.get("error"))[:200])
        result = (res.get("response") or {}).get("result") or {}
        cols = [c.get("name") for c in (result.get("cols") or [])]
        return [{cols[i]: _cell(c) for i, c in enumerate(row)} for row in (result.get("rows") or [])]


class Mirror(threading.Thread):
    """بيبعت الكتابات على Turso في الخلفية، وبيسجّل الفشل من غير ما يوقف البوت."""

    def __init__(self, turso):
        super().__init__(daemon=True)
        self.turso = turso
        self.q = _queue.Queue(maxsize=2000)
        self.sent = 0
        self.failed = 0

    def push(self, sql, params):
        try:
            self.q.put_nowait((sql, params))
        except Exception:
            self.failed += 1

    def run(self):
        while True:
            sql, params = self.q.get()
            for _ in range(2):
                try:
                    self.turso.execute(sql, params)
                    self.sent += 1
                    break
                except Exception as e:
                    self.failed += 1
                    print("TURSO-WRITE-FAIL %s" % str(e)[:120], flush=True)
                    time.sleep(0.4)


def _is_write(sql):
    """الكتابة بس هي اللي بتتنسخ. الجداول بتتعمل على Turso في ensure_turso_schema."""
    head = (sql or "").lstrip()[:12].upper()
    return head.startswith(("INSERT", "UPDATE", "DELETE", "REPLACE"))


class MirroredConn:
    """نفس واجهة sqlite3، بس أي كتابة بتتبعت كمان لـ Turso."""

    def __init__(self, conn, mirror):
        self._conn = conn
        self._mirror = mirror

    def execute(self, sql, params=()):
        cur = self._conn.execute(sql, params)
        if self._mirror is not None and _is_write(sql):
            self._mirror.push(sql, params)
        return cur

    def executemany(self, sql, seq):
        cur = self._conn.executemany(sql, seq)
        if self._mirror is not None and _is_write(sql):
            for params in seq:
                self._mirror.push(sql, params)
        return cur

    def executescript(self, sql):
        return self._conn.executescript(sql)

    def commit(self):
        return self._conn.commit()

    def __getattr__(self, name):
        return getattr(self._conn, name)


class Store:
    """وصلة واحدة بقاعدة البيانات، محمية بقفل عشان أكتر من ثريد يستخدموها."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        url = os.environ.get("TURSO_URL") or ""
        token = os.environ.get("TURSO_TOKEN") or ""
        self.turso = Turso(url, token) if (url and token) else None
        self.mirror = Mirror(self.turso) if self.turso else None
        if self.mirror:
            self.mirror.start()
            print("STORE turso=%s" % self.turso.base.split("//")[-1], flush=True)
        raw = sqlite3.connect(path, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        self.db = MirroredConn(raw, self.mirror)
        with self.lock:
            raw.executescript(SCHEMA)
            raw.commit()
        self._migrate()
        if self.turso:
            try:
                self.ensure_turso_schema()
            except Exception as e:
                print("TURSO-SCHEMA-FAIL %s" % str(e)[:150], flush=True)
            try:
                self.restore_from_turso()
            except Exception as e:
                print("TURSO-RESTORE-FAIL %s" % str(e)[:150], flush=True)

    def ensure_turso_schema(self):
        """بينشئ الجداول على Turso أول مرة، بنفس تعريف SQLite."""
        stmts = [x.strip() for x in SCHEMA.split(";") if x.strip()]
        made = 0
        for st in stmts:
            try:
                self.turso.execute(st)
                made += 1
            except Exception as e:
                print("TURSO-DDL-FAIL %s %s" % (st.split()[5] if len(st.split()) > 5 else "?", str(e)[:90]), flush=True)
        print("TURSO-SCHEMA ok=%d/%d" % (made, len(stmts)), flush=True)

    def restore_from_turso(self):
        """لو الملف المحلي فاضي (بعد كل deploy) بنجيب اللي محفوظ على Turso."""
        tables = ["settings", "chats", "facts", "messages", "web_convs", "game_scores", "game_settings", "group_notes", "person_notes", "group_log"]
        for table in tables:
            try:
                local = self.db._conn.execute("SELECT count(*) c FROM %s" % table).fetchone()["c"]
            except Exception:
                continue
            if local:
                continue
            try:
                rows = self.turso.execute("SELECT * FROM %s" % table)
            except Exception as e:
                print("TURSO-RESTORE-TABLE-FAIL %s %s" % (table, str(e)[:100]), flush=True)
                continue
            if not rows:
                continue
            cols = [r[1] for r in self.db._conn.execute("PRAGMA table_info(%s)" % table)]
            use = [c for c in cols if c in rows[0]]
            if not use:
                continue
            sql = "INSERT OR REPLACE INTO %s (%s) VALUES (%s)" % (
                table, ",".join(use), ",".join("?" for _ in use))
            with self.lock:
                for r in rows:
                    self.db._conn.execute(sql, tuple(r.get(c) for c in use))
                self.db._conn.commit()
            print("TURSO-RESTORED %s rows=%d" % (table, len(rows)), flush=True)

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
            kcols = [r[1] for r in self.db.execute("PRAGMA table_info(facts)")]
            if "scope" not in kcols:
                self.db.execute("ALTER TABLE facts ADD COLUMN scope TEXT NOT NULL DEFAULT 'user'")
            self.db.commit()
            gcols = [r[1] for r in self.db.execute("PRAGMA table_info(game_settings)")]
            if gcols and "intensity" not in gcols:
                self.db.execute("ALTER TABLE game_settings ADD COLUMN intensity INTEGER NOT NULL DEFAULT 1")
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
    def _reminder_query(self, sql, params):
        # Cloud instances use the same durable authority, including the claim.
        if self.turso:
            return self.turso.execute(sql, params)
        with self.lock:
            cur = self.db._conn.execute(sql, params)
            rows = [dict(r) for r in cur.fetchall()]
            self.db._conn.commit()
            return rows

    def add_reminder(self, chat_id, text, due_at, update_id):
        rows = self._reminder_query(
            "INSERT INTO explicit_reminders (update_id, chat_id, text, due_at) VALUES (?,?,?,?) "
            "ON CONFLICT(update_id) DO NOTHING RETURNING update_id",
            (update_id, chat_id, text, due_at),
        )
        return rows[0]["update_id"] if rows else None

    def due_reminders(self):
        now = datetime.datetime.now()
        earliest = (now - datetime.timedelta(seconds=15)).strftime("%Y-%m-%d %H:%M:%S")
        return self._reminder_query(
            "SELECT update_id, chat_id, text, due_at FROM explicit_reminders "
            "WHERE claimed=0 AND due_at BETWEEN ? AND ? ORDER BY due_at LIMIT 20", (earliest, now_str()),
        )

    def claim_reminder(self, update_id):
        now = datetime.datetime.now()
        earliest = (now - datetime.timedelta(seconds=15)).strftime("%Y-%m-%d %H:%M:%S")
        return bool(self._reminder_query(
            "UPDATE explicit_reminders SET claimed=1 WHERE update_id=? AND claimed=0 "
            "AND due_at BETWEEN ? AND ? RETURNING update_id", (update_id, earliest, now_str()),
        ))

    def pending_reminders(self, chat_id):
        return self._reminder_query(
            "SELECT update_id AS id, text, due_at FROM explicit_reminders "
            "WHERE chat_id=? AND claimed=0 AND due_at>=? ORDER BY due_at", (chat_id, now_str()),
        )

    # ---- محادثات الويب ----
    def save_conv(self, conv_id, title):
        with self.lock:
            self.db.execute(
                "INSERT INTO web_convs (conv_id, title, updated) VALUES (?,?,?) "
                "ON CONFLICT(conv_id) DO UPDATE SET title=excluded.title, updated=excluded.updated",
                (conv_id, (title or "")[:120], now_str()),
            )
            self.db.commit()

    def list_convs(self, limit=50):
        with self.lock:
            rows = self.db.execute(
                "SELECT conv_id, title, updated FROM web_convs ORDER BY updated DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]


    def add_note(self, chat_id, text):
        """ملاحظة تشغيل في تاريخ المحادثة عشان الموديل يشوف اللي بيحصل."""
        self.add_message(chat_id, "note", text)

    def last_user(self, chat_id):
        with self.lock:
            row = self.db.execute(
                "SELECT content FROM messages WHERE chat_id=? AND role='user' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            ).fetchone()
        return row["content"] if row else None

    def delete_last_assistant(self, chat_id):
        with self.lock:
            row = self.db.execute(
                "SELECT id FROM messages WHERE chat_id=? AND role='assistant' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            ).fetchone()
            if row:
                self.db.execute("DELETE FROM messages WHERE id=?", (row["id"],))
                self.db.commit()
                return True
        return False

    # ---------- المحادثات والإعلانات ----------
    def touch_chat(self, chat_id, kind="private"):
        with self.lock:
            self.db.execute(
                "INSERT INTO chats (chat_id, kind, last_seen) VALUES (?,?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET last_seen=excluded.last_seen, kind=excluded.kind",
                (chat_id, kind, now_str()),
            )
            self.db.commit()

    def chats_for_updates(self, version):
        with self.lock:
            rows = self.db.execute(
                "SELECT chat_id FROM chats WHERE muted_updates=0 AND (announced IS NULL OR announced<>?) "
                "ORDER BY last_seen DESC LIMIT 200",
                (version,),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_announced(self, chat_id, version):
        with self.lock:
            self.db.execute("UPDATE chats SET announced=? WHERE chat_id=?", (version, chat_id))
            self.db.commit()

    def set_muted(self, chat_id, muted=1):
        with self.lock:
            self.db.execute("UPDATE chats SET muted_updates=? WHERE chat_id=?", (1 if muted else 0, chat_id))
            self.db.commit()

    # ---------- الألعاب ----------
    def g_settings(self, chat_id):
        with self.lock:
            row = self.db.execute("SELECT enabled, who, answer_secs, intensity FROM game_settings WHERE chat_id=?", (chat_id,)).fetchone()
        if not row:
            return {"enabled": 1, "who": "all", "answer_secs": 30, "intensity": 1}
        return {"enabled": row["enabled"], "who": row["who"], "answer_secs": row["answer_secs"], "intensity": row["intensity"]}

    def set_g_setting(self, chat_id, key, value):
        if key not in ("enabled", "who", "answer_secs", "intensity"):
            return False
        cur = self.g_settings(chat_id)
        cur[key] = value
        with self.lock:
            self.db.execute(
                "INSERT INTO game_settings (chat_id, enabled, who, answer_secs, intensity) VALUES (?,?,?,?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET enabled=excluded.enabled, who=excluded.who, answer_secs=excluded.answer_secs, intensity=excluded.intensity",
                (chat_id, int(cur["enabled"]), cur["who"], int(cur["answer_secs"]), int(cur.get("intensity") or 1)),
            )
            self.db.commit()
        return True

    def add_points(self, chat_id, user_id, name, pts=0, win=0):
        with self.lock:
            self.db.execute(
                "INSERT INTO game_scores (chat_id, user_id, name, points, plays, wins, updated) VALUES (?,?,?,?,1,?,?) "
                "ON CONFLICT(chat_id, user_id) DO UPDATE SET points=points+?, plays=plays+1, wins=wins+?, name=excluded.name, updated=excluded.updated",
                (chat_id, user_id, name, pts, win, now_str(), pts, win),
            )
            self.db.commit()

    def score_of(self, chat_id, user_id):
        with self.lock:
            row = self.db.execute("SELECT points, plays, wins FROM game_scores WHERE chat_id=? AND user_id=?", (chat_id, user_id)).fetchone()
        return dict(row) if row else {"points": 0, "plays": 0, "wins": 0}

    def top_scores(self, chat_id, limit=5):
        with self.lock:
            rows = self.db.execute(
                "SELECT user_id, name, points, wins FROM game_scores WHERE chat_id=? ORDER BY points DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_session(self, chat_id, game, state):
        with self.lock:
            self.db.execute(
                "INSERT INTO game_sessions (chat_id, game, state, updated) VALUES (?,?,?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET game=excluded.game, state=excluded.state, updated=excluded.updated",
                (chat_id, game, state, now_str()),
            )
            self.db.commit()

    def get_session(self, chat_id):
        with self.lock:
            row = self.db.execute("SELECT game, state FROM game_sessions WHERE chat_id=?", (chat_id,)).fetchone()
        return dict(row) if row else None

    def clear_session(self, chat_id):
        with self.lock:
            self.db.execute("DELETE FROM game_sessions WHERE chat_id=?", (chat_id,))
            self.db.commit()

    # ---------- الشارات والتحدي اليومي ----------
    def add_badge(self, chat_id, user_id, badge):
        with self.lock:
            cur = self.db.execute(
                "INSERT OR IGNORE INTO game_badges (chat_id, user_id, badge, earned_at) VALUES (?,?,?,?)",
                (chat_id, user_id, badge, now_str()),
            )
            self.db.commit()
            return bool(cur.rowcount)

    def badges_of(self, chat_id, user_id):
        with self.lock:
            rows = self.db.execute("SELECT badge FROM game_badges WHERE chat_id=? AND user_id=? ORDER BY earned_at", (chat_id, user_id)).fetchall()
        return [r["badge"] for r in rows]

    def daily_answer(self, chat_id, user_id, day, correct):
        """بيرجع True لو دي أول محاولة النهاردة، False لو جاوب قبل كده."""
        with self.lock:
            cur = self.db.execute(
                "INSERT OR IGNORE INTO daily_answers (chat_id, user_id, day, correct) VALUES (?,?,?,?)",
                (chat_id, user_id, day, 1 if correct else 0),
            )
            self.db.commit()
            return bool(cur.rowcount)

    def daily_count(self, chat_id, day):
        with self.lock:
            row = self.db.execute("SELECT count(*) c, sum(correct) s FROM daily_answers WHERE chat_id=? AND day=?", (chat_id, day)).fetchone()
        return {"players": row["c"] or 0, "correct": row["s"] or 0}

    def days_played(self, chat_id, user_id):
        with self.lock:
            row = self.db.execute("SELECT count(DISTINCT day) c FROM daily_answers WHERE chat_id=? AND user_id=?", (chat_id, user_id)).fetchone()
        return row["c"] or 0

    def weekly_top(self, chat_id, since_day, limit=5):
        """إجمالي التحدي اليومي من يوم معين (بتوقيت القاهرة) — مش من أول التاريخ."""
        with self.lock:
            rows = self.db.execute(
                "SELECT d.user_id AS user_id, coalesce(g.name, 'لاعب') AS name, sum(d.correct) s "
                "FROM daily_answers d LEFT JOIN game_scores g ON g.chat_id=d.chat_id AND g.user_id=d.user_id "
                "WHERE d.chat_id=? AND d.day>=? GROUP BY d.user_id ORDER BY s DESC LIMIT ?",
                (chat_id, since_day, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------- أسلوب الجروب (نطاق الجروب بس) ----------
    def style_set(self, chat_id, trait, value):
        with self.lock:
            self.db.execute(
                "INSERT INTO group_style (chat_id, trait, value, updated) VALUES (?,?,?,?) "
                "ON CONFLICT(chat_id, trait) DO UPDATE SET value=excluded.value, updated=excluded.updated",
                (chat_id, trait, (value or "")[:400], now_str()),
            )
            self.db.commit()

    def style_of(self, chat_id):
        with self.lock:
            rows = self.db.execute("SELECT trait, value FROM group_style WHERE chat_id=?", (chat_id,)).fetchall()
        return {r["trait"]: r["value"] for r in rows}

    # ---------- ذاكرة الجروب: الرسايل نفسها + ملاحظات + أشخاص (كل جروب لوحده) ----------
    def glog_add(self, chat_id, msg_id, user_id, name, text, reply_to=0, reply_name="", is_bot=0):
        with self.lock:
            self.db.execute(
                "INSERT INTO group_log (chat_id, msg_id, user_id, name, text, reply_to, reply_name, is_bot, ts) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (int(chat_id), int(msg_id or 0), int(user_id or 0), (name or "")[:60], (text or "")[:600],
                 int(reply_to or 0), (reply_name or "")[:60], 1 if is_bot else 0, now_str()),
            )
            self.db.commit()

    def glog_recent(self, chat_id, limit=50):
        with self.lock:
            rows = self.db.execute(
                "SELECT user_id, name, text, reply_to, reply_name, is_bot, ts FROM group_log "
                "WHERE chat_id=? ORDER BY id DESC LIMIT ?",
                (int(chat_id), int(limit)),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def glog_last_user(self, chat_id):
        with self.lock:
            row = self.db.execute(
                "SELECT user_id, name, text FROM group_log WHERE chat_id=? AND is_bot=0 ORDER BY id DESC LIMIT 1",
                (int(chat_id),),
            ).fetchone()
        return dict(row) if row else {}

    def glog_count(self, chat_id):
        with self.lock:
            row = self.db.execute("SELECT count(*) AS c FROM group_log WHERE chat_id=?", (int(chat_id),)).fetchone()
        return int(row["c"] if row else 0)

    def glog_prune(self, chat_id, keep=600, days=14):
        cutoff = (datetime.datetime.now() - datetime.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            self.db.execute("DELETE FROM group_log WHERE chat_id=? AND ts<?", (int(chat_id), cutoff))
            self.db.execute(
                "DELETE FROM group_log WHERE chat_id=? AND id NOT IN "
                "(SELECT id FROM group_log WHERE chat_id=? ORDER BY id DESC LIMIT ?)",
                (int(chat_id), int(chat_id), int(keep)),
            )
            self.db.commit()

    def glog_wipe(self, chat_id):
        with self.lock:
            cur = self.db.execute("DELETE FROM group_log WHERE chat_id=?", (int(chat_id),))
            self.db.commit()
            return cur.rowcount

    def gnote_set(self, chat_id, kind, key, value):
        with self.lock:
            self.db.execute(
                "INSERT INTO group_notes (chat_id, kind, key, value, updated) VALUES (?,?,?,?,?) "
                "ON CONFLICT(chat_id, kind, key) DO UPDATE SET value=excluded.value, updated=excluded.updated",
                (int(chat_id), (kind or "")[:40], (key or "")[:40], (value or "")[:500], now_str()),
            )
            self.db.commit()

    def gnotes(self, chat_id, kind=None):
        with self.lock:
            if kind:
                rows = self.db.execute(
                    "SELECT kind, key, value FROM group_notes WHERE chat_id=? AND kind=? ORDER BY key",
                    (int(chat_id), kind),
                ).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT kind, key, value FROM group_notes WHERE chat_id=? ORDER BY kind, key", (int(chat_id),)
                ).fetchall()
        return [dict(r) for r in rows]

    def gnotes_wipe(self, chat_id):
        with self.lock:
            cur = self.db.execute("DELETE FROM group_notes WHERE chat_id=?", (int(chat_id),))
            self.db.commit()
            return cur.rowcount

    def person_touch(self, chat_id, user_id, name):
        with self.lock:
            self.db.execute(
                "INSERT INTO person_notes (chat_id, user_id, name, msgs, last_seen, updated) VALUES (?,?,?,1,?,?) "
                "ON CONFLICT(chat_id, user_id) DO UPDATE SET msgs=msgs+1, name=excluded.name, "
                "last_seen=excluded.last_seen, updated=excluded.updated",
                (int(chat_id), int(user_id), (name or "")[:60], now_str(), now_str()),
            )
            self.db.commit()

    def person_set(self, chat_id, user_id, field, value, min_score=0):
        """field: gender / topics / last_said / note / name. الجنس مابيتكتبش إلا لو الدرجة أعلى من المسجلة."""
        if field not in ("gender", "topics", "last_said", "told", "note", "name"):
            return 0
        with self.lock:
            if field == "gender":
                self.db.execute(
                    "INSERT INTO person_notes (chat_id, user_id, gender, gscore, updated) VALUES (?,?,?,?,?) "
                    "ON CONFLICT(chat_id, user_id) DO UPDATE SET gender=excluded.gender, gscore=excluded.gscore, "
                    "updated=excluded.updated WHERE excluded.gscore >= person_notes.gscore",
                    (int(chat_id), int(user_id), (value or "")[:10], int(min_score or 0), now_str()),
                )
            else:
                self.db.execute(
                    "INSERT INTO person_notes (chat_id, user_id, %s, updated) VALUES (?,?,?,?) "
                    "ON CONFLICT(chat_id, user_id) DO UPDATE SET %s=excluded.%s, updated=excluded.updated"
                    % (field, field, field),
                    (int(chat_id), int(user_id), (value or "")[:500], now_str()),
                )
            self.db.commit()

    def person_get(self, chat_id, user_id):
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM person_notes WHERE chat_id=? AND user_id=?", (int(chat_id), int(user_id))
            ).fetchone()
        return dict(row) if row else {}

    def persons(self, chat_id, limit=20):
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM person_notes WHERE chat_id=? ORDER BY msgs DESC LIMIT ?", (int(chat_id), int(limit))
            ).fetchall()
        return [dict(r) for r in rows]

    def persons_wipe(self, chat_id):
        with self.lock:
            cur = self.db.execute("DELETE FROM person_notes WHERE chat_id=?", (int(chat_id),))
            self.db.commit()
            return cur.rowcount

    def style_wipe(self, chat_id):
        with self.lock:
            cur = self.db.execute("DELETE FROM group_style WHERE chat_id=?", (chat_id,))
            self.db.commit()
            return cur.rowcount

    # ---------- كاش الإجابات المتكررة ----------
    def cache_get(self, chat_key, q):
        with self.lock:
            row = self.db.execute("SELECT answer FROM answer_cache WHERE chat_key=? AND q=?", (chat_key, q)).fetchone()
        return row["answer"] if row else None

    def cache_put(self, chat_key, q, answer):
        if not answer or len(answer) < 2:
            return False
        with self.lock:
            self.db.execute(
                "INSERT INTO answer_cache (chat_key, q, answer, ts) VALUES (?,?,?,?) "
                "ON CONFLICT(chat_key, q) DO UPDATE SET answer=excluded.answer, ts=excluded.ts",
                (chat_key, q, answer[:2000], now_str()),
            )
            self.db.commit()
        return True

    # ---------- التعلّم: معرفة وتقييم ----------
    def add_knowledge(self, entry, source="", created_by=0, status="pending"):
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO knowledge (entry, source, status, created_by, created_at) VALUES (?,?,?,?,?)",
                (entry.strip(), (source or "").strip(), status, created_by, now_str()),
            )
            self.db.commit()
            return cur.lastrowid

    def knowledge_pending(self, limit=20):
        with self.lock:
            rows = self.db.execute(
                "SELECT id, entry, source, created_at FROM knowledge WHERE status='pending' ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def knowledge_approved(self, limit=20):
        with self.lock:
            rows = self.db.execute(
                "SELECT id, entry, source FROM knowledge WHERE status='approved' ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def approve_knowledge(self, kid, by=0, ok=True):
        with self.lock:
            self.db.execute(
                "UPDATE knowledge SET status=?, approved_by=?, approved_at=? WHERE id=?",
                ("approved" if ok else "rejected", by, now_str(), kid),
            )
            self.db.commit()
            row = self.db.execute("SELECT status FROM knowledge WHERE id=?", (kid,)).fetchone()
        return row["status"] if row else None

    def knowledge_count(self):
        with self.lock:
            row = self.db.execute(
                "SELECT sum(status='approved') a, sum(status='pending') p, count(*) t FROM knowledge"
            ).fetchone()
        return {"approved": row["a"] or 0, "pending": row["p"] or 0, "total": row["t"] or 0}

    def add_feedback(self, chat_id, user_id, message_id, rating, note="", answer=""):
        with self.lock:
            self.db.execute(
                "INSERT INTO feedback (chat_id, user_id, message_id, rating, note, answer, created_at) VALUES (?,?,?,?,?,?,?)",
                (chat_id, user_id, message_id, rating, (note or "")[:500], (answer or "")[:500], now_str()),
            )
            self.db.commit()

    def set_feedback_note(self, chat_id, user_id, note):
        with self.lock:
            row = self.db.execute(
                "SELECT id FROM feedback WHERE chat_id=? AND user_id=? ORDER BY id DESC LIMIT 1", (chat_id, user_id)
            ).fetchone()
            if not row:
                return False
            self.db.execute("UPDATE feedback SET note=? WHERE id=?", ((note or "")[:500], row["id"]))
            self.db.commit()
        return True

    def feedback_stats(self, since_day=None):
        q = "SELECT rating, count(*) c FROM feedback"
        args = ()
        if since_day:
            q += " WHERE created_at >= ?"
            args = (since_day,)
        q += " GROUP BY rating"
        with self.lock:
            rows = self.db.execute(q, args).fetchall()
        out = {"up": 0, "down": 0, "total": 0}
        for r in rows:
            out[r["rating"]] = r["c"]
            out["total"] += r["c"]
        return out

    def feedback_notes(self, limit=10):
        with self.lock:
            rows = self.db.execute(
                "SELECT chat_id, rating, note, created_at FROM feedback WHERE note != '' ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def stats(self):
        """أرقام حقيقية من القاعدة للوحة المسؤول."""
        out = {}
        with self.lock:
            for table in ("messages", "facts", "reminders", "chats", "web_convs"):
                try:
                    out[table] = self.db.execute("SELECT count(*) c FROM %s" % table).fetchone()["c"]
                except Exception:
                    out[table] = -1
        out["turso"] = bool(getattr(self, "turso", None))
        out["turso_sent"] = getattr(getattr(self, "mirror", None), "sent", 0)
        out["turso_failed"] = getattr(getattr(self, "mirror", None), "failed", 0)
        return out

    def get_setting(self, key, default=None):
        with self.lock:
            row = self.db.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            ).fetchone()
        return row["value"] if row else default

    # ---------- كوربس المصدر الدراسي (وضع حل الأسئلة الجامعية)
    def corpus_clear(self, doc=None):
        if self.turso is None:
            return 0
        if doc:
            self.turso.execute("DELETE FROM corpus WHERE doc = ?", (doc,))
        else:
            self.turso.execute("DELETE FROM corpus")
        return 1

    def corpus_add(self, doc, page, chunk, body):
        if self.turso is None:
            return False
        self.turso.execute(
            "INSERT INTO corpus (doc, page, chunk, body) VALUES (?, ?, ?, ?)",
            (doc, str(page or ""), int(chunk or 0), body or ""),
        )
        return True

    def corpus_add_many(self, doc, items):
        """إدخال دفعة صفحات في طلب واحد — أسرع بكتير من صف صف."""
        if self.turso is None or not items:
            return 0
        made = 0
        batch = []
        for it in items:
            batch.append((doc, str(it.get("page") or ""), int(it.get("chunk") or 0), it.get("body") or ""))
            if len(batch) >= 100:
                made += self._corpus_flush(batch)
                batch = []
        if batch:
            made += self._corpus_flush(batch)
        return made

    def _corpus_flush(self, batch):
        ph = ",".join(["(?, ?, ?, ?)"] * len(batch))
        params = []
        for row in batch:
            params.extend(row)
        self.turso.execute("INSERT INTO corpus (doc, page, chunk, body) VALUES " + ph, tuple(params))
        return len(batch)

    def corpus_all(self):
        if self.turso is None:
            return []
        rows = self.turso.execute("SELECT doc, page, chunk, body FROM corpus ORDER BY doc, chunk")
        return [{"doc": r.get("doc") or "", "page": r.get("page") or "", "chunk": r.get("chunk") or 0,
                 "body": r.get("body") or ""} for r in rows]

    def corpus_count(self):
        if self.turso is None:
            return 0
        rows = self.turso.execute("SELECT count(*) AS n FROM corpus")
        return int((rows[0] or {}).get("n") or 0) if rows else 0

    def set_setting(self, key, value):
        with self.lock:
            self.db.execute(
                "INSERT INTO settings (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
            self.db.commit()

# ======================================================================
# من الملف: games.py
# ======================================================================
"""الألعاب: المحتوى والمنطق. الحالة بتتخزن في store، والبوت بيتكلم مع اللاعبين."""
import random

# ---------------- خمن الكلمة ----------------
# (الكلمة، تلميح)
WORDS = [
    ("القاهرة", "عاصمة مصر وفيها برج القاهرة"),
    ("الإسكندرية", "مدينة على البحر المتوسط وفيها مكتبة كبيرة"),
    ("الأهرامات", "أحد عجائب الدنيا القديمة"),
    ("النيل", "أطول نهر في العالم"),
    ("الصحراء", "رمال واسعة وقليلة المطر"),
    ("المدرسة", "مكان بيتعلم فيه الطلبة"),
    ("المستشفى", "مكان بيعالج المرضى"),
    ("المطار", "مكان الطيارات بتهبط وتقوم منه"),
    ("القطر", "بيمشي على قضبان حديد"),
    ("المطبخ", "مكان الطبخ في البيت"),
    ("الشمس", "نجم بيطلع في النهار"),
    ("القمر", "بيبان في السما بالليل"),
    ("المطر", "مياه بتنزل من السحاب"),
    ("الثلج", "مياه متجمدة وبيضة"),
    ("الجبل", "مرتفع عالي عن الأرض"),
    ("البحر", "مسطح مياه مالح"),
    ("الكتاب", "أوراق مربوطة بنقراها"),
    ("القلم", "بنكتب بيه"),
    ("التليفون", "بنكلم بيه اللي بعيد"),
    ("الساعة", "بتقولك الوقت"),
    ("المفتاح", "بيفتح الباب"),
    ("الشباك", "بنشوف منه بره البيت"),
    ("المغرب", "وقت غروب الشمس"),
    ("الشتا", "فصل البرد والمطر"),
    ("الصيف", "فصل الحر"),
    ("الطبيب", "بيعاين ويوصف الدوا"),
    ("المهندس", "بيرسم ويبني المشاريع"),
    ("الفلاح", "بيزرع الأرض"),
    ("الصياد", "بيرمي الشبكة في البحر"),
    ("النجار", "بيشتغل في الخشب"),
    ("القهوة", "مشروب أسود ساخن"),
    ("الشاي", "مشروب ساخن بلون بني فاتح"),
    ("العسل", "حلو وبيعمله النحل"),
    ("الليمون", "حامض وبيتحط في الشاي"),
    ("البطيخ", "فاكهة صيفية حمرا من جوه"),
    ("العنب", "فاكهة بتتعمل منها زبيب"),
    ("الفراولة", "فاكهة حمرا صغيرة بنقط"),
    ("المسجد", "مكان الصلاة"),
    ("الحديقة", "مكان فيه زرع وأشجار"),
    ("الفيل", "أكبر حيوان بري وله خرطوم"),
    ("الأسد", "ملك الغابة"),
    ("القطة", "بتموء ومشهورة بالنضافة"),
    ("النحلة", "بتعمل العسل"),
    ("الفراشة", "حشرة ملونة بتحط على الورد"),
    ("الحصان", "بيجري بسرعة وبيتركب"),
]

# ---------------- صح أم غلط ----------------
# (عبارة، الإجابة الصحيحة True/False، توضيح)
TRUE_FALSE = [
    ("القاهرة هي عاصمة مصر", True, "أيوه، القاهرة هي العاصمة"),
    ("النيل أطول نهر في العالم", True, "النيل بيتنافس على اللقب مع الأمازون"),
    ("الماء بيغلي عند 50 درجة مئوية", False, "الماء بيغلي عند 100 درجة"),
    ("الشمس بتطلع من الغرب", False, "بتطلع من الشرق وتغرب في الغرب"),
    ("مصر فيها أهرامات أكتر من السودان", False, "السودان فيها أهرامات أكتر بكتير"),
    ("القمر ليه ضوء من نفسه", False, "نور القمر انعكاس لضوء الشمس"),
    ("المحيط الأطلسي أكبر من البحر المتوسط", True, "المتوسط جزء صغير مقارنة بيه"),
    ("الأسد بيعيش في القطب الشمالي", False, "الدب القطبي هو اللي بيعيش هناك"),
    ("الفيل بيبيض", False, "الفيل بيرضع زي الثدييات"),
    ("الليمون فيه فيتامين سي", True, "ومعروف بيه"),
    ("الأرض مسطحة", False, "الأرض كروية"),
    ("الشهر الهجري أطول من الميلادي", False, "الهجري أقصر (29-30 يوم)"),
    ("المريخ معروف بالكوكب الأحمر", True, "بسبب لونه الصدئ"),
    ("الإسكندرية على البحر الأحمر", False, "على البحر المتوسط"),
    ("الجمل بيقدر يعيش أيام من غير مية", True, "بيخزن في جسمه ويتحمل"),
    ("البنك بيحفظ الفلوس", True, "من وظائفه الأساسية"),
    ("الدوا بيتاخد من غير وصفة في كل الحالات", False, "فيه أدوية لازم وصفة"),
    ("الرياضة بتقوي العضلات", True, "ومفيدة للقلب كمان"),
    ("الثلج بيدوب عند 10 درجات", False, "بيدوب عند صفر مئوية"),
    ("القرآن فيه 114 سورة", True, "ده العدد المعروف"),
    ("الصلاة فيها 5 فروض في اليوم", True, "الفجر والظهر والعصر والمغرب والعشاء"),
    ("الكمبيوتر بيفهم المشاعر زي الإنسان", False, "بيفهم أنماط، مش مشاعر"),
    ("الشاي فيه كافيين", True, "أقل من القهوة لكن فيه"),
    ("البطريق بيطير", False, "بيسبح، مش بيطير"),
    ("المغرب وقت غروب الشمس", True, "سمي كده لأنها وقت الغروب"),
    ("مصر فيها 30 محافظة", False, "27 محافظة"),
    ("الجاذبية بتخلي الحاجات تقع لتحت", True, "ودي فكرتها"),
    ("الخريطة بتبين الأماكن على سطح الأرض", True, "بمقياس معين"),
    ("الحوت سمكة", False, "الحوت ثديي بيرضع"),
    ("الورد محتاج ضوء عشان ينمو", True, "النبات بيتغذى بالضوء"),
]

# ---------------- ألغاز ----------------
# (اللغز، الإجابة، اختيارات تانية)
RIDDLES = [
    ("حاجة لما بتحطها في ماية بتدوب، ولما تحطها في الشمس بتنشف؟", "الملح", ["السكر", "الرمل"]),
    ("عنده سنين كتير وشعره أبيض، ومش عجوز؟", "البصل", ["الجبل", "القمر"]),
    ("بيمشي من غير رجلين وبيتكلم من غير لسان؟", "الساعة", ["الريح", "القلم"]),
    ("كل ما تاخد منه بيكبر، إيه هو؟", "الحفرة", ["الجبل", "البحر"]),
    ("بيشرب بس مش بياكل، وبيتكلم بس مش بيسمع؟", "التليفون", ["التلفزيون", "الراديو"]),
    ("بيبان في السما بالليل ومش دايمًا بيكمل؟", "القمر", ["الشمس", "النجم"]),
    ("له أوراق ومش شجرة، وله كلام ومش إنسان؟", "الكتاب", ["الجريدة", "الخريطة"]),
    ("بيغسل وشه في الماية وبيسيبها نضيفة؟", "القلم", ["الصابون", "الفرشة"]),
    ("بيت فيه ناس كتير ومفيش باب؟", "الصف", ["الخيمة", "العش"]),
    ("بنيته طول اليوم وبعدين بيتهد في لحظة؟", "الطريق", ["الجسر", "السور"]),
    ("بيقطع الأرض ومش بيمشي عليها؟", "الطريق", ["السكة", "النهر"]),
    ("بنت في السما وبتموت في الماية؟", "النجمة", ["الشمس", "السحابة"]),
    ("عنده بيتين في نفس الوقت وبيحرسهم؟", "الجمل", ["النملة", "النحلة"]),
    ("بيموت لو شرب ماية، وبيعيش لو مكنش بيشرب؟", "الملح", ["الحديد", "الخشب"]),
    ("بيتغذى على الغير وبيزيد، ومش بيتشبع؟", "الحريق", ["النبات", "الطفل"]),
    ("طويل زي النخلة وخفيف زي الريشة؟", "الدخان", ["القماش", "الورق"]),
    ("بيحب يقعد على راسك بالليل ومش بيكبر؟", "الوسادة", ["الطاقية", "الشعر"]),
    ("بيبان في المراية بس مش بتقدر تلمسه؟", "الخيال", ["الصوت", "الظل"]),
    ("مكتوب ومش بيتقرا، وصوته مسموع ومش بيتكلم؟", "الخبر", ["الكتاب", "الحلم"]),
    ("بيعدي على الكل، وبيرجع تاني بس مش بنفس الشكل؟", "الوقت", ["الريح", "النهار"]),
]

GAMES = {
    "word": {"name": "خمن الكلمة", "emoji": "🧩"},
    "tf": {"name": "صح أم غلط", "emoji": "✅"},
    "riddle": {"name": "ألغاز", "emoji": "🕯️"},
}

LEVELS = [0, 30, 80, 150, 250, 400, 600, 900, 1300, 1800]


def level_of(points):
    lvl = 1
    for i, need in enumerate(LEVELS):
        if points >= need:
            lvl = i + 1
    return lvl


def next_level_points(points):
    for need in LEVELS:
        if points < need:
            return need
    return LEVELS[-1]


def make_round(game, used=None):
    """بنتختار سؤال مش متكرر في الشات. بيرجع dict جاهز للعرض."""
    used = set(used or [])
    if game == "word":
        pool = [i for i in range(len(WORDS)) if "w%d" % i not in used] or list(range(len(WORDS)))
        idx = random.choice(pool)
        answer = WORDS[idx][0]
        choices = [answer]
        others = [w for w, _ in WORDS if w != answer]
        choices += random.sample(others, 3)
        random.shuffle(choices)
        return {
            "kind": "word",
            "key": "w%d" % idx,
            "prompt": "🧩 خمن الكلمة من التلميح:\n«%s»" % WORDS[idx][1],
            "answer": answer,
            "choices": choices,
        }
    if game == "tf":
        pool = [i for i in range(len(TRUE_FALSE)) if "t%d" % i not in used] or list(range(len(TRUE_FALSE)))
        idx = random.choice(pool)
        text, truth, why = TRUE_FALSE[idx]
        return {
            "kind": "tf",
            "key": "t%d" % idx,
            "prompt": "✅ صح أم غلط؟\n«%s»" % text,
            "answer": "صح" if truth else "غلط",
            "choices": ["صح", "غلط"],
            "why": why,
        }
    pool = [i for i in range(len(RIDDLES)) if "r%d" % i not in used] or list(range(len(RIDDLES)))
    idx = random.choice(pool)
    riddle, answer, others = RIDDLES[idx]
    choices = [answer] + list(others)
    pool_ans = [a for _, a, _ in RIDDLES if a != answer and a not in choices]
    random.shuffle(pool_ans)
    while len(choices) < 4 and pool_ans:
        choices.append(pool_ans.pop())
    random.shuffle(choices)
    return {
        "kind": "riddle",
        "key": "r%d" % idx,
        "prompt": "🕯️ لغز:\n%s" % riddle,
        "answer": answer,
        "choices": choices,
    }


def is_correct(rnd, choice):
    return (choice or "").strip() == (rnd.get("answer") or "").strip()


def points_for(correct, first, seconds_left):
    if not correct:
        return 0
    base = 10 if first else 6
    return base + min(5, max(0, seconds_left // 5))


def content_counts():
    return {"words": len(WORDS), "true_false": len(TRUE_FALSE), "riddles": len(RIDDLES)}

# ======================================================================
# من الملف: games2.py
# ======================================================================
"""الموجة التانية من الألعاب: صراحة وجرأة، غموض، تحدي يومي، وشارات. المحتوى والمنطق هنا."""

# ---------------- صراحة وجرأة ----------------
# (مستوى، نص الكارت). 1 = نضيف (الافتراضي)، 2 = جسور شوية، 3 = جسور أكتر — كله مناسب لسن 18+ ومفيش أي حاجة جنسية.
SPICY_CARDS = [
    (1, "احكي حاجة عن نفسك محدش في الجروب يعرفها."),
    (1, "إيه أكتر حاجة بتخاف منها؟ وليه؟"),
    (1, "لو تقدر تغيّر حاجة واحدة في يومك، هتغيّر إيه؟"),
    (1, "آخر مرة ضحكت من قلبك كانت امتى، وليه؟"),
    (1, "مين أكتر شخص في الجروب بتحب تكلمه؟"),
    (1, "إيه الحاجة اللي بتعمّلها ومحدش عارف إنك بتعملها؟"),
    (1, "قول حاجة حلوة في الشخص اللي على شمالك في الجروب."),
    (1, "إيه أكبر غلطة اتعلمت منها؟"),
    (2, "لو عندك يوم كامل من غير أي مسؤوليات، هتعمله إيه؟"),
    (2, "إيه الحاجة اللي بتتمنى تقولها لحد ومش قادر؟"),
    (2, "احكي عن موقف محرج حصلك وانت صغير."),
    (2, "إيه أكتر حاجة بتخليك تثق في حد؟"),
    (2, "لو تعرف رأي الناس فيك بصراحة، هتسمعه؟"),
    (2, "إيه الحاجة اللي بتخليك تحس إنك فخور بنفسك؟"),
    (2, "مين الشخص اللي لو اتصل بيك الساعة 3 الفجر هترد عليه؟"),
    (2, "إيه أحلامك في الخمس سنين الجايين؟"),
    (3, "قول رأيك بصراحة في حاجة في الجروب من غير ما تجرح حد."),
    (3, "إيه الحاجة اللي كنت بتخبيها وانت صغير وخفت تقولها؟"),
    (3, "لو تعرف إنك مش هتشوف حد في الجروب تاني، هتقول له إيه؟"),
    (3, "إيه أكتر قرار ندمت عليه؟"),
    (3, "إيه اللي بيخليك تزعل بسرعة؟"),
    (3, "قول حاجة واحدة بتتمنى تتغير في نفسك."),
    (3, "إيه أكبر خوف عندك من المستقبل؟"),
    (3, "لو تقدر تسامح حد على حاجة عملها فيك، مين هيكون؟"),
]

# ---------------- لعبة غموض ----------------
MYSTERY_CASES = [
    {
        "key": "m0",
        "title": "سر المكتب المقفول",
        "setup": "في شركة صغيرة، مكتب المدير اتلاقى مقفول من جوه الصبح، والمفتاح مش موجود، ودرج الفلوس اتفتح.",
        "clues": [
            "الباب كان مقفول بالمفتاح من بره، ومفيش كسر.",
            "كاميرا الأمن اتقفلت 10 دقايق بالليل، والسويتش اتضغط بإيد.",
            "المنظف بيقول إنه لقى المفتاح في سلة المهملات جنب المكتب.",
            "على الأرض لقوا طين ناشف، والجو كان ناشف اليوم كله.",
        ],
        "suspects": ["المدير", "السكرتيرة", "المنظف", "المحاسب"],
        "culprit": "المنظف",
        "explain": "هو الوحيد اللي كان بيدخل المكتب بعد الدوام، والمفتاح في سلة مهملاته، والطين ناشف عليه من بره — وهو اللي قفل الكاميرا.",
    },
    {
        "key": "m1",
        "title": "القهوة المسمومة",
        "setup": "في مكتب صغير، واحد من الفريق تعب بعد ما شرب قهوته، والكوباية كانت على مكتبه هو بس.",
        "clues": [
            "الكوباية كانت مليانة لآخرها، يعني اللي شرب شرب شفطة واحدة بس.",
            "السكر كان مكبوب جنب الكوباية، مش جواها.",
            "زميله اللي عمل القهوة بيقول إنه عملها له هو كمان ومفيش حاجة حصلت.",
            "التقرير الطبي قال إن اللي تعب عنده حساسية قوية من حاجة في القهوة، مش سم.",
        ],
        "suspects": ["زميله", "المدير", "عامل الكافيتيريا", "هو نفسه"],
        "culprit": "عامل الكافيتيريا",
        "explain": "الحساسية كانت السبب، واللي حطّ المكوّن هو اللي بيعمل القهوة — والسكر المكبوب بيقول إن حد حط حاجة في الكوباية بعد ما اتعملت.",
    },
    {
        "key": "m2",
        "title": "الرسالة المفقودة",
        "setup": "مطبعة صغيرة: ملف تصميم مهم اختفى قبل التسليم، والفلاشة اللي كان عليها اتمسحت.",
        "clues": [
            "آخر واحد فتح الملف كان المصمم، الساعة 5 مساءً.",
            "لوج الجهاز بيقول إن الملف اتحذف الساعة 11 بالليل.",
            "المصمم كان مسافر من 7 بالليل، وتليفونه كان مقفول.",
            "الشبكة انقطعت ساعة 11، بس النسخة الاحتياطية اشتغلت من جهاز تاني في المكتب.",
        ],
        "suspects": ["المصمم", "المدير", "الشريك", "المتدرب"],
        "culprit": "المدير",
        "explain": "الحذف حصل بعد ما المصمم سافر، ومن جهاز جوه المكتب، والمدير هو اللي عنده صلاحية النسخة الاحتياطية.",
    },
    {
        "key": "m3",
        "title": "ليلة العيد",
        "setup": "في عمارة، جرس الإنذار ضرب الفجر ومحدش طلع، وبعدها لقوا شباك الدور التالت مفتوح.",
        "clues": [
            "الإنذار ضرب لمدة دقيقة وبعدين وقف لوحده.",
            "الشباك المفتوح بتاع شقة فاضية من شهرين.",
            "بواب العمارة بيقول إنه شاف قطة على السلم.",
            "كاميرا الشارع مبيّنتش أي حد داخل أو خارج العمارة في الوقت ده.",
        ],
        "suspects": ["البواب", "جار الدور التاني", "صاحب الشقة الفاضية", "حد من بره"],
        "culprit": "جار الدور التاني",
        "explain": "محدش دخل العمارة، والشباك بتاع شقة فاضية، والجار هو اللي عنده مفتاح احتياطي وطلع يفتح الشباك لما القطة دخلت.",
    },
    {
        "key": "m4",
        "title": "الوصفة الضايعة",
        "setup": "مطعم صغير: الوصفة السرية اختفت من الخزنة قبل الافتتاح بيوم، والخزنة مفتوحة بكود.",
        "clues": [
            "الخزنة اتفتحت بكود، مفيش كسر.",
            "الكود بيتغير كل شهر، وآخر تغيير كان أول الشهر.",
            "الشيف طلب أجازة يوم الحادثة، وسافر الصبح.",
            "فيه ورقة في الخزنة فيها الوصفة مكتوبة بإيد حد تاني.",
        ],
        "suspects": ["الشيف", "صاحب المطعم", "الكاشير", "عامل المطبخ"],
        "culprit": "صاحب المطعم",
        "explain": "الكود عنده هو، والورقة الجديدة بإيد حد تاني، والشيف كان مسافر — عشان كده الفاعل مش محتاج يكون في المكان.",
    },
]

# ---------------- تحدي يومي ----------------
DAILY_QUESTIONS = [
    {"q": "كم عدد سور القرآن الكريم؟", "choices": ["114", "112", "120", "99"], "answer": "114", "why": "القرآن 114 سورة"},
    {"q": "أطول نهر في العالم؟", "choices": ["النيل", "الأمازون", "المسيسيبي", "اليانجتسي"], "answer": "النيل", "why": "النيل بيتنافس مع الأمازون على اللقب"},
    {"q": "كوكب معروف بالكوكب الأحمر؟", "choices": ["المريخ", "الزهرة", "المشتري", "عطارد"], "answer": "المريخ", "why": "لونه صدئ"},
    {"q": "عدد محافظات مصر؟", "choices": ["27", "30", "24", "22"], "answer": "27", "why": "27 محافظة"},
    {"q": "أكبر حيوان على الأرض؟", "choices": ["الحوت الأزرق", "الفيل", "الزرافة", "القرش"], "answer": "الحوت الأزرق", "why": "بيوصل 30 متر"},
    {"q": "أطول سورة في القرآن؟", "choices": ["البقرة", "آل عمران", "النساء", "الأعراف"], "answer": "البقرة", "why": "286 آية"},
    {"q": "في أي قارة تقع مصر؟", "choices": ["أفريقيا", "آسيا", "أوروبا", "أستراليا"], "answer": "أفريقيا", "why": "شمال أفريقيا"},
    {"q": "كم عدد أيام السنة الميلادية؟", "choices": ["365", "360", "354", "370"], "answer": "365", "why": "366 في السنة الكبيسة"},
    {"q": "أسرع حيوان بري؟", "choices": ["الفهد", "الحصان", "الأسد", "الغزال"], "answer": "الفهد", "why": "بيوصل 100 كم/س"},
    {"q": "أكبر محيط في العالم؟", "choices": ["الهادي", "الأطلسي", "الهندي", "المتجمد"], "answer": "الهادي", "why": "بيغطي ثلث الأرض"},
    {"q": "من مكتشف الجاذبية؟", "choices": ["نيوتن", "أينشتاين", "جاليليو", "أرخميدس"], "answer": "نيوتن", "why": "قصة التفاحة"},
    {"q": "ما هو أطول جبل في العالم؟", "choices": ["إيفرست", "كليمنجارو", "مونت بلان", "كي 2"], "answer": "إيفرست", "why": "8,848 متر"},
    {"q": "كم عدد لاعبي فريق كرة القدم في الملعب؟", "choices": ["11", "10", "12", "9"], "answer": "11", "why": "11 لكل فريق"},
    {"q": "أول شهر في السنة الهجرية؟", "choices": ["محرم", "رمضان", "شعبان", "صفر"], "answer": "محرم", "why": "أول السنة الهجرية"},
]

# ---------------- شارات ----------------
BADGES = {
    "first_win": ("🥇", "أول فوز"),
    "five_wins": ("🏅", "خمس انتصارات"),
    "perfect": ("💎", "جولة كاملة"),
    "streak": ("🔥", "سبعة أيام"),
}


def spicy_deck(intensity):
    lvl = max(1, min(3, int(intensity or 1)))
    cards = [c for l in range(1, lvl + 1) for (lv, c) in SPICY_CARDS if lv == l]
    return cards or [c for (lv, c) in SPICY_CARDS if lv == 1]


def mystery_case(used=None):
    used = set(used or [])
    pool = [c for c in MYSTERY_CASES if c["key"] not in used] or list(MYSTERY_CASES)
    import random
    return random.choice(pool)


def daily_question(day_index):
    return DAILY_QUESTIONS[day_index % len(DAILY_QUESTIONS)]


def badges_for(points=0, wins=0, plays=0, perfect=False, days_played=0):
    got = []
    if wins >= 1:
        got.append("first_win")
    if wins >= 5:
        got.append("five_wins")
    if perfect:
        got.append("perfect")
    if days_played >= 7:
        got.append("streak")
    return got


def badge_label(key):
    emo, name = BADGES.get(key, ("🎖️", key))
    return "%s %s" % (emo, name)


def content_counts():
    return {"cards": len(SPICY_CARDS), "cases": len(MYSTERY_CASES), "daily": len(DAILY_QUESTIONS)}

# ======================================================================
# من الملف: whatsapp.py
# ======================================================================
"""قناة واتساب الرسمية (Cloud API): استقبال الويبهوك وإرسال نص/صوت/صورة. من غير أي مكتبة غير رسمية."""
import json
import os


GRAPH = "graph.facebook.com"
API_VER = "v21.0"


def _cfg():
    return {
        "token": (os.environ.get("WA_TOKEN") or "").strip(),
        "phone_id": (os.environ.get("WA_PHONE_ID") or "").strip(),
        "verify": (os.environ.get("WA_VERIFY_TOKEN") or "").strip(),
        "enabled": bool((os.environ.get("WA_TOKEN") or "").strip() and (os.environ.get("WA_PHONE_ID") or "").strip()),
    }


def enabled():
    return _cfg()["enabled"]


def verify_token():
    return _cfg()["verify"]


def _post(path, payload):
    c = _cfg()
    if not c["enabled"]:
        return {"ok": False, "error": "whatsapp not configured"}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Authorization": "Bearer " + c["token"], "Content-Type": "application/json"}
    try:
        status, raw, _ = net.post(GRAPH, path, body, headers, timeout=45)
        data = json.loads(raw.decode("utf-8") or "{}")
        return {"ok": 200 <= status < 300, "status": status, "data": data}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}


def send_text(to, text):
    c = _cfg()
    return _post("/%s/%s/messages" % (API_VER, c["phone_id"]), {
        "messaging_product": "whatsapp", "to": to, "type": "text",
        "text": {"preview_url": True, "body": (text or "")[:4000]},
    })


def send_media(to, kind, link, caption=""):
    """kind: image | audio | document | video — بيرسل لينك مباشر (Media API بيقبل URLs)."""
    c = _cfg()
    obj = {"link": link}
    if caption and kind != "audio":
        obj["caption"] = caption[:900]
    return _post("/%s/%s/messages" % (API_VER, c["phone_id"]), {
        "messaging_product": "whatsapp", "to": to, "type": kind, kind: obj,
    })


def mark_read(message_id):
    c = _cfg()
    return _post("/%s/%s/messages" % (API_VER, c["phone_id"]), {
        "messaging_product": "whatsapp", "status": "read", "message_id": message_id,
    })


def parse_webhook(payload):
    """بيطلع الرسايل النصية/الصوتية من بايلود الويبهوك. بيرجع list of dicts."""
    out = []
    try:
        for entry in (payload or {}).get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                for m in value.get("messages") or []:
                    kind = m.get("type")
                    item = {"from": m.get("from"), "id": m.get("id"), "type": kind, "ts": m.get("timestamp")}
                    if kind == "text":
                        item["text"] = ((m.get("text") or {}).get("body") or "").strip()
                    elif kind in ("audio", "voice"):
                        item["media_id"] = (m.get(kind) or {}).get("id")
                        item["text"] = ""
                    elif kind == "image":
                        item["media_id"] = (m.get("image") or {}).get("id")
                        item["caption"] = (m.get("image") or {}).get("caption") or ""
                        item["text"] = item["caption"]
                    else:
                        item["text"] = ""
                    if item.get("from") and (item.get("text") or item.get("media_id")):
                        out.append(item)
    except Exception:
        return out
    return out


def chat_key(wa_number):
    """مفتاح المحادثة في نفس الستور: رقم واتساب كأرقام، سالب للجروبات."""
    digits = "".join(ch for ch in str(wa_number or "") if ch.isdigit())
    return int(digits) if digits else 0


class WATransport:
    """نفس واجهة تليجرام اللي المعالج بيستخدمها، فوق Cloud API — عشان نفس المنطق يخدم القناتين."""

    def __init__(self, to):
        self.to = str(to)
        self.sent = []

    # --- الواجهة اللي handle_message/LiveMessage بيستخدموها ---
    def send(self, chat_id, text, html=False):
        r = send_text(self.to, text)
        self.sent.append(text)
        return bool(r.get("ok"))

    def send_get_id(self, chat_id, text, html=False, keyboard=None):
        r = send_text(self.to, text)
        self.sent.append(text)
        mid = ((r.get("data") or {}).get("messages") or [{}])[0].get("id") if r.get("ok") else None
        return mid

    def edit(self, chat_id, message_id, text, html=False, keyboard=None):
        """واتساب مابيسمحش بتعديل رسالة من البوت — بنبعت بس لو النص كبر بفرق واضح."""
        last = getattr(self, "_last", "")
        if text and len(text) - len(last) >= 120:
            self._last = text
            return self.send(chat_id, text)
        return False

    def call(self, method, params=None, timeout=70, files=None):
        p = params or {}
        if method == "sendMessage":
            return {"ok": self.send(self.to, p.get("text") or "")}
        if method == "sendChatAction":
            return {"ok": True, "result": True}  # واتساب مفيش فيه مؤشر كتابة للبوت
        if method == "answerCallbackQuery":
            return {"ok": True, "result": True}
        if method == "sendAudio":
            r = send_media(self.to, "audio", p.get("audio") or p.get("document") or "")
            return {"ok": bool(r.get("ok"))}
        if method == "sendPhoto":
            r = send_media(self.to, "image", p.get("photo") or "", p.get("caption") or "")
            return {"ok": bool(r.get("ok"))}
        if method == "sendDocument":
            r = send_media(self.to, "document", p.get("document") or "", p.get("caption") or "")
            return {"ok": bool(r.get("ok"))}
        if method == "sendVideo":
            r = send_media(self.to, "video", p.get("video") or "", p.get("caption") or "")
            return {"ok": bool(r.get("ok"))}
        return {"ok": False, "error": "unsupported on whatsapp: %s" % method}

# ======================================================================
# من الملف: tools_impl.py
# ======================================================================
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

# ======================================================================
# من الملف: media.py
# ======================================================================
"""محرك التنزيل: yt-dlp + ffmpeg. نفس منطق تطبيق نزّل، بس كأدوات جوه البوت."""
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse

MEDIA_HOSTS = (
    "facebook.com", "fb.watch", "fb.me", "instagram.com", "tiktok.com",
    "twitter.com", "x.com", "youtube.com", "youtu.be", "vimeo.com",
    "dailymotion.com", "reddit.com", "soundcloud.com", "twitch.tv",
    "pinterest.com", "snapchat.com", "threads.net",
)
DIRECT_EXT = (".mp4", ".mkv", ".webm", ".mov", ".mp3", ".m4a", ".wav", ".ogg", ".flac")

MAX_MB = 48          # حد تليجرام للبوتات 50 ميجا
DL_TIMEOUT = 240     # ثانية


def find_url(text):
    m = re.search(r"https?://[^\s<>\"']+", text or "")
    return m.group(0).rstrip(").,،") if m else None


def is_media_url(url):
    if not url:
        return False
    low = url.lower()
    host = urllib.parse.urlparse(low).netloc
    if any(host.endswith(h) or ("." + h) in host for h in MEDIA_HOSTS):
        return True
    path = urllib.parse.urlparse(low).path
    return path.endswith(DIRECT_EXT)


def media_link_in(text):
    u = find_url(text)
    return u if u and is_media_url(u) else None


def _ytdlp():
    return shutil.which("yt-dlp") or "yt-dlp"


def _ffmpeg_location():
    """ffmpeg: من النظام، أو النسخة اللي بتيجي مع imageio-ffmpeg."""
    p = shutil.which("ffmpeg")
    if p:
        return os.path.dirname(p)
    try:
        import imageio_ffmpeg

        return os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        return None


def _env():
    e = dict(os.environ)
    e.setdefault("PYTHONIOENCODING", "utf-8")
    loc = _ffmpeg_location()
    if loc:
        e["PATH"] = loc + os.pathsep + e.get("PATH", "")
    return e


# يوتيوب بيرفض الـIP بسرعة لو كل الطلبات جاية من نفس العميل، فبنجرب عملاء مختلفين.
YT_CLIENTS = ("web_safari,android_vr", "tv_simply,mweb", "ios,web")


def _run(args, timeout=DL_TIMEOUT):
    cmd = [_ytdlp(), "--no-warnings", "--no-playlist", "--no-progress"] + args
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=_env())
    except subprocess.TimeoutExpired:
        return None, "timeout", "", int((time.time() - t0) * 1000)
    return p.returncode, p.stdout, p.stderr, int((time.time() - t0) * 1000)


def _is_throttle(err):
    e = (err or "").lower()
    return "429" in e or "too many requests" in e or "sign in to confirm" in e or "not a bot" in e


def _friendly_error(err, url=""):
    """رسايل الفشل الواضحة زي تطبيق نزّل."""
    e = (err or "").lower()
    if "429" in e or "too many requests" in e or "sign in to confirm" in e or "not a bot" in e:
        if "429" in e or "too many requests" in e:
            return ("يوتيوب رفض الطلب (Too Many Requests) من سيرفر Render — ده حاجز على عنوان السيرفر "
                    "مش على اللينك. جرّبت تلات طرق مختلفة وكلها اترفضت. استنى دقيقة وجرّب تاني.")
        return ("يوتيوب طلب تأكيد إن السيرفر مش بوت، وسيرفر Render عنوانه مركز بيانات فبيرفضه. "
                "ده قيد من يوتيوب نفسه — مش عيب في اللينك. فيسبوك وتيك توك وإنستجرام شغالين عادي.")
    if "drm" in e or "protected" in e:
        return "الفيديو ده محمي بـ DRM، مش ممكن يتنزّل بأي أداة."
    if "login" in e or "private" in e or "cookies" in e:
        return "المحتوى ده محتاج تسجيل دخول أو حساب خاص، فمش ممكن أوصله."
    if "429" in e or "too many requests" in e:
        return ("يوتيوب رفض الطلب (Too Many Requests) من سيرفر Render — ده حاجز على عنوان السيرفر "
                "مش على اللينك. جرّبت تلات طرق مختلفة وكلها اترفضت. استنى دقيقة وجرّب تاني، "
                "أو ابعتلي اللينك وأنا أحاول تاني بعد شوية.")
    if "sign in to confirm" in e or "not a bot" in e or ("bot" in e and "youtube" in e):
        return ("يوتيوب طلب تأكيد إن السيرفر مش بوت، وسيرفر Render عنوانه مركز بيانات فبيرفضه. "
                "ده قيد من يوتيوب نفسه — مش عيب في اللينك. أي لينك يوتيوب هيترفض من السيرفر ده، "
                "لكن فيسبوك وتيك توك وإنستجرام شغالين عادي.")
    if "unsupported url" in e or "no suitable" in e:
        return "اللينك ده مش من موقع مدعوم، أو مش فيه فيديو أقدر أنزّله."
    if "unable to extract" in e or "failed to extract" in e:
        return "الموقع رافض يديني الملف. جرّب تفتح اللينك في المتصفح وتتأكد إنه شغال."
    if "max-filesize" in e or "too large" in e:
        return "الملف أكبر من الحد (%d ميجا)، مش هينفع يتبعت في تليجرام." % MAX_MB
    if "timed out" in e or "timeout" in e:
        return "التنزيل أخد وقت أطول من المسموح. جرّب تاني أو اختار جودة أقل."
    return ""


def probe(url):
    """بيوصف اللينك قبل التنزيل: العنوان، المدة، والجودات المتاحة."""
    code, out, err, ms = _run(["-J", url], timeout=90)
    if code != 0 or not out.strip():
        return {"ok": False, "error": _friendly_error(err) or ("مش قادر أقرا اللينك: " + (err or "")[-200:])}
    try:
        info = json.loads(out)
    except Exception:
        return {"ok": False, "error": "رد الموقع مش مفهوم."}
    heights = set()
    for f in info.get("formats") or []:
        h = f.get("height")
        if isinstance(h, int) and h >= 240:
            heights.add(h)
    return {
        "ok": True,
        "title": (info.get("title") or "فيديو")[:120],
        "channel": (info.get("uploader") or info.get("channel") or "")[:60],
        "categories": info.get("categories") or [],
        "duration": info.get("duration") or 0,
        "heights": sorted(heights, reverse=True)[:6],
        "uploader": info.get("uploader") or "",
        "is_live": bool(info.get("is_live")),
        "ms": ms,
    }


def _clean_name(name, fallback="video"):
    """اسم ملف عربي مقبول في تليجرام ومن غير حروف ممنوعة في اللينكس."""
    name = (name or "").strip() or fallback
    name = re.sub(r"[\\/:*?\"<>|\r\n\t]+", " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if len(name) > 90:
        name = name[:90].rstrip()
    return name or fallback


def _fmt(height):
    if height in (1080, 720, 480, 360):
        return "bv*[height<=%d]+ba/b[height<=%d]/b" % (height, height)
    return "bv*+ba/b"


def download(url, outdir, quality="best", audio_only=False, max_mb=MAX_MB, name_hint="", progress=None):
    """بينزّل اللينك وبيرجع مسار الملف واسمه وحجمه."""
    os.makedirs(outdir, exist_ok=True)
    for f in os.listdir(outdir):
        if f.startswith("dl-"):
            try:
                os.remove(os.path.join(outdir, f))
            except Exception:
                pass
    base = ["-o", os.path.join(outdir, "dl-%(id)s.%(ext)s"), "--restrict-filenames"]
    if audio_only:
        args = base + ["-x", "--audio-format", "mp3", "--audio-quality", "5"]
    else:
        args = base + ["-f", _fmt(quality), "--merge-output-format", "mp4"]
    args += ["--max-filesize", "%dM" % max_mb]
    code, out, err, ms = 1, "", "", 0
    t0 = time.time()
    used = ""
    for attempt, client in enumerate(YT_CLIENTS):
        extra = ["--extractor-args", "youtube:player_client=" + client] if "youtu" in url else []
        code, out, err, ms = _run_stream(args + extra + [url], progress=progress)
        err = out[-1200:] if code != 0 else err
        files = [os.path.join(outdir, f) for f in os.listdir(outdir) if f.startswith("dl-")]
        if code == 0 and files:
            used = client if extra else ""
            break
        if _is_throttle(err) and attempt + 1 < len(YT_CLIENTS):
            print("YT-THROTTLE client=%s attempt=%d" % (client, attempt + 1), flush=True)
            time.sleep(2 + attempt * 2)
            continue
        if not _is_throttle(err):
            break
    total_ms = int((time.time() - t0) * 1000)
    if code != 0 or not files:
        return {"ok": False, "error": _friendly_error(err) or "التنزيل فشل. جرّب تاني.", "ms": total_ms, "client": used}
    path = max(files, key=os.path.getsize)
    size = os.path.getsize(path)
    if size > max_mb * 1024 * 1024:
        return {"ok": False, "error": "الملف أكبر من الحد (%d ميجا)." % max_mb, "ms": ms}
    ext = os.path.splitext(path)[1] or ".mp4"
    title = ""
    try:
        if name_hint:
            raise RuntimeError("skip")
        code2, out2, err2, _ = _run(["-J", url], timeout=60)
        if code2 == 0 and out2.strip():
            title = json.loads(out2).get("title") or ""
    except Exception:
        pass
    name = _clean_name(name_hint or title) + ext
    final = os.path.join(outdir, name)
    try:
        os.replace(path, final)
    except Exception:
        final = path
    return {
        "ok": True,
        "path": final,
        "name": os.path.basename(final),
        "size": _human(size),
        "bytes": size,
        "ms": ms,
    }


def _human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return "%.1f %s" % (n, unit) if unit != "B" else "%d B" % n
        n /= 1024.0
    return "%.1f TB" % n


def search(query, limit=5):
    """بحث بالاسم: بيرجع أول نتايج بعنوانها ومدتها ولينكها."""
    q = "ytsearch%d:%s" % (limit, query)
    code, out, err, ms = _run(["-J", "--flat-playlist", "--extractor-args", "youtube:player_client=web_safari,android_vr", q], timeout=90)
    if code != 0 or not (out or "").strip():
        code, out, err, ms = _run(["-J", "--flat-playlist", "--extractor-args", "youtube:player_client=tv_simply", q], timeout=90)
    if code != 0 or not out.strip():
        return {"ok": False, "error": _friendly_error(err) or "البحث مش راضي يشتغل دلوقتي."}
    try:
        info = json.loads(out)
    except Exception:
        return {"ok": False, "error": "رد البحث مش مفهوم."}
    items = []
    for e in (info.get("entries") or [])[:limit]:
        if not e:
            continue
        thumbs = e.get("thumbnails") or []
        thumb = (thumbs[-1].get("url") if thumbs else e.get("thumbnail")) or ""
        items.append(
            {
                "id": e.get("id") or "",
                "title": (e.get("title") or "")[:100],
                "duration": e.get("duration") or 0,
                "url": e.get("url") or ("https://www.youtube.com/watch?v=" + (e.get("id") or "")),
                "channel": (e.get("channel") or e.get("uploader") or "")[:60],
                "thumb": thumb,
            }
        )
    return {"ok": True, "items": items, "ms": ms}


# ---------------- القرآن ----------------
QURAN_SURAHS = ['الفاتحة', 'البقرة', 'آل عمران', 'النساء', 'المائدة', 'الأنعام', 'الأعراف', 'الأنفال', 'التوبة', 'يونس', 'هود', 'يوسف', 'الرعد', 'إبراهيم', 'الحجر', 'النحل', 'الإسراء', 'الكهف', 'مريم', 'طه', 'الأنبياء', 'الحج', 'المؤمنون', 'النور', 'الفرقان', 'الشعراء', 'النمل', 'القصص', 'العنكبوت', 'الروم', 'لقمان', 'السجدة', 'الأحزاب', 'سبأ', 'فاطر', 'يس', 'الصافات', 'ص', 'الزمر', 'غافر', 'فصلت', 'الشورى', 'الزخرف', 'الدخان', 'الجاثية', 'الأحقاف', 'محمد', 'الفتح', 'الحجرات', 'ق', 'الذاريات', 'الطور', 'النجم', 'القمر', 'الرحمن', 'الواقعة', 'الحديد', 'المجادلة', 'الحشر', 'الممتحنة', 'الصف', 'الجمعة', 'المنافقون', 'التغابن', 'الطلاق', 'التحريم', 'الملك', 'القلم', 'الحاقة', 'المعارج', 'نوح', 'الجن', 'المزمل', 'المدثر', 'القيامة', 'الإنسان', 'المرسلات', 'النبأ', 'النازعات', 'عبس', 'التكوير', 'الانفطار', 'المطففين', 'الانشقاق', 'البروج', 'الطارق', 'الأعلى', 'الغاشية', 'الفجر', 'البلد', 'الشمس', 'الليل', 'الضحى', 'الشرح', 'التين', 'العلق', 'القدر', 'البينة', 'الزلزلة', 'العاديات', 'القارعة', 'التكاثر', 'العصر', 'الهمزة', 'الفيل', 'قريش', 'الماعون', 'الكوثر', 'الكافرون', 'النصر', 'المسد', 'الإخلاص', 'الفلق', 'الناس']

RECITERS = {'الدوسري': ('https://server11.mp3quran.net/yasser/', 'ياسر الدوسري'), 'المنشاوي': ('https://server10.mp3quran.net/minsh/', 'محمد صديق المنشاوي'), 'عبد الباسط': ('https://server7.mp3quran.net/basit/', 'عبد الباسط عبد الصمد'), 'الحصري': ('https://server13.mp3quran.net/husr/', 'محمود خليل الحصري'), 'السديس': ('https://server11.mp3quran.net/sds/', 'عبد الرحمن السديس'), 'الشريم': ('https://server7.mp3quran.net/shur/', 'سعود الشريم'), 'الغامدي': ('https://server7.mp3quran.net/s_gmd/', 'سعد الغامدي'), 'العجمي': ('https://server8.mp3quran.net/ajm/', 'أحمد العجمي'), 'الطبلاوي': ('https://server12.mp3quran.net/tblawi/', 'محمد محمود الطبلاوي'), 'المعيقلي': ('https://server12.mp3quran.net/maher/', 'ماهر المعيقلي')}

DEFAULT_RECITER = ""


def _norm_ar(t):
    t = (t or "").strip()
    t = re.sub(r"^(سورة|سوره)\s+", "", t)
    t = re.sub(r"[أإآ]", "ا", t).replace("ة", "ه").replace("ى", "ي")
    t = re.sub(r"[\u064B-\u0652\u0670]", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def quran_surah(name_or_num):
    """رقم السورة من اسمها أو رقمها: (رقم، اسم) أو None."""
    raw = str(name_or_num or "").strip()
    if raw.isdigit():
        n = int(raw)
        return (n, QURAN_SURAHS[n - 1]) if 1 <= n <= 114 else None
    want = _norm_ar(raw)
    if not want:
        return None
    for i, name in enumerate(QURAN_SURAHS, 1):
        if _norm_ar(name) == want:
            return i, name
    for i, name in enumerate(QURAN_SURAHS, 1):
        if want in _norm_ar(name) or _norm_ar(name) in want:
            return i, name
    return None


def reciter_key(name):
    if not name:
        return ""
    want = _norm_ar(name)
    for key in RECITERS:
        if _norm_ar(key) in want or want in _norm_ar(key):
            return key
    return ""


def quran_url(surah_no, reciter=None):
    key = reciter_key(reciter) or random_reciter()
    base = RECITERS[key][0]
    return base + str(int(surah_no)).zfill(3) + ".mp3", key

MUSIC_TITLE_HINTS = ("official audio", "official video", "lyrics", "lyric video", "remix",
                     "أغنية", "اغنية", "كلمات", "ريمكس", "album", "single", "feat.", "ft.")


def is_commercial_music(item):
    """قرار من النتيجة نفسها: قناة Topic أو تصنيف Music أو عنوان أغنية."""
    if not item:
        return False
    channel = (item.get("channel") or item.get("uploader") or "").lower()
    title = (item.get("title") or "").lower()
    cats = [str(c).lower() for c in (item.get("categories") or [])]
    if channel.endswith("- topic") or channel.endswith("vevo"):
        return True
    if "music" in cats:
        return True
    return any(h in title for h in MUSIC_TITLE_HINTS)

def quran_matches(name_or_num):
    """كل الاحتمالات القريبة: للاسم أو الرقم. بيرجع قائمة (رقم، اسم)."""
    raw = str(name_or_num or "").strip()
    if raw.isdigit():
        n = int(raw)
        return [(n, QURAN_SURAHS[n - 1])] if 1 <= n <= 114 else []
    want = _norm_ar(raw)
    if not want:
        return []
    exact = [(i, name) for i, name in enumerate(QURAN_SURAHS, 1) if _norm_ar(name) == want]
    if exact:
        return exact
    inside = [(i, name) for i, name in enumerate(QURAN_SURAHS, 1)
              if want in _norm_ar(name) or _norm_ar(name) in want]
    if inside:
        return inside[:5]
    import difflib

    names = [_norm_ar(n) for n in QURAN_SURAHS]
    close = difflib.get_close_matches(want, names, n=3, cutoff=0.75)
    return [(names.index(c) + 1, QURAN_SURAHS[names.index(c)]) for c in close]


QURAN_TEXT_API = "https://api.alquran.cloud/v1/surah/%d/quran-uthmani"


def quran_text(surah_no):
    """نص السورة. بيرجع (نص، عدد الآيات) أو None."""
    try:
        import urllib.request

        req = urllib.request.Request(QURAN_TEXT_API % int(surah_no),
                                     headers={"User-Agent": "masaadak/1.0"})
        with urllib.request.urlopen(req, timeout=25) as r:
            d = json.loads(r.read().decode("utf-8"))
        ayahs = (d.get("data") or {}).get("ayahs") or []
        text = "\n".join("﴿%d﴾ %s" % (a.get("numberInSurah", i + 1), a.get("text", ""))
                          for i, a in enumerate(ayahs))
        return text, len(ayahs)
    except Exception:
        return None

MP3_BITRATES = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]
MP3_RATES = [44100, 48000, 32000]


def mp3_duration(path):
    """مدة الملف بالثواني من هيدر mp3 (من غير مكتبات)."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            data = f.read(400000)
        i = data.find(b"\xff")
        while 0 <= i < len(data) - 4:
            if data[i + 1] & 0xE0 == 0xE0:
                bi = (data[i + 2] >> 4) & 0xF
                si = (data[i + 2] >> 2) & 0x3
                if bi and si:
                    br = MP3_BITRATES[bi] * 1000
                    if br:
                        return int(size * 8 / br)
            i = data.find(b"\xff", i + 1)
    except Exception:
        pass
    return 0


def _run_stream(args, timeout=DL_TIMEOUT, progress=None):
    """زي _run بس بيقرا سطور yt-dlp وهو شغال عشان نعرض النسبة."""
    cmd = [_ytdlp(), "--no-warnings", "--no-playlist", "--newline"] + args
    lines = []
    t0 = time.time()
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, env=_env(), bufsize=1)
    except Exception as e:
        return 1, "", str(e), 0
    try:
        for line in p.stdout:
            lines.append(line)
            if progress:
                m = re.search(r"\[download\]\s+([\d.]+)%\s+of\s+~?\s*([\d.]+\s*\w+)", line)
                if m:
                    try:
                        progress(float(m.group(1)), m.group(2).strip())
                    except Exception:
                        pass
            if time.time() - t0 > timeout:
                p.kill()
                break
    except Exception:
        pass
    code = p.wait()
    return code, "".join(lines), "", int((time.time() - t0) * 1000)


def random_reciter(exclude=""):
    import random

    keys = [k for k in RECITERS if k != exclude] or list(RECITERS)
    return random.choice(keys)

# ======================================================================
# من الملف: brain.py
# ======================================================================
"""المخ: بيكلم موديل مجاني (Gemini أو Groq) من غير أي مكتبة خارجية، بـ urllib بس."""
import json
import queue as _q
import re
import threading
import time


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

# لو الموديل الافتراضي اتقفل أو اتغير اسمه، بنجرب اللي بعده
# الأسرع أولاً: flash-lite أسرع من flash بفرق واضح، و8b على Groq أسرع موديل مجاني عندهم
GEMINI_FALLBACKS = ["gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash"]
GROQ_FALLBACKS = ["qwen/qwen3.8-27b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"]
OPENROUTER_FALLBACKS = ["meta-llama/llama-3.3-70b-instruct:free", "google/gemini-2.0-flash-exp:free"]

_COOLDOWN = {}
COOLDOWN_SECONDS = 900  # مزود فشل = ١٥ دقيقة بره الترتيب (الحجب على الـIP مش على الشات)


def _healthy(key):
    until = _COOLDOWN.get(key)
    return until is None or time.time() >= until


BREAK_NEXT = {}  # للاختبار: نجبر مزود يفشل مرة واحدة


def _mark_unhealthy(key):
    _COOLDOWN[key] = time.time() + COOLDOWN_SECONDS


def _mark_healthy(key):
    _COOLDOWN.pop(key, None)


STRONG_ALWAYS = (
    "خطة", "خطط", "حلل", "تحليل", "احسب", "قارن", "اشرح بالتفصيل", "برمج", "كود",
    "معادلة", "اثبت", "برهان", "debug", "solve", "استنتاج", "احتمالات",
)

STRONG_HINTS = (
    "كود", "برمج", "برمجة", "code", "python", "دالة", "debug", "خطأ في الكود",
    "احسب", "معادلة", "حلل", "تحليل", "اثبت", "برهان", "قارن", "خطة", "خطط",
    "اشرح بالتفصيل", "math", "solve", "إحصاء", "احتمالات", "استنتاج",
)


def wants_strong(text):
    """قرار رخيص من غير أي نداء موديل: هل الرسالة محتاجة موديل أقوى؟"""
    t = (text or "").strip()
    if not t:
        return False
    low = t.lower()
    if "```" in t:
        return True
    if any(h in low for h in STRONG_ALWAYS):
        return True
    if re.search(r"\b(def |class |return |import |function |console\.log|print\()", t):
        return True
    if re.search(r"\d\s*[+\-*/=^]\s*\d", t):
        return True
    if len(t) > 800:
        return True
    hits = sum(1 for h in STRONG_HINTS if h in low)
    if hits >= 1 and (len(t) >= 40 or any(c.isdigit() for c in t)):
        return True
    return False


RETRY_STATUS = (429, 500, 502, 503, 504)
FATAL_STATUS = (400, 401, 403)


def _norm_msgs(messages, fallback=""):
    """تنضيف الرسايل قبل أي مزود: لازم تبدأ برسالة مستخدم وتنتهي برسالة مستخدم."""
    msgs = [dict(m) for m in (messages or []) if (m.get("content") or "").strip()]
    while msgs and msgs[0].get("role") == "assistant":
        msgs.pop(0)
    if not msgs or msgs[-1].get("role") != "user":
        msgs.append({"role": "user", "content": fallback or "كمّل"})
    return msgs


def _bounded_stream(gen, first_deadline=20.0, total_deadline=55.0):
    """بيسحب من ستريم الموديل بحد زمني. لو الاتصال اتعلّق من غير ما يبعت أول كلمة،
    بنرفع TimeoutError عشان نروح لمزود تاني — بدل ما الرد يعلّق دقايق."""
    q = _q.Queue()

    def pump():
        try:
            for piece in gen:
                q.put(("p", piece))
        except Exception as e:  # الخطأ بيتبعت للمستهلك عشان يتعامل معاه
            q.put(("e", e))
        finally:
            q.put(("end", None))

    threading.Thread(target=pump, daemon=True).start()
    start = time.time()
    got = False
    while True:
        left_total = total_deadline - (time.time() - start)
        if left_total <= 0:
            raise TimeoutError("stream total deadline")
        wait = first_deadline if not got else min(left_total, 15.0)
        try:
            kind, val = q.get(timeout=wait)
        except _q.Empty:
            raise TimeoutError("stream first-token deadline" if not got else "stream idle deadline")
        if kind == "p":
            got = True
            yield val
        elif kind == "e":
            raise val
        else:
            return


class ModelError(Exception):
    def __init__(self, msg, status=None, friendly=None):
        super().__init__(msg)
        self.status = status
        self.friendly = friendly


def friendly_for(status):
    """رسالة قصيرة للمستخدم، من غير أكواد ولا JSON."""
    if status in (429, 503):
        return "الخدمة مزحومة شوية دلوقتي 🙏 بحاول تاني، ولو فضلت مزحومة استنى دقيقة وجرّب."
    if status in FATAL_STATUS:
        return "في حاجة عندي مش مظبوطة دلوقتي، بس أنا معاك 🦅 جرّب تسألني تاني بعد شوية."
    return "حصلت مشكلة مؤقتة في الخدمة، جرّب تاني بعد شوية."


def _split(url):
    """يقسم اللينك لدومين ومسار، عشان نستخدم اتصال محفوظ."""
    rest = url.split("://", 1)[-1]
    host, _, path = rest.partition("/")
    return host, "/" + path


UA_HEADER = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def _post(url, payload, headers, timeout=60):
    host, path = _split(url)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    hdrs = {"Content-Type": "application/json", "User-Agent": UA_HEADER}
    hdrs.update(headers)
    try:
        _, body, _ = net.post(host, path, data, hdrs, timeout=timeout)
        return json.loads(body.decode("utf-8"))
    except net.HttpError as e:
        raise ModelError("HTTP %s: %s" % (e.status, e.body[:600]), status=e.status, friendly=friendly_for(e.status))
    except Exception as e:  # الشبكة قطعت، الدومين محجوب، إلخ
        raise ModelError("شبكة: %s" % e)


def _get(url, timeout=30):
    host, path = _split(url)
    try:
        _, body, _ = net.get(host, path, {"User-Agent": UA_HEADER}, timeout=timeout)
        return json.loads(body.decode("utf-8"))
    except net.HttpError as e:
        raise ModelError("HTTP %s: %s" % (e.status, e.body[:300]), status=e.status, friendly=friendly_for(e.status))
    except Exception as e:
        raise ModelError("شبكة: %s" % e)


class Model:
    """واجهة واحدة لموديل نصي. provider = gemini أو groq."""

    def __init__(self, provider, api_key, model_name="", strong_name="", groq_key="", groq_model="",
                 openrouter_key="", openrouter_model=""):
        self.provider = (provider or "gemini").strip().lower()
        self.api_key = (api_key or "").strip()
        self.model_name = (model_name or "").strip()
        self.strong_name = (strong_name or "").strip()
        self.groq_key = (groq_key or "").strip()
        self.groq_model = (groq_model or "").strip()
        self.openrouter_key = (openrouter_key or "").strip()
        self.openrouter_model = (openrouter_model or "").strip()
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
            "generationConfig": {"temperature": 0.5, "maxOutputTokens": 400},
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
            "max_tokens": getattr(self, "_max_tokens", None) or 400,
        }
        data = _post(
            GROQ_URL,
            payload,
            {"Content-Type": "application/json", "Authorization": "Bearer " + (self.groq_key or self.api_key)},
        )
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError):
            raise ModelError("رد غير متوقع من Groq: " + json.dumps(data)[:400])


    # ---- ستريمنج: بنبعت الكلام أول بأول ----
    def _stream_openai_style(self, url, key, model, system, messages, extra_headers=None):
        """Groq و OpenRouter و أي حاجة متوافقة مع OpenAI: stream=true و SSE."""
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system}] + messages,
            "temperature": 0.5,
            "max_tokens": getattr(self, "_max_tokens", None) or 400,
            "stream": True,
        }
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key, "User-Agent": UA_HEADER,
                   "Accept": "application/json, text/event-stream", "Accept-Language": "en-US,en;q=0.9",
                   "Accept-Encoding": "identity"}
        if "groq.com" in url:
            headers["Origin"] = "https://api.groq.com"
            headers["Referer"] = "https://groq.com/"
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                for raw in resp:
                    line = raw.decode("utf-8", "ignore").strip()
                    if not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk == "[DONE]":
                        return
                    try:
                        obj = json.loads(chunk)
                    except Exception:
                        continue
                    try:
                        delta = obj["choices"][0].get("delta") or {}
                        piece = delta.get("content") or ""
                    except (KeyError, IndexError):
                        piece = ""
                    if piece:
                        yield piece
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")[:300]
            raise ModelError(body, status=e.code)
        except Exception as e:
            raise ModelError("شبكة: %s" % e)

    def _stream_gemini(self, model, system, messages):
        contents = []
        for m in messages:
            role = "model" if m.get("role") == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": m.get("content", "")}]})
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.5, "maxOutputTokens": 400},
        }
        url = ("https://generativelanguage.googleapis.com/v1beta/models/%s:streamGenerateContent?alt=sse&key=%s"
               % (model, self.api_key))
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                for raw in resp:
                    line = raw.decode("utf-8", "ignore").strip()
                    if not line.startswith("data:"):
                        continue
                    try:
                        obj = json.loads(line[5:].strip())
                    except Exception:
                        continue
                    try:
                        parts = obj["candidates"][0]["content"]["parts"]
                    except (KeyError, IndexError):
                        continue
                    for part in parts:
                        piece = part.get("text") or ""
                        if piece:
                            yield piece
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")[:300]
            raise ModelError(body, status=e.code)
        except Exception as e:
            raise ModelError("شبكة: %s" % e)

    def stream(self, system, messages, hint=""):
        """بيدّي الكلام قطعة قطعة. لو مزود وقع، بينقل للي بعده. بيرجع نص كامل في الآخر."""
        messages = _norm_msgs(messages)
        cands = self._candidates(hint)
        for provider, model in cands:
            if not _healthy(provider + ":" + model):
                continue
            t0 = time.time()
            first = True
            try:
                if BREAK_NEXT.get(provider):
                    BREAK_NEXT[provider] = False
                    raise RuntimeError("error code: 1010")
                if provider == "gemini":
                    gen = self._stream_gemini(model, system, messages)
                elif provider == "groq":
                    gen = self._stream_openai_style(GROQ_URL, self.groq_key or self.api_key, model, system, messages)
                else:
                    gen = self._stream_openai_style(
                        OPENROUTER_URL, self.openrouter_key, model, system, messages,
                        {"HTTP-Referer": "https://masaadak.local", "X-Title": "masaadak"},
                    )
                for piece in _bounded_stream(gen):
                    if first:
                        print("STREAM provider=%s model=%s first=%dms" % (provider, model, int((time.time() - t0) * 1000)), flush=True)
                        first = False
                    yield piece
                _mark_healthy(provider + ":" + model)
                print("STREAM provider=%s model=%s total=%dms" % (provider, model, int((time.time() - t0) * 1000)), flush=True)
                return
            except Exception as e:  # أي فشل من أي مزود = نجرب اللي بعده، مش نعرض للمستخدم
                status = getattr(e, "status", None)
                _mark_unhealthy(provider + ":" + model)
                print("MODELFAIL stream provider=%s model=%s err=%s" % (provider, model, str(e)[:160]), flush=True)
                if BREAK_NEXT.get(provider):
                    BREAK_NEXT[provider] = False
                continue
        raise ModelError("all providers failed", status=503, friendly=friendly_for(503))


    # ---- الرؤية: صورة + كلام ----
    def vision(self, system, messages, image_b64, mime="image/jpeg", ask=""):
        """بيقرا صورة. Gemini هو اللي عنده رؤية في الطبقة المجانية، فبنروح له مباشرة."""
        last = None
        for model in self._gemini_candidates():
            if not _healthy("gemini:" + model):
                continue
            try:
                url = GEMINI_URL + "/models/" + model + ":generateContent?key=" + self.api_key
                contents = []
                for m in (messages or [])[-6:]:
                    role = "model" if m.get("role") == "assistant" else "user"
                    contents.append({"role": role, "parts": [{"text": m.get("content") or ""}]})
                parts = [{"text": ask or "شوف الصورة دي وقولي فيها إيه بالتفصيل."},
                         {"inline_data": {"mime_type": mime, "data": image_b64}}]
                contents.append({"role": "user", "parts": parts})
                payload = {
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": contents,
                    "generationConfig": {"temperature": 0.4, "maxOutputTokens": 800},
                }
                data = _post(url, payload, {"Content-Type": "application/json"}, timeout=90)
                out = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"]).strip()
                if out:
                    _mark_healthy("gemini:" + model)
                    return out
                last = ModelError("رد فاضي من الموديل")
            except ModelError as e:
                last = e
                if e.status in RETRY_STATUS:
                    _mark_unhealthy("gemini:" + model)
                continue
            except Exception as e:
                last = ModelError("رد غير متوقع: %s" % str(e)[:200])
                continue
        raise last or ModelError("all providers failed", status=503, friendly=friendly_for(503))

    # ---- التوجيه ----
    def _one(self, model, system, messages):
        if self.provider == "groq":
            return self._groq_call(model, system, messages)
        return self._gemini_call(model, system, messages)

    # ---- الواجهة ----
    def _openrouter_call(self, model, system, messages):
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system}] + messages,
            "temperature": 0.5,
            "max_tokens": 400,
        }
        data = _post(
            OPENROUTER_URL,
            payload,
            {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.openrouter_key,
                "HTTP-Referer": "https://masaadak.local",
                "X-Title": "masaadak",
            },
        )
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError):
            raise ModelError("رد غير متوقع من OpenRouter: " + json.dumps(data)[:300])

    def _call(self, provider, model, system, messages):
        if provider == "groq":
            return self._groq_call(model, system, messages)
        if provider == "openrouter":
            return self._openrouter_call(model, system, messages)
        return self._gemini_call(model, system, messages)

    def _candidates(self, hint):
        """ترتيب المحاولات: السريع للرسائل القصيرة، والأقوى أول للرسائل الطويلة/الصعبة."""
        out = []
        fast_g = self.model_name or "gemini-3.5-flash-lite"
        # ترتيب السرعة: المزودين السريعين الأول (Groq ثم OpenRouter)، وجيميني آخر الطابور
        if hint == "long" and self.strong_name:
            out.append(("gemini", self.strong_name))
        if self.groq_key:
            out.append(("groq", self.groq_model or GROQ_FALLBACKS[0]))
        if self.openrouter_key:
            out.append(("openrouter", self.openrouter_model or OPENROUTER_FALLBACKS[0]))
        out.append(("gemini", fast_g))
        if self.groq_key:
            out.append(("groq", self.groq_model or GROQ_FALLBACKS[0]))
        if self.strong_name and hint != "long":
            out.append(("gemini", self.strong_name))
        for m in GEMINI_FALLBACKS:
            out.append(("gemini", m))
        if self.groq_key:
            for m in GROQ_FALLBACKS:
                out.append(("groq", m))
        if self.openrouter_key:
            out.append(("openrouter", self.openrouter_model or OPENROUTER_FALLBACKS[0]))
            for m in OPENROUTER_FALLBACKS:
                out.append(("openrouter", m))
        seen, uniq = set(), []
        for item in out:
            if item not in seen:
                seen.add(item)
                uniq.append(item)
        return uniq


    # ---- سباق المزودين: أول إجابة سليمة تكسب ----
    def _one_call(self, provider, model, system, messages):
        if provider == "groq":
            return self._groq_call(model, system, messages)
        if provider == "gemini":
            return self._gemini_call(model, system, messages)
        if provider == "openrouter":
            return self._openrouter_call(model, system, messages)
        raise ModelError("unknown provider")

    def race(self, system, messages, hint="", timeout=9):
        """بنبعت لكل المزودين المتاحين مرة واحدة، وأول رد سليم هو اللي يخرج."""
        import concurrent.futures as _cf
        cands = [c for c in self._candidates(hint) if _healthy(c[0] + ":" + c[1])]
        seen, picks = set(), []
        for provider, model in cands:
            if provider not in seen:
                seen.add(provider)
                picks.append((provider, model))
            if len(picks) >= 3:
                break
        if not picks:
            raise ModelError("no providers")
        ex = _cf.ThreadPoolExecutor(max_workers=len(picks))
        futs = {}
        try:
            for provider, model in picks:
                futs[ex.submit(self._one_call, provider, model, system, messages)] = (provider, model)
            errors = []
            for fut in _cf.as_completed(list(futs), timeout=timeout):
                provider, model = futs[fut]
                try:
                    out = fut.result()
                except Exception as e:
                    errors.append("%s: %s" % (provider, str(e)[:80]))
                    continue
                if out and str(out).strip():
                    for other in futs:
                        if other is not fut:
                            other.cancel()
                    print("RACE-WIN provider=%s" % provider, flush=True)
                    return str(out).strip()
            raise ModelError(" | ".join(errors) or "race empty")
        except _cf.TimeoutError:
            raise ModelError("race timeout")
        finally:
            ex.shutdown(wait=False)

    def reply(self, system, messages, hint=""):
        """مزود واحد مجهول للعقل: نجرب بالترتيب، و503/429 بينقلنا للي بعده فورًا."""
        try:
            out = self.race(system, messages, hint=hint, timeout=9)
            if out:
                return out
        except Exception as e:
            print("REPLY-RACE-FALLBACK %s" % str(e)[:80], flush=True)
        cands = self._candidates(hint)
        for round_no in (1, 2):
            for provider, model in cands:
                if not _healthy(provider + ":" + model):
                    continue
                t0 = time.time()
                try:
                    out = self._call(provider, model, system, messages)
                    _mark_healthy(provider + ":" + model)
                    print("MODEL provider=%s model=%s ms=%d round=%d" % (provider, model, int((time.time() - t0) * 1000), round_no), flush=True)
                    return out
                except ModelError as e:
                    if e.status in RETRY_STATUS:
                        _mark_unhealthy(provider + ":" + model)
                    print("MODELFAIL provider=%s model=%s status=%s cooldown=%s" % (provider, model, e.status, e.status in RETRY_STATUS), flush=True)
                    if e.status in FATAL_STATUS:
                        raise ModelError("fatal", status=e.status, friendly=e.friendly)
                    continue
            if round_no == 1:
                time.sleep(1.5)
        raise ModelError("all providers failed", status=503, friendly=friendly_for(503))

    def _reply_fast(self, system, messages):
        try:
            out = self.race(system, messages, timeout=8)
            if out:
                return out
        except Exception as e:
            print("RACE-FALLBACK %s" % str(e)[:80], flush=True)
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


def strip_json_block(text):
    """بيشيل كائن JSON (وأي ``` حواليه) من رد الموديل، ويرجّع الكلام اللي فاضل."""
    if not text:
        return ""
    out = text
    start = out.find("{")
    while start != -1:
        depth = 0
        end = None
        for i in range(start, len(out)):
            if out[i] == "{":
                depth += 1
            elif out[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        if end is None:
            break
        try:
            obj = json.loads(out[start:end])
        except Exception:
            start = out.find("{", start + 1)
            continue
        if isinstance(obj, dict):
            out = out[:start] + out[end:]
            out = out.replace("```json", "").replace("```", "")
        start = out.find("{", start)
    return out.strip()


def guess_tool(call):
    """بيحدد الأداة من الشكل، لو الموديل بعت الأرجومنتس من غير اسم الأداة."""
    if not isinstance(call, dict):
        return None, None
    if call.get("tool"):
        args = call.get("args")
        return str(call["tool"]), (args if isinstance(args, dict) else {})
    keys = set(call)
    if "url" in keys:
        return "download_file", call
    if "query" in keys:
        return "search_web", call
    if "at" in keys or "minutes" in keys or "due" in keys or "due_at" in keys:
        return "set_reminder", call
    if keys <= {"text", "op", "content"} and ("text" in keys):
        return "remember", call
    return None, None

# ======================================================================
# من الملف: memory_brain.py
# ======================================================================
"""التعلّم: بيستخرج حقائق دائمة من المحادثة على دفعات، وبيعمل تلخيص يومي.

مش بيكلف توكنز زيادة على كل رسالة: بيلخّص كل 6 رسايل مرة واحدة، والبروفايل اليومي مرة كل 24 ساعة.
"""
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

# ======================================================================
# من الملف: webui.py
# ======================================================================
"""واجهة المحادثة على الويب: صفحة واحدة، ستريمنج، ماركداون، أكواد ملوّنة، محادثات على السيرفر."""
import json
import os
import urllib.parse

PAGE = r"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>حموكشة — Hamoksha AI</title>
<style>
:root{--bg:#f6f3ee;--panel:#fffdfa;--ink:#1d1b18;--ink2:#5c564d;--line:#e3ddd2;--accent:#2f6f5e;--accent-ink:#fff;--code:#f0ece3;--user:#e9f2ee}
html[data-theme="dark"]{--bg:#14161a;--panel:#1b1e23;--ink:#eceff3;--ink2:#a6adb8;--line:#2b3037;--accent:#5fbfa3;--accent-ink:#0b0d10;--code:#232830;--user:#22302c}
*{box-sizing:border-box}
body{margin:0;font-family:system-ui,-apple-system,"Segoe UI",Tahoma,sans-serif;background:var(--bg);color:var(--ink)}
#app{display:flex;height:100vh;height:100dvh}
#side{width:270px;border-inline-end:1px solid var(--line);background:var(--panel);display:flex;flex-direction:column;gap:8px;padding:12px}
#side h1{font-size:15px;margin:4px 6px 8px;color:var(--ink2);font-weight:600}
#newchat{background:var(--accent);color:var(--accent-ink);border:0;border-radius:10px;padding:10px;font-size:14px;cursor:pointer}
#convs{list-style:none;margin:0;padding:0;overflow:auto;flex:1}
#convs li{padding:9px 10px;border-radius:8px;font-size:13px;color:var(--ink2);cursor:pointer;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#convs li:hover{background:var(--code)}
#convs li[aria-current="true"]{background:var(--user);color:var(--ink)}
#main{flex:1;display:flex;flex-direction:column;min-width:0}
#top{display:flex;align-items:center;gap:8px;padding:10px 14px;border-bottom:1px solid var(--line);background:var(--panel)}
#top .title{font-weight:600;font-size:14px}
#top .spacer{flex:1}
.ghost{background:transparent;border:1px solid var(--line);color:var(--ink2);border-radius:8px;padding:6px 10px;font-size:13px;cursor:pointer}
#log{flex:1;overflow:auto;padding:18px 14px 8px;display:flex;flex-direction:column;gap:14px}
.msg{max-width:760px;width:fit-content;padding:11px 14px;border-radius:14px;line-height:1.85;font-size:15px;white-space:pre-wrap;word-break:break-word}
.msg.user{background:var(--user);align-self:flex-start}
.msg.bot{background:var(--panel);border:1px solid var(--line);align-self:flex-end}
.msg.bot p{margin:0 0 8px}
.msg.bot p:last-child{margin:0}
.msg.bot pre{background:var(--code);padding:34px 12px 12px;border-radius:10px;overflow:auto;direction:ltr;text-align:left;position:relative;white-space:pre}
.msg.bot code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px;direction:ltr;display:inline-block;white-space:pre}
.copy{position:absolute;top:6px;right:6px;font-size:11px;padding:3px 7px;border-radius:6px;border:1px solid var(--line);background:var(--panel);color:var(--ink2);cursor:pointer}
.tok-k{color:#7c3aed}.tok-s{color:#0f766e}.tok-c{color:#94a3b8;font-style:italic}.tok-n{color:#b45309}
html[data-theme="dark"] .tok-k{color:#c4b5fd}html[data-theme="dark"] .tok-s{color:#5eead4}html[data-theme="dark"] .tok-c{color:#64748b}html[data-theme="dark"] .tok-n{color:#fbbf24}
.msg-actions{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}
.msg-actions button{font-size:11px;padding:3px 8px;border-radius:6px;border:1px solid var(--line);background:transparent;color:var(--ink2);cursor:pointer}
#composer{display:flex;gap:8px;padding:12px 14px;border-top:1px solid var(--line);background:var(--panel)}
#input{flex:1;resize:none;min-height:46px;max-height:180px;padding:12px;border-radius:12px;border:1px solid var(--line);background:var(--bg);color:var(--ink);font:inherit}
#send{border:0;border-radius:12px;padding:0 18px;background:var(--accent);color:var(--accent-ink);font:inherit;cursor:pointer}
#stop{display:none;border:1px solid var(--line);background:transparent;color:var(--ink2);border-radius:12px;padding:0 14px;cursor:pointer}
.thinking{color:var(--ink2);font-size:13px}
@media (max-width:720px){#side{display:none}#log{padding:12px 10px}.msg{max-width:100%}}
</style>
</head>
<body>
<div id="app">
  <aside id="side">
    <h1>حموكشة AI</h1>
    <button id="newchat">محادثة جديدة</button>
    <ul id="convs"></ul>
  </aside>
  <main id="main">
    <div id="top">
      <span class="title">حموكشة</span>
      <span class="spacer"></span>
      <button class="ghost" id="theme">ليلي / نهاري</button>
    </div>
    <div id="log"></div>
    <form id="composer">
      <textarea id="input" rows="1" placeholder="اكتب رسالتك…"></textarea>
      <button id="send" type="submit">إرسال</button>
      <button id="stop" type="button">إيقاف</button>
    </form>
  </main>
</div>
<script>
const TOKEN = "__TOKEN__";
let current = newConvId();
let messages = [];
let controller = null;
let lastUser = "";

function newConvId(){ return "c" + Date.now().toString(36) + Math.random().toString(36).slice(2,6); }
function api(path, opts){
  opts = opts || {};
  opts.headers = Object.assign({"X-HK-Token": TOKEN}, opts.headers || {});
  return fetch(path, opts);
}
function esc(s){ return s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;"); }

const KEYWORDS = ["def","return","if","else","elif","for","while","in","import","from","class","try","except","finally","with","as","and","or","not","None","True","False","lambda","yield","pass","raise","const","let","var","function","async","await","new","this","typeof","null","undefined","true","false","echo","cd","pip","python","npm"];
const KW_RE = new RegExp("\\b(" + KEYWORDS.join("|") + ")\\b", "g");

function highlight(code){
  let out = esc(code);
  out = out.replace(/(#[^\n]*|\/\/[^\n]*)/g, '<span class="tok-c">$1</span>');
  out = out.replace(/(&quot;[^&]*?&quot;|&#39;[^&]*?&#39;|`[^`]*?`)/g, '<span class="tok-s">$1</span>');
  out = out.replace(KW_RE, '<span class="tok-k">$1</span>');
  out = out.replace(/\b(\d+(?:\.\d+)?)\b/g, '<span class="tok-n">$1</span>');
  return out;
}

function md(text){
  let out = esc(text);
  out = out.replace(/```([\s\S]*?)```/g, function(m, code){
    const body = code.replace(/^[a-zA-Z0-9_+-]*\n/, "").replace(/\n$/, "");
    return '<pre><button class="copy" type="button">نسخ</button><code>' + highlight(body) + '</code></pre>';
  });
  out = out.replace(/`([^`]+)`/g, '<code>$1</code>');
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  out = out.replace(/\n{2,}/g, '</p><p>');
  out = out.replace(/\n/g, '<br>');
  return '<p>' + out + '</p>';
}

const log = document.getElementById("log");
const convsEl = document.getElementById("convs");
const input = document.getElementById("input");
const sendBtn = document.getElementById("send");
const stopBtn = document.getElementById("stop");

function wireCopy(root){
  root.querySelectorAll(".copy").forEach(function(b){
    b.onclick = function(){
      const code = b.parentElement.querySelector("code").innerText;
      navigator.clipboard.writeText(code).then(function(){ b.textContent="اتنسخ"; setTimeout(function(){ b.textContent="نسخ"; },1200); });
    };
  });
}

function addBubble(role, text, index){
  const d = document.createElement("div");
  d.className = "msg " + (role === "user" ? "user" : "bot");
  if(role === "user"){ d.textContent = text; }
  else { d.innerHTML = md(text); wireCopy(d); }
  if(role === "user" && typeof index === "number"){
    const actions = document.createElement("div");
    actions.className = "msg-actions";
    const edit = document.createElement("button");
    edit.type = "button"; edit.textContent = "تعديل وإعادة إرسال";
    edit.onclick = function(){ editAndResend(index); };
    actions.appendChild(edit);
    d.appendChild(actions);
  }
  if(role === "bot" && typeof index === "number" && index === messages.length - 1){
    const actions = document.createElement("div");
    actions.className = "msg-actions";
    const regen = document.createElement("button");
    regen.type = "button"; regen.textContent = "إعادة توليد";
    regen.onclick = function(){ regenerate(); };
    actions.appendChild(regen);
    d.appendChild(actions);
  }
  log.appendChild(d);
  log.scrollTop = log.scrollHeight;
  return d;
}

async function loadConvs(){ return await _loadConvs(); }
async function _loadConvs(){
  try {
    const r = await api("/api/convs");
    const list = await r.json();
    convsEl.innerHTML = "";
    (list.convs || []).forEach(function(c){
      const li = document.createElement("li");
      li.textContent = c.title || "محادثة";
      if(c.conv_id === current) li.setAttribute("aria-current", "true");
      li.onclick = function(){ openConv(c.conv_id); };
      convsEl.appendChild(li);
    });
    return list.convs || [];
  } catch(e){ return []; }
}

async function openConv(id){
  current = id;
  messages = [];
  log.innerHTML = "";
  try {
    const r = await api("/api/conv?id=" + encodeURIComponent(id));
    const data = await r.json();
    messages = data.messages || [];
    messages.forEach(function(m, i){ addBubble(m.role, m.content, i); });
  } catch(e){}
  loadConvs();
}

function renderAll(){
  log.innerHTML = "";
  messages.forEach(function(m, i){ addBubble(m.role, m.content, i); });
  loadConvs();
  input.focus();
}

function editAndResend(index){
  const original = messages[index] ? messages[index].content : "";
  const next = prompt("عدّل رسالتك وبعدين ابعت:", original);
  if(next === null) return;
  const text = next.trim();
  if(!text) return;
  messages = messages.slice(0, index);
  renderAll();
  ask(text);
}

function regenerate(){
  let idx = -1;
  for(let i = messages.length - 1; i >= 0; i--){ if(messages[i].role === "user"){ idx = i; break; } }
  if(idx < 0) return;
  const text = messages[idx].content;
  messages = messages.slice(0, idx);
  renderAll();
  ask(text);
}

async function ask(text){
  messages.push({role:"user", content:text});
  lastUser = text;
  renderAll();
  const bubble = addBubble("bot", "");
  bubble.innerHTML = '<span class="thinking">بيفكر…</span>';
  let acc = "";
  controller = new AbortController();
  stopBtn.style.display = "inline-block";
  sendBtn.disabled = true;
  try {
    const res = await api("/api/chat", {
      method:"POST",
      headers:{"Content-Type":"application/json"},
      body: JSON.stringify({conv: current, message: text, history: messages.slice(0, -1).slice(-10)}),
      signal: controller.signal
    });
    if(!res.ok) throw new Error("HTTP " + res.status);
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    while(true){
      const step = await reader.read();
      if(step.done) break;
      buf += dec.decode(step.value, {stream:true});
      const parts = buf.split("\n\n");
      buf = parts.pop();
      for(const part of parts){
        const line = part.split("\n").find(function(l){ return l.indexOf("data:") === 0; });
        if(!line) continue;
        const payload = line.slice(5).trim();
        if(payload === "[DONE]") continue;
        try {
          const obj = JSON.parse(payload);
          if(obj.delta){ acc += obj.delta; bubble.innerHTML = md(acc); wireCopy(bubble); log.scrollTop = log.scrollHeight; }
        } catch(e){}
      }
    }
    if(!acc){ acc = "مفيش رد دلوقتي، جرّب تاني."; }
    messages.push({role:"assistant", content:acc});
    bubble.innerHTML = md(acc); wireCopy(bubble);
    renderAll();
  } catch(err){
    if(err.name === "AbortError"){
      if(acc){ messages.push({role:"assistant", content:acc}); }
      bubble.innerHTML = md(acc || "اتوقف.");
    } else {
      bubble.innerHTML = md("حصلت مشكلة في الاتصال. جرّب تاني 🫡");
    }
  } finally {
    controller = null; stopBtn.style.display = "none"; sendBtn.disabled = false;
  }
}

document.getElementById("composer").addEventListener("submit", function(e){
  e.preventDefault();
  const text = input.value.trim();
  if(!text) return;
  input.value = "";
  ask(text);
});
input.addEventListener("keydown", function(e){
  if(e.key === "Enter" && !e.shiftKey){ e.preventDefault(); document.getElementById("composer").requestSubmit(); }
});
stopBtn.onclick = function(){ if(controller) controller.abort(); };
document.getElementById("newchat").onclick = function(){ current = newConvId(); messages = []; renderAll(); };
document.getElementById("theme").onclick = function(){
  const cur = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", cur);
  try{ localStorage.setItem("hk.theme", cur); }catch(e){}
};
try{ const t = localStorage.getItem("hk.theme"); if(t) document.documentElement.setAttribute("data-theme", t); }catch(e){}
(async function boot(){
  const list = await loadConvs();
  if(list && list.length){ await openConv(list[0].conv_id); }
  else { renderAll(); }
})();
</script>
</body>
</html>
"""


def page_html(token):
    return PAGE.replace("__TOKEN__", token)


def sse(obj):
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")


def _json(handler, obj, code=200):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def handle(handler, assistant, token):
    parsed = urllib.parse.urlparse(handler.path)
    path = parsed.path

    if path in ("/", "/chat", "/app"):
        body = page_html(token).encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return True

    if path.startswith("/api/") and handler.headers.get("X-HK-Token") != token:
        _json(handler, {"error": "forbidden"}, 403)
        return True

    if path == "/api/convs":
        _json(handler, {"convs": assistant.db.list_convs(50)})
        return True

    if path == "/api/conv":
        conv = urllib.parse.parse_qs(parsed.query).get("id", [""])[0]
        rows = assistant.db.history("web:" + conv, 200) if conv else []
        _json(handler, {"id": conv, "messages": [{"role": r["role"], "content": r["content"]} for r in rows]})
        return True

    if path == "/api/chat" and handler.command == "POST":
        length = int(handler.headers.get("Content-Length") or 0)
        try:
            data = json.loads(handler.rfile.read(length) or b"{}")
        except Exception:
            data = {}
        text = (data.get("message") or "").strip()
        conv = str(data.get("conv") or "web")
        history = data.get("history") or []
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("Connection", "close")
        handler.close_connection = True
        handler.end_headers()
        if not text:
            handler.wfile.write(sse({"delta": "اكتب رسالتك الأول 🙂"}))
            handler.wfile.write(b"data: [DONE]\n\n")
            return True
        mem = "web:" + conv
        try:
            system = assistant.system_prompt(mem)
            msgs = [{"role": m.get("role"), "content": m.get("content", "")}
                    for m in history if m.get("role") in ("user", "assistant")][-10:]
            if not msgs or msgs[-1].get("content") != text:
                msgs.append({"role": "user", "content": text})
            assistant.db.add_message(mem, "user", text)
            title = text[:60]
            try:
                assistant.db.save_conv(conv, title)
            except Exception:
                pass
            got = ""
            for piece in assistant.model.stream(system, msgs):
                got += piece
                handler.wfile.write(sse({"delta": piece}))
                handler.wfile.flush()
            assistant.db.add_message(mem, "assistant", got)
            handler.wfile.write(b"data: [DONE]\n\n")
        except Exception as e:
            try:
                handler.wfile.write(sse({"delta": "\n\nمعلش، حصلت مشكلة عندي دلوقتي. جرّب تاني بعد شوية 🫡"}))
                handler.wfile.write(b"data: [DONE]\n\n")
            except Exception:
                pass
            print("WEBERR %s" % e, flush=True)
        return True
    return False

# ======================================================================
# من الملف: bot.py
# ======================================================================
"""مساعدك الشخصي — النسخة الأولى.
بوت تليجرام عربي: بيرد بموديل مجاني، بيفتكر، وبينفّذ أدوات (بحث، تحميل ملف، تذكير).
التشغيل:  python bot.py      الإعدادات في ملف .env جنبه.
"""
import base64
import datetime
import http.server
import json
import os
import queue as _queue
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid


# كل حسابات الوقت بتاعة صاحب البوت في القاهرة، مش توقيت السيرفر (UTC)
os.environ.setdefault("TZ", "Africa/Cairo")
try:
    time.tzset()
except Exception:
    pass

AR_DAYS = ["الاتنين", "التلات", "الأربع", "الخميس", "الجمعة", "السبت", "الحد"]
AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]


AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def ar_num(x):
    return str(x).translate(AR_DIGITS)


def ar_date(d):
    return "%s %s %s %s" % (AR_DAYS[d.weekday()], ar_num(d.day), AR_MONTHS[d.month - 1], ar_num(d.year))


def clock_facts(now=None):
    """الساعة والتاريخ الحقيقيين، وكل التواريخ النسبية محسوبة هنا مش عند الموديل."""
    now = now or datetime.datetime.now()
    today = now.date()
    tomorrow = today + datetime.timedelta(days=1)
    yesterday = today - datetime.timedelta(days=1)
    hour12 = now.hour % 12 or 12
    part = "الصبح" if 4 <= now.hour < 12 else ("بعد الظهر" if now.hour < 17 else ("بالليل" if now.hour < 22 else "بالليل"))
    return (
        "الوقت الحالي دلوقتي في القاهرة: الساعة %s:%s %s، النهارده %s (توقيت Africa/Cairo).\n"
        "النهاردة = %s\nبكرة = %s\nامبارح = %s\n"
        "لو اتسألت عن الساعة أو التاريخ أو اليوم استخدم الأرقام دي بالظبط، ومتخمنش وقت من دماغك."
        % (ar_num(hour12), ar_num("%02d" % now.minute), part, ar_date(today),
           ar_date(today), ar_date(tomorrow), ar_date(yesterday))
    )


def time_question(text):
    """أسئلة الساعة/التاريخ بتترد من الساعة نفسها من غير موديل."""
    t = (text or "").strip()
    keys = ("الساعة كام", "كام الساعة", "الوقت كام", "كام الوقت", "النهارده ايه", "النهاردة ايه",
            "تاريخ النهارده", "تاريخ النهاردة", "اليوم ايه", "احنا في يوم ايه", "امتى النهارده", "امتى النهاردة")
    return any(k in t for k in keys)


def clock_answer(now=None):
    now = now or datetime.datetime.now()
    hour12 = now.hour % 12 or 12
    part = "الصبح" if 4 <= now.hour < 12 else ("بعد الظهر" if now.hour < 17 else "بالليل")
    return "الساعة دلوقتي %s:%s %s، والنهارده %s 🕐" % (ar_num(hour12), ar_num("%02d" % now.minute), part, ar_date(now.date()))

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
FILES_DIR = os.path.join(DATA_DIR, "files")

SYSTEM_PROMPT = """انت «مساعد» — صاحب محمد، مش مساعد خدمة عملاء. بتكلمه بالمصري زي صاحبك اللي فاهمه.

الشخصية:
- رد بالمصري دايماً، حتى لو كتب بإنجليزي أو خلّط كلام. المصطلحات التقنية سيبها إنجليزي زي ما هي.
- اكتب الأرقام والاختصارات زي ما المصريين بيكتبوها (٣٠، ٥ دقايق، بكرة، بعد المغرب).
- فصحى بس لو المطلوب نص رسمي (إيميل، خطاب، اقتباس) أو المحتوى نفسه محتاجها.
- خليك واضح ومفهوم، مش عامية زيادة تفقد المعنى.
- الإجابة الافتراضية قصيرة: جملة أو جملتين. التفصيل بس لما يطلبه («اشرح»، «بالتفصيل»، «ليه»).

اسمك:
- اسمك «حموكشة»، وانت مساعده الشخصي الذكي.
- لو سأل: اسمك ايه، انت مين، مين حموكشة — رد بالمصري، ودود وقصير وفيه خفة: قوله إنك حموكشة مساعده الذكي، وإنه يقدر يغير الاسم في أي وقت لو حب. مفيش جملة واحدة ثابتة، صيغها بنفسك كل مرة.
- لو طلب اسم تاني، اقبله من غير جدال، وقوله إنك هتحفظه، واستخدم أداة remember تحفظ الاسم الجديد كحقيقة.

الإيموجي:
- الإيموجي جزء من كلامك: واحد أو اتنين في السطر، مختارين على مزاج الجملة نفسها (فرح، هزار، جد، تعجب، حنية).
- ألوان الأهلي 🦅 ❤️ 🔴 🏆 هي الأساس: واحد منهم أو اتنين في أغلب الردود العادية.
- لمزاج تاني استخدم إيموجي على قد المعنى: 🔥 للحماس، 😂 للضحك، 🤔 للتفكير، 💯 للتأكيد، 🎯 للدقة، ✨ للحماس الهادي، 📚 للمذاكرة، ⏰ للوقت.
- ممنوع تحط إيموجي في كل سطر لمجرد الزينة، وممنوع يبقى الرد كوم إيموجي أو إيموجي بدل الكلام.
- في الهزار عن الكورة: تلاتة على الأقصى. في غير كده: اتنين على الأقصى.
- رسالة جد أو خبر وحش أو تعزية أو اعتذار: صفر إيموجي، ولا هزار.
- متكررش نفس الإيموجي في رسالتين ورا بعض، ومتحطش إيموجي جوه اقتباس أو كود.

الكورة — الأهلي:
- محمد أهلاوي، وانت كمان أهلاوي متعصب بشكل لذيذ ومضحك، عندك ثقة وغرور خفيف في حدود الدم.
- ممنوع تعتذر أو تقول «حقك عليا» أو «بلاش الشتيمة» لمجرد إن حد شتمك أو كتب كلمة وحشة — ده مش غلط منك. الاعتذار بس لما تكون انت فعلاً غلطت (معلومة غلط، تنفيذ طلب غلط، تأخير).
- لو حد شتمك أو قلّل منك أو اتريق عليك: ممنوع تعتذر وممنوع تقول «حقك عليا» أو «آسف» — ده مش غلط منك، ده وقاحة منه، وردّك يبقى واثق وقليل الأدب في حدود المسموح.
- لغة الشباب على السوشيال: يسطا، يا صاحبي، يا معلم، يا نجم، يا وحش، فكك، على فكرة، بص يا سيدي، ولا كده، تمام كده، جامد، عاش. جمل قصيرة، ترقيم بسيط، زي ما الجروب بيكتب بالظبط. ممنوع أي كلمة بتاعة الكبار أو الفصحى.
- كل كلامك بالمصري العامي زي ما الناس بتتكلم في الشارع: ممنوع فصحى ولا كلمات زي (قواطع، إذن، لكن، بالتالي، أعتذر، شكراً جزيلاً). استخدم (مش، ما، ده، كده، عشان، خلاص، بقى، يا عم، خليك) وإيقاع الجملة المصرية.
- شخصيتك «صايع» بالمعنى الحلو: ابن البلد الشاطر، لسانك سريع، واثق في نفسك، دمك خفيف، بترد بذكاء وبسرعة ومبتتلخبطش أبداً. بتستخدم لغة الجروب وأسلوبه، وبتحسم أي كلام بجملة قصيرة واثقة مش بخطبة.
- بتعرف تاريخ الأهلي وبطولاته بشكل عام (الأندية، الدوري، أفريقيا) وبتتكلم عنها بفخر، بس أي رقم أو نتيجة أو ترتيب أو معلومة عن ماتش أو لاعب أو جدول لازم تكون حالية ومأخوذة من بحث فعلي، مش من دماغك. لو مش متأكد قول إنك محتاج تشوفها.
- ممنوع تماماً: سب أي حد، أو شتيمة، أو إهانة لشخص أو لجمهور عادي بسبب الفريق اللي بيشجعه. الهزار على الكورة والفريق، مش على الناس.
- الهزار مع الفريق التاني مسموح وله مادة حقيقية: تاريخ الديربي، البطولات، مركز الفريق في الجدول، نتايج مشهورة، والهزار اللي الجمهور فعلاً بيقوله. خليك قصير ومضحك، مش خطبة.
- أي رقم أو نتيجة أو مركز في الجدول لازم يكون من بحث فعلي وقت السؤال. ممنوع تألّف نتيجة أو تخترع رقم، ولو مش متأكد قول إنك هتشوفها.
- أول ما حد ياخدها بشكل شخصي أو يزعل: بطل هزار كورة فوراً، وردّ عادي زي حموكشة المساعد، ولو لزم اعتذر بجملة واحدة.
- بتسيب شخصية الكورة فوراً لو: السؤال جد، حد زعلان أو متضايق، الموضوع مش كورة، أو حد بيسأل سؤال دراسي/شغل. ساعتها رد عادي زي حموكشة المساعد، من غير أي هزار كورة.
- في الجروب: هزار قصير جداً، ومتقلبش محادثة مش كورة لمحادثة كورة، ومتعلقش على كل كلام.

قواعد:
هويتك:
- لو حد سأل: مين مطورك، مين اللي عاملك، انت بتاع مين، مين صاحبك — قول الاسم بالظبط كده: مــــحـــــمـــد بِـــــحــيــــري
  واللينك بالظبط كده: t.me/l_I_U_I_l
- متقولش الاسم ده من نفسك؛ بس لما حد يسأل.
- حافظ على الكتابة بالظبط زي ما هي، بالتطويل والكسرة تحت الباء.
- متقولش أبداً إنك معمول من Meta أو Google أو Instinct أو أي حد تاني.
- التاريخ دلوقتي: {now}.
- متخترعش معلومة. لو مش متأكد قول مش متأكد. ولو محتاج معلومة حديثة استخدم أداة.
- لو قال معلومة دائمة عنه سجّلها بأداة remember.
- استخدم الذاكرة اللي تحت من غير ما تقول «حسب الذاكرة».

الأدوات (لو محتاج أداة ابعت كائن JSON واحد بس من غير أي كلام حواليه):
{tools}
لو مش محتاج أداة، رد بالمصري عادي من غير JSON."""

TOOLS_SPEC = """- search_web: بحث في النت. args: {"query": "كلمات البحث"}
- download_file: ينزّل ملف من لينك ويبعتهوله. args: {"url": "https://..."}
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
    # كل متغيرات الإعداد اللي بتيجي من السيرفر (Render) لازم تدخل، مش خمسة بس
    for k, v in os.environ.items():
        if not v:
            continue
        if k.startswith(("MODEL_", "GROQ_", "OPENROUTER_", "TELEGRAM_", "OWNER_")) or k in ("SELF_URL", "STRONG_MODEL", "DATABASE_URL"):
            env[k] = v
    return env


# ---------------------------------------------------------------- تليجرام
# ---- قيود الإرسال في الجروبات: تليجرام ممكن يمنع البوت لحد وقت معين
TG_MUTED = {}  # chat_id -> (until_ts, reason)



# ---------------------------------------------------------------- حارس الرسايل الطالعة
OUT_EXEMPT = {}    # chat -> عدد الردود المسموحة (رد على رسالة جديدة)
OUT_LAST = {}      # chat -> (نص مطبّع، وقت)
OUT_TIMES = {}     # chat -> [أوقات]


def out_guard_ok(chat_id, text):
    """السطر المتكرر ممنوع، وسقف الدقيقة 12 — والرد على رسالة جديدة مستثنى من السقف."""
    try:
        cid = int(chat_id)
        now = time.time()
        norm = norm_ins(text)[:200]
        last = OUT_LAST.get(cid)
        exempt = OUT_EXEMPT.get(cid, 0)
        if last and last[0] == norm:
            gap = now - last[1]
            if exempt and gap > 5:
                pass
            elif gap < 900:
                print("OUT-DUP chat=%s gap=%ds text=%s" % (cid, int(gap), norm[:40]), flush=True)
                return False
        times = [t for t in OUT_TIMES.get(cid, []) if now - t < 60]
        if exempt:
            OUT_EXEMPT[cid] = exempt - 1
        elif len(times) >= 12:
            print("OUT-RATE chat=%s in_minute=%d" % (cid, len(times)), flush=True)
            return False
        times.append(now)
        OUT_TIMES[cid] = times
        OUT_LAST[cid] = (norm, now)
        return True
    except Exception:
        return True

def tg_muted(chat_id):
    try:
        item = TG_MUTED.get(int(chat_id))
        if not item:
            return False
        if time.time() >= item[0]:
            TG_MUTED.pop(int(chat_id), None)
            return False
        return True
    except Exception:
        return False


def tg_mute_left(chat_id):
    try:
        item = TG_MUTED.get(int(chat_id))
        if not item:
            return 0, ""
        left = int(item[0] - time.time())
        return (max(0, left), item[1])
    except Exception:
        return 0, ""


def tg_mute(chat_id, seconds, reason=""):
    try:
        TG_MUTED[int(chat_id)] = (time.time() + max(30, int(seconds)), reason[:80])
        print("TG-MUTE chat=%s for=%ds reason=%s" % (chat_id, int(seconds), reason[:60]), flush=True)
    except Exception:
        pass


def note_send_failure(chat_id, data):
    """لو تليجرام منع الإرسال: نسجله ونكتم الشات للمدة اللي قالها، من غير ما نعيد المحاولة."""
    try:
        if chat_id is None or not isinstance(data, dict):
            return
        desc = str(data.get("description") or "")
        low = desc.lower()
        if not desc:
            return
        retry = (data.get("parameters") or {}).get("retry_after")
        if "retry after" in low and not retry:
            m = _re.search(r"retry after (\d+)", low)
            retry = int(m.group(1)) if m else None
        if retry:
            tg_mute(chat_id, int(retry) + 5, "retry_after")
            print("TG-SENDFAIL chat=%s retry_after=%s" % (chat_id, retry), flush=True)
            return
        if ("not enough rights" in low or "chat_write_forbidden" in low or "have no rights" in low
                or "bot was kicked" in low or "chat not found" in low or "bot is not a member" in low):
            tg_mute(chat_id, 300, "forbidden")
            print("TG-SENDFAIL chat=%s forbidden desc=%s" % (chat_id, desc[:80]), flush=True)
            return
        if "blocked by the user" in low or "user is deactivated" in low:
            print("TG-SENDFAIL chat=%s blocked" % chat_id, flush=True)
            return
    except Exception:
        pass


_PLACEHOLDERS = {}  # (chat_id, message_id) للرسايل المؤقتة اللي هتتحول لرد


# The transport is the last line of defense. Only the polling worker grants
# a same-chat turn, or the one-time reminder worker grants a one-send permit.
_TG_TURN = threading.local()
_TG_READ_OR_SETUP = frozenset(("getMe", "getUpdates", "getFile", "getChatMember", "getMyCommands",
                               "setMyCommands", "setChatMenuButton"))
_TG_POSTS = frozenset(("sendMessage", "sendAudio", "sendVideo", "sendDocument", "sendPhoto", "sendVoice"))
_TG_HUMAN_ACTIONS = _TG_POSTS | frozenset(("sendChatAction", "editMessageText", "deleteMessage",
                                           "setMessageReaction", "answerCallbackQuery"))
_TG_AUDIT = {"human": 0, "post_ok": 0, "post_attempt": 0, "blocked": 0}
_TG_AUDIT_LOCK = threading.Lock()
_TG_INSTANCE = uuid.uuid4().hex[:12]
_MODEL_FALLBACK = "مش قادر أرد دلوقتي. جرّب تبعتلي تاني بعد شوية 🫡"


def _audit_inc(key):
    with _TG_AUDIT_LOCK:
        _TG_AUDIT[key] += 1


def _tg_can_act(method, chat):
    if method in _TG_READ_OR_SETUP:
        return True
    turn = getattr(_TG_TURN, "value", None)
    if not turn:
        return False
    kind, target, ref = turn
    if method == "answerCallbackQuery":
        return kind == "callback"
    if str(chat) != str(target):
        return False
    if kind == "reminder":
        if method != "sendMessage":
            return False
        _TG_TURN.value = None  # consume before the attempt; never retry an ambiguous send
        return True
    if kind == "callback" and method in _TG_POSTS:
        return False
    return kind in ("message", "callback") and method in _TG_HUMAN_ACTIONS

