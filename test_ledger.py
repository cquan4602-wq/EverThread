import contextlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
import everthread as et
from audit_memory import run_audit


class LedgerTests(unittest.TestCase):
    a,b="银河手帐","春日花店"

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr,et,"HOME",et.HOME)
        et.HOME=Path(tmp.name)
        for p in (self.a,self.b):
            et.run("create",project=p)

    def save(self,s,p=None):
        et.run("save",project=p or self.a,body=s)
        return et.run()["notes"][0]["id"]

    def packet(self):
        return et.run("context",project=self.a)["text"]

    def review(self,i,action):
        et.run("review",id=i,action=action,project=self.a)

    def event(self,i,text,sid="a",kind="UserPromptSubmit"):
        return et.run("bridge",client="Codex",event=dict(hook_event_name=kind,
            session_id=sid,turn_id=str(i),prompt=text,last_assistant_message=text))

    def test_audit(self):
        self.assertEqual([k for k,v in run_audit().items() if not v],[])

    def test_review_and_later_change(self):
        old=self.save("导出格式是 JPG。")
        self.save("导出格式是 PNG。")
        self.assertIn("待确认",self.packet())
        self.review(old,"confirm")
        self.assertIn("JPG",self.packet())
        self.assertNotIn("PNG",self.packet())
        self.review(old,"auto")
        self.assertIn("待确认",self.packet())
        self.review(old,"confirm")
        self.save("导出格式改为 AVIF。")
        self.assertNotIn("JPG",self.packet())
        self.assertIn("AVIF",self.packet())

    def test_mute_does_not_resurrect(self):
        x=self.save("主题色用黄色，必须保留水印。")
        et.run("pin",project=self.a,id=x,pinned=True)
        y=self.save("主题色改成绿色。")
        self.review(y,"mute")
        self.assertNotRegex(self.packet(),"绿色|黄色")
        self.assertIn("必须保留水印",self.packet())
        self.review(y,"auto")
        self.assertIn("绿色",self.packet())
        self.assertEqual(len(et.run("recall",project=self.a)),2)

    def test_cross_project_move_and_delete(self):
        x=self.save("主题色是粉色。")
        with self.assertRaises(ValueError):
            et.run("review",id=x,project=self.b,action="mute")
        self.review(x,"confirm")
        et.run("move",id=x,project=self.b)
        self.assertEqual(et.run()["notes"][0]["action"],"auto")
        self.assertNotIn("粉色",self.packet())
        self.review_move_cleanup(x)

    def review_move_cleanup(self,x):
        et.run("review",id=x,action="mute",project=self.b)
        et.run("delete",id=x)
        with contextlib.closing(sqlite3.connect(et.HOME/"memory.db")) as db:
            for table in ("et_review","et_source","et_labels"):
                self.assertFalse(db.execute("SELECT 1 FROM "+table).fetchone())

    def test_sleep_switch(self):
        self.save("海边散步。")
        self.save("禁止上传病历。")
        with contextlib.closing(sqlite3.connect(et.HOME/"memory.db")) as db,db:
            db.execute("UPDATE notes SET stamp=datetime('now','-31 days')")
        self.assertNotIn("散步",self.packet())
        self.assertIn("禁止上传",self.packet())
        et.run("auto",settings={"sleep":False})
        self.assertIn("散步",self.packet())

    def test_assistant_not_proof(self):
        self.save("E491 文件同步失败。")
        self.event(1,self.a+"回顾进度")
        self.event(1,"已解决：E491 改动后复测通过。",kind="Stop")
        text=self.packet()
        self.assertIn("助手未核",text)
        self.assertIn("勿原样重试",text)
        self.assertNotIn("已有后续做法",text)
        self.review(et.run()["notes"][0]["id"],"confirm")
        self.assertIn("已有后续做法",self.packet())

    def test_agent_change_claim_with_tail_is_not_kept(self):
        self.save("决定：主题色用墨绿。")
        self.event(1, self.a+"看看主题色")
        self.event(1, "主题色改成大红，已经生效。", kind="Stop")
        text=self.packet()
        self.assertIn("墨绿",text)
        self.assertNotIn("大红",text)

    def test_agent_change_variants_blocked_without_dropping_engineering_notes(self):
        self.save("决定：主题色用墨绿。")
        blocked=(
            "主题色已设为大红，生效了。",
            "主题色现在是大红色，已生效。",
            "我把主题色设成了大红，已经生效。",
            "配色改成大红，已经生效。",
        )
        kept=(
            "请确认数据库迁移前已做好备份。",
            "以后连接数据库请走只读账号。",
            "连接池不再复用已关闭的数据库句柄。",
            "已修复 E512：端口冲突，改为自动检测空闲端口。",
            "数据库查询慢的最终原因是缺少索引。",
            "我已查明主题色闪烁的原因，不再依赖异步加载。",
        )
        for i,reply in enumerate(blocked,1):
            with self.subTest(blocked=reply):
                self.event(i, self.a+"看看情况")
                self.event(i, reply, kind="Stop")
        text=self.packet()
        self.assertIn("墨绿",text)
        self.assertNotIn("大红",text)
        for i,reply in enumerate(kept,len(blocked)+1):
            with self.subTest(kept=reply):
                self.event(i, self.a+"查一下记录")
                self.event(i, reply, kind="Stop")
        text=self.packet()
        for snippet in ("做好备份","只读账号","数据库句柄","自动检测空闲端口","缺少索引","异步加载"):
            self.assertIn(snippet,text)
        self.assertIn("助手未核",text)

    def test_negative(self):
        for s in ("未验证","not verified","未经证实"):
            self.assertEqual(et.memory.classify(s),"待验证")
        for s in ("未通过","unresolved","not fixed"):
            self.assertEqual(et.memory.classify(s),"失败经验")

    def test_scope_and_immediate_override(self):
        self.save("测试环境端口为 8010。")
        self.save("生产环境端口是 8020。")
        self.save("主题色用蓝色。禁止上传。")
        self.save("主题色改成红色。",self.b)
        self.event(1,self.a+"回顾进度")
        self.event(1,self.b+"回顾进度","b")
        packet=self.event(2,"主题色改成红色。")
        self.assertNotIn("蓝色",packet)
        for s in ("禁止上传","8010","8020",self.a):
            self.assertIn(s,packet)
        self.assertNotIn(self.a,self.event(2,"继续回顾进度","b"))
        self.assertIn("红色",self.packet())
