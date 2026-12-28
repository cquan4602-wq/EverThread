"""Additional examples, separate from the frozen audit. Never use a real database."""
from pathlib import Path
import tempfile
import unittest

import everthread as et


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, et, "HOME", et.HOME)
        et.HOME = Path(tmp.name)
        self.turn = 0
        for project, body in [("寒江相机", "决定：快门静音。禁止同步原片。"),
                              ("晨星剧场", "决定：帷幕青色。")]:
            et.run("create", project=project)
            et.run("save", project=project, body=body)

    def ask(self, text, reply=False):
        if not reply:
            self.turn += 1
        return et.run("bridge", client="Codex", event=dict(
            session_id="sample", turn_id=str(self.turn), prompt=text,
            hook_event_name="Stop" if reply else "UserPromptSubmit",
            last_assistant_message=text))

    def test_partial_name_needs_a_second_clue(self):
        self.assertIn("静音", self.ask("相机快门延迟能再调低吗"))
        self.assertIn("青色", self.ask("剧场帷幕要不要换材质"))
        self.assertNotIn("静音", self.ask("相机几点发货"))

    def test_do_not_mix_two_hints(self):
        self.ask("晨星剧场")
        answer = self.ask("相机快门和剧场帷幕对比一下")
        self.assertNotIn("静音", answer)
        self.assertNotIn("青色", answer)

    def test_shared_vocabulary(self):
        et.run("save", project="晨星剧场", body="决定：快门设为自动。")
        self.assertNotIn("静音", self.ask("相机快门呢"))

    def test_preamble_and_break(self):
        self.ask("寒江相机")
        self.ask("今天天气不错")
        self.assertIn("静音", self.ask("风停了，咱们继续吧"))
        self.assertNotIn("静音", self.ask("换个话题，继续说早餐"))

    def test_same_custom_key_in_two_projects(self):
        a, b = "寒江相机", "晨星剧场"
        self.ask(a+"，约定：行距=26。")
        self.ask(b+"，约定：行距=72。")
        self.ask(a)
        self.ask("行距改为39。")
        self.ask("行距改为88。", reply=True)
        first = et.run("context", project=a)["text"]
        second = et.run("context", project=b)["text"]
        self.assertIn("39", first)
        self.assertIn("禁止同步原片", first)
        self.assertNotRegex(first, "26|72|88")
        self.assertIn("72", second)
        self.assertNotIn("39", second)
