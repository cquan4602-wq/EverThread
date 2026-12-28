"""Casual, mixed-project turns; no real chat history and no network."""
from pathlib import Path
import tempfile
import everthread as et


def replay(host, probe=None):
    pet,web,audio="桌面宠物","个人网站","音乐播放器"
    for p in (pet,web,audio):
        et.run("create",project=p)
    tests={}
    turn=0
    def say(text,reply="",session="lobby"):
        nonlocal turn
        turn+=1
        def send(kind):
            return et.run("bridge",client=host,event=dict(session_id=session,
                turn_id=str(turn),prompt=text,last_assistant_message=reply,hook_event_name=kind))
        packet=send("UserPromptSubmit")
        if reply:
            send("Stop")
        if probe:
            probe(turn,text,packet,reply,session)
        return packet
    def saved(p):
        return " ".join(n["body"] for n in et.run()["notes"] if n["project"]==p)
    def current(p):
        return et.run("context",project=p)["text"]
    def check(label,x,yes=(),no=()):
        tests[label]=all(s in x for s in yes) and not any(s in x for s in no)

    say("ciallo～我想做个桌宠，桌面宠物的主题色用蓝色。禁止上传原图。")
    say("对了，个人网站的主题色用紫色。端口用 6417。")
    say("还有我的音乐播放器，主题色用橙色。决定：播放队列采用随机顺序。")
    check("跨题返回",say("桌宠这边现在是什么进度呀"),["蓝色","禁止上传原图"],["紫色","橙色"])
    say("那我先去上课啦，食堂今天吃炸鸡！","好，去吧！")
    check("闲聊不入库",saved(pet),no=["炸鸡","去吧"])
    check("下课续聊",say("我回来了，继续吧～"),["禁止上传原图"],["6417","随机顺序"])
    say("桌宠，嗯……主题色改成绿色吧。","好的，主题色改为红色。")
    check("用户改口",current(pet),["绿色","禁止上传原图"],["蓝色","红色"])
    say("先放放桌宠，回到个人网站，主题色换成白色吧。")
    check("一句话先放下再切换",current(web),["白色","6417"],["紫色","绿色"])
    check("切换不污染前一个",current(pet),["绿色"],["白色","6417"])
    say("个人网站啊，主题色要不要改成粉色？算了我先想想。")
    check("犹豫不算改口",current(web),no=["粉色"])
    say("个人网站的主题色改成白色。")
    say("诶，个人网站的主题色还是用白色吧。")
    check("语气词不是新值",current(web),["白色"],["待确认","紫色"])
    say("音乐播放器这边，导出格式是 WAV。")
    say("我想了想，导出格式改成 FLAC 吧。")
    check("省略项目名改口",current(audio),["FLAC","随机顺序"],["WAV","6417"])
    say("回到桌宠看看进度")
    say("算了算了，主题色还是换成青色吧。")
    check("口语改口",current(pet),["青色","禁止上传原图"],["绿色","紫色","红色"])
    check("两个项目比较不混入",say("桌宠和个人网站对比一下呗"),no=["禁止上传原图","6417"])
    check("歧义后不猜",say("继续吧"),no=["禁止上传原图","6417","随机顺序"])
    say("个人网站的进度呢")
    say("这个周末我打算去爬山呢，嘿嘿。","带点水吧。")
    check("这个不一定指项目",saved(web),no=["爬山","带点水"])
    say("回到桌宠")
    say("桌宠的主题色改成黄色。这次别记。")
    check("跳过单轮",saved(pet),no=["黄色"])
    check("不同窗口不串",say("我回来了，继续吧",session="other"),no=["禁止上传原图","6417","随机顺序"])
    say("个人网站：端口改成 6518。")
    check("明确搁置不借用原项目",say("先不聊个人网站了，我要去吃饭啦"),no=["6518","白色"])
    say("音乐播放器，帮我回顾一下")
    say("换个话题，今晚吃啥？")
    check("明确换话题后不擅自续上",say("继续吧"),no=["随机顺序","橙色"])
    check("显式点名能找回",say("回到个人网站，回顾进度"),["6518","白色"],["6417","青色","FLAC"])
    say("桌宠的主题色改成黑色，禁止联网。")
    say("桌宠的主题色从黑色换成灰色。")
    check("从旧值换新值",current(pet),["灰色","禁止联网","禁止上传原图"],["黑色","青色","绿色"])
    return tests


def run(host,probe=None):
    home=et.HOME
    try:
        with tempfile.TemporaryDirectory() as folder:
            et.HOME=Path(folder)
            return replay(host,probe)
    finally:
        et.HOME=home


if __name__=="__main__":
    success=True
    for host in ("Codex","DeepSeek Harness"):
        tests=run(host)
        print(host, str(sum(tests.values()))+"/"+str(len(tests)), "failed:",[s for s in tests if not tests[s]])
        success &= all(tests.values())
    raise SystemExit(0 if success else 1)
