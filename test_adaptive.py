"""0.7.0: adaptive aliases, traceable credibility/links, reply privacy guard."""
import contextlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import everthread as et
import ledger
import privacy


class AdaptiveMemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="everthread-070-")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, et, "HOME", et.HOME)
        self.home = Path(tmp.name)
        et.HOME = self.home

    def send(self, text, turn, sid="S", stop=False, reply=None, client="Codex"):
        event = dict(session_id=sid, turn_id=str(turn), prompt=text,
                     last_assistant_message=reply if reply is not None else text,
                     hook_event_name="Stop" if stop else "UserPromptSubmit")
        return et.run("bridge", client=client, event=event)

    def last_trace(self):
        with contextlib.closing(sqlite3.connect(self.home/"memory.db")) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM et_trace ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row)

    def rows(self, sql, *args):
        with contextlib.closing(sqlite3.connect(self.home/"memory.db")) as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute(sql, args)]

    def aliases(self):
        return {a["alias"]: a for a in et.run("aliases")}

    # ---- Phase 1: adaptive aliases --------------------------------------
    def test_explicit_alias_learning_derivation_and_routing(self):
        et.run("create", project="EverThread")
        et.run("save", project="EverThread", body="决定：0.7.0 要做自适应记忆。")
        out = self.send("今天继续做 EverThread 吧，就那个小记忆插件。", 1, sid="a1")
        self.assertIn("自适应记忆", out)
        self.assertEqual(self.last_trace()["reason"], "match")
        aliases = self.aliases()
        self.assertIn("小记忆插件", aliases)
        self.assertEqual(aliases["小记忆插件"]["project"], "EverThread")
        self.assertFalse(aliases["小记忆插件"]["derived"])
        self.assertGreaterEqual(aliases["小记忆插件"]["explicit_count"], 1)
        self.assertTrue(aliases["小记忆"]["derived"])
        self.assertEqual(aliases["小记忆"]["project"], "EverThread")

        before = {k: (v["score"], v["explicit_count"]) for k, v in aliases.items()}
        out = self.send("小记忆那个项目，咱们继续优化一下。", 2, sid="a1")
        self.assertIn("自适应记忆", out)
        row = self.last_trace()
        self.assertEqual((row["outcome"], row["project"], row["reason"]), ("injected", "EverThread", "alias"))
        after = {k: (v["score"], v["explicit_count"]) for k, v in self.aliases().items()}
        self.assertEqual(before, after, "using an alias must not reinforce itself as evidence")

        # A derived-only candidate must not switch projects from a cold session.
        cold = self.send("小记忆那个项目怎么样", 1, sid="a2")
        self.assertNotIn("自适应记忆", cold)
        self.assertNotEqual(self.last_trace()["project"], "EverThread")
        # A full, explicitly taught alias may still route from a cold session.
        direct = self.send("小记忆插件那个项目怎么样", 1, sid="a3")
        self.assertIn("自适应记忆", direct)
        self.assertEqual(self.last_trace()["project"], "EverThread")

    def test_broad_alias_rejected_and_evidence_dedup_per_thread(self):
        et.run("create", project="EverThread")
        self.send("EverThread，就是插件。", 1, sid="b1")
        self.assertNotIn("插件", self.aliases())
        self.send("EverThread，就那个小记忆插件。", 2, sid="b1")
        self.send("EverThread，就那个小记忆插件。", 3, sid="b1")
        a = self.aliases()["小记忆插件"]
        self.assertEqual(a["explicit_count"], 1, "same thread must count once")
        self.assertEqual(a["score"], 2)
        self.send("EverThread，就那个小记忆插件。", 1, sid="b2")
        a = self.aliases()["小记忆插件"]
        self.assertEqual(a["explicit_count"], 2, "independent thread adds evidence")
        self.assertGreaterEqual(a["score"], 3)

    def test_user_denial_revokes_wrong_alias_then_recovers(self):
        et.run("create", project="EverThread")
        et.run("save", project="EverThread", body="决定：继续优化记忆。")
        self.send("EverThread，就那个小记忆插件。", 1, sid="c1")
        self.assertIn("继续优化记忆", self.send("小记忆那个项目，继续优化一下。", 2, sid="c1"))
        self.send("不是这个项目", 3, sid="c1")
        aliases = self.aliases()
        self.assertEqual(aliases["小记忆"]["state"], "denied")
        self.assertEqual(aliases["小记忆"]["score"], 0)
        out = self.send("小记忆那个项目，现在怎么样", 4, sid="c1")
        self.assertNotIn("继续优化记忆", out)
        self.assertNotEqual(self.last_trace()["project"], "EverThread")
        # A fresh explicit declaration is independent evidence and can recover from denial.
        self.send("EverThread，就那个小记忆插件。", 1, sid="c2")
        self.assertGreater(self.aliases()["小记忆插件"]["score"], 0)

    def test_high_score_alias_denied_is_suspended_until_explicit_again(self):
        project = "晨星剧场"
        et.run("create", project=project)
        et.run("save", project=project, body="决定：幕布用青色。")
        for i in range(3):
            self.send(f"{project}，就那个小记。", 1, sid=f"h{i}")
        before = self.aliases()["小记"]
        self.assertGreaterEqual(before["score"], 3)
        self.assertEqual(before["state"], "trusted")
        self.assertIn("幕布用青色", self.send("小记那个项目，咱们继续优化一下。", 2, sid="h0"))
        self.send("不是这个项目", 3, sid="h0")
        denied = self.aliases()["小记"]
        self.assertEqual(denied["state"], "denied")
        self.assertEqual(denied["confidence"], "已暂停")
        self.assertGreater(denied["score"], 0, "high score must not bypass explicit denial")
        out = self.send("小记那个项目，咱们继续优化一下。", 4, sid="h0")
        self.assertNotIn("幕布用青色", out)
        self.assertNotEqual(self.last_trace()["project"], project)
        # Another correction while suspended keeps it suspended.
        self.send("不是小记", 5, sid="h1")
        self.assertEqual(self.aliases()["小记"]["state"], "denied")
        # Explicit re-declaration in the same thread refreshes evidence order without inflating count.
        count = denied["explicit_count"]
        self.send(f"{project}，就那个小记。", 6, sid="h0")
        restored = self.aliases()["小记"]
        self.assertNotEqual(restored["state"], "denied")
        self.assertEqual(restored["explicit_count"], count)
        self.assertIn("幕布用青色", self.send("小记那个项目，咱们继续优化一下。", 7, sid="h0"))
        # Repeated same-thread deny/recover cycles must both refresh evidence order.
        for cycle in range(2):
            turn = 8 + cycle * 3
            self.assertIn("幕布用青色", self.send("小记那个项目，咱们继续优化一下。", turn, sid="h0"))
            self.send("不是这个项目", turn + 1, sid="h0")
            self.assertEqual(self.aliases()["小记"]["state"], "denied")
            self.send(f"{project}，就那个小记。", turn + 2, sid="h0")
            self.assertNotEqual(self.aliases()["小记"]["state"], "denied")

    def test_shared_alias_is_ambiguous_until_deleted(self):
        for project in ("寒江相机", "晨星剧场"):
            et.run("create", project=project)
            et.run("save", project=project, body=f"决定：{project}继续。")
        self.send("寒江相机，就那个小记。", 1, sid="d1")
        self.send("晨星剧场，也叫做小记。", 1, sid="d2")
        aliases = [(a["project"], a["state"]) for a in et.run("aliases") if a["alias"] == "小记"]
        self.assertEqual(sorted(aliases), [("寒江相机", "shared"), ("晨星剧场", "shared")])
        out = self.send("小记那个项目怎么样", 2, sid="d1")
        self.assertNotIn("寒江相机继续", out)
        self.assertNotIn("晨星剧场继续", out)
        self.assertEqual(self.last_trace()["project"], "")
        removed = et.run("aliases", action="delete", project="晨星剧场", alias="小记")
        self.assertEqual(removed["removed"], 1)
        aliases = {a["project"]: a for a in et.run("aliases") if a["alias"] == "小记"}
        self.assertNotIn("晨星剧场", aliases)
        self.assertEqual(aliases["寒江相机"]["project"], "寒江相机")
        out = self.send("小记那个项目怎么样", 3, sid="d1")
        self.assertIn("寒江相机继续", out)
        self.assertEqual(self.last_trace()["project"], "寒江相机")
        removed = et.run("aliases", action="reset")
        self.assertGreaterEqual(removed["removed"], 1)
        self.assertEqual(et.run("aliases"), [])

    def test_no_learning_from_assistant_sensitive_or_disabled(self):
        et.run("create", project="EverThread")
        et.run("save", project="EverThread", body="决定：保持简洁。")
        self.send("EverThread 现在怎么样", 1, sid="e1")
        self.send("", 1, sid="e1", stop=True, reply="EverThread，就那个小记忆插件。")
        self.assertNotIn("小记忆插件", self.aliases())
        self.send("EverThread，就那个小秘密，密码是 Abc123456xyz。", 2, sid="e2")
        self.assertNotIn("小秘密", self.aliases())
        self.send("EverThread，就那个小秘密，这次别记。", 3, sid="e3")
        self.assertNotIn("小秘密", self.aliases())
        et.run("auto", settings={"aliases": False})
        self.send("EverThread，就那个小记忆插件。", 4, sid="e4")
        self.assertNotIn("小记忆插件", self.aliases())
        et.run("auto", settings={"aliases": True})
        self.assertIn("保持简洁", self.send("EverThread 现在怎么样", 5, sid="e5"))

    def test_aliases_cli_lists_and_deletes(self):
        et.run("create", project="EverThread")
        self.send("EverThread，就那个小记忆插件。", 1, sid="f1")
        env = {**os.environ, "EVERTHREAD_HOME": str(self.home), "PYTHONDONTWRITEBYTECODE": "1"}
        p = subprocess.run([sys.executable, "-X", "utf8", "everthread.py", "aliases"],
                           capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        import json
        data = json.loads(p.stdout)
        self.assertEqual(data[0]["alias"], "小记忆插件")
        p = subprocess.run([sys.executable, "-X", "utf8", "everthread.py", "aliases",
                            "--action", "delete", "--project", "EverThread", "--alias", "小记忆插件"],
                           capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
        self.assertEqual(json.loads(p.stdout)["removed"], 1)

    # ---- Phase 2: credibility, evidence and links ------------------------
    def test_evidence_credibility_review_and_deny(self):
        project = "寒江相机"
        et.run("create", project=project)
        et.run("save", project=project, body="决定：主题色用墨绿。")
        et.run("save", project=project, body="可能下个版本做导出。")
        self.send(f"{project} 现在怎么样", 1, sid="ev1")
        self.send("", 1, sid="ev1", stop=True, reply="已修复：E731 已实测通过。")
        notes = et.run("list")["notes"]
        by_body = {n["body"]: n for n in notes}
        decision = by_body["决定：主题色用墨绿。"]
        idea = by_body["可能下个版本做导出。"]
        reply = [n for n in notes if n["origin"] == "助手回复"][0]
        self.assertEqual(decision["evidence_kind"], "user_decision")
        self.assertGreaterEqual(decision["credibility"], 85)
        self.assertEqual(idea["evidence_kind"], "unverified")
        self.assertEqual(self.rows("SELECT kind FROM et_evidence WHERE note=?", idea["id"])[0]["kind"],
                         "user_idea")
        self.assertLessEqual(idea["credibility"], 35)
        self.assertIn(reply["state"], ("助手转述", "待核实"))
        self.assertLessEqual(reply["credibility"], 30)
        ev = self.rows("SELECT kind,credibility FROM et_evidence WHERE note=?", reply["id"])[0]
        self.assertEqual(ev["kind"], "assistant_speculation")
        self.assertLessEqual(ev["credibility"], 25)

        # Confirming an assistant claim is user evidence; repeating recall is not.
        et.run("review", project=project, id=reply["id"], action="confirm")
        confirmed = [n for n in et.run("list")["notes"] if n["id"] == reply["id"]][0]
        self.assertEqual(confirmed["state"], "已确认")
        self.assertGreaterEqual(confirmed["credibility"], 90)
        before = self.rows("SELECT credibility FROM et_evidence WHERE note=?", reply["id"])[0]["credibility"]
        for _ in range(3):
            et.run("context", project=project)
            et.run("recall", project=project)
        after = self.rows("SELECT credibility FROM et_evidence WHERE note=?", reply["id"])[0]["credibility"]
        self.assertEqual(before, after)

        et.run("save", project=project, body="决定：导出格式用 PNG。")
        png = [n for n in et.run("list")["notes"] if "导出格式用 PNG" in n["body"]][0]
        self.assertIn("PNG", et.run("context", project=project)["text"])
        et.run("review", project=project, id=png["id"], action="deny")
        status = [n for n in et.run("list")["notes"] if n["id"] == png["id"]][0]
        self.assertEqual(status["state"], "已否定")
        self.assertEqual(status["credibility"], 0)
        self.assertNotIn("导出格式用 PNG", et.run("context", project=project)["text"])
        self.assertTrue(any("导出格式用 PNG" in n["body"] for n in et.run("recall", project=project)))
        et.run("review", project=project, id=png["id"], action="auto")
        self.assertIn("PNG", et.run("context", project=project)["text"])

    def test_failure_solution_links_conditions_and_project_isolation(self):
        project = "苔灯X7"
        other = "邻居项目"
        et.run("create", project=project)
        et.run("create", project=other)
        et.run("save", project=project, body="苔灯X7 离线导出失败：旧驱动下 GPU 并发会出现 E731 黑图。")
        et.run("save", project=project, body="已修复：E731 离线导出改用 CPU 串行，复测通过。")
        et.run("save", project=other, body="邻居项目 离线导出失败：旧驱动下 GPU 并发会出现 E731 黑图。")
        et.run("save", project=other, body="已修复：E731 邻居项目改用 ARM 串行，复测通过。")
        links = self.rows("SELECT project,relation,condition,status FROM et_link WHERE relation='failure_solution'")
        self.assertTrue(any(l["project"] == project and l["status"] == "active" for l in links))
        cond = [l["condition"] for l in links if l["project"] == project][0]
        self.assertIn("旧驱动", cond)
        self.assertIn("GPU", cond)
        self.assertIn("并发", cond)
        cross = self.rows("""SELECT COUNT(*) AS n FROM et_link l
            JOIN notes a ON a.id=l.source JOIN notes b ON b.id=l.target
            WHERE a.project<>b.project OR l.project<>a.project OR l.project<>b.project""")[0]["n"]
        self.assertEqual(cross, 0)
        text = et.run("context", project=project, focus="E731 黑图 导出失败")["text"]
        self.assertIn("【适用条件：", text)
        self.assertIn("旧驱动", text)
        self.assertIn("GPU", text)
        self.assertIn("CPU", text)
        self.assertNotIn("ARM", text)
        self.assertNotIn("邻居项目", text)

    def test_assistant_claim_is_not_verified_solution(self):
        project = "证据测试"
        et.run("create", project=project)
        et.run("save", project=project, body="导出失败：旧驱动下 GPU 并发出现 E888 黑图。")
        self.send(f"{project} 现在怎么样", 1, sid="claim1")
        self.send("", 1, sid="claim1", stop=True, reply="已修复：E888 改用 CPU 串行，已验证通过。")
        reply = [n for n in et.run("list")["notes"] if n["origin"] == "助手回复"][0]
        self.assertLessEqual(reply["credibility"], 30)
        self.assertIn(reply["state"], ("助手转述", "待核实"))
        links = self.rows("SELECT target FROM et_link WHERE project=? AND relation='failure_solution'", project)
        self.assertFalse(any(l["target"] == reply["id"] for l in links))
        self.assertEqual(self.rows("SELECT kind FROM et_evidence WHERE note=?", reply["id"])[0]["kind"],
                         "assistant_speculation")
        # Lifecycle: confirm makes it eligible; deny/mute/auto removes the link.
        et.run("review", project=project, id=reply["id"], action="confirm")
        active = self.rows("""SELECT target FROM et_link WHERE project=? AND relation='failure_solution'
            AND status='active'""", project)
        self.assertTrue(any(l["target"] == reply["id"] for l in active))
        for action in ("deny", "mute"):
            et.run("review", project=project, id=reply["id"], action="confirm")
            et.run("review", project=project, id=reply["id"], action=action)
            links = self.rows("SELECT target FROM et_link WHERE project=? AND relation='failure_solution'", project)
            self.assertFalse(any(l["target"] == reply["id"] for l in links), action)
        et.run("review", project=project, id=reply["id"], action="auto")
        links = self.rows("SELECT target FROM et_link WHERE project=? AND relation='failure_solution'", project)
        self.assertFalse(any(l["target"] == reply["id"] for l in links))
        et.run("review", project=project, id=reply["id"], action="confirm")
        snapshot = sorted(tuple(r) for r in self.rows("""SELECT project,source,target,relation,condition,status
            FROM et_link WHERE project=? ORDER BY project,source,target,relation,condition""", project))
        with contextlib.closing(sqlite3.connect(self.home/"memory.db")) as db:
            ledger.sync_links(db, project)
            db.commit()
        rebuilt = sorted(tuple(r) for r in self.rows("""SELECT project,source,target,relation,condition,status
            FROM et_link WHERE project=? ORDER BY project,source,target,relation,condition""", project))
        self.assertEqual(snapshot, rebuilt)

    def test_link_lifecycle_review_move_delete(self):
        a, b = "关联甲", "关联乙"
        et.run("create", project=a)
        et.run("create", project=b)
        et.run("save", project=a, body="导出失败：旧驱动 GPU 并发 E733 黑图。")
        et.run("save", project=a, body="已修复：E733 改用 CPU 串行，复测通过。")
        fix = [n for n in et.run("list")["notes"] if "CPU 串行" in n["body"] and n["project"] == a][0]
        self.assertTrue(self.rows("SELECT 1 FROM et_link WHERE project=? AND target=?", a, fix["id"]))
        et.run("review", project=a, id=fix["id"], action="mute")
        self.assertFalse(self.rows("SELECT 1 FROM et_link WHERE project=? AND target=?", a, fix["id"]))
        et.run("review", project=a, id=fix["id"], action="auto")
        self.assertTrue(self.rows("SELECT 1 FROM et_link WHERE project=? AND target=?", a, fix["id"]))
        et.run("move", project=b, id=fix["id"])
        self.assertFalse(self.rows("SELECT 1 FROM et_link WHERE project=? AND target=?", a, fix["id"]))
        self.assertFalse(self.rows("SELECT 1 FROM et_link WHERE project=? AND target=?", b, fix["id"]))
        et.run("move", project=a, id=fix["id"])
        self.assertTrue(self.rows("SELECT 1 FROM et_link WHERE project=? AND target=?", a, fix["id"]))
        et.run("delete", project=a, id=fix["id"])
        self.assertFalse(self.rows("SELECT 1 FROM et_link WHERE project=? AND target=?", a, fix["id"]))

    # ---- Phase 4 partial: reply guard vs coding replies ------------------
    def test_reply_guard_allows_code_and_placeholder_json_but_blocks_real_secret(self):
        project = "寒江相机"
        et.run("create", project=project)
        et.run("save", project=project, body="决定：快门静音。")
        self.send(f"{project} 现在怎么样", 1, sid="p1")
        reply = "循环示例：" + "{a}" * 13 + ' 接口示例：{"token":"example","user":"alice"} mock 返回：{"password":"demo"}'
        self.assertFalse(privacy.sensitive_reply(reply))
        self.assertTrue(privacy.sensitive(reply), "prompt guard stays strict")
        self.send("", 1, sid="p1", stop=True, reply=reply)
        self.assertEqual(self.last_trace()["outcome"], "saved_reply")
        self.assertTrue(any(reply in n["body"] for n in et.run("recall", project=project)))
        self.send(f"{project} 现在怎么样", 2, sid="p2")
        self.send("", 2, sid="p2", stop=True, reply="token=abcd1234efgh5678")
        self.assertEqual(self.last_trace()["outcome"], "skipped_reply_secret")
        self.send(f"{project} 现在怎么样", 3, sid="p3")
        self.send("", 3, sid="p3", stop=True, reply='{"token":"real-s3cr3t-9988"}')
        self.assertEqual(self.last_trace()["outcome"], "skipped_reply_secret")
        self.send(f"{project} 接口示例：{{\"token\":\"example\"}}", 4, sid="p4")
        self.assertEqual(self.last_trace()["outcome"], "skipped_secret")
        bad_replies = [
            '{"token":"real-s3cr3t-9988"',
            "{'password': 'hunter2-real'}",
            '{"note":"ok"} ' * 30 + '{"token":"hidden-after-thirty"}',
            ' '.join('{"token":"example"}' for _ in range(30)) + ' {"password":"final-real"}',
        ]
        for i, bad in enumerate(bad_replies):
            with self.subTest(bad=bad[:30]):
                self.assertTrue(privacy.sensitive_reply(bad))
                self.send(f"{project} 现在怎么样", 10 + i, sid=f"pq{i}")
                self.send("", 10 + i, sid=f"pq{i}", stop=True, reply=bad)
                self.assertEqual(self.last_trace()["outcome"], "skipped_reply_secret")
        self.assertFalse(privacy.sensitive_reply("示例代码：password = get_password(); token = os.environ['TOKEN']"))
        # Every structured key, including idtoken/privatekey, and escaped JSON fields/values.
        import json as _json
        for key in sorted(privacy._KEYS):
            with self.subTest(key=key):
                self.assertTrue(privacy.sensitive_reply(_json.dumps({key: "actual-secret-value-123"})), key)
        for raw_key in ("idToken", "privateKey", "apiKey", "access_token", "client-secret"):
            self.assertTrue(privacy.sensitive_reply('{"' + raw_key + '":"actual-secret-value-123"}'), raw_key)
        self.assertTrue(privacy.sensitive_reply(r'{"\u0074oken":"actual-secret-9988"}'))
        self.assertTrue(privacy.sensitive_reply(r'{"token":"\u0072eal-secret-9988"}'))

    # ---- Migration --------------------------------------------------------
    def test_upgrade_from_064_schema_backfills_evidence(self):
        home = Path(tempfile.mkdtemp(prefix="everthread-064-upgrade-"))
        self.addCleanup(__import__("shutil").rmtree, home, True)
        old = sqlite3.connect(home/"memory.db")
        try:
            old.executescript("""
                CREATE TABLE projects(name TEXT PRIMARY KEY, tags TEXT);
                CREATE TABLE notes(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, body TEXT, stamp TEXT);
                INSERT INTO projects VALUES('旧项目','');
                INSERT INTO notes(project,body,stamp) VALUES('旧项目','决定：旧记录保留。','2026-01-01 00:00:00');
                PRAGMA user_version=2;
            """)
        finally:
            old.close()
        previous = et.HOME
        et.HOME = home
        try:
            listed = et.run("list")
            self.assertEqual(len(listed["notes"]), 1)
            self.assertEqual(listed["notes"][0]["body"], "决定：旧记录保留。")
            with contextlib.closing(sqlite3.connect(home/"memory.db")) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM et_evidence").fetchone()[0], 1)
                kind = db.execute("SELECT kind FROM et_evidence").fetchone()[0]
                self.assertEqual(kind, "user_decision")
                self.assertEqual(db.execute("SELECT COUNT(*) FROM et_alias").fetchone()[0], 0)
        finally:
            et.HOME = previous


if __name__ == "__main__":
    unittest.main()
