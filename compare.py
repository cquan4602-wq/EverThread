"""Offline fixture for measuring the context that EverThread actually adds."""
import statistics
import tempfile
import time
from pathlib import Path
import everthread as app


def seed():
    app.run("create",project="桌面宠物", style="耐心老师")
    app.run("create",project="个人网站")
    app.run("save",project="个人网站",body="网站专用资料。")
    app.run("save",project="桌面宠物",body="背景用浅绿色。")
    app.run("pin",project="桌面宠物",id=2,pinned=True)
    app.run("save",project="桌面宠物",body="决定：走路动画用四帧。")
    app.run("save",project="桌面宠物",body="禁止上传用户图片。")
    for i in range(45):
        app.run("save",project="桌面宠物",body=f"第{i}张素材是 300 x 600 的透明背景图片，画面中有一棵树。")


def measure(light):
    app.run("auto",settings={"write":False,"adaptive":light})
    times=[]
    for i in range(31):
        start=time.perf_counter()
        result=app.run("bridge",client="Codex",event={
            "hook_event_name":"UserPromptSubmit","session_id":f"demo-{light}-{i}",
            "turn_id":i, "prompt":"桌宠的走路动画用几帧？"})
        times.append(1000*(time.perf_counter()-start))
    assert all(s in result for s in ("四帧","禁止上传","浅绿色","例子","第44张"))
    assert "网站专用" not in result
    print("adaptive=%s chars=%d median_ms=%.2f checks=6/6" %
          (light,len(result),statistics.median(times[1:])))
    return len(result)


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        app.HOME=Path(tmp)
        seed()
        fixed=measure(False)
        reduced=measure(True)
        assert reduced<fixed
