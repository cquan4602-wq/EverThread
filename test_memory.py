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
