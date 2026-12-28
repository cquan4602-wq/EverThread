"""Install user-level connectors; preserve unrelated plugins and previous file bytes."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

SOURCE=Path(__file__).resolve().parent
PLUGIN="dsh-everthread"
EVENTS=("UserPromptSubmit","Stop")

def write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(data)
    try:
        os.replace(f.name,path)
    finally:
        Path(f.name).unlink(missing_ok=True)

def encoded(obj):
    return (json.dumps(obj,ensure_ascii=False,indent=2)+"\n").encode()

def change(action,home,codex,desktop):
    home=Path(home).absolute()
    target=home/"connector-0.6"
    plugin=target/"dsh"
    link=desktop/"node_modules"/PLUGIN
    hooks=codex/"hooks.json"
    manifest=desktop/"package.json"
    state=home/"connected.json"
    if action=="status":
        return "已配置，重启客户端后检查连接" if state.exists() else "还没连接"
    paths={"codex":hooks,"dsh":manifest}
    if action=="off":
        if not state.exists():
            return "未连接"
        meta=json.loads(state.read_bytes())
        backup=Path(meta["backup"])
        changes={}
        for name in meta["installed"]:
            path=paths[name]
            if path.absolute()!=Path(meta[name]):
                raise ValueError("客户端路径已变化，请核对备份。")
            if not path.exists():
                continue
            if path.read_bytes()==(backup/(name+".after")).read_bytes():
                old=backup/(name+".before")
                changes[name]=old.read_bytes() if old.exists() else None
            else:
                obj=json.loads(path.read_bytes())
                if name=="codex":
                    for event in EVENTS:
                        groups=obj["hooks"].get(event,[])
                        for group in groups:
                            group["hooks"]=[h for h in group["hooks"] if h.get("command")!=meta["command"]]
                        obj["hooks"][event]=[g for g in groups if g["hooks"]]
                else:
                    if obj["dependencies"].get(PLUGIN)!=meta["dependency"]:
                        raise ValueError("插件来源已变化，请核对备份。")
                    obj["dependencies"].pop(PLUGIN)
                    obj["dsh"]["profile"]["bundles"].remove(PLUGIN)
                changes[name]=encoded(obj)
        for name,content in changes.items():
            if content is None:
                paths[name].unlink()
            else:
                write(paths[name],content)
        if "dsh" in meta["installed"] and link.exists() and link.resolve()==plugin.resolve():
            if link.is_symlink():
                link.unlink()
            elif os.name=="nt":
                link.rmdir()
        state.unlink()
        return "已断开。请重启客户端。记忆和备份仍保留在本机。"
    if action!="on":
        raise ValueError("使用 on、off 或 status")
    if state.exists():
        return "已经安装。若要重新安装，请先断开。"
    old={}
    changes={}
    py=Path(sys.executable).as_posix()
    script=(target/"bridge.py").as_posix()
    if any(c in py+script for c in '"$%\n\r`!'):
        raise ValueError("安装路径含特殊符号，请换一个目录。")
    command=(py if " " not in py else '"'+py+'"')+' -E -s "'+script+'"'
    dependency="link:"+plugin.as_posix()
    if codex.is_dir():
        old["codex"]=hooks.read_bytes() if hooks.exists() else None
        obj=json.loads(old["codex"]) if old["codex"] is not None else {}
        for event in EVENTS:
            groups=obj.setdefault("hooks",{}).setdefault(event,[])
            if any("everthread" in h.get("command","").lower() for g in groups for h in g["hooks"]):
                raise ValueError("已有 EverThread 连接，请先核对配置。")
            groups.append({"hooks":[{"type":"command","command":command,"timeout":4}]})
        changes["codex"]=encoded(obj)
    if manifest.exists():
        old["dsh"]=manifest.read_bytes()
        obj=json.loads(old["dsh"])
        bundles=obj["dsh"]["profile"]["bundles"]
        if PLUGIN in bundles or PLUGIN in obj["dependencies"] or os.path.lexists(link):
            raise ValueError("已有同名插件，未覆盖。")
        obj["dependencies"][PLUGIN]=dependency
        bundles.append(PLUGIN)
        changes["dsh"]=encoded(obj)
    if not changes:
        raise ValueError("未找到客户端，请先打开一次 Codex 或 DeepSeek Harness。")
    backup=home/"backups"/str(time.time_ns())
    backup.mkdir(parents=True)
    for name,data in changes.items():
        if old[name] is not None:
            write(backup/(name+".before"),old[name])
        write(backup/(name+".after"),data)
    meta=dict(backup=str(backup),installed=list(changes),command=command,dependency=dependency,
              codex=str(hooks.absolute()),dsh=str(manifest.absolute()))
    if target.exists() and not (target/".everthread").exists():
        raise ValueError("安装目录已被占用。")
    write(target/".everthread",b"EverThread 0.7.0")
    for filename in ("bridge.py","privacy.py","ledger.py","memory.py","context_engine.py","everthread.py","index.html","connect.py",
                     "dsh/package.json","dsh/index.js","dsh/cordis.patch.yml"):
        write(target/filename,(SOURCE/filename).read_bytes())
    write(plugin/"local.json",encoded(dict(home=str(home),python=sys.executable,script=script)))
    written=[]
    linked=False
    try:
        if "dsh" in changes:
            link.parent.mkdir(exist_ok=True)
            if os.name=="nt":
                import _winapi
                _winapi.CreateJunction(str(plugin),str(link))
            else:
                link.symlink_to(plugin,target_is_directory=True)
            linked=True
        for name,data in changes.items():
            path=paths[name]
            if (path.read_bytes() if path.exists() else None)!=old[name]:
                raise ValueError("设置刚刚有改动，请重试。")
            write(path,data)
            written.append(name)
        write(state,encoded(meta))
    except Exception:
        for name in written:
            if old[name] is None:
                paths[name].unlink(missing_ok=True)
            else:
                write(paths[name],old[name])
        if linked:
            link.unlink() if link.is_symlink() else link.rmdir()
        raise
    return "已安装："+", ".join(changes)+"。请重启客户端。若使用 Codex，请在 /hooks 中查看并信任这两个操作。\n备份："+str(backup)

if __name__=="__main__":
    root=Path.home()
    from everthread import HOME
    action=sys.argv[1] if len(sys.argv)>1 else "status"
    try:
        print(change(action, HOME,Path(os.getenv("CODEX_HOME") or root/".codex"),root/".dsh/profiles/desktop"))
    except Exception as e:
        print("操作未完成：",e)
        sys.exit(1)
