"""Project-local, reversible decisions over immutable note text. No model or network."""
from collections import defaultdict
from datetime import datetime, timedelta
import re
import sqlite3
import privacy

SCHEMA = """
CREATE TABLE IF NOT EXISTS et_source(note INTEGER PRIMARY KEY, role TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS et_review(note INTEGER PRIMARY KEY, action TEXT NOT NULL,
    horizon INTEGER NOT NULL, seq INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS et_review_clean AFTER DELETE ON notes BEGIN
    DELETE FROM et_source WHERE note=old.id;
    DELETE FROM et_review WHERE note=old.id;
END;
CREATE TRIGGER IF NOT EXISTS et_review_reset AFTER UPDATE OF project,body ON notes BEGIN
    DELETE FROM et_review WHERE note=old.id;
END;
CREATE TABLE IF NOT EXISTS et_evidence(
    note INTEGER PRIMARY KEY,
    project TEXT NOT NULL,
    kind TEXT NOT NULL,
    credibility INTEGER NOT NULL,
    reason TEXT NOT NULL,
    updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS et_link(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    source INTEGER NOT NULL,
    target INTEGER NOT NULL,
    relation TEXT NOT NULL,
    condition TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    updated INTEGER NOT NULL,
    UNIQUE(project, source, target, relation, condition)
);
CREATE INDEX IF NOT EXISTS et_link_project ON et_link(project,relation);
CREATE TRIGGER IF NOT EXISTS et_evidence_clean AFTER DELETE ON notes BEGIN
    DELETE FROM et_evidence WHERE note=old.id;
    DELETE FROM et_link WHERE source=old.id OR target=old.id;
END;
CREATE TRIGGER IF NOT EXISTS et_evidence_reset AFTER UPDATE OF project,body ON notes BEGIN
    DELETE FROM et_evidence WHERE note=old.id;
    DELETE FROM et_link WHERE source=old.id OR target=old.id;
END;
"""
FIELDS = {
    "主题色": "主题色|主色调|主色|品牌色|主题颜色",
    "背景色": "背景色|背景颜色",
    "按钮颜色": "按钮颜色|按钮色",
    "导出格式": "离线导出格式|导出格式|输出格式",
    "批次上限": "单批上限|批次上限|每批上限|每批最多",
    "默认语言": "默认语言|界面语言",
    "数据库": "数据库|存储引擎",
    "端口": "服务端口|端口号|端口",
    "框架": "前端框架|后端框架|开发框架",
}
FROM_VALUE=re.compile(r"("+ "|".join(FIELDS.values()) +r")\s*从[^，,。；;]{1,15}?(?=改成|改为|换成|换为|改用|调整为)")
SCOPE=re.compile(r"深色模式|浅色模式|夜间模式|日间模式|生产环境|测试环境|开发环境|移动端|桌面端|安卓端|iOS端|首页|详情页|封面|登录页")
VALUE=re.compile(r"^\s*(?:现在|最终|以后|统一|还是|就|先|确定|决定|从[^，。；]{1,15}?)?\s*"
                 r"(?:改成|改为|换成|换为|改用|设为|定为|调整为|设置为|确定为|使用|采用|选用|选择|默认|就是|用|为|是|[:：=])\s*"
                 r"([^，,。！？；;\n]{1,42})[，,。！？；;\n]?$")
TENTATIVE=re.compile(r"未决定|未确认|还没确认|先不改|不改成|不改为|之前|曾经|假设|推测|假设|可能|大概|也许|猜|似乎|建议|考虑|要不|要不要|是否|如果|假如|例如|比如|备选|试试|或许|\?|？|吗[。！]?$|未确定|待确认|还没定|暂定|不确定|好像|据说|maybe|perhaps",re.I)
REVISION=re.compile(r"还是用|还是选|决定|确定|确认|最终|改成|改为|改用|换成|换为|调整为|纠正|更正|以后|定为|以此为准|不再")
_FIELD_CLAIM_NAMES=r"(?:"+"|".join(FIELDS.values())+r"|配色)"
_AGENT_SET_VERB=r"(?:改成|改为|改用|换[成为]|设[成为]|设置为|调[成为]|调整为|定为|确定为|切换为)"
_AGENT_MOD=r"(?:已经|已|统一|最终|重新|先|直接|也|就|都|被){0,3}"
_AGENT_FROM_GAP=r"(?:从[^，,。；;：:]{1,15}?)?"
AGENT_CHANGE=re.compile(
    _FIELD_CLAIM_NAMES+r"\s*"+_AGENT_MOD+_AGENT_FROM_GAP+_AGENT_MOD+_AGENT_SET_VERB
    +r"|"+_FIELD_CLAIM_NAMES+r"\s*(?:现在是|目前是|当前是|已经是|已是)[^。！？；;\n]{1,30}(?:生效|更新|应用|启用)"
)
SPLIT=re.compile(r"\n+|(?<=[。！？；])|(?<=[.!?])\s+")
NEGATIVE=re.compile(r"禁止|不得|不许|必须|不要|不能|仅限|不允许|只能|严禁")
LABELS={"user":"用户原话","agent":"助手回复","manual":"手动记录","legacy":"历史记录"}
ACTION={"auto":"按规则判断","confirm":"用户确认","mute":"已忽略","deny":"已否定"}


def save(db,project,body,role):
    ident=db.execute("INSERT INTO notes(project,body) VALUES(?,?)",(project,body)).lastrowid
    db.execute("INSERT INTO et_source VALUES(?,?)",(ident,role))
    refresh_evidence_for_note(db,ident)
    link_note(db,project,ident)
    return ident


def review(db,project,ident,action):
    if action not in ACTION or not db.execute("SELECT 1 FROM notes WHERE project=? AND id=?",(project,ident)).fetchone():
        raise ValueError("这条记忆已变动，请刷新后重试。")
    if action=="auto":
        db.execute("DELETE FROM et_review WHERE note=?",(ident,))
    else:
        db.execute("""INSERT OR REPLACE INTO et_review VALUES(?,?,
          (SELECT max(id) FROM notes),(SELECT coalesce(max(seq),0)+1 FROM et_review))""",(ident,action))
    db.execute("DELETE FROM et_sent WHERE project=?",(project,))
    refresh_evidence_for_note(db,ident)
    if action=="confirm":
        link_note(db,project,ident)


def field_of(sentence):
    """Only match bounded, explicit settings. Do not infer a slot from a color alone."""
    hits=[]
    for label,pattern in FIELDS.items():
        for m in re.finditer(pattern,sentence):
            hits.append((label,m))
    if not hits:
        # A stand-alone colour decision must not overwrite a scoped UI property.
        colour=re.fullmatch(r"(?:提问：|回复：)?(?:决定[：:]?)?(?:最终|现在|还是|就)?(?:使用|用|改成|改为|选|换成)([蓝红黄绿白黑紫橙青粉灰]色)(?:吧|了)?[。！]?",sentence)
        if colour:
            return "配色",colour[1]
    if len(hits)!=1 or len(SCOPE.findall(sentence))>1:
        return None
    label,m=hits[0]
    if label=="框架":
        label=m[0]
    scope=SCOPE.search(sentence)
    if scope:
        label=scope[0]+"·"+label
    tail=sentence[m.end():]
    if m[0]=="每批最多":
        tail="为"+tail
    value=VALUE.fullmatch(tail)
    if not value or re.search(r"别|不再|不要|并非|不是|不改|先别|暂不|保持不变|禁止",sentence[:m.end()]):
        return None
    v=re.sub(r"[\s。；！]+$","",value[1]).casefold()
    if not v or re.search("或者|还是|还是用|不变|不确定|暂时|不知道|什么|不再|原来|之前",v):
        return None
    v=re.sub(r"(?:吧|呀|啦|呢|啊|哦|嘛|哈|~|～)+$","",v).strip() or v
    return (label,v) if v else None


def source(row):
    if row["role"]:
        return row["role"]
    if row["body"].startswith("回复："):
        return "agent"
    if row["body"].startswith("提问："):
        return "user"
    return "legacy"


def records(db,project,limit=-1):
    return [dict(r) for r in db.execute("""SELECT n.*,l.kind,l.issue,s.role,
        pins.note IS NOT NULL AS pinned,coalesce(v.action,'auto') AS action,
        coalesce(v.horizon,0) AS horizon,coalesce(v.seq,0) AS seq
        FROM notes n JOIN et_labels l ON l.note=n.id LEFT JOIN pins ON pins.note=n.id
        LEFT JOIN et_source s ON s.note=n.id LEFT JOIN et_review v ON v.note=n.id
        WHERE n.project=? ORDER BY n.id DESC LIMIT ?""",(project,limit))]


class Selection(list):
    def __init__(self):
        super().__init__()
        self.receipt=[]


CLAUSE=re.compile(r"[,，]\s*(?=禁止|不得|不许|必须|不要|不能|仅限|不允许|只能|严禁|另一个要求|主题色|背景色|按钮颜色|导出格式|下一步[：:])")


def sentences(body):
    for sentence in SPLIT.split(body):
        # Splitting "如果重做，主题色改为…" would drop its condition.
        if TENTATIVE.search(sentence):
            yield sentence
        else:
            yield from CLAUSE.split(sentence)


def setting_text(sentence, project):
    text = sentence.strip().removeprefix("提问：").removeprefix("回复：").strip()
    if project and text.startswith(project):
        text = text[len(project):].lstrip("，,:： ")
    return text


def declared_key(text):
    # Only an explicit, short "约定：字段=值" or "决定：字段=值" defines a
    # new project-local field. No guessing from arbitrary code assignments.
    marker, sep, rest = text.replace("：",":",1).partition(":")
    if not sep or marker not in ("约定","决定"):
        return ""
    key, eq, value = rest.replace("＝","=",1).partition("=")
    key = key.strip()
    if (eq and value.strip() and 2<=len(key)<=24 and key.isidentifier()
            and not NEGATIVE.search(key) and not TENTATIVE.search(text)):
        return key
    return ""


_CHANGES = ("改为","改成","换为","换成","调整为","设为","改用")


def custom_field(text, keys):
    if not keys:
        return None
    declared = declared_key(text)
    if declared:
        text = text.replace("：",":",1).partition(":")[2].strip()
    # Look up bounded prefixes, not every historical field for every sentence.
    for length in range(min(24,len(text)),1,-1):
        key = text[:length]
        if key not in keys:
            continue
        tail = text[length:].lstrip().replace("＝","=",1)
        if not declared and not tail.startswith(_CHANGES):
            continue
        match = VALUE.fullmatch(tail)
        if match:
            value = match[1].strip().rstrip("。！；").strip()
            if value and not value.startswith("=") and not NEGATIVE.search(value):
                return key,value.casefold()
    return None


def hidden_note(body):
    return privacy.sensitive(body) or privacy.optout(body)


def project_keys(rows, project, hidden):
    keys = set()
    for r in rows:
        if r["id"] in hidden or r["action"] in ("mute","deny") or source(r)=="agent":
            continue
        if "=" in r["body"] or "＝" in r["body"]:
            for raw in sentences(r["body"]):
                key = declared_key(setting_text(raw,project))
                if key:
                    keys.add(key)
    return keys


def local_change(db,project,text):
    if not text.startswith(("约定：","决定：")) and not any(word in text[:32] for word in _CHANGES):
        return False
    rows = records(db,project,160)
    hidden = {r["id"] for r in rows if hidden_note(r["body"])}
    return bool(custom_field(text,project_keys(rows,project,hidden)))


FAILURE_RE=re.compile(r"失败|报错|出错|崩溃|不兼容|超时|异常|未通过|没通过|failed|failure|traceback",re.I)
RESOLUTION_RE=re.compile(r"已解决|已修复|解决了|修复成功|有效方案|有效做法|已恢复|resolved|fixed\b",re.I)
VERIFIED_RE=re.compile(r"已验证|实测|验证通过|测试通过|复测通过|已确认|核实了|verified|passed",re.I)
DECISION_RE=re.compile(r"决定|确定采用|约定|改为|改成|决策|下一步|待办|TODO|必须|禁止|不得|不允许|只能|约束|验收",re.I)
PREF_RE=re.compile(r"偏好|喜欢|习惯|希望|更想|不喜欢|讨厌",re.I)
_CODE_RE=re.compile(r"(?<![A-Za-z0-9])(?:[A-Z]{1,10}[-_]?\d{3,8}|[A-Z_]*ERROR|[A-Z]+EXCEPTION)(?![A-Za-z0-9])",re.I)
_CONDITION_RE=re.compile(r"(?:旧|新)?驱动|GPU|CPU|并发|串行|离线|在线|Windows|macOS|Linux|安卓|iOS|移动端|桌面端|旧版|新版|旧环境|新环境|本地|云端",re.I)
_CONDITION_DISPLAY={"gpu":"GPU","cpu":"CPU","windows":"Windows","macos":"macOS","linux":"Linux","ios":"iOS"}


def _origin(body,role=""):
    if role:
        return role
    if body.startswith("回复："):
        return "agent"
    if body.startswith("提问："):
        return "user"
    return "legacy"


def _clean_body(body):
    return re.sub(r"^(?:提问|回复)：","",str(body or "")).strip()


def evidence_for(body,origin="legacy",action="auto"):
    """Return (kind, credibility 0-100, static reason). Never stores raw text."""
    if action=="deny":
        return ("user_denied",0,"你明确否定了这条")
    if action=="confirm":
        return ("user_confirmed",92,"你明确确认了这条")
    if privacy.optout(body) or privacy.sensitive(body):
        return ("private",0,"可能含敏感值或要求不记录，仅本机保留")
    if origin=="agent":
        return ("assistant_speculation",25,"助手未经用户确认，只作参考")
    text=_clean_body(body)
    if TENTATIVE.search(text) and not NEGATIVE.search(text):
        return ("user_idea",35,"临时设想或待确认，不算已定事实")
    if RESOLUTION_RE.search(text):
        return ("resolution",76,"有效做法或已验证的解决方案")
    if VERIFIED_RE.search(text):
        return ("verified_fact",82,"用户记录中写明已验证或实测")
    if FAILURE_RE.search(text):
        return ("failure",70,"失败经验，需核对条件")
    if DECISION_RE.search(text) or NEGATIVE.search(text):
        return ("user_decision",85,"用户明确决定或限制")
    if PREF_RE.search(text):
        return ("user_preference",72,"用户偏好或习惯")
    if origin=="manual":
        return ("manual_statement",66,"手动记录")
    if origin=="legacy":
        return ("legacy_record",56,"历史记录")
    return ("user_statement",60,"用户普通陈述")


def refresh_evidence_for_note(db,ident):
    row=db.execute("""SELECT n.project,n.body,coalesce(s.role,'') AS role,
        coalesce(v.action,'auto') AS action FROM notes n
        LEFT JOIN et_source s ON s.note=n.id LEFT JOIN et_review v ON v.note=n.id
        WHERE n.id=?""",(ident,)).fetchone()
    if not row:
        db.execute("DELETE FROM et_evidence WHERE note=?",(ident,))
        return
    project,body,role,action=row[0],row[1],row[2],row[3]
    kind,cred,reason=evidence_for(body,_origin(body,role),action)
    db.execute("""INSERT OR REPLACE INTO et_evidence
        (note,project,kind,credibility,reason,updated) VALUES(?,?,?,?,?,?)""",
        (ident,project,kind,int(cred),reason,int(datetime.now().timestamp())))


def condition_from(body):
    tokens={}
    for match in _CONDITION_RE.findall(_clean_body(body)):
        low=match.casefold()
        tokens[low]=_CONDITION_DISPLAY.get(low,match)
    return "、".join(tokens[k] for k in sorted(tokens))


def _codes(body):
    return {m.upper() for m in _CODE_RE.findall(_clean_body(body))}


def sync_links(db,project):
    """Rebuild traceable failure→solution links for one project (bounded, no cross-project)."""
    db.execute("DELETE FROM et_link WHERE project=? AND relation='failure_solution'",(project,))
    rows=db.execute("""SELECT n.id,n.body,coalesce(s.role,'') AS role,
        coalesce(v.action,'auto') AS action FROM notes n
        LEFT JOIN et_source s ON s.note=n.id LEFT JOIN et_review v ON v.note=n.id
        WHERE n.project=? ORDER BY n.id""",(project,)).fetchall()
    fails=[]
    fixes=[]
    for row in rows:
        ident,body,role,action=row[0],row[1],row[2],row[3]
        clean=_clean_body(body)
        if not clean:
            continue
        codes=_codes(clean)
        if not codes:
            continue
        origin=_origin(body,role)
        if RESOLUTION_RE.search(clean) and not (origin=="agent" and action!="confirm"):
            fixes.append((ident,codes))
        elif FAILURE_RE.search(clean) and not RESOLUTION_RE.search(clean):
            fails.append((ident,codes,condition_from(body)))
    now=int(datetime.now().timestamp())
    for code in {c for _,cs,_ in fails for c in cs}:
        group_f=[f for f in fails if code in f[1]]
        group_x=[f for f in fixes if code in f[1]]
        for f_id,_,f_cond in group_f:
            for x_id,_ in sorted(group_x,key=lambda x:x[0],reverse=True)[:2]:
                db.execute("""INSERT OR IGNORE INTO et_link
                    (project,source,target,relation,condition,status,updated)
                    VALUES(?,?,?,?,?,?,?)""",
                    (project,f_id,x_id,"failure_solution",f_cond,"active",now))


def link_note(db,project,ident):
    """Incrementally link a newly saved/confirmed failure or solution to recent peers."""
    row=db.execute("""SELECT n.body,coalesce(s.role,'') AS role,
        coalesce(v.action,'auto') AS action FROM notes n
        LEFT JOIN et_source s ON s.note=n.id LEFT JOIN et_review v ON v.note=n.id
        WHERE n.id=?""",(ident,)).fetchone()
    if not row:
        return
    body,role,action=row[0],row[1],row[2]
    clean=_clean_body(body)
    codes=_codes(clean)
    if not codes:
        return
    origin=_origin(body,role)
    new_fix=bool(RESOLUTION_RE.search(clean)) and not (origin=="agent" and action!="confirm")
    new_fail=bool(FAILURE_RE.search(clean)) and not RESOLUTION_RE.search(clean)
    if not (new_fix or new_fail):
        return
    others=db.execute("""SELECT n.id,n.body,coalesce(s.role,'') AS role,
        coalesce(v.action,'auto') AS action FROM notes n
        LEFT JOIN et_source s ON s.note=n.id LEFT JOIN et_review v ON v.note=n.id
        WHERE n.project=? AND n.id<>? ORDER BY n.id DESC LIMIT 400""",(project,ident)).fetchall()
    now=int(datetime.now().timestamp())
    for other in others:
        oid,obody,orole,oaction=other[0],other[1],other[2],other[3]
        oclean=_clean_body(obody)
        ocodes=_codes(oclean)
        if not (codes & ocodes):
            continue
        o_origin=_origin(obody,orole)
        o_fix=bool(RESOLUTION_RE.search(oclean)) and not (o_origin=="agent" and oaction!="confirm")
        o_fail=bool(FAILURE_RE.search(oclean)) and not RESOLUTION_RE.search(oclean)
        if new_fail and o_fix:
            fail_id,fail_body,fix_id=ident,body,oid
        elif new_fix and o_fail:
            fail_id,fail_body,fix_id=oid,obody,ident
        else:
            continue
        db.execute("""INSERT OR IGNORE INTO et_link
            (project,source,target,relation,condition,status,updated)
            VALUES(?,?,?,?,?,?,?)""",
            (project,fail_id,fix_id,"failure_solution",condition_from(fail_body),"active",now))


def sync_evidence(db,project=None):
    """Backfill derived evidence and links for notes written before 0.7.0."""
    missing=db.execute("""SELECT n.id,n.project FROM notes n
        LEFT JOIN et_evidence e ON e.note=n.id WHERE e.note IS NULL""").fetchall()
    projects=set()
    for ident,proj in missing:
        refresh_evidence_for_note(db,ident)
        projects.add(proj)
    for proj in projects:
        sync_links(db,proj)
    return len(missing)


def decide(rows,focus="",sleep=True,current=""):
    """Build the effective projection. Raw notes and history are never rewritten."""
    now=datetime.now()
    threshold=(now-timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
    terms={x.casefold() for x in re.split(r"[,，\s]+",focus) if len(x)>=2}
    choices=defaultdict(list)
    parts={}
    out=Selection()
    out.original=sum(len(r['body']) for r in rows)
    project = rows[0]["project"] if rows else ""
    hidden = {r["id"] for r in rows if hidden_note(r["body"])}
    keys = project_keys(rows,project,hidden)
    base_info={}

    def resolve(sentence):
        return field_of(sentence) or custom_field(setting_text(sentence,project),keys)

    if current:
        # Shadow old matching settings before the new user instruction is persisted.
        for s in sentences(current):
            slot=resolve(s)
            if slot and not TENTATIVE.search(s) and (REVISION.search(s) or slot[0] in keys):
                choices[slot[0]].append(((float("inf"),0,0),slot[1],True,None))
    for pos,r in enumerate(rows):
        ident=r["id"]
        origin=source(r)
        human=r["action"]=="confirm"
        r.update(origin=LABELS[origin],state="正常",reason="本项目的近期记录",confirmed=human)
        if human:
            r.update(state="已确认",reason="由你明确确认")
        elif origin=="agent":
            r.update(state="助手转述",reason="只作参考，没有独立核实")
        body=r["body"]
        kind,cred,why=evidence_for(body,origin,r["action"])
        base_info[ident]=(kind,int(cred),why)
        if ident in hidden:
            # Suppress before both conflict resolution and lexical routing. Even
            # pinned or confirmed old notes must not be used as model context.
            r.update(state="仅本机",reason="可能含敏感值或要求不记录，不向助手提供")
            parts[ident]=[]
            continue
        pieces=[]
        for i,raw in enumerate(sentences(body)):
            s=raw.strip()
            if not s:
                continue
            slot=resolve(s)
            uncertain=bool(TENTATIVE.search(s)) and not human
            tag=(ident,i)
            pieces.append((tag,s,slot,uncertain))
            if slot and (human or (origin!="agent" and not uncertain)):
                rank=(max(ident,r["horizon"]),r["seq"],i)
                choices[slot[0]].append((rank,slot[1],human or bool(REVISION.search(s)),tag))
        parts[ident]=pieces
        old=pos>=120 or r["stamp"]<threshold
        protected=(r["pinned"] or human or r["kind"]!="一般记录" or NEGATIVE.search(body)
                   or any(slot and not tentative for _,_,slot,tentative in pieces))
        if sleep and old and not protected:
            matches=[x for x in terms if x in body.casefold()]
            if any(len(x)>=3 for x in matches) or len(matches)>=2 or (len(terms)==1 and matches):
                r.update(state="已唤醒",reason="旧记录与这次关键词相符")
            else:
                r.update(state="已休眠",reason="超过 30 天或不在最近 120 条内，原文仍可搜索")
    verdict={}
    conflicts={}
    for key,claims in choices.items():
        claims.sort(reverse=True)
        top=claims[0]
        rivals=set()
        for _,v,decisive,_ in claims:
            rivals.add(v)
            if decisive:
                break
        if len(rivals)>1:
            conflicts[key]=top[3]
            verdict[key]=None
        else:
            verdict[key]=top[3]
    for r in rows:
        ident=r["id"]
        kept=[]
        rejected=[]
        agent=source(r)=="agent" and not r["confirmed"]
        if r["state"]=="仅本机":
            pass
        elif r["action"]=="deny":
            r.update(state="已否定",reason="你明确否定了这条，原文仍保留，可恢复自动判断")
        elif r["action"]=="mute":
            r.update(state="已忽略",reason="你选择了不再带上，仍可恢复")
        elif r["state"]!="已休眠":
            for tag,s,slot,uncertain in parts[ident]:
                if agent and not uncertain and (slot or AGENT_CHANGE.search(s)):
                    # 未经确认的助手回复即使自称“已经改成/已经设为/已经生效”，也不能当用户决定。
                    # 尾随从句会让 field_of() 认不出槽位，所以只认字段词紧跟改口或生效断言。
                    rejected.append(("待核实","助手不能替用户拍板或改口"))
                    continue
                if slot:
                    key=slot[0]
                    winner=verdict.get(key)
                    if agent or uncertain:
                        rejected.append(("待核实","助手或疑问句不能替你做决定"))
                        continue
                    if key in conflicts:
                        rejected.append(("待确认",f"{key}有不同说法，请选一条确认"))
                        if tag==conflicts[key]:
                            kept.append(f"【待确认】{key}有不同说法，请先向用户确认。")
                        continue
                    if tag!=winner:
                        why=f"已被 #{winner[0]} 的{key}替代" if winner else "当前消息已改动这一项"
                        rejected.append(("已替代",why))
                        continue
                    r.update(state="当前决定",reason=f"{key}以这条为准" + ("（你已确认）" if r["confirmed"] else ""))
                if uncertain and not NEGATIVE.search(s.replace("要不要","")):
                    rejected.append(("待核实","提问或猜想不当成已确认事实"))
                    continue
                if agent and (r["kind"] in ("验证记录","项目决定","有效做法","需求与限制")
                              or NEGATIVE.search(s) or re.search(r"已验证|已确认|已实测|已生效|已切换|已更新|通过|成功|确定",s)):
                    s="【助手未核】"+s
                if slot and not uncertain:
                    # In "from X to Y", retain only Y in the effective excerpt.
                    # The receipt and raw note still have the exact historical wording.
                    s=FROM_VALUE.sub(r"\1",s,count=1)
                kept.append(s)
            if rejected:
                state,reason=rejected[0]
                if kept and not any(x.startswith("【待确认】") for x in kept):
                    state="部分保留"
                    reason+="，其他句子照常判断"
                r.update(state=state,reason=reason)
        kind,cred,why=base_info.get(ident,("user_statement",50,""))
        state=r["state"]
        if state=="仅本机":
            kind,cred="private",0
        elif state in ("已否定","已忽略"):
            kind,cred="user_denied",0
        elif state=="已替代":
            kind,cred="obsolete_decision",min(cred,15)
        elif state=="待确认":
            kind,cred="pending_conflict",min(cred,35)
        elif state=="待核实":
            kind,cred="unverified",min(cred,30)
        elif state=="助手转述":
            kind,cred="assistant_speculation",min(cred,25)
        elif state=="已休眠":
            cred=min(cred,45)
        elif state in ("当前决定","已确认"):
            cred=max(cred,85)
            if kind in ("user_statement","legacy_record","manual_statement"):
                kind="user_decision"
        r["credibility"]=int(cred)
        r["evidence_kind"]=kind
        r["evidence_reason"]=why
        out.receipt.append({k:r[k] for k in ("id","state","reason","origin","action","credibility","evidence_kind","evidence_reason")})
        if kept:
            r["body"]="\n".join(kept)
            if r["state"]=="已唤醒":
                r["wake"]=True
            out.append(r)
    return out
