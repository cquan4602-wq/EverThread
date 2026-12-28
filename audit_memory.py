"""A deterministic black-box audit: synthetic projects only, no network or API key."""
from pathlib import Path
import tempfile,sqlite3,contextlib
import everthread as et

def audit():
    A,B="云雀画册","雨燕画册"
    for p in (A,B): et.run("create",project=p)
    def save(s,p=A):
        et.run("save",project=p,body=s)
    def view(p=A,focus="",budget=1200):
        return et.run("context",project=p,focus=focus,budget=budget)["text"]
    counter=iter(range(1,100))
    def ask(text,reply="",host="Codex"):
        event={"session_id":"study","turn_id":str(next(counter)),"prompt":text}
        x=et.run("bridge",client=host,event=dict(event,hook_event_name="UserPromptSubmit"))
        if reply:
            et.run("bridge",client=host,event=dict(event,hook_event_name="Stop",last_assistant_message=reply))
        return x
    results={}
    save("决定：主题色用蓝色。禁止上传原图。")
    save("决定：主题色改成绿色。")
    save("决定：主题色用紫色。",B)
    x=view()
    results["旧决定退出"]=("绿色" in x and "蓝色" not in x)
    results["同条限制保留"]="禁止上传原图" in x
    results["同字段不同项目"]="紫色" not in x and "绿色" not in view(B)
    ask(A+"的主题色呢？","已确认：主题色改成红色。")
    x=view()
    results["助手不能代用户改口"]="红色" not in x and "绿色" in x
    save("要不要把主题色改成黑色？")
    results["提问不是决定"]="黑色" not in view()
    save("导出格式是 AVIF。")
    save("导出格式是 PNG。")
    x=view()
    results["无明确改口先求证"]="待确认" in x and "AVIF" not in x and "PNG" not in x
    save("决定：导出格式改为 WebP。")
    x=view()
    results["用户消解冲突"]="WebP" in x and "AVIF" not in x and "PNG" not in x
    save("失败：E709 缓存落盘失败。")
    save("有效方案：E709 海岛脚本复测通过。",B)
    results["相同错误码隔离"]="海岛" not in view()
    save("今天点了栗子蛋糕。")
    with contextlib.closing(sqlite3.connect(et.HOME/"memory.db")) as db, db:
        db.execute("UPDATE notes SET stamp='2001-01-01 00:00:00' WHERE body LIKE '%栗子蛋糕%'")
    results["闲聊自然淡出"]="栗子" not in view()
    results["点名可找回"]="栗子" in view(focus="栗子蛋糕")
    save("决定：单批上限设为 37 张。")
    with contextlib.closing(sqlite3.connect(et.HOME/"memory.db")) as db, db:
        db.executemany("INSERT INTO notes(project,body) VALUES(?,?)",[(A,f"第{i}次随手试画。") for i in range(500)])
    x=view(budget=400)
    results["500条后关键记忆"]=all(t in x for t in ("37","禁止上传原图","绿色","WebP"))
    results["沉睡原文不删除"]=len(et.run("recall",project=A,body="栗子"))==1
    results["窗口外还能唤醒"]="栗子" in view(focus="栗子蛋糕")
    results["跨助手同项目"]="绿色" in ask(A+"，回顾主题色",host="DeepSeek Harness")
    x=ask(A+"和"+B+"对比")
    results["双项目歧义不混入"]=not any(k in x for k in ("紫色","绿色","海岛"))
    return results

def run_audit():
    old=et.HOME
    try:
        with tempfile.TemporaryDirectory() as folder:
            et.HOME=Path(folder)
            return audit()
    finally:
        et.HOME=old

if __name__=="__main__":
    r=run_audit()
    for case,ok in r.items():
        print("PASS" if ok else "FAIL",case)
    print(f"{sum(r.values())}/{len(r)}")
    raise SystemExit(0 if all(r.values()) else 1)
