import json, os, re, sys, sqlite3, webbrowser, secrets
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer

HOME = Path(os.getenv("EVERTHREAD_HOME") or Path.home()/".everthread")

def run(op="list", **d):
    HOME.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(HOME/"memory.db")
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS projects(name TEXT PRIMARY KEY, tags TEXT);
            CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY AUTOINCREMENT,
            project TEXT, body TEXT, stamp TEXT DEFAULT (datetime('now','localtime')));
            INSERT OR IGNORE INTO projects VALUES('待整理',''),('全局偏好','');
            """)
            db.execute("BEGIN IMMEDIATE")
            projects = dict(db.execute("SELECT * FROM projects"))
            p = d.get("project","").strip()
            body = d.get("body","").strip()
            if op == "create":
                if not p or len(p)>50 or p in projects:
                    raise ValueError("请输入不重复的空间名（1–50 字）")
                db.execute("INSERT INTO projects VALUES(?,?)",(p,d.get("tags","")))
            elif op in ("save","move","recall"):
                if not p and op=="save":
                    hits = [k for k,v in projects.items() if k not in ("待整理","全局偏好")
                            and any(t.casefold() in body.casefold() for t in [k]+re.split(r"[,，\s]+",v) if len(t)>=2)]
                    p = hits[0] if len(hits)==1 else "待整理"
                if p not in projects:
                    raise ValueError("请选择已有空间")
                if op=="save":
                    if not body:
                        raise ValueError("请填写记忆")
                    db.execute("INSERT INTO notes(project,body) VALUES(?,?)",(p,body))
                elif op=="move":
                    db.execute("UPDATE notes SET project=? WHERE id=?",(p,d["id"]))
                else:
                    return [dict(x) for x in db.execute("SELECT * FROM notes WHERE project=? AND instr(lower(body),lower(?)) ORDER BY id DESC LIMIT 8",(p,body))]
            elif op=="delete":
                db.execute("DELETE FROM notes WHERE id=?",(d["id"],))
            elif op=="list":
                return dict(projects=projects,notes=[dict(x) for x in db.execute("SELECT * FROM notes ORDER BY id DESC")])
            else:
                raise ValueError("未知操作")
            return {"project":p}
    finally:
        db.close()

key = secrets.token_hex(24)
class Panel(BaseHTTPRequestHandler):
    def reply(self,data,mime="application/json"):
        self.send_response(200)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Frame-Options","DENY")
        self.end_headers()
        self.wfile.write(data.encode())

    def valid(self):
        return self.headers.get("Host")==f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self.valid() or self.path!="/":
            return self.send_error(404)
        self.reply(Path(__file__).with_name("index.html").read_text(encoding="utf8").replace("__KEY__",key),"text/html")

    def do_POST(self):
        if not self.valid() or self.headers.get("X-Key")!=key:
            return self.send_error(403)
        try:
            result=run(**json.loads(self.rfile.read(min(int(self.headers["Content-Length"]),2000000))))
        except (ValueError,TypeError,KeyError,AttributeError) as e:
            result={"error":str(e)}
        self.reply(json.dumps(result))

if __name__=="__main__":
    if len(sys.argv)>1:
        import argparse
        a=argparse.ArgumentParser()
        a.add_argument("op",choices=["create","save","list","recall"])
        a.add_argument("--project",default="")
        a.add_argument("--body",default="")
        a.add_argument("--tags",default="")
        print(json.dumps(run(**vars(a.parse_args())),ensure_ascii=False))
    else:
        with HTTPServer(("127.0.0.1",0),Panel) as server:
            url=f"http://127.0.0.1:{server.server_port}/"
            print(url,flush=True)
            webbrowser.open(url)
            server.serve_forever()
