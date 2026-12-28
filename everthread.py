import json, os, re, sys, sqlite3, webbrowser, secrets
import hashlib, platform, shutil, subprocess, tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
import bridge, memory, ledger, privacy
from context_engine import DEFAULT, STYLES, SYSTEM_SPACES, compact, validate, header
from http.server import BaseHTTPRequestHandler, HTTPServer

HOME = Path(os.getenv("EVERTHREAD_HOME") or Path.home()/".everthread")
DB_TIMEOUT = 10
SCHEMA_VERSION = 3


def connect_db(timeout=None, home=None, migrate_journal=True):
    """Open memory.db with settings that tolerate concurrent hook processes.

    WAL lets a hook write while the panel (or another hook) is reading. WAL is
    saved in the database file, so an existing memory.db is upgraded in place
    without touching any rows. busy_timeout gives a concurrent writer time to
    finish instead of failing immediately with "database is locked".

    With migrate_journal=False the connection never changes the source's
    journal mode (used by backup so a legacy rollback-mode DB stays untouched).
    """
    wait = DB_TIMEOUT if timeout is None else timeout
    base = HOME if home is None else Path(home)
    base.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(base/"memory.db", timeout=wait)
    try:
        db.row_factory = sqlite3.Row
        db.execute(f"PRAGMA busy_timeout={int(wait * 1000)}")
        try:
            row = db.execute("PRAGMA journal_mode").fetchone()
            mode = (row[0] if row else "").lower()
            if migrate_journal and mode != "wal":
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
    "et_source", "et_review", "et_labels", "et_trace",
    "et_alias", "et_alias_evidence", "et_alias_usage",
    "et_evidence", "et_link",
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
                if db.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
                    db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM et_options WHERE key='evidence_07'").fetchone():
                ledger.sync_evidence(db)
                db.execute("INSERT OR IGNORE INTO et_options VALUES('evidence_07',1)")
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
            if op=="aliases":
                action=d.get("action","list")
                if action=="list":
                    return bridge.aliases_list(db)
                if action=="delete":
                    if not str(d.get("alias","")).strip():
                        raise ValueError("请指定要删除的别名")
                    return {"removed":bridge.alias_delete(db,d.get("project",""),d["alias"])}
                if action=="reset":
                    return {"removed":bridge.alias_reset(db,d.get("project",""))}
                raise ValueError("请选择 list、delete 或 reset")
            projects = dict(db.execute("SELECT * FROM projects"))
            p = d.get("project","").strip()
            body = d.get("body","").strip()
            if op == "create":
                if privacy.sensitive(p) or privacy.sensitive(d.get("tags","")):
                    raise ValueError("名称或关键词可能含敏感值。")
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
                        if any(privacy.sensitive(v) for v in d["settings"].values() if isinstance(v,str)):
                            raise ValueError("会话设置可能含敏感值，请移除后再保存。")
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
                    if privacy.sensitive(body):
                        raise ValueError("这条内容可能含敏感值，请移除后再保存。")
                    ledger.save(db,p,body,"manual")
                    memory.index_notes(db)
                elif op=="move":
                    old_row=db.execute("SELECT project FROM notes WHERE id=?", (d["id"],)).fetchone()
                    db.execute("DELETE FROM pins WHERE note=?", (d["id"],))
                    db.execute("UPDATE notes SET project=? WHERE id=?",(p,d["id"]))
                    ledger.refresh_evidence_for_note(db,d["id"])
                    ledger.sync_links(db,p)
                    if old_row and old_row[0]!=p:
                        ledger.sync_links(db,old_row[0])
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


CONNECTOR_FILES = (
    "bridge.py", "privacy.py", "ledger.py", "memory.py", "context_engine.py", "everthread.py",
    "index.html", "connect.py", "dsh/package.json", "dsh/index.js", "dsh/cordis.patch.yml",
)
SOURCE_DIR = Path(__file__).resolve().parent


def _sha256_file(path):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _file_size(path):
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0


def _node_info():
    exe = shutil.which("node")
    if not exe:
        return False, None
    try:
        p = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=5)
        version = p.stdout.strip() if p.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        version = None
    return True, version or None


def _table_names(db):
    try:
        return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.Error:
        return set()


def _count_rows(db, tables):
    counts = {}
    for name in sorted(tables):
        if name.startswith("sqlite_"):
            continue
        quoted = '"' + name.replace('"', '""') + '"'
        try:
            counts[name] = int(db.execute("SELECT COUNT(*) FROM " + quoted).fetchone()[0])
        except sqlite3.Error:
            pass
    return counts


def doctor(home=None):
    """Read-only self check. Never creates directories/tables or switches WAL."""
    base = Path(home) if home is not None else HOME
    dbfile = base / "memory.db"
    node_available, node_version = _node_info()
    report = {
        "env": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "node_available": node_available,
            "node_version": node_version,
        },
        "database": {
            "exists": dbfile.is_file(),
            "size_bytes": 0, "wal_bytes": 0, "shm_bytes": 0,
            "journal_mode": None, "synchronous": None, "user_version": None,
            "schema_ready": False, "trace_available": False, "counts": {},
        },
        "connector": {"connected_json_exists": False, "connector_dir_exists": False, "files": {}},
        "status": {"paused": False, "settings": {}, "clients": []},
        "trace": {"available": False, "trace_available": False, "recent": [], "summary": {}},
    }

    conn_dir = base / "connector-0.6"
    report["connector"]["connected_json_exists"] = (base / "connected.json").is_file()
    report["connector"]["connector_dir_exists"] = conn_dir.is_dir()
    files = {}
    for rel in CONNECTOR_FILES:
        src_hash = _sha256_file(SOURCE_DIR / rel)
        inst_hash = _sha256_file(conn_dir / rel)
        if inst_hash is None:
            status = "missing"
        elif src_hash is not None and inst_hash == src_hash:
            status = "match"
        else:
            status = "outdated"
        files[rel] = {
            "status": status,
            "source": src_hash[:12] if src_hash else None,
            "installed": inst_hash[:12] if inst_hash else None,
        }
    report["connector"]["files"] = files

    if report["database"]["exists"]:
        report["database"]["size_bytes"] = _file_size(dbfile)
        report["database"]["wal_bytes"] = _file_size(str(dbfile) + "-wal")
        report["database"]["shm_bytes"] = _file_size(str(dbfile) + "-shm")
        uri = "file:" + quote(dbfile.as_posix(), safe="/:") + "?mode=ro"
        db = None
        try:
            db = sqlite3.connect(uri, uri=True)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA busy_timeout=1000")
            report["database"]["journal_mode"] = str(db.execute("PRAGMA journal_mode").fetchone()[0]).lower()
            report["database"]["synchronous"] = int(db.execute("PRAGMA synchronous").fetchone()[0])
            report["database"]["user_version"] = int(db.execute("PRAGMA user_version").fetchone()[0])
            tables = _table_names(db)
            trace_available = "et_trace" in tables
            report["database"]["trace_available"] = trace_available
            report["trace"]["available"] = trace_available
            report["trace"]["trace_available"] = trace_available
            report["database"]["counts"] = _count_rows(db, tables)
            try:
                report["database"]["schema_ready"] = bool(_schema_ready(db))
            except sqlite3.Error:
                report["database"]["schema_ready"] = False
            if "et_options" in tables:
                opts = {}
                try:
                    opts = {r[0]: r[1] for r in db.execute("SELECT key,value FROM et_options")}
                except sqlite3.Error:
                    opts = {}
                report["status"]["paused"] = bool(int(opts.get("pause", 0) or 0) == 1)
                report["status"]["settings"] = {k: bool(opts.get(k, default)) for k, default in bridge.OPTIONS.items()}
            if "et_status" in tables:
                try:
                    report["status"]["clients"] = [dict(x) for x in db.execute(
                        "SELECT client,project,datetime(seen,'unixepoch','localtime') AS stamp "
                        "FROM et_status ORDER BY seen DESC")]
                except sqlite3.Error:
                    report["status"]["clients"] = []
            if trace_available:
                try:
                    report["trace"]["recent"] = [dict(x) for x in db.execute(
                        "SELECT ts,client,event,outcome,project,reason,packet_chars,duration_ms "
                        "FROM et_trace ORDER BY id DESC LIMIT 10")]
                    summary = {}
                    for row in db.execute(
                            "SELECT outcome, COUNT(*) AS n FROM "
                            "(SELECT outcome FROM et_trace ORDER BY id DESC LIMIT 200) "
                            "GROUP BY outcome ORDER BY n DESC, outcome"):
                        summary[str(row[0])] = int(row[1])
                    report["trace"]["summary"] = summary
                except sqlite3.Error:
                    report["trace"]["recent"] = []
                    report["trace"]["summary"] = {}
        except sqlite3.Error as exc:
            report["database"]["error"] = type(exc).__name__
        finally:
            if db is not None:
                db.close()
    return report


def _format_doctor(report):
    env = report["env"]
    db = report["database"]
    conn = report["connector"]
    status = report["status"]
    trace = report["trace"]
    lines = ["EverThread 自检（只读）"]
    if env.get("node_version"):
        node = f"Node {env['node_version']}"
    else:
        node = "Node 已找到但版本未知" if env.get("node_available") else "Node 不可用"
    lines.append(f"环境: Python {env['python']} | {env['platform']} | {node}")
    if not db["exists"]:
        lines.append("数据库: 不存在（未创建 memory.db，也不会自动建库）")
    else:
        counts = " ".join(f"{k}={v}" for k, v in db["counts"].items()) or "无表"
        lines.append(
            f"数据库: 存在 | {db['size_bytes']} 字节 | WAL {db['wal_bytes']} | SHM {db['shm_bytes']} | "
            f"模式 {db['journal_mode']} | synchronous {db['synchronous']} | user_version {db['user_version']} | "
            f"schema_ready {db['schema_ready']} | trace_available {db['trace_available']}"
        )
        lines.append(f"  表行数: {counts}")
    files = conn["files"]
    matched = sum(1 for v in files.values() if v["status"] == "match")
    outdated = [k for k, v in files.items() if v["status"] == "outdated"]
    missing = [k for k, v in files.items() if v["status"] == "missing"]
    lines.append(
        f"连接器: connected.json={'有' if conn['connected_json_exists'] else '无'} | "
        f"connector-0.6={'存在' if conn['connector_dir_exists'] else '不存在'} | 匹配 {matched}/{len(files)}"
    )
    if outdated:
        lines.append("  过时: " + ", ".join(f"{k}({files[k]['installed']}→{files[k]['source']})" for k in outdated))
    if missing:
        lines.append("  缺失: " + ", ".join(missing))
    lines.append(
        f"状态: 暂停={status['paused']} | 客户端记录={len(status['clients'])} | 开关="
        + json.dumps(status["settings"], ensure_ascii=False, sort_keys=True)
    )
    if trace["available"]:
        summary = " ".join(f"{k}={v}" for k, v in trace["summary"].items()) or "无记录"
        lines.append(f"轨迹: 可用 | 最近显示 {len(trace['recent'])} 条 | 近 200 条汇总: {summary}")
    else:
        lines.append("轨迹: 不可用（无 et_trace 表）")
    lines.append("提示: doctor 只读；备份请用 python everthread.py backup --out <目录或新文件>")
    return "\n".join(lines) + "\n"


def _backup_target(out_path):
    out = Path(out_path)
    if out.exists():
        if out.is_dir():
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            out = out / f"memory-backup-{stamp}.db"
            if out.exists():
                raise ValueError("同名备份文件已存在，请稍后重试或换一个输出目录")
            return out
        raise ValueError("备份文件已存在，拒绝覆盖；请换一个文件名")
    return out


def backup_db(out_path, home=None):
    """Online consistent hot backup using SQLite's native backup API."""
    base = HOME if home is None else Path(home)
    dbfile = base / "memory.db"
    if not dbfile.is_file():
        raise ValueError("源数据库 memory.db 不存在，未创建空备份")
    target = _backup_target(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    suffixes = ("-wal", "-shm", "-journal")

    def check_destination():
        if any(target.resolve() == Path(str(dbfile.resolve()) + suffix) for suffix in suffixes):
            raise ValueError("请勿将备份路径设为正在使用的数据库辅助文件。")
        if any(os.path.lexists(str(target)+suffix) for suffix in ("", *suffixes)):
            raise ValueError("目标或同名辅助文件已存在，请另选备份名。")

    check_destination()
    # SQLite must never open the public target: even opening it may modify an
    # unrelated hot journal. Only clean up the staging directory that we own.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".et-backup-") as td:
        staged = Path(td)/"snapshot.db"
        with closing(connect_db(home=base, migrate_journal=False)) as src, \
                closing(sqlite3.connect(staged)) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise RuntimeError("无法生成独立备份文件")
            if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("备份完整性检查失败")
            notes = dst.execute("SELECT COUNT(*) FROM notes").fetchone()[0] if "notes" in _table_names(dst) else 0
        size = staged.stat().st_size
        check_destination()
        # Atomic no-replace publication. Never unlink a path in the output folder.
        if os.name == "nt":
            os.rename(staged, target)  # On Windows an existing destination is an error.
        else:
            os.link(staged, target)
    return {"path": str(target), "size_bytes": size, "notes": notes, "integrity": "ok"}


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
        a.add_argument("op",choices=["create","save","list","recall","profile","context","doctor","backup","aliases"])
        a.add_argument("--project",default="")
        a.add_argument("--body",default="")
        a.add_argument("--tags",default="")
        a.add_argument("--focus",default="")
        a.add_argument("--budget",type=int)
        a.add_argument("--plain",action="store_true",help="Print only the context, without JSON")
        a.add_argument("--json",action="store_true",help="With doctor: print JSON")
        a.add_argument("--out",default=None,help="With backup: output directory or new .db file")
        a.add_argument("--action",default="list",help="With aliases: list, delete or reset")
        a.add_argument("--alias",default="",help="With aliases delete: alias text")
        for field in ("style","nickname","preferences","voice"):
            a.add_argument("--"+field)
        args=vars(a.parse_args())
        plain=args.pop("plain")
        as_json=args.pop("json")
        out_path=args.pop("out")
        op=args["op"]
        if op=="doctor":
            if out_path is not None:
                a.error("--out 仅适用于 backup")
            report=doctor()
            if as_json:
                print(json.dumps(report,ensure_ascii=False))
            else:
                sys.stdout.write(_format_doctor(report))
            sys.exit(0)
        if op=="backup":
            if as_json:
                a.error("--json 仅适用于 doctor")
            if not out_path:
                a.error("backup 需要 --out <目录或新文件>")
            try:
                result=backup_db(out_path)
            except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
                print(f"备份失败：{exc}",file=sys.stderr)
                sys.exit(1)
            print(json.dumps(result,ensure_ascii=False))
            sys.exit(0)
        if as_json:
            a.error("--json 仅适用于 doctor")
        if out_path is not None:
            a.error("--out 仅适用于 backup")
        if op!="aliases":
            args.pop("action",None)
            args.pop("alias",None)
        if op=="profile":
            settings={k:args.pop(k) for k in DEFAULT if args.get(k) is not None}
            if settings:
                args["settings"]=settings
        if plain and op!="context":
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
