"""Privacy guards: positive and negative pairs, no personal data or network."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import everthread as et
import privacy
import ledger


class GuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, et, "HOME", et.HOME)
        et.HOME = Path(tmp.name)
        self.p = "柳叶记事"
        et.run("create", project=self.p)

    def test_nested_and_multilingual(self):
        value = "仅作演示的样本"
        for text in [
            json.dumps({"auth": [{"apiKey": value}]}),
            '日志 {"令牌":"样本","令牌":null}',
            '配置 {"client_secret":"示例',
            "{'passcode': '例子'}", "我的密码是北极光", "密码是我的密码",
            "ｐａｓｓｗｏｒｄ＝７８", '验证码：“样本”', 'token="123"',
        ]:
            with self.subTest(text=text):
                self.assertTrue(privacy.sensitive(text))
        for text in ['{"passwordHint":"如何设置"}','{"password":null}',
                     "密码是如何重置的？", "讨论令牌的有效期限", 'token: str']:
            self.assertFalse(privacy.sensitive(text), text)

    def test_confirm_does_not_bypass_old_note_guard(self):
        with closing(sqlite3.connect(et.HOME/"memory.db")) as db, db:
            ident = ledger.save(db,self.p,'决定：主题色改成黄绿。{"token":"仅作演示"}',"user")
            db.execute("INSERT INTO pins VALUES (?)", (ident,))
        et.run("review",project=self.p,id=ident,action="confirm")
        result=et.run("context",project=self.p,focus="黄绿")
        self.assertNotIn("黄绿",result["text"])
        self.assertEqual(result["receipt"][0]["state"],"仅本机")
        self.assertIn("黄绿",et.run("recall",project=self.p)[0]["body"])

    def test_manual_and_profile(self):
        fields={"preferences":'{"password":"秋天"}'}
        with self.assertRaises(ValueError):
            et.run('profile', project=self.p,settings=fields)
        with closing(sqlite3.connect(et.HOME/"memory.db")) as db, db:
            db.execute("INSERT INTO profiles VALUES(?,?)",(self.p,json.dumps(fields)))
        self.assertNotIn("秋天",et.run("context",project=self.p)["text"])

    def test_hidden_note_cannot_replace_safe_setting(self):
        et.run("save",project=self.p,body="主题色用青色。")
        with closing(sqlite3.connect(et.HOME/"memory.db")) as db, db:
            ledger.save(db,self.p,'主题色改成橙色。密码是海上的星星。','legacy')
        text=et.run("context",project=self.p)["text"]
        self.assertIn('青色',text)
        self.assertNotIn('橙色',text)
