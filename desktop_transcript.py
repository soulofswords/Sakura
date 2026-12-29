"""Local Companion transcript, independent of the bounded LLM context and phone API."""
from contextlib import closing
from pathlib import Path
import sqlite3
import threading

from agent_history import redact_text


class DesktopTranscript:
    def __init__(self, directory, *, live=False):
        self.path = Path(directory) / "companion-chat.sqlite3"
        self._lock = threading.RLock()
        self.epoch = 0
        self._first_new_id = None
        self._live = live
        self._anchor = None

    def close(self):
        with self._lock:
            if self._anchor is not None:
                self._anchor.close()
                self._anchor = None

    def _start_journal(self):
        # A live reader keeps WAL from checkpointing on every connection close.
        # No cursor or transaction is shared between chat and history workers.
        if not self._live or self._anchor is not None:
            return
        anchor = sqlite3.connect(self.path, timeout=.2, check_same_thread=False)
        try:
            if anchor.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal":
                self._anchor = anchor
        except sqlite3.OperationalError:
            pass  # Another instance can hold the database in rollback mode.
        finally:
            if self._anchor is None:
                anchor.close()
                self._live = False

    def _open(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._start_journal()
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("CREATE TABLE IF NOT EXISTS dialogue (id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT NOT NULL, answer TEXT NOT NULL)")
        if self._first_new_id is None:
            # Live bubbles already appear in the window, including replies sent during startup.
            self._first_new_id = db.execute("SELECT coalesce(max(id),0)+1 FROM dialogue").fetchone()[0]
        return db

    def append(self, question, answer, epoch):
        if not all(isinstance(s, str) and s.strip() for s in (question, answer)):
            return
        with self._lock:
            if epoch != self.epoch:
                return
            with closing(self._open()) as db, db:
                db.execute("INSERT INTO dialogue(question,answer) VALUES (?,?)",
                           (redact_text(question), redact_text(answer)))

    def page(self, before=0):
        with self._lock, closing(self._open()) as db:
            stop = min(before or self._first_new_id, self._first_new_id)
            rows = db.execute("SELECT id,question,answer FROM dialogue WHERE id < ? ORDER BY id DESC LIMIT 26",
                              (stop,)).fetchall()
        messages = []
        for _, question, answer in reversed(rows[:25]):
            messages.extend(({"role": "user", "text": question}, {"role": "assistant", "text": answer}))
        return {"messages": messages, "before": rows[24][0] if len(rows) > 25 else 0}

    def clear(self):
        with self._lock, closing(self._open()) as db, db:
            self.epoch += 1
            db.execute("DELETE FROM dialogue")
            if self._anchor is not None:
                db.commit()
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()

    def forget(self, topic, words):
        wanted = words(topic)
        if not wanted:
            return
        with self._lock, closing(self._open()) as db, db:
            self.epoch += 1
            db.create_function("mentions", 1, lambda text: int(wanted <= words(text)))
            db.execute("DELETE FROM dialogue WHERE mentions(question) OR mentions(answer)")
            if self._anchor is not None:
                db.commit()
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
