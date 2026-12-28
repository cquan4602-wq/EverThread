import tempfile, unittest, threading, urllib.request, json
import everthread as et

class Test(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old=et.HOME
        self.addCleanup(setattr,et,"HOME",old)
        et.HOME=et.Path(tmp.name)
        et.run("create",project="宠物",tags="小家伙")
        et.run("create",project="网站")

    def test_route(self):
        for text,target in [("小家伙跑起来","宠物"),("网站和宠物","待整理"),("以后再说","待整理")]:
            self.assertEqual(et.run("save",body=text)["project"],target)
        self.assertEqual(len(et.run("recall",project="宠物")),1)

    def test_correct(self):
        et.run("save",body="改配色")
        et.run("move",id=1,project="网站")
        self.assertEqual(et.run("recall",project="网站",body="配色")[0]["body"],"改配色")
        et.run("delete",id=1)
        self.assertFalse(et.run()["notes"])

    def test_panel(self):
        with et.HTTPServer(("127.0.0.1",0),et.Panel) as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                url=f"http://127.0.0.1:{server.server_port}/"
                with urllib.request.urlopen(url) as r:
                    self.assertIn(et.key,r.read().decode())
                with urllib.request.urlopen(urllib.request.Request(url,b'{}',{"X-Key":et.key})) as r:
                    self.assertIn("网站",json.load(r)["projects"])
            finally:
                server.shutdown()

    def test_profiles_and_scope(self):
        et.run("profile",project="宠物",settings={"style":"倾听者","nickname":"小叶","voice":"用短句","preferences":"不要表情"})
        et.run("profile",project="宠物",settings={"budget":512})
        for project in ("宠物","网站","全局偏好","待整理"):
            et.run("save",project=project,body=project+"样例")
        text=et.run("context",project="宠物")["text"]
        for expected in ("先听我说完","小叶","短句","不要表情","宠物样例"):
            self.assertIn(expected,text)
        for forbidden in ("网站样例","全局偏好样例","待整理样例"):
            self.assertNotIn(forbidden,text)
        self.assertEqual(et.run("profile",project="网站"),et.DEFAULT)
        self.assertNotIn("小叶",et.run("context",project="网站")["text"])
        for project in ("全局偏好","待整理","","缺失"):
            with self.assertRaises(ValueError):
                et.run("context",project=project)

    def test_no_destructive_compression(self):
        et.run("save",project="网站",body="决定使用蓝色。"*100+"下一步：确认按钮。")
        original=et.run("recall",project="网站")
        result=et.run("context",project="网站",budget=256)
        self.assertEqual(result["text"].count("决定使用蓝色。"),1)
        self.assertIn("下一步",result["text"])
        self.assertLess(result["chars"],result["original"])
        self.assertEqual(original,et.run("recall",project="网站"))
        self.assertEqual(et.run("profile",project="网站")["budget"],1200)

    def test_focus_and_hard_cap(self):
        et.run("save",project="网站",body="字"*700+"焦点片段"+"🌱"*900)
        et.run("save",project="网站",body="近期内容"*200)
        result=et.run("context",project="网站",focus="焦点",budget=256)
        self.assertIn("焦点片段",result["text"])
        self.assertEqual(result["chars"],len(result["text"]))
        self.assertLessEqual(result["chars"],256)
        self.assertEqual(result["clipped"],1)

    def test_pin_and_move(self):
        et.run("save",project="宠物",body="旧版重要约定。")
        et.run("pin",project="宠物",id=1,pinned=True)
        et.run("save",project="宠物",body="旧版重要约定。"+"新消息"*300)
        text=et.run("context",project="宠物",focus="新消息",budget=256)["text"]
        self.assertIn("#1 旧版重要约定。",text)
        et.run("move",project="网站",id=1)
        self.assertFalse(et.run()["notes"][-1]["pinned"])

    def test_invalid_profile_atomic(self):
        before=et.run("profile",project="网站")
        for change in ({"budget":255},{"budget":16001},{"style":"未知"},
                       {"budget":256,"voice":"哈"*235}):
            with self.assertRaises(ValueError):
                et.run("profile",project="网站",settings=change)
            self.assertEqual(before,et.run("profile",project="网站"))

    def test_existing_database(self):
        with tempfile.TemporaryDirectory() as folder:
            previous=et.HOME
            self.addCleanup(setattr,et,"HOME",previous)
            et.HOME=et.Path(folder)
            db=et.sqlite3.connect(et.HOME/"memory.db")
            db.executescript("""
                CREATE TABLE projects(name TEXT PRIMARY KEY, tags TEXT);
                CREATE TABLE notes(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project TEXT, body TEXT, stamp TEXT);
                INSERT INTO projects VALUES('旧会话','旧项目');
                INSERT INTO notes VALUES(12,'旧会话','原来的决定','2026-01-01');
            """)
            db.close()
            self.assertIn("#12 原来的决定",et.run("context",project="旧会话")["text"])
            self.assertEqual(et.run("profile",project="旧会话"),et.DEFAULT)

    def test_cli(self):
        import subprocess, os, sys
        def cli(*args):
            return subprocess.check_output([sys.executable,et.__file__,*args],
                env={**os.environ,"EVERTHREAD_HOME":str(et.HOME),"PYTHONUTF8":"1"}).decode("utf8")
        cli("profile","--project","网站","--style","耐心老师","--nickname","阿明")
        out=cli("context","--project","网站","--plain")
        self.assertIn("阿明",out)
        self.assertIn("例子",out)
        self.assertEqual(out,et.run("context",project="网站")["text"])

    def test_pair_and_resolution(self):
        from memory import classify
        self.assertEqual(classify("尚未验证能否解决失败"),"待验证")
        self.assertEqual(classify("未解决：E901 还是不行"),"失败经验")
        for msg in ("图片导入失败：E732 使用旧解码器时异常","有效方案：E732 改用新解码器复测通过"):
            et.run("save",project="宠物",body=msg)
        et.run("save",project="网站",body="已解决：E732 使用网站方案")
        text=et.run("context",project="宠物",focus="图片")["text"]
        self.assertIn("历史原因",text)
        self.assertIn("新解码器",text)
        self.assertNotIn("网站方案",text)
        self.assertNotIn("勿原样重试",text)
        self.assertNotIn("E732",et.run("context",project="宠物",focus="别的主题")["text"])
        et.run("delete",id=2)
        self.assertIn("勿原样重试",et.run("context",project="宠物",focus="图片")["text"])
        et.run("auto",settings={"lessons":False})
        self.assertNotIn("E732",et.run("context",project="宠物",focus="图片")["text"])

    def test_long_dialogue(self):
        from long_test import seed,ask,score,PROJECT
        seed()
        et.run("auto",settings={"write":False})
        text=ask()
        self.assertFalse(score(text))
        self.assertNotIn("E409",text)
        self.assertNotIn("假办法",text)
        et.run("profile",project=PROJECT,settings={"budget":256})
        tight=ask(2)
        self.assertFalse(score(tight))
        self.assertNotIn("：的照片",tight)
        for i in range(16):
            et.run("save",project=PROJECT,body=f"约束：不得修改第{i}个存档。")
        self.assertIn("未装下",ask(3))

    def test_move_and_index(self):
        et.run("save",project="宠物",body="待验证：能耗")
        self.assertEqual(et.run()["notes"][0]["kind"],"待验证")
        et.run("move",id=1,project="网站")
        self.assertNotIn("能耗",et.run("context",project="宠物")["text"])
        self.assertIn("能耗",et.run("context",project="网站")["text"])
