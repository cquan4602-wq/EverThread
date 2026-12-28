"""Derived labels and project-local incident recall. No extra copies of note text."""
import re
import sqlite3
import ledger

SCHEMA = ledger.SCHEMA + """
CREATE TABLE IF NOT EXISTS et_labels(note INTEGER PRIMARY KEY,kind TEXT,issue TEXT);
CREATE INDEX IF NOT EXISTS et_by_project ON notes(project,id);
CREATE TRIGGER IF NOT EXISTS et_delete_label AFTER DELETE ON notes
BEGIN DELETE FROM et_labels WHERE note=old.id; END;
CREATE TRIGGER IF NOT EXISTS et_edit_label AFTER UPDATE OF body ON notes
BEGIN DELETE FROM et_labels WHERE note=old.id; END;
"""
GROUPS=("需求与限制","项目决定","失败经验","有效做法","验证记录","待验证","下一步","一般记录")
ISSUE=re.compile(r'(?<![A-Za-z0-9])(?:[A-Z]{1,10}[-_]?\d{3,8}|[A-Z_]*ERROR|[A-Z]+EXCEPTION)(?![A-Za-z0-9])',re.I)
RULES=[
    (5,r"未验证|未经证实|无法确认|未证实|not verified|待验证|尚未|未确认|未测试|未经验证|没验证|还没测试|待核实|未实测|不确定|unverified|not tested"),
    (2,r"unresolved|not (?:resolved|fixed)|未解决|没有解决|未修复|仍然?失败|仍然?报错|不兼容|不能使用|没通过|未通过|仍出现"),
    (3,r"已解决|已修复|解决了|修复成功|恢复正常|复测通过|有效方案|有效做法|已恢复|resolved|fixed\b"),
    (2,r"失败|报错|出错|崩溃|无效|超时|阻塞|异常|failed|failure|traceback"),
    (0,r"需求[：:]|禁止|不得|不允许|不能|仅限|只允许|务必|必须|不要|约束|只在本地|must not|never"),
    (6,r"下一步|待办|接下来|TODO|next step"),
    (1,r"决定|确定采用|改为|约定|采用|决策|decision"),
    (4,r"已验证|实测|验证通过|测试通过|已确认|核实了|verified|passed"),
]
RULES=[(GROUPS[i],re.compile(p,re.I)) for i,p in RULES]


def classify(body):
    body=re.sub(r"^(提问|回复)：","",body).strip()
    return next((kind for kind,pattern in RULES if pattern.search(body)),GROUPS[-1])


def index_notes(db):
    # Reclassify old derived labels once. Never update the source notes.
    if not db.execute("SELECT 1 FROM et_options WHERE key='labels_06'").fetchone():
        db.execute("DELETE FROM et_labels")
        db.execute("INSERT INTO et_options VALUES('labels_06',1)")
    missing=db.execute("""SELECT n.id,n.body FROM notes n LEFT JOIN et_labels l ON n.id=l.note
                          WHERE l.note IS NULL""").fetchall()
    rows=[]
    for row in missing:
        codes={m.upper() for m in ISSUE.findall(row["body"])}
        rows.append((row["id"],classify(row["body"]),next(iter(codes)) if len(codes)==1 else ""))
    if rows:
        db.executemany("INSERT INTO et_labels VALUES(?,?,?)",rows)


def recall(db,project,focus="",reuse=True,current=""):
    # Separate long-lived categories from the rolling chat window. Never join across projects.
    index_notes(db)
    sleep=dict(db.execute("SELECT key,value FROM et_options")).get("sleep",1)
    notes=ledger.decide(ledger.records(db,project),focus,sleep,current)
    items=ledger.Selection()
    items.receipt=notes.receipt
    items.original=notes.original
    outcomes={}
    paired=set()
    seen=set()
    links={}
    try:
        for source,target,condition in db.execute("""SELECT source,target,condition FROM et_link
                WHERE project=? AND relation='failure_solution' AND status='active'""",(project,)):
            links[(source,target)]=condition
    except sqlite3.Error:
        links={}
    tokens=[s.casefold() for s in re.split(r"[,，\s]+",focus) if len(s)>=2 and s not in {"失败","问题","出现","做法","通过","解决","复测","之前","报错","测试","有效","错误","方案","上次","修复","之前的"}]
    for pos,row in enumerate(notes):
        item=dict(row)
        kind,code=item["kind"],item["issue"]
        body=item["body"]
        if kind in GROUPS[2:4] and not item["pinned"]:
            if not reuse:
                continue
            if kind==GROUPS[3] and item["origin"]=="助手回复" and not item["confirmed"]:
                # A claim of success isn't proof that the user's failure went away.
                if not tokens or any(t in body.casefold() for t in tokens):
                    items.append(item)
                continue
            key=(code,kind)
            if code and key in seen:
                continue
            if code:
                seen.add(key)
            hits=sum(t in body.casefold() for t in tokens)
            if kind==GROUPS[3] and code:
                outcomes[code]=item
            if kind==GROUPS[2]:
                if code and code in outcomes:
                    fix=outcomes[code]
                    if hits or not tokens or any(t in fix["body"].casefold() for t in tokens):
                        paired.add(code)
                        condition=links.get((item["id"],fix["id"]),"")
                        if condition and "【适用条件：" not in fix["body"]:
                            fix["body"]="【适用条件："+condition+"】"+fix["body"]
                        if "【后续做法，先核对条件】" not in fix["body"]:
                            fix["body"]="【后续做法，先核对条件】"+fix["body"]
                        item["body"]="【历史原因，已有后续做法】"+body
                    else:
                        continue
                else:
                    if tokens and not hits and pos>=6:
                        continue
                    item["body"]="【曾失败，先核对条件，勿原样重试】"+body
            elif code and (code,GROUPS[2]) in seen:
                continue
        items.append(item)
    items[:]=[i for i in items if i["pinned"] or not tokens or i["kind"]!=GROUPS[3]
            or i["issue"] in paired or not i["issue"]
            or any(t in i["body"].casefold() for t in tokens)]
    return items
