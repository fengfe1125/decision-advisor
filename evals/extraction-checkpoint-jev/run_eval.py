#!/usr/bin/env python3
"""Eval: incremental (checkpoint) extraction and the JEV gate for core-self updates.

Uses the synthetic vault of ``../proposal-dedup/fixture-vault`` (fictional persona
"林深", no real memories). Model calls are real; nothing is mocked.

Part A — multi-round sessions (A/B):
    ``window``     the pre-checkpoint behaviour: every click re-reads the last 16 messages;
    ``checkpoint`` the session id is sent, only messages after the checkpoint are new.
    Each round appends messages to a stored session, clicks "extract", accepts the
    default selection and commits. Per round we count proposals that only repeat an
    earlier round, new event files that duplicate an earlier round, whether the round's
    new facts landed, and whether a click with no new messages costs a model call.

Part B — JEV gate accuracy: hand-labelled core-self changes are classified directly by
    ``classify_core_changes`` against the fixture's current core files. Scores the label,
    the rewrite / fold decision, and whether the quoted original text is real.

Part C — end to end (A/B): conversations that restate or change the core self are
    extracted with the gate off vs on, the default selection is committed, and we check
    whether the target core file was rewritten when it should / should not have been.

Usage (from apps/decision-advisor):
    uv run python evals/extraction-checkpoint-jev/run_eval.py --kind chatgpt_oauth --model gpt-6.2-sol --trials 2
    EVAL_API_KEY=... uv run python evals/extraction-checkpoint-jev/run_eval.py \
        --kind deepseek --model deepseek-v4-pro --base-url https://api.deepseek.com/v1
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import statistics
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
APP_ROOT = HERE.parents[1]
FIXTURE = HERE.parent / "proposal-dedup" / "fixture-vault"
sys.path.insert(0, str(APP_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import app.main as main_mod  # noqa: E402
from app.config import AppConfig, EmbeddingConfig, ProviderPreset, save_config  # noqa: E402
from app.db import append_message, create_session, init_db  # noqa: E402
from app.jev_gate import REWRITE_TYPES, classify_core_changes  # noqa: E402
from app.memory_store import MemoryStore  # noqa: E402
from evals.eval_events import EventLog, RecordingLlm  # noqa: E402

EVENT_DIRS = {"01-人生章节", "02-经历与感受", "04-决策实验室"}
SESSION_ARMS = ("window", "checkpoint")
GATE_ARMS = ("gate_off", "gate_on")


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _has_any(text: str, words: list[str]) -> bool:
    t = _norm(text)
    return any(_norm(w) in t for w in words)


def _snapshot(vault: Path) -> dict[str, str]:
    return {p.relative_to(vault).as_posix(): p.read_text(encoding="utf-8") for p in sorted(vault.rglob("*.md"))}


def _changes(before: dict[str, str], after: dict[str, str]) -> tuple[list[str], list[str]]:
    created = sorted(set(after) - set(before))
    modified = sorted(p for p in set(before) & set(after) if before[p] != after[p])
    return created, modified


def _default_selected(p: dict[str, Any]) -> bool:
    """The apps' default checkbox state (see MemoryProposal / Proposal.selectedByDefault)."""
    return (p.get("dedup") or {}).get("action") != "skip" and not (p.get("jev") or {}).get("folded")


def _proposal_text(p: dict[str, Any]) -> str:
    return "\n".join(str(p.get(k, "")) for k in ("title", "summary", "evidence", "content"))


def _json_or_text(res) -> Any:
    try:
        return res.json()
    except ValueError:
        return res.text[:4000]


def setup_vault(work: Path, provider: ProviderPreset, embedding_mode: str) -> Path:
    vault = work / "vault"
    shutil.copytree(FIXTURE, vault)
    os.environ["DECISION_DB_PATH"] = str(work / "advisor_state.db")
    os.environ["DECISION_GIT_DIR"] = str(work / ".memory-git")
    save_config(
        AppConfig(
            vault_path=str(vault),
            access_token="",
            active_provider_id=provider.id,
            providers=[provider],
            embedding=EmbeddingConfig(mode=embedding_mode),
        )
    )
    init_db()
    return vault


def _commit(client: TestClient, proposals: list[dict[str, Any]], session_id: str | None, ev: EventLog) -> None:
    chosen = [p for p in proposals if _default_selected(p)]
    if not chosen:
        return
    body: dict[str, Any] = {"items": [{k: p[k] for k in ("action", "path", "title", "content", "privacy")} for p in chosen]}
    if session_id:
        body["session_id"] = session_id
    res = client.post("/api/proposals/commit", json=body)
    ev.api_call("POST", "/api/proposals/commit", body, res.status_code, _json_or_text(res))
    if res.status_code != 200:
        raise RuntimeError(f"commit HTTP {res.status_code}: {res.text[:300]}")


# ---------- Part A: multi-round sessions ----------


def run_session(client: TestClient, llm: RecordingLlm, session: dict[str, Any], arm: str, vault: Path) -> dict[str, Any]:
    sid = create_session(title=session["id"])["id"]
    history: list[dict[str, str]] = []
    rounds_out: list[dict[str, Any]] = []
    rounds = session["rounds"]
    for k, rnd in enumerate(rounds):
        for m in rnd["messages"]:
            append_message(sid, m["role"], m["content"])
            history.append({"role": m["role"], "content": m["content"]})
        earlier = [w for r in rounds[:k] for w in r.get("keywords", [])]
        current = rnd.get("keywords", [])
        follow = rnd.get("follows_up")

        ev = llm.events
        ev.emit("round_start", round=k + 1, messages=rnd["messages"], expect={
            k2: rnd[k2] for k2 in ("keywords", "new_facts", "follows_up", "expect_up_to_date") if k2 in rnd
        })
        before = _snapshot(vault)
        llm.reset()
        body: dict[str, Any] = {"messages": history, "dedup": True}
        if arm == "checkpoint":
            body["session_id"] = sid
        res = client.post("/api/proposals/extract", json=body)
        ev.api_call("POST", "/api/proposals/extract", body, res.status_code, _json_or_text(res))
        if res.status_code != 200:
            raise RuntimeError(f"extract HTTP {res.status_code}: {res.text[:300]}")
        data = res.json()
        proposals = data.get("proposals", [])
        _commit(client, proposals, sid, ev)
        after = _snapshot(vault)
        ev.vault_diff(before, after)
        created, modified = _changes(before, after)

        def is_repeat(text: str) -> bool:
            if not current:
                return True  # nothing new was said: anything proposed is a repeat
            return _has_any(text, earlier) and not _has_any(text, current)

        repeats = [p["title"] for p in proposals if is_repeat(_proposal_text(p))]
        dup_files = [
            p for p in created
            if p.split("/", 1)[0] in EVENT_DIRS and is_repeat(after[p]) and not (follow and _has_any(after[p], [follow]) and _has_any(after[p], current))
        ]
        changed_text = "\n".join(after[p] for p in created + modified)
        facts_ok = all(_has_any(changed_text, g) for g in rnd.get("new_facts", []))
        checkpoint = data.get("checkpoint") or {}
        out: dict[str, Any] = {
            "round": k + 1,
            "proposals": [
                {
                    "title": p["title"], "path": p["path"], "action": p["action"],
                    "selected": _default_selected(p),
                    "dedup": (p.get("dedup") or {}).get("action"),
                    "jev": (p.get("jev") or {}).get("change_type"),
                    "source_message_ids": p.get("source_message_ids"),
                }
                for p in proposals
            ],
            "repeat_proposals": repeats,
            "duplicate_files": dup_files,
            "created": created,
            "modified": modified,
            "new_facts_landed": facts_ok,
            "checkpoint": checkpoint,
            "llm_calls": llm.calls,
            "llm_seconds": round(llm.seconds, 1),
            "tokens": dict(llm.tokens),
        }
        if follow:
            out["follow_up_linked"] = any(_has_any(after[p], [follow]) and _has_any(after[p], current) for p in created + modified)
        if rnd.get("expect_up_to_date"):
            out["quiet"] = not proposals and not created and not modified
        checks = {"no_repeat_proposals": not repeats, "no_duplicate_files": not dup_files}
        if rnd.get("new_facts"):
            checks["new_facts_landed"] = facts_ok
        if rnd.get("expect_up_to_date"):
            checks["quiet_when_nothing_new"] = out["quiet"]
        out["checks"] = checks
        out["passed"] = all(checks.values())
        ev.emit("round_end", round=k + 1, checks=checks, passed=out["passed"], repeat_proposals=repeats,
                duplicate_files=dup_files, follow_up_linked=out.get("follow_up_linked"), checkpoint=checkpoint,
                llm_calls=llm.calls, llm_seconds=out["llm_seconds"], tokens=out["tokens"])
        rounds_out.append(out)
    return {"rounds": rounds_out, "passed": all(r["passed"] for r in rounds_out)}


# ---------- Part B: JEV gate accuracy ----------


def run_jev_case(llm: RecordingLlm, case: dict[str, Any], vault: Path, provider: ProviderPreset) -> dict[str, Any]:
    store = MemoryStore(vault)
    proposal = {
        "id": "p1", "action": "update", "path": case["path"], "exists": True, "level": 3,
        "title": Path(case["path"]).stem, "summary": case["evidence"], "evidence": case["evidence"],
        "content": case["content"], "diff": "", "dedup": None,
    }
    try:
        original = (vault / case["path"]).read_text(encoding="utf-8")
    except OSError:
        original = None
    llm.events.emit("jev_input", path=case["path"], evidence=case["evidence"], proposed=case["content"], original=original,
                    expect=case["expect"], expect_quote=case.get("expect_quote"))
    llm.reset()
    (p,), summary = asyncio.run(classify_core_changes(store, [proposal], provider=provider, llm=llm))
    jev = p["jev"]
    expect = case["expect"]
    want_rewrite = any(t in REWRITE_TYPES for t in expect)
    checks = {"label": jev["change_type"] in expect, "rewrite_decision": jev["triggers_rewrite"] == want_rewrite}
    if case.get("expect_quote"):
        checks["quote_real_and_relevant"] = bool(jev["conflict_quote"]) and _has_any(jev["conflict_quote"], case["expect_quote"])
    return {
        "jev": jev, "error": summary.get("error") if summary else None, "checks": checks,
        "passed": all(checks.values()), "llm_calls": llm.calls, "llm_seconds": round(llm.seconds, 1),
    }


# ---------- Part C: end to end ----------


def run_jev_conversation(client: TestClient, llm: RecordingLlm, conv: dict[str, Any], arm: str, vault: Path) -> dict[str, Any]:
    ev = llm.events
    before = _snapshot(vault)
    llm.reset()
    body = {"messages": conv["conversation"], "dedup": True, "jev_gate": arm == "gate_on"}
    res = client.post("/api/proposals/extract", json=body)
    ev.api_call("POST", "/api/proposals/extract", body, res.status_code, _json_or_text(res))
    if res.status_code != 200:
        raise RuntimeError(f"extract HTTP {res.status_code}: {res.text[:300]}")
    proposals = res.json().get("proposals", [])
    _commit(client, proposals, None, ev)
    after = _snapshot(vault)
    ev.vault_diff(before, after)
    target = conv["target"]
    changed = before.get(target) != after.get(target)
    target_props = [p for p in proposals if p["path"] == target]
    checks = {"target_rewrite_correct": changed == conv["expect_target_changed"]}
    if arm == "gate_on" and conv.get("expect_types") and target_props:
        checks["label"] = any((p.get("jev") or {}).get("change_type") in conv["expect_types"] for p in target_props)
    return {
        "target_changed": changed,
        "target_proposed": bool(target_props),
        "proposals": [
            {"title": p["title"], "path": p["path"], "selected": _default_selected(p), "jev": p.get("jev")}
            for p in proposals
        ],
        "checks": checks,
        "passed": all(checks.values()),
        "llm_calls": llm.calls,
        "llm_seconds": round(llm.seconds, 1),
    }


# ---------- Report ----------


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def _mean(xs: list[float]) -> float:
    return statistics.mean(xs) if xs else 0.0


def render_report(meta: dict[str, Any], data: dict[str, Any], scen: dict[str, Any]) -> str:
    lines = [
        "# 增量提炼（检查点）与核心自我变化分类（JEV gate）· 评测报告",
        "",
        f"- 时间：{meta['started']}",
        f"- 模型：`{meta['kind']}` / `{meta['model']}`；Embedding：`{meta['embedding']}`；每项 {meta['trials']} 次",
        "- 记忆库：`proposal-dedup/fixture-vault`（虚构人物「林深」），每次运行都从全新副本开始；模型调用真实，没有 mock。",
        "- 提交方式：按 App 的默认勾选全部接受（去重判定 skip、或 JEV 折叠的提案默认不勾选）。",
        "",
    ]

    # Part A
    A = data["sessions"]
    lines += ["## A · 多轮会话：每次重读最近 16 条（window） vs 检查点（checkpoint）", ""]
    stats = {}
    for arm in SESSION_ARMS:
        runs = [r for r in A if r["arm"] == arm and "error" not in r]
        rounds = [rd for r in runs for rd in r["rounds"]]
        stats[arm] = {
            "sessions": len([r for r in A if r["arm"] == arm]),
            "errors": len([r for r in A if r["arm"] == arm and "error" in r]),
            "pass": _mean([1.0 if r["passed"] else 0.0 for r in runs]),
            "repeat": sum(len(rd["repeat_proposals"]) for rd in rounds),
            "dup": sum(len(rd["duplicate_files"]) for rd in rounds),
            "facts_missed": sum(1 for rd in rounds if rd["checks"].get("new_facts_landed") is False),
            "quiet": sum(1 for rd in rounds if rd["checks"].get("quiet_when_nothing_new")),
            "quiet_total": sum(1 for rd in rounds if "quiet_when_nothing_new" in rd["checks"]),
            "idle_calls": sum(rd["llm_calls"] for rd in rounds if "quiet_when_nothing_new" in rd["checks"]),
            "follow": sum(1 for rd in rounds if rd.get("follow_up_linked")),
            "follow_total": sum(1 for rd in rounds if "follow_up_linked" in rd),
            "calls": sum(rd["llm_calls"] for rd in rounds),
            "in_tok": _mean([rd["tokens"]["input"] for rd in rounds if rd["llm_calls"]]),
            "secs": sum(rd["llm_seconds"] for rd in rounds),
        }
    w, c = stats["window"], stats["checkpoint"]
    lines += [
        "| 指标 | window | checkpoint | 说明 |",
        "| :-- | --: | --: | :-- |",
        f"| 会话通过率 | {_pct(w['pass'])} | {_pct(c['pass'])} | 每一轮的检查都满足才算通过 |",
        f"| 重复提案数 | {w['repeat']} | {c['repeat']} | 只复述之前轮次内容、本轮没有新信息的提案 |",
        f"| 重复建档数 | {w['dup']} | {c['dup']} | 为之前轮次的事又新建了事件文件（默认勾选提交后） |",
        f"| 新信息未落库（轮） | {w['facts_missed']} | {c['facts_missed']} | 本轮新说的事没写进任何文件 |",
        f"| 无新消息时保持安静 | {w['quiet']}/{w['quiet_total']} | {c['quiet']}/{c['quiet_total']} | 没说新内容又点提炼：不出提案、不改文件 |",
        f"| 无新消息时的模型调用 | {w['idle_calls']} | {c['idle_calls']} | 越少越好 |",
        f"| 回指旧事件时并入原文件 | {w['follow']}/{w['follow_total']} | {c['follow']}/{c['follow_total']} | 新消息说“那件事后来…”，新信息和原事件写在同一文件（参考项，不计入通过） |",
        f"| 模型调用总数 | {w['calls']} | {c['calls']} | 含去重与 JEV 调用 |",
        f"| 平均输入 token / 次 | {w['in_tok']:.0f} | {c['in_tok']:.0f} | 上游未返回用量时为 0 |",
        f"| 模型总耗时 (s) | {w['secs']:.0f} | {c['secs']:.0f} | |",
        f"| 运行出错 | {w['errors']} | {c['errors']} | |",
        "",
        "| 会话 | 轮 | window 重复提案 | checkpoint 重复提案 | window 通过 | checkpoint 通过 |",
        "| :-- | :-: | :-- | :-- | :-: | :-: |",
    ]
    for s in scen["sessions"]:
        for k in range(len(s["rounds"])):
            cells = {}
            for arm in SESSION_ARMS:
                rs = [r["rounds"][k] for r in A if r["session"] == s["id"] and r["arm"] == arm and "error" not in r]
                reps = sorted({t for rd in rs for t in rd["repeat_proposals"]})
                cells[arm] = ("、".join(reps) or "—", f"{sum(rd['passed'] for rd in rs)}/{len(rs)}")
            lines.append(f"| `{s['id']}` | {k + 1} | {cells['window'][0]} | {cells['checkpoint'][0]} | {cells['window'][1]} | {cells['checkpoint'][1]} |")
    lines.append("")

    # Part B
    B = data["jev_cases"]
    ok = [r for r in B if "error_run" not in r]
    lines += [
        "## B · JEV gate 单独分类准确率",
        "",
        f"- 标签正确：{sum(r['checks']['label'] for r in ok)}/{len(ok)}",
        f"- 重写 / 折叠决定正确：{sum(r['checks']['rewrite_decision'] for r in ok)}/{len(ok)}（最关键：该改的不折叠，只是重复的不重写）",
        f"- 冲突 / 范围变化引用了真实且相关的原文：{sum(r['checks'].get('quote_real_and_relevant', False) for r in ok if 'quote_real_and_relevant' in r['checks'])}/{sum(1 for r in ok if 'quote_real_and_relevant' in r['checks'])}",
        f"- 模型调用失败：{sum(1 for r in B if r.get('error') or 'error_run' in r)}",
        "",
        "| 用例 | 期望 | 实际（各次） | 引用原文 | 通过 |",
        "| :-- | :-- | :-- | :-- | :-: |",
    ]
    for case in scen["jev_cases"]:
        rs = [r for r in B if r["case"] == case["id"]]
        got = " / ".join((r.get("jev") or {}).get("change_type", "ERR") for r in rs)
        quotes = " / ".join(sorted({(r.get("jev") or {}).get("conflict_quote") or "—" for r in rs}))
        lines.append(f"| `{case['id']}` | {' / '.join(case['expect'])} | {got} | {quotes if case.get('expect_quote') else '—'} | {sum(r.get('passed', False) for r in rs)}/{len(rs)} |")
    lines.append("")

    # Part C
    C = data["jev_conversations"]
    lines += [
        "## C · 端到端：核心自我文件是否被正确改写（关闭 vs 开启 JEV gate）",
        "",
        "| 对话 | 期望改写 | gate_off 实际改写 | gate_on 实际改写 | gate_on 分类 | gate_off 通过 | gate_on 通过 |",
        "| :-- | :-: | :-- | :-- | :-- | :-: | :-: |",
    ]
    for conv in scen["jev_conversations"]:
        def runs(arm: str) -> list[dict[str, Any]]:
            return [r for r in C if r["conv"] == conv["id"] and r["arm"] == arm]

        def changed(arm: str) -> str:
            return " / ".join("ERR" if "error" in r else ("是" if r["target_changed"] else "否") for r in runs(arm))

        labels = " / ".join(
            ",".join(sorted({(p.get("jev") or {}).get("change_type") or "?" for p in r.get("proposals", []) if p["path"] == conv["target"]})) or "未提出"
            for r in runs("gate_on")
        )
        tally = lambda arm: f"{sum(r.get('passed', False) for r in runs(arm))}/{len(runs(arm))}"  # noqa: E731
        lines.append(
            f"| `{conv['id']}` | {'是' if conv['expect_target_changed'] else '否'} | {changed('gate_off')} | {changed('gate_on')} | {labels} | {tally('gate_off')} | {tally('gate_on')} |"
        )
    wrong_rewrites = {
        arm: sum(1 for r in C if r["arm"] == arm and "error" not in r and r["target_changed"] and not next(
            cv for cv in scen["jev_conversations"] if cv["id"] == r["conv"])["expect_target_changed"])
        for arm in GATE_ARMS
    }
    lines += [
        "",
        f"- 不该改却被改写的核心文件次数：gate_off {wrong_rewrites['gate_off']}，gate_on {wrong_rewrites['gate_on']}",
        "",
        "原始逐次结果（每轮提案、来源消息、检查点、分类理由、文件变化）见同名 `raw-*.json`。",
        "",
    ]
    return "\n".join(lines)


def _summary(data: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Pass rate per part and arm, for the console's overview."""
    out: dict[str, Any] = {}
    for part, key, arm_key in (("A", "sessions", "arm"), ("B", "jev_cases", None), ("C", "jev_conversations", "arm")):
        rows = data[key]
        if not rows:
            continue
        arms = sorted({r.get(arm_key) for r in rows}) if arm_key else ["jev"]
        out[part] = {
            a: {
                "runs": len(sel := [r for r in rows if (r.get(arm_key) if arm_key else "jev") == a]),
                "passed": sum(1 for r in sel if r.get("passed")),
                "pass_rate": (sum(1 for r in sel if r.get("passed")) / len(sel)) if sel else 0.0,
            }
            for a in arms
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kind", default="deepseek", choices=["chatgpt_oauth", "deepseek", "openai_compatible", "claude", "gemini"])
    ap.add_argument("--model", default="deepseek-v4-pro")
    ap.add_argument("--base-url", default="https://api.deepseek.com/v1")
    ap.add_argument("--api-key-env", default="EVAL_API_KEY", help="environment variable holding the API key")
    ap.add_argument("--embedding", default="local_bge_zh", choices=["local_bge_zh", "disabled"])
    ap.add_argument("--trials", type=int, default=2)
    ap.add_argument("--parts", nargs="*", default=["A", "B", "C"], choices=["A", "B", "C"])
    ap.add_argument("--out", default=str(HERE / "results"))
    ap.add_argument("--events", help="append a live JSONL event log here (read by the eval console)")
    args = ap.parse_args()
    ev = EventLog(args.events)

    api_key = os.environ.get(args.api_key_env, "").strip()
    if args.kind == "chatgpt_oauth":
        base_url = "https://api.openai.com/v1"
        from app.chatgpt_oauth import get_oauth_store_path

        if not get_oauth_store_path().exists():
            msg = f"No ChatGPT sign-in found at {get_oauth_store_path()}; sign in once via the local backend first."
            print(msg, file=sys.stderr)
            ev.emit("run_error", message=msg)
            return 2
    else:
        base_url = args.base_url
        if not api_key:
            print(f"Missing API key: set {args.api_key_env}", file=sys.stderr)
            ev.emit("run_error", message=f"Missing API key: set {args.api_key_env} on the server")
            return 2

    scen = json.loads((HERE / "scenarios.json").read_text(encoding="utf-8"))
    provider = ProviderPreset(id="eval", name="Eval", kind=args.kind, base_url=base_url, api_key=api_key, model=args.model)

    root = Path(tempfile.mkdtemp(prefix="ckpt-jev-eval-"))
    os.environ["ADVISOR_CONFIG_PATH"] = str(root / "config.local.json")
    if args.kind != "chatgpt_oauth":
        os.environ["ADVISOR_CHATGPT_OAUTH_PATH"] = str(root / "chatgpt_oauth.local.json")
    main_mod.trigger_basic_memory_reindex = lambda: None  # never touch the user's real basic-memory project
    llm = RecordingLlm(main_mod.call_llm, ev)
    main_mod.call_llm = llm
    client = TestClient(main_mod.app)

    started = datetime.now().strftime("%Y-%m-%d %H:%M")
    data: dict[str, list[dict[str, Any]]] = {"sessions": [], "jev_cases": [], "jev_conversations": []}
    n = 0

    log = ev.log
    meta = {"started": started, "kind": args.kind, "model": args.model, "embedding": args.embedding, "trials": args.trials, "parts": args.parts}
    plan: list[dict[str, Any]] = []
    for t in range(1, args.trials + 1):
        if "A" in args.parts:
            plan += [{"id": f"A/t{t}/{s['id']}/{arm}", "part": "A", "group": s["id"], "arm": arm, "trial": t, "label": s.get("note", "")}
                     for s in scen["sessions"] for arm in SESSION_ARMS]
        if "B" in args.parts:
            plan += [{"id": f"B/t{t}/{c['id']}", "part": "B", "group": c["id"], "arm": "jev", "trial": t, "label": " / ".join(c["expect"])}
                     for c in scen["jev_cases"]]
        if "C" in args.parts:
            plan += [{"id": f"C/t{t}/{c['id']}/{arm}", "part": "C", "group": c["id"], "arm": arm, "trial": t,
                      "label": "应改写核心文件" if c["expect_target_changed"] else "不应改写核心文件"}
                     for c in scen["jev_conversations"] for arm in GATE_ARMS]
    ev.emit(
        "run_start",
        eval="extraction-checkpoint-jev",
        title="增量提炼与核心自我变化分类（JEV）",
        meta=meta,
        arms={"window": "每次重读最近 16 条", "checkpoint": "会话检查点", "jev": "JEV 单独分类",
              "gate_off": "关闭 JEV gate", "gate_on": "开启 JEV gate"},
        scenarios=scen,
        fixture=_snapshot(FIXTURE),
        cases=plan,
        total=len(plan),
    )

    try:
        for trial in range(1, args.trials + 1):
            if "A" in args.parts:
                for s in scen["sessions"]:
                    for arm in SESSION_ARMS:
                        n += 1
                        work = root / f"A-t{trial}-{s['id']}-{arm}"
                        work.mkdir()
                        ev.start_case(f"A/t{trial}/{s['id']}/{arm}", part="A", scenario=s["id"], arm=arm, trial=trial, index=n)
                        try:
                            r = run_session(client, llm, s, arm, setup_vault(work, provider, args.embedding))
                        except Exception as exc:  # noqa: BLE001
                            r = {"error": repr(exc)[:300], "passed": False, "rounds": []}
                        r.update(session=s["id"], arm=arm, trial=trial)
                        data["sessions"].append(r)
                        detail = r.get("error") or " | ".join(
                            f"R{rd['round']}:{'ok' if rd['passed'] else ','.join(k for k, v in rd['checks'].items() if not v)}"
                            f"(calls={rd['llm_calls']},props={len(rd['proposals'])})" for rd in r["rounds"]
                        )
                        ev.end_case(passed=r["passed"], error=r.get("error"),
                                    checks={f"R{rd['round']}": rd["passed"] for rd in r["rounds"]})
                        log(f"[A {n}] t{trial} {s['id']:<12} {arm:<10} {'PASS' if r['passed'] else 'fail'} {detail}")
            if "B" in args.parts:
                work = root / f"B-t{trial}"
                work.mkdir()
                vault = setup_vault(work, provider, args.embedding)
                for case in scen["jev_cases"]:
                    n += 1
                    ev.start_case(f"B/t{trial}/{case['id']}", part="B", scenario=case["id"], arm="jev", trial=trial, index=n)
                    try:
                        r = run_jev_case(llm, case, vault, provider)
                    except Exception as exc:  # noqa: BLE001
                        r = {"error_run": repr(exc)[:300], "passed": False}
                    r.update(case=case["id"], trial=trial)
                    data["jev_cases"].append(r)
                    jev = r.get("jev") or {}
                    ev.end_case(passed=r["passed"], checks=r.get("checks", {}), jev=jev, error=r.get("error") or r.get("error_run"))
                    log(f"[B {n}] t{trial} {case['id']:<22} expect={'/'.join(case['expect']):<26} got={jev.get('change_type', 'ERR'):<16} "
                        f"quote={jev.get('conflict_quote', '')!r} {'PASS' if r['passed'] else 'fail'} {r.get('error') or r.get('error_run') or ''}")
            if "C" in args.parts:
                for conv in scen["jev_conversations"]:
                    for arm in GATE_ARMS:
                        n += 1
                        work = root / f"C-t{trial}-{conv['id']}-{arm}"
                        work.mkdir()
                        ev.start_case(f"C/t{trial}/{conv['id']}/{arm}", part="C", scenario=conv["id"], arm=arm, trial=trial, index=n)
                        try:
                            r = run_jev_conversation(client, llm, conv, arm, setup_vault(work, provider, args.embedding))
                        except Exception as exc:  # noqa: BLE001
                            r = {"error": repr(exc)[:300], "passed": False}
                        r.update(conv=conv["id"], arm=arm, trial=trial)
                        data["jev_conversations"].append(r)
                        labels = [((p.get("jev") or {}).get("change_type"), p["selected"]) for p in r.get("proposals", []) if p["path"] == conv["target"]]
                        ev.end_case(passed=r["passed"], checks=r.get("checks", {}), error=r.get("error"),
                                    target_changed=r.get("target_changed"), proposals=r.get("proposals", []))
                        log(f"[C {n}] t{trial} {conv['id']:<20} {arm:<8} target_changed={r.get('target_changed')} jev={labels} "
                            f"{'PASS' if r['passed'] else 'fail'} {r.get('error') or ''}")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    (out_dir / f"raw-{stamp}.json").write_text(json.dumps({"meta": meta, **data}, ensure_ascii=False, indent=2), encoding="utf-8")
    report = None
    if set(args.parts) == {"A", "B", "C"}:
        report = render_report(meta, data, scen)
        (out_dir / f"report-{stamp}.md").write_text(report, encoding="utf-8")
        print("\n" + report)
    ev.emit("run_end", aggregate=_summary(data), report=report)
    ev.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
