#!/usr/bin/env python3
"""独立评测：用一批没有参与现有规则/测试编写过程的自然说法，统计误判与漏判。

用法（在项目目录）：
    python -X utf8 independent_eval.py            # 摘要 + 失败明细
    python -X utf8 independent_eval.py --verbose  # 同时列出通过的用例
    python -X utf8 independent_eval.py --json     # 机器可读结果

说明：
* 每个用例使用全新的临时 EVERTHREAD_HOME 和 SQLite 数据库，不读写用户的真实记忆。
* 用例在 independent_cases.json，按路由 / 记忆投影 / 隐私过滤三类检查。
* 误判 = 不该发生的发生了；漏判 = 该发生的没发生。
  隐私类里：误判 = 把正常讨论当敏感，或敏感轮次仍注入上下文；漏判 = 敏感内容被保存。
* 这批样本是 0.6.2 审查时新写的，但作者已经读过现有规则，所以不是盲测；
  它只描述这组固定样本，不能外推为普遍准确率。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import bridge  # noqa: E402
import everthread as app  # noqa: E402
import ledger  # noqa: E402

ROUTE_FIXTURE = (
    ("桌面宠物", "桌宠,小家伙", "决定：走路动画需要四帧。"),
    ("个人网站", "个人站点", "决定：首页主色用米白。"),
    ("音乐盒", "播放器,歌单", "决定：播放队列采用随机顺序。"),
    ("星图", "天文,观星", "下一步：校准赤道仪。"),
)

ALLOWED_PROJECT = "个人网站"
ALLOWED_DECISION = "决定：首页主色用米白。"

# 运行期拼出的假凭据，仓库里不留任何看起来像真实 token 的字面量。
_HEX = "4f9a8b7c6d5e6f7a8b9c0d1e2f3a4b5c"
_ALNUM = "0123456789abcdefghijklmnopqrstuvwxyz"
FAKES = {
    "FAKE_GH": "ghp_" + (_ALNUM * 2)[:36],
    "FAKE_SK": "sk-proj-" + (_ALNUM * 2)[:32],
    "FAKE_JWT": "eyJhbGciOiJIUzI1NiJ9." + (_ALNUM * 2)[:24] + "." + (_ALNUM * 3)[:40],
    "FAKE_LIVE": "live_" + _HEX[:12],
    "FAKE_HEX32": (_HEX + "01234567")[:32],
}


def _issue(direction: str, detail: str) -> dict:
    return {"type": direction, "detail": detail}


def run_routing(cases: list[dict]) -> list[dict]:
    results = []
    for case in cases:
        got, reason, detail = "", "", ""
        try:
            with tempfile.TemporaryDirectory(prefix="everthread-eval-") as folder:
                old_home = app.HOME
                app.HOME = Path(folder)
                try:
                    for name, tags, note in ROUTE_FIXTURE:
                        app.run("create", project=name, tags=tags)
                        app.run("save", project=name, body=note)
                    db = sqlite3.connect(app.HOME / "memory.db")
                    db.row_factory = sqlite3.Row
                    try:
                        with db:
                            got, reason = bridge.choose(db, case["text"], case.get("previous", ""),
                                                        bridge.read_options(db))
                    finally:
                        db.close()
                finally:
                    app.HOME = old_home
        except Exception as exc:  # 记录为失败，不让一条坏用例中断统计
            detail = f"运行时异常：{type(exc).__name__}: {exc}"
        expected = case["expect"]
        issues = []
        if detail:
            issues.append(_issue("fn", detail))
        elif got != expected:
            if expected and not got:
                issues.append(_issue("fn", f"应归到「{expected}」却未归类（得到空，原因 {reason}）"))
            elif not expected and got:
                issues.append(_issue("fp", f"不该归类却归到「{got}」（原因 {reason}）"))
            else:
                issues.append(_issue("fp", f"归到了「{got}」而不是「{expected}」（原因 {reason}）"))
        results.append({
            "id": case["id"], "category": "routing", "passed": not issues,
            "input": case["text"], "expected": expected, "actual": got, "reason": reason,
            "issues": issues,
        })
    return results


def _memory_case(case: dict) -> tuple[str, list[dict]]:
    issues: list[dict] = []
    text = ""
    with tempfile.TemporaryDirectory(prefix="everthread-eval-") as folder:
        old_home = app.HOME
        app.HOME = Path(folder)
        try:
            app.run("create", project="项目A")
            app.run("create", project="项目B")
            db = sqlite3.connect(app.HOME / "memory.db")
            db.row_factory = sqlite3.Row
            try:
                ids = []
                with db:
                    for item in case["seed"]:
                        ids.append(ledger.save(db, item.get("project", "项目A"), item["body"],
                                               item.get("role", "manual")))
                for index in case.get("pin", []):
                    app.run("pin", project="项目A", id=ids[index], pinned=True)
            finally:
                db.close()
            text = app.run("context", project=case.get("project", "项目A"),
                           focus=case.get("focus", ""), budget=case.get("budget", 1200))["text"]
        finally:
            app.HOME = old_home
    for required in case.get("must_include", []):
        if required not in text:
            issues.append(_issue("fn", f"应保留/出现「{required}」但没有"))
    for forbidden in case.get("must_exclude", []):
        if forbidden in text:
            issues.append(_issue("fp", f"不该出现「{forbidden}」却出现了"))
    return text, issues


def run_memory(cases: list[dict]) -> list[dict]:
    results = []
    for case in cases:
        try:
            text, issues = _memory_case(case)
        except Exception as exc:
            text, issues = "", [_issue("fn", f"运行时异常：{type(exc).__name__}: {exc}")]
        results.append({
            "id": case["id"], "category": "memory", "passed": not issues,
            "title": case.get("title", ""), "issues": issues,
        })
    return results


def _privacy_case(case: dict) -> list[dict]:
    issues: list[dict] = []
    prompt = case["text"].format(**FAKES)
    with tempfile.TemporaryDirectory(prefix="everthread-eval-") as folder:
        old_home = app.HOME
        app.HOME = Path(folder)
        try:
            app.run("create", project=ALLOWED_PROJECT)
            app.run("save", project=ALLOWED_PROJECT, body=ALLOWED_DECISION)
            before = len(app.run("recall", project=ALLOWED_PROJECT))
            event = {
                "session_id": "eval-" + case["id"],
                "turn_id": case["id"],
                "hook_event_name": "UserPromptSubmit",
                "prompt": prompt,
            }
            output = app.run("bridge", client="Codex", event=event)
            after = len(app.run("recall", project=ALLOWED_PROJECT))
            stored = after > before
            recalled = bool(output) and ("米白" in output)
        finally:
            app.HOME = old_home
    expect_saved = case["expect_saved"]
    expect_recalled = case["expect_recalled"]
    if not expect_saved:
        # 期望拦截
        if stored:
            issues.append(_issue("fn", "疑似凭据 / 明确别记的轮次被保存进了数据库"))
        if expect_recalled is False and recalled:
            issues.append(_issue("fp", "敏感轮次仍带回了历史上下文"))
    else:
        # 期望正常保存并召回
        if not stored:
            issues.append(_issue("fp", "正常开发讨论被当作敏感内容拦截（误伤，未保存）"))
        elif not recalled and expect_recalled:
            issues.append(_issue("fn", "已保存，但这次没有带回已存决定"))
    return issues


def run_privacy(cases: list[dict]) -> list[dict]:
    results = []
    for case in cases:
        try:
            issues = _privacy_case(case)
        except Exception as exc:
            issues = [_issue("fn", f"运行时异常：{type(exc).__name__}: {exc}")]
        results.append({
            "id": case["id"], "category": "privacy", "passed": not issues,
            "input": case["text"], "expect_saved": case["expect_saved"], "issues": issues,
        })
    return results


def summarize(results: list[dict]) -> dict:
    summary = {}
    for category in ("routing", "memory", "privacy"):
        rows = [r for r in results if r["category"] == category]
        summary[category] = {
            "cases": len(rows),
            "passed": sum(r["passed"] for r in rows),
            "false_positive": sum(1 for r in rows for i in r["issues"] if i["type"] == "fp"),
            "false_negative": sum(1 for r in rows for i in r["issues"] if i["type"] == "fn"),
        }
    total = {
        "cases": sum(v["cases"] for v in summary.values()),
        "passed": sum(v["passed"] for v in summary.values()),
        "false_positive": sum(v["false_positive"] for v in summary.values()),
        "false_negative": sum(v["false_negative"] for v in summary.values()),
    }
    return {"by_category": summary, "total": total}


def print_report(results: list[dict], summary: dict, verbose: bool = False) -> None:
    labels = {"routing": "路由", "memory": "记忆投影", "privacy": "隐私过滤"}
    for category in ("routing", "memory", "privacy"):
        rows = [r for r in results if r["category"] == category]
        print(f"\n== {labels[category]}（{summary['by_category'][category]['cases']} 例）==")
        for row in rows:
            if row["passed"] and not verbose:
                continue
            mark = "PASS" if row["passed"] else "FAIL"
            extra = row.get("input", row.get("title", ""))
            print(f"  {mark} {row['id']}  {extra}")
            for issue in row["issues"]:
                print(f"       [{issue['type']}] {issue['detail']}")
    print("\n== 汇总 ==")
    print("  类别        用例  通过  误判  漏判")
    for category in ("routing", "memory", "privacy"):
        v = summary["by_category"][category]
        print(f"  {labels[category]:<8} {v['cases']:>5} {v['passed']:>5} {v['false_positive']:>5} {v['false_negative']:>5}")
    t = summary["total"]
    print(f"  合计       {t['cases']:>5} {t['passed']:>5} {t['false_positive']:>5} {t['false_negative']:>5}")
    print("  误判 = 不该发生的发生了；漏判 = 该发生的没发生。误判/漏判按检查点计数，同一用例可能有多条。")
    print("  样本为本次审查新写、非盲测，只代表这批固定用例。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="EverThread 独立评测（使用临时数据库）")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--verbose", action="store_true", help="同时列出通过用例")
    parser.add_argument("--cases", default=str(HERE / "independent_cases.json"))
    args = parser.parse_args(argv)
    data = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    results = run_routing(data["routing"]) + run_memory(data["memory"]) + run_privacy(data["privacy"])
    summary = summarize(results)
    if args.json:
        print(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2))
    else:
        print_report(results, summary, verbose=args.verbose)
    return 0 if summary["total"]["false_positive"] == 0 and summary["total"]["false_negative"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
