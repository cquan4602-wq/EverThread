import json
import tempfile
import unittest
from pathlib import Path

import everthread as et
from connect import change, PLUGIN


class Automatic(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr,et,"HOME",et.HOME)
        et.HOME=Path(tmp.name)/"本地 记忆"
        self.root=Path(tmp.name)
        et.run("create", project="桌面宠物",style="耐心老师")
        et.run("create", project="个人网站",tags="个人站点")
        et.run("save",project="桌面宠物",body="决定：走路动画需要四帧。")
        et.run("save",project="个人网站",body="下一步：发布网站。")

    def send(self,text,turn,session="A",host="Codex",stop=False):
        return et.run("bridge",client=host,event=dict(session_id=session,turn_id=str(turn),
            prompt=text,last_assistant_message=text,hook_event_name="Stop" if stop else "UserPromptSubmit"))

    def test_switch_and_return(self):
        self.assertIn("四帧",self.send("继续做桌宠",1))
        self.assertIn("日常",self.send("让它跑起来",2))
        self.assertNotIn("四帧",self.send("回到个人网站",3))
        self.send("走路动画已完成",2,stop=True)
        text=self.send("小家伙现在怎么样啦",4)
        self.assertIn("已完成",text)
        self.assertNotIn("发布网站",text)
        self.assertIn("例子",text)

    def test_unmatched_ambiguous_private(self):
        self.assertNotIn("四帧",self.send("今天天气怎样",1))
        self.assertIn("问一句",self.send("个人网站和桌面宠物",2))
        self.assertFalse(self.send("桌面宠物这次别记",3))
        self.assertFalse(self.send("个人网站密码 abc",4))
        self.send("随意回复",4,stop=True)
        self.assertEqual(len(et.run()["notes"]),2)

    def test_duplicate_and_pause(self):
        self.send("桌面宠物",1)
        self.send("桌面宠物",1)
        self.send("已完成",1,stop=True)
        self.send("已完成",1,stop=True)
        self.assertEqual(len(et.run()["notes"]),4)
        et.run("auto",paused=True)
        self.assertFalse(self.send("个人网站",2))
        et.run("auto",paused=False)
        self.send("继续",3)
        self.assertEqual(len(et.run()["notes"]),4)

    def test_sessions_and_hosts(self):
        self.send("做桌面宠物",1)
        self.send("继续改",2,"B")
        self.send("继续改",3,host="DeepSeek Harness")
        self.assertEqual(len(et.run()["notes"]),3)
        self.assertIn("四帧",self.send("做桌面宠物",4,host="DeepSeek Harness"))

    def test_new_and_similarity(self):
        self.send("想做一个音乐播放器",1)
        self.send("决定：播放队列采用随机顺序。",1,stop=True)
        self.assertIn("音乐播放器",et.run()["projects"])
        self.send("个人网站",2)
        self.assertIn("随机顺序",self.send("播放队列采用什么顺序",3))

    def test_install_restore(self):
        codex=self.root/"codex"
        desktop=self.root/"desktop"
        desktop.mkdir()
        codex.mkdir()
        c=codex/"hooks.json"
        m=desktop/"package.json"
        c.write_bytes(b'{"hooks":{"Stop":[{"hooks":[{"command":"keep"}]}]}}')
        m.write_bytes(b'{"dependencies":{},"dsh":{"profile":{"bundles":[]}}}')
        before=(c.read_bytes(),m.read_bytes())
        def do(op):return change(op,et.HOME,codex,desktop)
        do("on")
        link=desktop/"node_modules"/PLUGIN
        self.assertTrue((link/"index.js").exists())
        self.assertEqual(len(json.loads(c.read_bytes())["hooks"]["Stop"]),2)
        do("on")
        do("off")
        self.assertFalse(link.exists())
        self.assertEqual(before,(c.read_bytes(),m.read_bytes()))
        do("on")
        obj=json.loads(m.read_bytes())
        obj["extra"]="keep"
        m.write_text(json.dumps(obj))
        do("off")
        self.assertEqual(json.loads(m.read_bytes())["extra"],"keep")

    def test_agent_choice(self):
        import re
        self.send("回到桌宠",1)
        self.send("回到个人网站",2)
        hint=self.send("上次那个怎样了",3)
        self.assertNotIn("四帧",hint)
        self.assertNotIn("发布网站",hint)
        code=re.search(r"pick ([0-9a-f]+)",hint)[1]
        packet=et.run("pick",code=code,number=2)
        self.assertIn("四帧",packet)
        self.assertNotIn("发布网站",packet)
        with self.assertRaises(ValueError):
            et.run("pick",code=code,number=1)
        self.send("动画已验证",3,stop=True)
        self.assertIn("动画已验证",et.run("context",project="桌面宠物")["text"])
        self.assertNotIn("pick ",self.send("上次那个",5,session="B"))

    def test_named(self):
        self.send("帮我做一个叫 StarNote 的项目",1)
        self.send("新建一个叫番茄钟的项目",2)
        self.send("新建会话：学习Python",3)
        self.assertTrue({"StarNote","番茄钟","学习Python"}<=set(et.run()["projects"]))

    def test_read_only(self):
        et.run("auto",settings={"write":False})
        self.assertIn("四帧",self.send("桌宠要用什么",1))
        self.send("新答案",1,stop=True)
        self.send("帮我做一个音乐播放器",2)
        self.assertEqual(len(et.run()["notes"]),2)
        self.assertNotIn("音乐播放器",et.run()["projects"])

    def test_write_only_and_disabled(self):
        et.run("auto",settings={"recall":False})
        self.assertFalse(self.send("帮我部署个人网站",1))
        self.send("部署完毕",1,stop=True)
        self.assertEqual(len(et.run()["notes"]),4)
        et.run("auto",settings={"write":False})
        self.assertFalse(self.send("个人网站",2))
        self.assertEqual(len(et.run()["notes"]),4)

    def test_off_during_turn(self):
        self.send("桌宠",1)
        et.run("auto",settings={"write":False})
        et.run("auto",settings={"write":True,"create":False})
        self.send("回复丢弃",1,stop=True)
        self.send("新建一个叫星河的项目",2)
        self.assertNotIn("星河",et.run()["projects"])
        self.assertEqual(len(et.run()["notes"]),3)

    def test_task_check(self):
        self.assertNotIn("验收条件",self.send("桌宠是什么颜色",1))
        self.assertIn("验收条件",self.send("重构桌宠动画",2))
        et.run("auto",settings={"check":False})
        self.assertNotIn("验收条件",self.send("重构桌宠动画",3))

    def test_quality_and_size(self):
        et.run("save",project="桌面宠物",body="颜色改成浅绿色。")
        et.run("pin",project="桌面宠物",id=3,pinned=True)
        for n in range(35):
            et.run("save",project="桌面宠物",body=f"第{n}张背景图片的尺寸是 300 x 600，素材已经下载。")
        et.run("auto",settings={"write":False})
        light=self.send("桌宠呢",1)
        et.run("auto",settings={"adaptive":False})
        normal=self.send("桌宠呢",2)
        self.assertLess(len(light),len(normal))
        for s in (light,normal):
            for word in ("浅绿色","四帧","例子","第34张"):
                self.assertIn(word,s)
            self.assertNotIn("发布网站",s)

    def test_old_selection_revoked(self):
        import re
        self.send("桌宠",1)
        self.send("个人网站",2)
        code=re.search(r"pick ([0-9a-f]+)",self.send("之前那个",3))[1]
        et.run("auto",settings={"recall":False})
        with self.assertRaises(ValueError):
            et.run("pick",code=code,number=1)

    def test_deduplicate_and_refresh(self):
        self.assertIn("四帧",self.send("桌宠配色",1))
        self.assertEqual("",self.send("桌宠配色",2))
        et.run("save",project="桌面宠物",body="禁止联网。")
        self.assertIn("禁止联网",self.send("桌宠配色",3))
        self.assertIn("禁止联网",self.send("桌宠，回顾一下",4))
        self.assertIn("禁止联网",self.send("桌宠配色",5,session="B"))
        self.assertIn("发布网站",self.send("个人网站",6))
        self.assertIn("禁止联网",self.send("桌宠配色",7))
