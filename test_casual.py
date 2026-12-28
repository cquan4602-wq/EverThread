import unittest
import tempfile
from pathlib import Path

import everthread as et
from casual_test import run


class CasualChat(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr,et,"HOME",et.HOME)
        et.HOME=Path(tmp.name)
        self.n=0
        for p in ("极光日记","山谷相机"):
            et.run("create",project=p)
        self.ask("极光日记的端口用 7613。禁止同步日记。")
        self.ask("山谷相机的端口用 7924。禁止上传底片。")

    def ask(self,text,thread="main"):
        self.n+=1
        return et.run("bridge",client="Codex",event=dict(session_id=thread,
            turn_id=str(self.n),hook_event_name="UserPromptSubmit",prompt=text))

    def packet(self,p="山谷相机"):
        return et.run("context",project=p)["text"]

    def test_keep_first_character(self):
        self.ask("开发一个个人网站")
        self.assertIn("个人网站",et.run()["projects"])
        self.assertNotIn("人网站",et.run()["projects"])
        self.ask("做个人博客")
        self.assertIn("个人博客",et.run()["projects"])

    def test_casual_both(self):
        for host in ("Codex","DeepSeek Harness"):
            with self.subTest(host=host):
                self.assertTrue(all(run(host).values()))

    def test_signoff_resume(self):
        self.ask("哎我累了，先睡一觉")
        self.ask("晚安～")
        p=self.ask("回来啦，咱接着弄")
        self.assertIn("7924",p)
        self.assertNotIn("7613",p)

    def test_unrelated_user(self):
        self.assertNotIn("7924",self.ask("接着做","new"))
        self.assertNotIn("7613",self.ask("端口改为 7639。","new"))
        self.assertNotIn("7639",self.packet())

    def test_reference_uncertain(self):
        p=self.ask("算了，还是之前那个项目呢？")
        self.assertNotRegex(p,"7613|7924")
        self.assertIn("问一句",p)

    def test_negative_switch(self):
        p=self.ask("先不做山谷相机了，咱们切回极光日记。")
        self.assertIn("7613",p)
        self.assertNotIn("7924",p)
        self.assertNotIn("山谷相机",self.packet("极光日记"))

    def test_conditional_not_decided(self):
        self.ask("山谷相机如果以后部署到云上，端口改成 8443。")
        self.assertIn("7924",self.packet())
        self.assertNotIn("8443",self.packet())

    def test_conditional_colour(self):
        self.ask("山谷相机的主题色用浅绿。")
        self.ask("山谷相机如果重做，主题色改为雪白。")
        self.assertIn("浅绿",self.packet())
        self.assertNotIn("雪白",self.packet())

    def test_break_does_not_resume(self):
        self.ask("换个话题，今天有啥好电影？")
        self.assertNotRegex(self.ask("那接着聊"),"7924|7613")

    def test_no_stale_port(self):
        self.ask("我改主意了，把端口从 7924 调整为 8270 啦！")
        self.assertIn("8270",self.packet())
        self.assertNotIn("7924",self.packet())
        self.assertIn("7924",et.run("recall",project="山谷相机")[0]["body"])

    def test_retained_restriction(self):
        self.ask("山谷相机，主题色用黄色，禁止使用麦克风。")
        self.ask("想了想，主题色还是用灰色吧。")
        self.assertNotIn("黄色",self.packet())
        self.assertIn("灰色",self.packet())
        self.assertIn("禁止使用麦克风",self.packet())
