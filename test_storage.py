"""SQLite stability: WAL, busy timeout, existing databases, concurrent hook I/O."""
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

import everthread as et


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="everthread-storage-")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, et, "HOME", et.HOME)
        et.HOME = Path(tmp.name)
        et.run("create", project="并发测试")
        et.run("save", project="并发测试", body="决定：保留旧记录。")

    def test_wal_and_busy_timeout_enabled(self):
        db = et.connect_db()
        try:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertGreaterEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 10000)
        finally:
            db.close()

    def test_reader_does_not_block_writer(self):
        dbfile = et.HOME / "memory.db"
        locked = threading.Event()
        release = threading.Event()
        reader_still_open = []
        errors = []

        def hold_reader():
            try:
                reader = sqlite3.connect(dbfile)
                try:
                    reader.execute("BEGIN")
                    reader.execute("SELECT body FROM notes").fetchall()
                    locked.set()
                    if not release.wait(8):
                        errors.append(TimeoutError("reader release timed out"))
                    reader_still_open.append(not errors)
                    reader.rollback()
                finally:
                    reader.close()
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)
                locked.set()

        thread = threading.Thread(target=hold_reader)
        thread.start()
        try:
            self.assertTrue(locked.wait(5))
            start = time.perf_counter()
            et.run("save", project="并发测试", body="并发写入：读事务进行中也应马上成功。")
            elapsed = time.perf_counter() - start
        finally:
            release.set()
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(reader_still_open, [True])
        # The reader releases at 8s if a lock bug blocks the writer, so a
        # 4s threshold still catches blocking while tolerating slow CI hosts.
        self.assertLess(elapsed, 4.0, f"writer waited {elapsed:.3f}s behind a reader")
        self.assertEqual(len(et.run("recall", project="并发测试")), 2)

    def test_writer_waits_for_short_concurrent_write(self):
        dbfile = et.HOME / "memory.db"
        locked = threading.Event()
        release = threading.Event()
        errors = []

        def hold_writer():
            try:
                other = sqlite3.connect(dbfile, timeout=10)
                try:
                    other.execute("BEGIN IMMEDIATE")
                    other.execute("UPDATE notes SET body=body WHERE id=1")
                    locked.set()
                    release.wait(5)
                    other.rollback()
                finally:
                    other.close()
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)
                locked.set()

        thread = threading.Thread(target=hold_writer)
        thread.start()
        timer = None
        try:
            self.assertTrue(locked.wait(5))
            timer = threading.Timer(0.4, release.set)
            timer.start()
            et.run("save", project="并发测试", body="等短写锁释放后写入成功。")
        finally:
            release.set()
            if timer is not None:
                timer.join()
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(et.run("recall", project="并发测试")), 2)

    def test_read_ops_do_not_wait_for_writer(self):
        dbfile = et.HOME / "memory.db"
        locked = threading.Event()
        release = threading.Event()
        writer_still_open = []
        errors = []

        def hold_writer():
            try:
                other = sqlite3.connect(dbfile, timeout=10)
                try:
                    other.execute("BEGIN IMMEDIATE")
                    other.execute("UPDATE notes SET body=body WHERE id=1")
                    locked.set()
                    if not release.wait(8):
                        errors.append(TimeoutError("writer release timed out"))
                    writer_still_open.append(not errors)
                    other.rollback()
                finally:
                    other.close()
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)
                locked.set()

        thread = threading.Thread(target=hold_writer)
        thread.start()
        try:
            self.assertTrue(locked.wait(5))
            start = time.perf_counter()
            listed = et.run("list")
            ctx = et.run("context", project="并发测试")
            recalled = et.run("recall", project="并发测试")
            profile = et.run("profile", project="并发测试")
            elapsed = time.perf_counter() - start
        finally:
            release.set()
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(writer_still_open, [True])
        # Same idea: a blocked read would wait out the writer's 8s timeout.
        self.assertLess(elapsed, 4.0, f"read ops waited {elapsed:.3f}s behind a writer")
        self.assertEqual(len(listed["notes"]), 1)
        self.assertIn("保留旧记录", ctx["text"])
        self.assertEqual(len(recalled), 1)
        self.assertIn("style", profile)

    def test_locked_legacy_db_keeps_safe_synchronous_mode(self):
        with tempfile.TemporaryDirectory(prefix="everthread-locked-legacy-") as folder:
            previous = et.HOME
            et.HOME = Path(folder)
            locked = threading.Event()
            release = threading.Event()
            errors = []
            try:
                legacy = sqlite3.connect(et.HOME / "memory.db")
                try:
                    legacy.execute("CREATE TABLE t(x INTEGER)")
                    legacy.commit()
                finally:
                    legacy.close()

                def hold_exclusive():
                    try:
                        conn = sqlite3.connect(et.HOME / "memory.db")
                        try:
                            conn.execute("BEGIN EXCLUSIVE")
                            locked.set()
                            release.wait(5)
                            conn.rollback()
                        finally:
                            conn.close()
                    except Exception as exc:  # pragma: no cover - reported below
                        errors.append(exc)
                        locked.set()

                thread = threading.Thread(target=hold_exclusive)
                thread.start()
                try:
                    self.assertTrue(locked.wait(5))
                    db = et.connect_db(timeout=0.05)
                finally:
                    release.set()
                    thread.join()
                try:
                    # SQLite synchronous=FULL is 2; must not drop to NORMAL (1) when WAL failed.
                    self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)
                    self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "delete")
                finally:
                    db.close()
                self.assertEqual(errors, [])
            finally:
                et.HOME = previous

    def test_existing_database_is_upgraded_without_losing_notes(self):
        with tempfile.TemporaryDirectory(prefix="everthread-legacy-") as folder:
            previous = et.HOME
            et.HOME = Path(folder)
            try:
                legacy = sqlite3.connect(et.HOME / "memory.db")
                try:
                    legacy.executescript("""
                        CREATE TABLE projects(name TEXT PRIMARY KEY, tags TEXT);
                        CREATE TABLE notes(id INTEGER PRIMARY KEY AUTOINCREMENT,
                            project TEXT, body TEXT, stamp TEXT);
                        INSERT INTO projects VALUES('旧会话','旧项目');
                        INSERT INTO notes VALUES(12,'旧会话','旧的决定仍然在','2026-01-01');
                    """)
                    self.assertEqual(legacy.execute("PRAGMA journal_mode").fetchone()[0].lower(), "delete")
                finally:
                    legacy.close()
                text = et.run("context", project="旧会话")["text"]
                self.assertIn("#12 旧的决定仍然在", text)
                check = sqlite3.connect(et.HOME / "memory.db")
                try:
                    self.assertEqual(check.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
                    self.assertEqual(check.execute("SELECT body FROM notes WHERE id=12").fetchone()[0],
                                     "旧的决定仍然在")
                finally:
                    check.close()
            finally:
                et.HOME = previous


if __name__ == "__main__":
    unittest.main()
