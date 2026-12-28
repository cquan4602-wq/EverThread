"""Synthetic scale benchmark for 0.7.0. Uses isolated temporary homes only; no network."""
import contextlib
import json
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

import bridge
import everthread as et
import ledger
import memory

PROJECT = "关键项目"
DECOY = "诱饵标记不应出现"
KEY = "关键标记-断电恢复与CPU串行方案"


def percentile(values, p):
    values = sorted(values)
    if not values:
        return 0.0
    idx = min(len(values) - 1, max(0, round((len(values) - 1) * p)))
    return values[idx]


def bench(n):
    with tempfile.TemporaryDirectory(prefix=f"everthread-scale-{n}-") as folder:
        previous = et.HOME
        et.HOME = Path(folder)
        try:
            et.run("create", project=PROJECT)
            with contextlib.closing(sqlite3.connect(et.HOME / "memory.db")) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("INSERT OR IGNORE INTO projects VALUES(?, '')", (PROJECT,))
                for j in range(1, 10):
                    db.execute("INSERT OR IGNORE INTO projects VALUES(?, '')", (f"项目{j}",))
                rows = []
                for i in range(n):
                    if i % 10 == 0:
                        proj, body = PROJECT, f"决定：{KEY}（第{i}条）"
                    else:
                        proj, body = f"项目{i % 10}", f"决定：项目{i % 10} 的普通记录 {i}。{DECOY}"
                    cur = db.execute("INSERT INTO notes(project,body) VALUES(?,?)", (proj, body))
                    db.execute("INSERT INTO et_source VALUES(?,?)", (cur.lastrowid, "user"))
                    rows.append((proj, cur.lastrowid))
                memory.index_notes(db)
                ledger.sync_evidence(db)
            et.run("auto", settings={"write": False, "recall": True})
            times = []
            out = ""
            for i in range(20):
                t0 = time.perf_counter()
                out = et.run("bridge", client="Codex", event=dict(
                    session_id="scale", turn_id=str(i + 1), hook_event_name="UserPromptSubmit",
                    prompt="关键项目 回顾一下，关键决定是什么", last_assistant_message=""))
                times.append((time.perf_counter() - t0) * 1000)
            with contextlib.closing(sqlite3.connect(et.HOME / "memory.db")) as db:
                trace = db.execute("SELECT outcome,project,packet_chars FROM et_trace ORDER BY id DESC LIMIT 1").fetchone()
                dbsize = (et.HOME / "memory.db").stat().st_size
            return {
                "notes": n,
                "db_kb": round(dbsize / 1024, 1),
                "avg_ms": round(statistics.mean(times), 2),
                "p95_ms": round(percentile(times, 0.95), 2),
                "key_hit": KEY in out,
                "decoy_leak": DECOY in out,
                "last_outcome": trace[0] if trace else "",
                "last_project": trace[1] if trace else "",
                "packet_chars": trace[2] if trace else 0,
            }
        finally:
            et.HOME = previous


if __name__ == "__main__":
    print(json.dumps([bench(n) for n in (100, 1000, 10000)], ensure_ascii=False))
