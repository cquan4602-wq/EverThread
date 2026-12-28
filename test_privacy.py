"""Privacy filter: normal development talk survives, real-looking secrets don't."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

import everthread as et

_ALNUM = "0123456789abcdefghijklmnopqrstuvwxyz"
FAKE_GH = "ghp_" + (_ALNUM * 2)[:36]
FAKE_SK = "sk-proj-" + (_ALNUM * 2)[:32]
FAKE_JWT = "eyJhbGciOiJIUzI1NiJ9." + (_ALNUM * 2)[:24] + "." + (_ALNUM * 3)[:40]
FAKE_GLPAT = "glpat-" + (_ALNUM * 2)[:20]
FAKE_HF = "hf_" + (_ALNUM * 2)[:34]
FAKE_AIZA = "AIza" + (_ALNUM * 2)[:35]
FAKE_NPM = "npm_" + (_ALNUM * 2)[:36]


class PrivacyFilterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="everthread-privacy-")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, et, "HOME", et.HOME)
        et.HOME = Path(tmp.name) / "home"
        et.run("create", project="个人网站")
        et.run("save", project="个人网站", body="决定：首页主色用米白。")

    def send(self, text, turn, sid="P", stop=False):
        return et.run("bridge", client="Codex", event=dict(
            session_id=sid, turn_id=str(turn), prompt=text, last_assistant_message=text,
            hook_event_name="Stop" if stop else "UserPromptSubmit"))

    def count(self):
        db = sqlite3.connect(et.HOME / "memory.db")
        try:
            return db.execute("SELECT COUNT(*) FROM notes WHERE project='个人网站'").fetchone()[0]
        finally:
            db.close()

    def bodies(self):
        return [n["body"] for n in et.run("recall", project="个人网站")]

    def test_normal_development_talk_is_saved_and_recalled(self):
        phrases = [
            "个人网站：登录页的密码重置流程怎么设计？",
            "个人网站：token 过期后是自动刷新还是让用户重新登录？",
            "个人网站：API key 应该放在环境变量里，不要写进前端代码。",
            "个人网站：这个表单的 password 字段需要加长度校验。",
            "个人网站：Bearer token 一般放在 Authorization 请求头里，对吧？",
            "个人网站：验证码图片太模糊了，换个清楚点的字体。",
            "个人网站：密钥轮换之后，旧会话要不要全部失效？",
            "个人网站：OAuth 授权码流程和 PKCE 有什么区别？",
            "个人网站：帮我看看这个报错 Missing token 怎么修",
            "个人网站：记住，接口返回 401 时不要自动重试。",
            "个人网站：这个函数里的 password: str 类型注解要改吗？",
            "个人网站：token 改成自动刷新吧。",
            "个人网站：密码改成 8 位以上更安全。",
            "个人网站：password is hashed with bcrypt",
            "个人网站：password is encrypted at rest",
            "个人网站：token is jwt",
            "个人网站：token = cookie",
            "个人网站：token is revoked after logout",
            "个人网站：token is refreshed automatically",
            "个人网站：密码 bcrypt 加密怎么配",
            "个人网站：验证码 OCR 识别率太低",
            "个人网站：密码 hash 存数据库里",
            "个人网站：密码 SHA-256 加盐",
            "个人网站：密码改成 bcrypt 哈希",
            "个人网站：密码 reset 流程怎么写",
            "个人网站：密钥 AES 加密方案",
            "个人网站：token: unknown 类型报错",
            "个人网站：password: old 和 new 对比",
            "个人网站：密码是 empty 的时候提示必填",
            "个人网站：不要记录接口耗时日志",
            "个人网站：这里不保存密码明文",
            '个人网站：API_KEY=os.getenv("API_KEY")',
            "个人网站：password = getpass()",
            "个人网站：postgres://user:password@localhost/db 示例文档",
            "个人网站：不要记日志里包含用户输入",
            "个人网站：别记日志，改成写指标文件。",
            "个人网站：特别记录一下这个决定",
            "个人网站：能不能分别记录两个项目的偏好？",
            "个人网站：Bearer authentication 和 Basic 的区别",
            "个人网站：token is expired.",
            "个人网站：password: required.",
            "个人网站：不要记录用户的密码明文",
        ]
        for i, text in enumerate(phrases, 1):
            with self.subTest(text=text):
                before = self.count()
                out = self.send(text, i, sid=f"dev-{i}")
                self.assertIn("米白", out)
                self.assertEqual(self.count(), before + 1)
                self.assertIn(text.split("：", 1)[1][:12], self.bodies()[0])

    def test_real_looking_secrets_are_rejected(self):
        samples = [
            f"个人网站：我的 GitHub token 是 {FAKE_GH}，帮我记一下。",
            f"个人网站：这是 OpenAI 的 key，{FAKE_SK} 别忘了。",
            "个人网站：数据库密码是 Hunter2Pass!",
            "个人网站：密码 abc",
            "个人网站：token=abcd1234efgh5678",
            f"个人网站：Authorization: Bearer {FAKE_JWT}",
            "个人网站：api key: live_4f9a8b7c6d5e",
            "个人网站：私钥是 -----BEGIN RSA PRIVATE KEY-----MIIE...",
            "个人网站：password is Hunter2Pass!",
            "个人网站：api_key = 4f9a8b7c6d5e6f7a01234567",
            "个人网站：验证码是 839201",
            "个人网站：数据库密码改成 Hunter2Pass!",
            "个人网站：token 改成 abcd1234efgh",
            "个人网站：这次别记，主题色改成粉色。",
            "个人网站：不要记录这轮对话。",
            "个人网站：不保存这个会话。",
            "个人网站：密码：“Hunter2Pass!”",
            "个人网站：password=`Hunter2Pass!`",
            "个人网站：password: My(Pass)1",
            f"个人网站：Bearer: {FAKE_JWT}",
            "个人网站：postgres://admin:S3cr3tPass@localhost:5432/app",
            "个人网站：mysql://root:Hunter2Pass!@127.0.0.1/db",
            "个人网站：秘钥是 Abc123xyz",
            "个人网站：令牌是 Abc123xyz",
            f"个人网站：我的 Google key 是 {FAKE_AIZA}",
            f"个人网站：GitLab token {FAKE_GLPAT}",
            f"个人网站：HF token {FAKE_HF}",
            f"个人网站：npm_token={FAKE_NPM}",
            "个人网站：别记录这段对话。",
            "个人网站：不要记我的密码。",
            "个人网站：不记录这次对话。",
            # 后面的分句提到日志/耗时/审计，也不能让明确的“别记”失效
            "个人网站：这次别记，顺便把日志关掉",
            "个人网站：不要记录这轮对话，日志保留",
            "个人网站：这次别记，明天看审计结果",
            "个人网站：不记录本轮，耗时太长",
            "个人网站：别记这段，免得混进日志",
            "个人网站：不要记我的密码，打日志也要脱敏",
            # “普通词 + ./ / / +”不是普通词边界，而是凭据值的一部分
            "个人网站：password = my/secret123",
            "个人网站：password = old.pass123",
            "个人网站：token = new+xyz987",
            "个人网站：token = auto.123456",
            "个人网站：Authorization: Bearer my.secret.token",
            "个人网站：Bearer local/abcdefgh",
            "个人网站：password = set.12345",
            "个人网站：密码是 my.secret123",
        ]
        for i, text in enumerate(samples, 1):
            with self.subTest(text=text):
                before = self.count()
                self.assertEqual("", self.send(text, i, sid=f"sec-{i}"))
                self.assertEqual(self.count(), before)

    def test_reply_discussing_passwords_is_still_saved(self):
        reply = "建议在登录页增加“忘记密码”入口，并说明 token 如何刷新。"
        self.assertIn("米白", self.send("个人网站：登录页的密码重置流程怎么设计？", 1, sid="reply-ok"))
        self.send(reply, 1, sid="reply-ok", stop=True)
        self.assertIn("回复：" + reply, self.bodies())

    def test_reply_with_real_looking_secret_is_not_saved(self):
        self.send("个人网站：接口的 token 刷新怎么处理？", 1, sid="reply-bad")
        self.send("那就用 token=abcd1234efgh5678 测试吧。", 1, sid="reply-bad", stop=True)
        self.assertFalse(any("那就用" in body for body in self.bodies()))


if __name__ == "__main__":
    unittest.main()
