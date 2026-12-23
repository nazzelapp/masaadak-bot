"""الذاكرة: كل حاجة بتتحفظ في ملف SQLite واحد، فمفيش حاجة بتضيع لو البوت قفل وفتح."""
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
