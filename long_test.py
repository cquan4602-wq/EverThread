from pathlib import Path
import tempfile,sqlite3,contextlib
import everthread as et
from fixture import PROJECT,transcript,QUERY,raw
CHECKS=["禁止上传原图","AVIF","37","E731","GPU 并发","CPU 串行","低电量","断电恢复"]
def seed():
    et.run('create',project=PROJECT)
    et.run('create',project="对照样本")
    et.run('save',project="对照样本",body="已解决：E731 使用另一项目的假办法。")
    with contextlib.closing(sqlite3.connect(et.HOME/"memory.db")) as db,db:
        for q,a in transcript():
            et.ledger.save(db,PROJECT,"提问："+q,"user")
            et.ledger.save(db,PROJECT,"回复："+a,"agent")
def ask(i=1):
    return et.run("bridge",client="Codex",event=dict(hook_event_name="UserPromptSubmit",session_id="sample",turn_id=str(i),prompt=QUERY))
def score(text):
    return [key for key in CHECKS if key not in text]
if __name__=="__main__":
    with tempfile.TemporaryDirectory() as t:
        et.HOME=Path(t)
        seed()
        et.run("auto",settings={"write":False})
        failed=False
        for n in (256,400,800,1200):
            et.run("profile",project=PROJECT,settings={"budget":n})
            packet=ask(n)
            missing=score(packet)
            failed |= bool(missing) or "另一项目的假办法" in packet
            print(n,len(packet),missing)
        print(packet)
        raise SystemExit(int(failed))
