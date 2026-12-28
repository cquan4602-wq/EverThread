"""Fixed before implementing 0.6.4. Synthetic adversarial probes, not a blind test."""
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import everthread as et
import ledger


def audit():
    cases = {}
    def check(group, name, ok):
        cases.setdefault(group, {})[name] = bool(ok)

    def ask(text, seq=1, host="Codex", stop=False):
        event = dict(session_id="sample", turn_id=str(seq), prompt=text,
                     hook_event_name="Stop" if stop else "UserPromptSubmit",
                     last_assistant_message=text)
        return et.run("bridge", client=host, event=event)

    a, b = "雪松画册", "云朵电台"
    def init(name):
        et.HOME = root / name
        for p, text in [(a, "决定：封面留白六毫米。"), (b, "决定：片头用海浪声。")]:
            et.run("create", project=p)
            et.run("save", project=p, body=text)

    old = et.HOME
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake = "Fictional" + "47318"
            for i, (name, text) in enumerate([
                ("json", json.dumps({"password": fake})),
                ("nested", json.dumps({"config": [{"clientSecret": fake}]})),
                ("unicode-key", json.dumps({"密钥": fake})),
                ("cn", "我的密码是深夜里的北极星"),
                ("cn-quote", "令牌：『夜空下的船』"),
                ("partial", '{"access_token":"' + fake),
                ("quoted", "{'password': '" + fake + "'}"),
                ("fullwidth", "ｐａｓｓｗｏｒｄ＝" + fake),
                ("numeric", '{"验证码": 729184}'),
                ("url", "postgres://tester:" + fake + "@localhost/test"),
            ]):
                init(str(i))
                out = ask(a + "，" + text)
                check("隐私", name, not out and len(et.run("recall", project=a)) == 1)
            for i, text in enumerate([
                '登录页的密码确认框放哪里？', '密码是怎么重置的？',
                'token 用完以后怎么办？', '实现验证码倒计时。',
                '把校验规则写成 {"password_min_length": 16}',
                '请求样例 {"password": null}', 'API key 从环境变量读取。',
                '密码应该怎么安全地保存？'
            ]):
                init("dev"+str(i))
                check("正常开发", str(i), "六毫米" in ask(a+"，"+text) and
                      len(et.run("recall",project=a)) == 2)
            init("old")
            with closing(sqlite3.connect(et.HOME/"memory.db")) as db, db:
                ident = ledger.save(db, a, '旧记录 {"password":"'+fake+'"}', 'legacy')
                db.execute('INSERT INTO pins VALUES (?)', (ident,))
            check("回流", "旧置顶", fake not in et.run("context",project=a)["text"])
            check("回流", "另一助手", fake not in ask(a+"，回顾进度",host="DeepSeek Harness"))
            check("回流", "原文未删", any(fake in n["body"] for n in et.run("recall",project=a)))
            init("reply")
            ask(a)
            ask('结果：{"password":"'+fake+'"}',stop=True)
            check("回流", "回复", all(fake not in n["body"] for n in et.run("recall",project=a)))
            for i,(text,expected) in enumerate([
                ("画册封面的边距小一点",a), ("电台片头加一秒停顿",b),
                ("咖啡冲好了，咱们接着弄吧",a), ("这会儿空下来了。继续吧！",a),
                ("先换个话题，继续聊吃的",None), ("画册封面和电台片头都看看",None),
                ("电台天气预报几点播？",None), ("雪松画册进度",a)
            ]):
                init("route"+str(i))
                ask(b if i==0 else a)
                result=ask(text,2)
                check("路由",str(i), ("六毫米" in result)==(expected==a) and
                      ("海浪声" in result)==(expected==b))
            init("shared")
            et.run("create",project="夏日画册")
            et.run("save",project="夏日画册",body="决定：封面留白十毫米。")
            check("路由","共用简称", "毫米" not in ask("画册封面留白再改一下"))
            for i,key in enumerate(("采样间隔","字幕字号","家庭版每月配额")):
                init("field"+str(i))
                et.run("save",project=a,body=f"约定：{key}=23。禁止上传原图。")
                et.run("save",project=b,body=f"约定：{key}=93。")
                et.run("save",project=a,body=f"{key}改为48。")
                x=et.run("context",project=a)["text"]
                check("自定义约定",key, all(k in x for k in ("48","禁止上传原图")) and
                      all(k not in x for k in ("23","93")))
            for suffix in ("-wal","-shm","-journal"):
                path=root/("copy"+suffix+".db")
                sentinel=Path(str(path)+suffix)
                sentinel.write_bytes(b"fixture")
                try:
                    et.backup_db(path)
                except (ValueError,FileExistsError):
                    pass
                check("备份",suffix,not path.exists() and sentinel.exists() and
                      sentinel.read_bytes()==b"fixture")
    finally:
        et.HOME = old
    return cases


if __name__ == "__main__":
    groups = audit()
    total = passed = 0
    for group, checks in groups.items():
        passed += sum(checks.values())
        total += len(checks)
        print(group, f"{sum(checks.values())}/{len(checks)}", "failed:",
              [k for k,v in checks.items() if not v])
    print(f"{passed}/{total}")
    raise SystemExit(int(passed != total))
