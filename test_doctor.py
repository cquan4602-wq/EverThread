"""Tests for 0.6.3: et_trace diagnostics, doctor self-check, online backup."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import bridge
import everthread as et


class DoctorTraceBackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="everthread-063-")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, et, "HOME", et.HOME)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        et.HOME = self.home

    # ---- helpers -------------------------------------------------------
    def send(self, text, turn, sid="S", stop=False, reply=None, host="Codex"):
        event = dict(
            session_id=sid, turn_id=str(turn), prompt=text,
            last_assistant_message=(reply if reply is not None else text),
            hook_event_name="Stop" if stop else "UserPromptSubmit",
        )
        return et.run("bridge", client=host, event=event)

    def traces(self):
        db = sqlite3.connect(et.HOME / "memory.db")
        db.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in db.execute("SELECT * FROM et_trace ORDER BY id")]
        finally:
            db.close()

    def last_trace(self):
        rows = self.traces()
        self.assertTrue(rows, "et_trace has no rows")
        return rows[-1]

    def cli(self, *args, home=None, stdin=None):
        env = {**os.environ, "EVERTHREAD_HOME": str(home if home is not None else et.HOME),
               "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run(
            [sys.executable, "-X", "utf8", et.__file__, *args],
            input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env, timeout=90,
        )

    def _seed_basic(self):
        et.run("create", project="宠物")
        et.run("create", project="网站")
        et.run("save", project="宠物", body="决定：主题色用墨绿。")
        et.run("save", project="网站", body="决定：首页主色用米白。")

    # ---- 1. missing DB is not created ----------------------------------
    def test_doctor_missing_db_creates_nothing_and_exits_zero(self):
        empty = self.root / "brand-new-dir"
        self.assertFalse(empty.exists())
        r = self.cli("doctor", "--json", home=empty)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertTrue({"env", "database", "connector", "status", "trace"} <= set(data))
        self.assertFalse(data["database"]["exists"])
        self.assertFalse(data["database"]["schema_ready"])
        self.assertFalse(data["database"]["trace_available"])
        self.assertFalse(data["trace"]["available"])
        self.assertFalse(empty.exists(), "doctor must not create EVERTHREAD_HOME or memory.db")
        r2 = self.cli("doctor", home=empty)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("不存在", r2.stdout)
        self.assertFalse(empty.exists())

    # ---- 2. initialized DB, JSON shape, no note bodies ------------------
    def test_doctor_json_initialized_db_hides_bodies(self):
        et.run("create", project="自检项目")
        sentinel = "DOCTOR-BODY-SENTINEL-7f3a"
        fake = "sk-test-doctor-000000000000000000000000"
        body=f"决定：{sentinel}；假凭据 {fake}"
        with self.assertRaises(ValueError):
            et.run("save", project="自检项目", body=body)
        # Simulate an older database containing a sensitive note.
        from contextlib import closing
        with closing(sqlite3.connect(et.HOME/"memory.db")) as db, db:
            db.execute("INSERT INTO notes(project,body) VALUES(?,?)", ("自检项目",body))
        r = self.cli("doctor", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        for key in ("env", "database", "connector", "status", "trace"):
            self.assertIn(key, data)
        db = data["database"]
        self.assertTrue(db["exists"])
        self.assertEqual(db["user_version"], 3)
        self.assertTrue(db["schema_ready"])
        self.assertTrue(db["trace_available"])
        self.assertIsInstance(db["counts"], dict)
        self.assertGreaterEqual(db["counts"].get("notes", 0), 1)
        for key in ("size_bytes", "wal_bytes", "shm_bytes", "journal_mode", "synchronous", "counts"):
            self.assertIn(key, db)
        self.assertEqual(data["env"]["python"], et.platform.python_version())
        self.assertNotIn(sentinel, r.stdout)
        self.assertNotIn(fake, r.stdout)

    # ---- 3. connector hashes: match / outdated / missing ----------------
    def test_doctor_connector_hashes(self):
        home = self.root / "conn-home"
        conn = home / "connector-0.6"
        (conn / "dsh").mkdir(parents=True)
        (home / "connected.json").write_text("{}", encoding="utf-8")
        for rel in et.CONNECTOR_FILES:
            target = conn / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(et.SOURCE_DIR / rel, target)
        with open(conn / "bridge.py", "ab") as fh:
            fh.write(b"\n# tampered copy\n")
        (conn / "index.html").unlink()
        data = et.doctor(home=home)
        report = data["connector"]
        self.assertTrue(report["connected_json_exists"])
        self.assertTrue(report["connector_dir_exists"])
        files = report["files"]
        self.assertEqual(set(files), set(et.CONNECTOR_FILES))
        self.assertEqual(len(files), 11)
        self.assertEqual(files["privacy.py"]["status"], "match")
        self.assertEqual(files["bridge.py"]["status"], "outdated")
        self.assertEqual(files["index.html"]["status"], "missing")
        self.assertIsNone(files["index.html"]["installed"])
        for rel in et.CONNECTOR_FILES:
            item = files[rel]
            self.assertRegex(item["source"], r"^[0-9a-f]{12}$", rel)
            if rel in ("bridge.py", "index.html"):
                continue
            self.assertEqual(item["status"], "match", rel)
            self.assertEqual(item["source"], item["installed"], rel)
            self.assertRegex(item["installed"], r"^[0-9a-f]{12}$", rel)
        self.assertRegex(files["bridge.py"]["installed"], r"^[0-9a-f]{12}$")
        self.assertNotEqual(files["bridge.py"]["source"], files["bridge.py"]["installed"])

    # ---- 4. required trace outcomes -------------------------------------
    def test_trace_outcomes_project_and_packet_chars(self):
        self._seed_basic()
        prompt = "宠物现在什么颜色"

        out = self.send(prompt + "，主题色怎么定", 1, sid="s-inj")
        self.assertTrue(out)
        row = self.last_trace()
        self.assertEqual((row["event"], row["outcome"], row["project"]), ("UserPromptSubmit", "injected", "宠物"))
        self.assertGreater(row["packet_chars"], 0)
        self.assertEqual(row["thread"], bridge.digest("s-inj"))
        self.assertNotIn("s-inj", str(row))

        self.send(prompt, 1, sid="s-dup")
        row = self.last_trace()
        self.assertEqual((row["outcome"], row["project"]), ("injected", "宠物"))
        # same thread + same project + same content on the next turn -> dedup
        self.send(prompt, 2, sid="s-dup")
        row = self.last_trace()
        self.assertEqual((row["event"], row["outcome"], row["project"]), ("UserPromptSubmit", "dedup", "宠物"))
        self.assertEqual(row["packet_chars"], 0)

        self.assertEqual(self.send("宠物这次别记", 3, sid="s-opt"), "")
        row = self.last_trace()
        self.assertEqual((row["outcome"], row["project"], row["packet_chars"]), ("skipped_optout", "", 0))

        self.assertEqual(self.send("宠物 密码 abc", 4, sid="s-sec"), "")
        row = self.last_trace()
        self.assertEqual((row["outcome"], row["project"], row["packet_chars"]), ("skipped_secret", "", 0))

        self.send("帮我看看这个函数为什么报错", 5, sid="s-none")
        row = self.last_trace()
        self.assertEqual((row["outcome"], row["project"], row["packet_chars"]), ("skipped_no_match", "", 0))

        self.assertIn("问一句", self.send("宠物和网站都看看", 6, sid="s-amb"))
        row = self.last_trace()
        self.assertEqual((row["outcome"], row["project"], row["packet_chars"]), ("skipped_ambiguous", "", 0))

        self.send("我先去吃饭啦", 7, sid="s-aside")
        row = self.last_trace()
        self.assertEqual((row["outcome"], row["project"], row["packet_chars"]), ("skipped_aside", "", 0))

        # saved_reply
        self.send("宠物现在什么颜色，主题色呢", 8, sid="s-stop")
        self.assertEqual(self.send("", 8, sid="s-stop", stop=True, reply="已确认使用墨绿。"), "")
        row = self.last_trace()
        self.assertEqual((row["event"], row["outcome"], row["project"], row["packet_chars"]),
                         ("Stop", "saved_reply", "宠物", 0))

        # skipped_reply_secret
        self.send("宠物现在什么颜色，主题色呢", 9, sid="s-stop2")
        self.assertEqual(self.send("", 9, sid="s-stop2", stop=True, reply="token=abcd1234efgh5678"), "")
        row = self.last_trace()
        self.assertEqual((row["event"], row["outcome"], row["project"], row["packet_chars"]),
                         ("Stop", "skipped_reply_secret", "", 0))

        outcomes = {r["outcome"] for r in self.traces()}
        required = {"injected", "dedup", "skipped_optout", "skipped_secret", "skipped_no_match",
                    "skipped_ambiguous", "skipped_aside", "saved_reply", "skipped_reply_secret"}
        self.assertTrue(required <= outcomes, outcomes)

    # ---- 4b. additional outcome paths -----------------------------------
    def test_trace_additional_outcomes(self):
        self._seed_basic()

        # skipped_empty / skipped_toolong
        self.send("   ", 1, sid="s-empty")
        self.assertEqual(self.last_trace()["outcome"], "skipped_empty")
        self.send("x" * 8001, 2, sid="s-long")
        self.assertEqual(self.last_trace()["outcome"], "skipped_toolong")

        # skipped_paused
        et.run("auto", paused=True)
        self.assertEqual(self.send("宠物现在什么颜色", 3, sid="s-paused"), "")
        row = self.last_trace()
        self.assertEqual((row["outcome"], row["project"], row["packet_chars"]), ("skipped_paused", "", 0))
        et.run("auto", paused=False)

        # skipped_disabled
        et.run("auto", settings={"write": False, "recall": False})
        self.assertEqual(self.send("宠物现在什么颜色", 4, sid="s-off"), "")
        self.assertEqual(self.last_trace()["outcome"], "skipped_disabled")
        et.run("auto", settings={"write": True, "recall": True})

        # skipped_dup_turn (same turn twice)
        self.send("宠物现在什么颜色", 5, sid="s-turn")
        self.send("宠物现在什么颜色", 5, sid="s-turn")
        row = self.last_trace()
        self.assertEqual((row["outcome"], row["project"]), ("skipped_dup_turn", "宠物"))

        # skipped_pause_cmd
        self.send("先不聊宠物了", 6, sid="s-pausecmd")
        self.assertEqual(self.last_trace()["outcome"], "skipped_pause_cmd")

        # write_only
        et.run("auto", settings={"recall": False})
        self.assertEqual(self.send("宠物现在什么颜色", 7, sid="s-wo"), "")
        row = self.last_trace()
        self.assertEqual((row["outcome"], row["project"], row["packet_chars"]), ("write_only", "宠物", 0))
        et.run("auto", settings={"recall": True})

        # stray Stop without a matching UserPromptSubmit turn gets its own outcome
        self.send("", 99, sid="s-stray", stop=True, reply="无人认领的回复")
        row = self.last_trace()
        self.assertEqual((row["event"], row["outcome"], row["project"], row["packet_chars"]),
                         ("Stop", "skipped_no_turn", "", 0))

        # reference_pick: two recent projects in one thread -> numbered choices
        self.send("宠物现在什么颜色", 1, sid="s-ref")
        self.send("网站现在什么颜色", 2, sid="s-ref")
        out = self.send("上次那个怎样了", 3, sid="s-ref")
        self.assertIn("pick ", out)
        row = self.last_trace()
        self.assertEqual((row["outcome"], row["project"], row["packet_chars"]), ("reference_pick", "", 0))

    # ---- 5. retention ----------------------------------------------------
    def test_trace_retention_keeps_latest_200(self):
        et.run("create", project="宠物")
        for i in range(225):
            self.send("宠物现在什么颜色", i + 1, sid="s-flood")
        rows = self.traces()
        self.assertEqual(len(rows), 200)
        ids = [r["id"] for r in rows]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(ids[-1], max(ids))
        self.assertGreaterEqual(min(ids), max(ids) - 200)

    # ---- 6. no prompt/reply/secret leakage ------------------------------
    def test_trace_and_doctor_never_leak_text_or_secrets(self):
        et.run("create", project="自检项目")
        s_prompt = "SENTINEL-PROMPT-4c2f9b"
        s_reply = "SENTINEL-REPLY-8a71d3"
        s_secret = "SENTINEL-SECRET-52e0c1"
        s_note = "SENTINEL-NOTE-91aa"
        fake_cred = "sk-proj-" + "a1b2c3d4e5f6g7h8i9j0k1l2m3n4"
        et.run("save", project="自检项目", body=f"决定：正文 {s_note} 只应留在 notes 里。")

        self.send(f"自检项目 记一下普通标记 {s_prompt}", 1, sid="s-leak1")
        self.send("", 1, sid="s-leak1", stop=True, reply=f"好的，已记下 {s_reply}")
        self.assertEqual(self.send(f"自检项目：密码是 {fake_cred}，还有 {s_secret}", 2, sid="s-leak2"), "")
        self.send("自检项目 还有什么其他注意事项吗", 3, sid="s-leak3")
        self.send("", 3, sid="s-leak3", stop=True, reply=f"token=abcd1234efgh5678 以及 {s_secret}")

        rows = self.traces()
        self.assertGreaterEqual(len(rows), 4)
        trace_text = "\n".join(" | ".join(str(v) for v in r.values()) for r in rows)
        for secret in (s_prompt, s_reply, s_secret, s_note, fake_cred, "abcd1234efgh5678", "s-leak"):
            self.assertNotIn(secret, trace_text)
        # raw session ids must not be stored; the digest is
        self.assertIn(bridge.digest("s-leak1"), trace_text)
        self.assertNotIn("s-leak1", trace_text)

        r = self.cli("doctor", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        for secret in (s_prompt, s_reply, s_secret, s_note, fake_cred, "abcd1234efgh5678", "s-leak"):
            self.assertNotIn(secret, r.stdout)
        self.assertTrue(data["trace"]["available"])
        self.assertGreaterEqual(len(data["trace"]["recent"]), 1)
        self.assertIn("summary", data["trace"])

    # ---- 7. online hot backup -------------------------------------------
    def test_backup_hot_integrity_and_refuse_overwrite(self):
        self._seed_basic()
        et.run("save", project="宠物", body="决定：备份记录三。")
        dbfile = et.HOME / "memory.db"
        outdir = self.root / "backup-out"
        outdir.mkdir()
        other = sqlite3.connect(dbfile, timeout=10)
        reader = sqlite3.connect(dbfile, timeout=10)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.execute("INSERT INTO notes(project,body) VALUES('宠物','未提交的写入不应出现在备份里')")
            reader.execute("BEGIN")
            reader.execute("SELECT COUNT(*) FROM notes").fetchall()
            result = et.backup_db(outdir, home=et.HOME)
        finally:
            reader.rollback(); reader.close()
            other.rollback(); other.close()
        self.assertEqual(result["integrity"], "ok")
        self.assertEqual(result["notes"], 3)
        target = Path(result["path"])
        self.assertTrue(target.is_file())
        self.assertEqual(target.parent, outdir)
        self.assertEqual([p.name for p in outdir.iterdir()], [target.name])
        self.assertEqual(target.stat().st_size, result["size_bytes"])
        check = sqlite3.connect(target)
        try:
            self.assertEqual(check.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            bodies = [r[0] for r in check.execute("SELECT body FROM notes")]
            self.assertEqual(len(bodies), 3)
            self.assertNotIn("未提交的写入不应出现在备份里", " ".join(bodies))
        finally:
            check.close()

        existing = self.root / "already-there.db"
        existing.write_bytes(b"keep-me")
        with self.assertRaises(ValueError):
            et.backup_db(existing, home=et.HOME)
        self.assertEqual(existing.read_bytes(), b"keep-me")

        fresh = self.root / "explicit-backup.db"
        r2 = et.backup_db(fresh, home=et.HOME)
        self.assertEqual(Path(r2["path"]), fresh)
        self.assertTrue(fresh.is_file())
        self.assertEqual(r2["integrity"], "ok")

        missing_home = self.root / "no-such-home"
        orphan = self.root / "should-not-exist.db"
        with self.assertRaises(ValueError):
            et.backup_db(orphan, home=missing_home)
        self.assertFalse(orphan.exists())
        self.assertFalse(missing_home.exists())

    def test_backup_legacy_source_keeps_journal_mode(self):
        home = self.root / "legacy-src"
        home.mkdir()
        dbfile = home / "memory.db"
        raw = sqlite3.connect(dbfile)
        try:
            raw.executescript("""
                CREATE TABLE projects(name TEXT PRIMARY KEY, tags TEXT);
                CREATE TABLE notes(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, body TEXT, stamp TEXT);
                INSERT INTO projects VALUES('旧项目','');
                INSERT INTO notes(project,body,stamp) VALUES('旧项目','旧记录一','2026-01-01 00:00:00');
                INSERT INTO notes(project,body,stamp) VALUES('旧项目','旧记录二','2026-01-02 00:00:00');
            """)
            self.assertEqual(raw.execute("PRAGMA journal_mode").fetchone()[0].lower(), "delete")
        finally:
            raw.close()
        outdir = self.root / "legacy-backup-out"
        outdir.mkdir()
        result = et.backup_db(outdir, home=home)
        self.assertEqual(result["integrity"], "ok")
        self.assertEqual(result["notes"], 2)
        target = Path(result["path"])
        self.assertTrue(target.is_file())
        self.assertEqual([p.name for p in outdir.iterdir()], [target.name])
        raw = sqlite3.connect(dbfile)
        try:
            self.assertEqual(raw.execute("PRAGMA journal_mode").fetchone()[0].lower(), "delete")
            self.assertEqual(raw.execute("SELECT COUNT(*) FROM notes").fetchone()[0], 2)
            self.assertEqual(raw.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='et_trace'").fetchone()[0], 0)
        finally:
            raw.close()
        self.assertFalse((home / "memory.db-wal").exists())
        self.assertFalse((home / "memory.db-shm").exists())

    # ---- 8. legacy DB: doctor is read-only, list upgrades ----------------
    def test_legacy_db_doctor_readonly_then_list_upgrades(self):
        home = self.root / "legacy-home"
        home.mkdir()
        dbfile = home / "memory.db"
        raw = sqlite3.connect(dbfile)
        try:
            raw.executescript("""
                CREATE TABLE projects(name TEXT PRIMARY KEY, tags TEXT);
                CREATE TABLE notes(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, body TEXT, stamp TEXT);
                INSERT INTO projects VALUES('旧会话','旧标签');
                INSERT INTO notes(project, body, stamp) VALUES('旧会话','旧决定仍然在','2026-01-01 00:00:00');
                INSERT INTO notes(project, body, stamp) VALUES('旧会话','旧约束仍然在','2026-01-02 00:00:00');
            """)
        finally:
            raw.close()
        before = dbfile.stat()
        data = et.doctor(home=home)
        after = dbfile.stat()
        self.assertTrue(data["database"]["exists"])
        self.assertFalse(data["database"]["schema_ready"])
        self.assertFalse(data["database"]["trace_available"])
        self.assertFalse(data["trace"]["available"])
        self.assertEqual(data["database"]["counts"].get("notes"), 2)
        self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)
        self.assertEqual(before.st_size, after.st_size)
        self.assertFalse((home / "memory.db-wal").exists())
        raw = sqlite3.connect(dbfile)
        try:
            tables = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")
                      if not r[0].startswith("sqlite_")}
        finally:
            raw.close()
        self.assertEqual(tables, {"projects", "notes"})

        previous = et.HOME
        et.HOME = home
        try:
            listed = et.run("list")
        finally:
            et.HOME = previous
        self.assertEqual(sorted(n["body"] for n in listed["notes"]), ["旧决定仍然在", "旧约束仍然在"])
        raw = sqlite3.connect(dbfile)
        try:
            tables = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("et_trace", tables)
            self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertEqual(raw.execute("SELECT COUNT(*) FROM notes").fetchone()[0], 2)
            self.assertEqual(raw.execute("SELECT id FROM notes ORDER BY id").fetchall(), [(1,), (2,)])
        finally:
            raw.close()

    # ---- 9. CLI smoke: doctor / doctor --json / backup --out ------------
    def test_cli_doctor_and_backup_smoke(self):
        et.run("create", project="命令行测试")
        et.run("save", project="命令行测试", body="决定：保留这条。")
        r = self.cli("doctor")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("EverThread 自检", r.stdout)
        self.assertIn("user_version 3", r.stdout)
        self.assertIn("数据库: 存在", r.stdout)
        r = self.cli("doctor", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["database"]["user_version"], 3)
        self.assertTrue(data["database"]["schema_ready"])
        outfile = self.root / "cli-backup.db"
        r = self.cli("backup", "--out", str(outfile))
        self.assertEqual(r.returncode, 0, r.stderr)
        result = json.loads(r.stdout)
        self.assertEqual(result["integrity"], "ok")
        self.assertEqual(result["notes"], 1)
        self.assertEqual(Path(result["path"]), outfile)
        self.assertTrue(outfile.is_file())
        # existing target is never silently overwritten
        r2 = self.cli("backup", "--out", str(outfile))
        self.assertNotEqual(r2.returncode, 0)
        self.assertTrue(outfile.is_file())

    # ---- 10. bridge.main error line only exposes exception class --------
    def test_bridge_main_error_hides_input(self):
        env = {**os.environ, "EVERTHREAD_HOME": str(self.home), "PYTHONDONTWRITEBYTECODE": "1"}
        secret_text = "SENTINEL-RAW-INPUT-3f9a"
        p = subprocess.run(
            [sys.executable, "-E", "-s", str(Path(bridge.__file__))],
            input="{not json " + secret_text, capture_output=True, text=True,
            encoding="utf-8", errors="replace", env=env, timeout=30,
        )
        self.assertEqual(p.stdout.strip(), "{}")
        self.assertIn("(JSONDecodeError)", p.stderr)
        self.assertNotIn(secret_text, p.stderr)
        self.assertFalse(self.home.exists() and (self.home / "memory.db").exists())

    # ---- 11. valid JSON event + run error must not create a missing DB -----
    _ERROR_CHILD = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, os.environ['REPO_UNDER_TEST'])\n"
        "import everthread, bridge\n"
        "everthread.HOME = Path(os.environ['EVERTHREAD_HOME'])\n"
        "def boom(*a, **k):\n"
        "    raise RuntimeError('boom')\n"
        "everthread.run = boom\n"
        "bridge.main()\n"
    )

    def _run_error_child(self, event, home):
        env = {**os.environ, "EVERTHREAD_HOME": str(home), "REPO_UNDER_TEST": str(et.SOURCE_DIR),
               "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run(
            [sys.executable, "-X", "utf8", "-c", self._ERROR_CHILD],
            input=json.dumps(event), capture_output=True, text=True, encoding="utf-8",
            errors="replace", env=env, timeout=60,
        )

    def test_bridge_main_valid_event_missing_db_creates_nothing(self):
        home = self.root / "missing-home"
        self.assertFalse(home.exists())
        event = {"session_id": "s-missing", "turn_id": "t-1",
                 "hook_event_name": "UserPromptSubmit", "prompt": "hello"}
        p = self._run_error_child(event, home)
        self.assertEqual(p.stdout.strip(), "{}")
        self.assertIn("(RuntimeError)", p.stderr)
        self.assertFalse(home.exists(), "error trace must not create EVERTHREAD_HOME or memory.db")
        self.assertFalse((home / "memory.db").exists())

    def test_bridge_main_error_writes_error_trace_for_existing_db(self):
        et.run("create", project="宠物")
        before = len(self.traces())
        event = {"session_id": "s-err-raw", "turn_id": "turn-raw-9",
                 "hook_event_name": "UserPromptSubmit", "prompt": "SENTINEL-BODY-5b1e"}
        p = self._run_error_child(event, et.HOME)
        self.assertEqual(p.stdout.strip(), "{}")
        self.assertIn("(RuntimeError)", p.stderr)
        self.assertNotIn("SENTINEL-BODY-5b1e", p.stderr)
        rows = self.traces()
        self.assertEqual(len(rows), before + 1)
        row = rows[-1]
        self.assertEqual((row["event"], row["outcome"], row["project"], row["reason"], row["packet_chars"]),
                         ("UserPromptSubmit", "error", "", "RuntimeError", 0))
        self.assertEqual(row["thread"], bridge.digest("s-err-raw"))
        blob = " | ".join(str(v) for v in row.values())
        for raw in ("s-err-raw", "turn-raw-9", "SENTINEL-BODY-5b1e"):
            self.assertNotIn(raw, blob)


if __name__ == "__main__":
    unittest.main()
