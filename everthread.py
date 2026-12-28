import json, os, re, sys, sqlite3, webbrowser, secrets
from pathlib import Path
import bridge, memory, ledger
from context_engine import DEFAULT, STYLES, SYSTEM_SPACES, compact, validate, header
from http.server import BaseHTTPRequestHandler, HTTPServer

HOME = Path(os.getenv("EVERTHREAD_HOME") or Path.home()/".everthread")
DB_TIMEOUT = 10


def connect_db(timeout=None):
    """Open memory.db with settings that tolerate concurrent hook processes.

    WAL lets a hook write while the panel (or another hook) is reading. WAL is
    saved in the database file, so an existing memory.db is upgraded in place
    without touching any rows. busy_timeout gives a concurrent writer time to
    finish instead of failing immediately with "database is locked".
    """
    wait = DB_TIMEOUT if timeout is None else timeout
    HOME.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(HOME/"memory.db", timeout=wait)
    try:
        db.row_factory = sqlite3.Row
        db.execute(f"PRAGMA busy_timeout={int(wait * 1000)}")
        try:
            row = db.execute("PRAGMA journal_mode=WAL").fetchone()
            mode = (row[0] if row else "").lower()
        except sqlite3.OperationalError:
            # 升级时若旧进程恰好占着锁，先沿用当前模式；下次连接会再尝试切 WAL。
            # 未确认处于 WAL 时保持默认的 synchronous=FULL，避免回滚模式下掉电损库。
            mode = ""
        if mode == "wal":
            db.execute("PRAGMA synchronous=NORMAL")
        return db
    except Exception:
        db.close()
        raise


SCHEMA = bridge.SCHEMA + """
CREATE TABLE IF NOT EXISTS projects(name TEXT PRIMARY KEY, tags TEXT);
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY AUTOINCREMENT,
project TEXT, body TEXT, stamp TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE IF NOT EXISTS profiles(project TEXT PRIMARY KEY, settings TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pins(note INTEGER PRIMARY KEY);
INSERT OR IGNORE INTO projects VALUES('待整理',''),('全局偏好','');
""" + memory.SCHEMA

REQUIRED_TABLES = frozenset({
    "projects", "notes", "profiles", "pins",
    "et_sent", "et_active", "et_turn", "et_status", "et_choice", "et_options",
    "et_source", "et_review", "et_labels",
})


def _schema_ready(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not REQUIRED_TABLES <= tables:
        return False
    present = {r[0] for r in db.execute("SELECT name FROM projects WHERE name IN ('待整理','全局偏好')")}
    return len(present) == 2


def _labels_ready(db):
    if not db.execute("SELECT 1 FROM et_options WHERE key='labels_06'").fetchone():
        return False
    return db.execute(
        "SELECT 1 FROM notes n LEFT JOIN et_labels l ON n.id=l.note WHERE l.note IS NULL LIMIT 1"
    ).fetchone() is None


def _run_read(db, op, d):
    projects = dict(db.execute("SELECT * FROM projects"))
    p = d.get("project", "").strip()
    body = d.get("body", "").strip()
    if op == "recall":
        if p not in projects:
            raise ValueError("请选择已有空间")
        return [dict(x) for x in db.execute(
            "SELECT * FROM notes WHERE project=? AND instr(lower(body),lower(?)) ORDER BY id DESC LIMIT 8",
            (p, body),
        )]
    if op == "profile":
        if p not in projects or p in SYSTEM_SPACES:
            raise ValueError("请选择独立会话")
        row = db.execute("SELECT settings FROM profiles WHERE project=?", (p,)).fetchone()
        return validate(json.loads(row[0]) if row else {})
    if op == "context":
        if p not in projects or p in SYSTEM_SPACES:
            raise ValueError("请选择独立会话")
        row = db.execute("SELECT settings FROM profiles WHERE project=?", (p,)).fetchone()
        profile = validate(json.loads(row[0]) if row else {})
        if d.get("budget") is not None:
            profile = validate({**profile, "budget": d["budget"]})
        notes = memory.recall(db, p, d.get("focus", ""), bridge.read_options(db)["lessons"])
        return compact(p, profile, notes, d.get("focus", ""))
    rows = []
    sleep = bridge.read_options(db)["sleep"]
    for name in projects:
        batch = ledger.records(db, name)
        receipt = ledger.decide([r.copy() for r in batch], sleep=sleep).receipt
        for record, decision in zip(batch, receipt):
            record.update(decision)
            rows.append(record)
    return dict(groups=memory.GROUPS, auto=bridge.status(db), projects=projects, styles=STYLES,
                defaults=DEFAULT, system=SYSTEM_SPACES, notes=sorted(rows, key=lambda r: -r["id"]))


def run(op="list", **d):
    db = connect_db()
    try:
        read_only = op in ("list", "context", "recall") or (op == "profile" and "settings" not in d)
        needs_labels = op in ("list", "context")
        if read_only:
            with db:
                db.execute("BEGIN")
                if _schema_ready(db) and (not needs_labels or _labels_ready(db)):
                    return _run_read(db, op, d)
        with db:
            if not _schema_ready(db):
                db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            if op=="pick":
                selected=bridge.pick(db,d["code"],d["number"])
                row=db.execute("SELECT settings FROM profiles WHERE project=?",(selected,)).fetchone()
                settings=validate(json.loads(row[0]) if row else {})
                notes=memory.recall(db,selected,reuse=bridge.read_options(db)["lessons"])
                return compact(selected,settings,notes)["text"]
            if op=="bridge":
                return bridge.bridge(db,d["client"],d["event"])
            if op=="auto":
                if "settings" in d:
                    values=d["settings"]
                    if not isinstance(values,dict) or any(k not in bridge.OPTIONS or type(v)!=bool for k,v in values.items()):
                        raise ValueError("请检查记忆选项")
                    db.executemany("INSERT OR REPLACE INTO et_options VALUES(?,?)",values.items())
                    if not values.get("write",True) or not values.get("recall",True):
                        db.execute("DELETE FROM et_choice")
                        db.execute("DELETE FROM et_turn")
                        db.execute("DELETE FROM et_sent")
                        db.execute("DELETE FROM et_active")
                if "paused" in d:
                    db.execute("INSERT OR REPLACE INTO et_options VALUES('pause',?)",(int(bool(d["paused"])),))
                    db.execute("DELETE FROM et_sent")
                    db.execute("DELETE FROM et_active")
                    db.execute("DELETE FROM et_turn")
                    db.execute("DELETE FROM et_choice")
                return bridge.status(db)
            projects = dict(db.execute("SELECT * FROM projects"))
            p = d.get("project","").strip()
            body = d.get("body","").strip()
            if op == "create":
                if not p or len(p)>50 or p in projects:
                    raise ValueError("请输入不重复的空间名（1–50 字）")
                db.execute("INSERT INTO projects VALUES(?,?)",(p,d.get("tags","")))
                if d.get("style"):
                    initial = validate({"style":d["style"]})
                    db.execute("INSERT OR REPLACE INTO profiles VALUES (?,?)",(p,json.dumps(initial)))
            elif op in ("profile", "context"):
                if p not in projects or p in SYSTEM_SPACES:
                    raise ValueError("请选择独立会话")
                row = db.execute("SELECT settings FROM profiles WHERE project=?", (p,)).fetchone()
                profile = validate(json.loads(row[0]) if row else {})
                if op == "profile":
                    if "settings" in d:
                        profile = validate({**profile, **d["settings"]})
                        header(p, profile)
                        db.execute("INSERT OR REPLACE INTO profiles VALUES (?,?)",
                                   (p, json.dumps(profile, ensure_ascii=False)))
                    return profile
                if d.get("budget") is not None:
                    profile = validate({**profile, "budget":d["budget"]})
                notes=memory.recall(db,p,d.get("focus",""),bridge.read_options(db)["lessons"])
                return compact(p, profile, notes, d.get("focus", ""))
            elif op == "review":
                ledger.review(db,p,d["id"],d["action"])
            elif op == "pin":
                if not db.execute("SELECT 1 FROM notes WHERE id=? AND project=?", (d["id"],p)).fetchone():
                    raise ValueError("记忆已变动，请刷新")
                if d["pinned"]:
                    db.execute("INSERT OR IGNORE INTO pins VALUES (?)", (d["id"],))
                else:
                    db.execute("DELETE FROM pins WHERE note=?", (d["id"],))
            elif op in ("save","move","recall"):
                if not p and op=="save":
                    hits = [k for k,v in projects.items() if k not in SYSTEM_SPACES
                            and any(t.casefold() in body.casefold() for t in [k]+re.split(r"[,，\s]+",v) if len(t)>=2)]
                    p = hits[0] if len(hits)==1 else "待整理"
                if p not in projects:
                    raise ValueError("请选择已有空间")
                if op=="save":
                    if not body:
                        raise ValueError("请填写记忆")
                    ledger.save(db,p,body,"manual")
                    memory.index_notes(db)
                elif op=="move":
                    db.execute("DELETE FROM pins WHERE note=?", (d["id"],))
                    db.execute("UPDATE notes SET project=? WHERE id=?",(p,d["id"]))
                else:
                    return [dict(x) for x in db.execute("SELECT * FROM notes WHERE project=? AND instr(lower(body),lower(?)) ORDER BY id DESC LIMIT 8",(p,body))]
            elif op=="delete":
                db.execute("DELETE FROM pins WHERE note=?", (d["id"],))
                db.execute("DELETE FROM notes WHERE id=?",(d["id"],))
            elif op=="list":
                memory.index_notes(db)
                rows=[]
                sleep=bridge.read_options(db)["sleep"]
                for name in projects:
                    batch=ledger.records(db,name)
                    receipt=ledger.decide([r.copy() for r in batch],sleep=sleep).receipt
                    for record,decision in zip(batch,receipt):
                        record.update(decision)
                        rows.append(record)
                return dict(groups=memory.GROUPS,auto=bridge.status(db),projects=projects,styles=STYLES,
                            defaults=DEFAULT,system=SYSTEM_SPACES,notes=sorted(rows,key=lambda r:-r["id"]))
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
        a.add_argument("op",choices=["create","save","list","recall","profile","context"])
        a.add_argument("--project",default="")
        a.add_argument("--body",default="")
        a.add_argument("--tags",default="")
        a.add_argument("--focus",default="")
        a.add_argument("--budget",type=int)
        a.add_argument("--plain",action="store_true",help="Print only the context, without JSON")
        for field in ("style","nickname","preferences","voice"):
            a.add_argument("--"+field)
        args=vars(a.parse_args())
        plain=args.pop("plain")
        if args["op"]=="profile":
            settings={k:args.pop(k) for k in DEFAULT if args.get(k) is not None}
            if settings:
                args["settings"]=settings
        if plain and args["op"]!="context":
            a.error("--plain 仅适用于 context")
        try:
            result=run(**args)
        except ValueError as exc:
            a.error(str(exc))
        if plain:
            sys.stdout.buffer.write(result["text"].encode("utf8"))
        else:
            print(json.dumps(result,ensure_ascii=False))
    else:
        with HTTPServer(("127.0.0.1",0),Panel) as server:
            url=f"http://127.0.0.1:{server.server_port}/"
            print(url,flush=True)
            webbrowser.open(url)
            server.serve_forever()
