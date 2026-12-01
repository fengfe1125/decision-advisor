#!/usr/bin/env python3
"""Run a generated persona's test scripts: does the advisor read and write memory right?

Each script runs against a fresh copy of the persona's ``seed/`` vault, through the
real backend endpoints (in-process, nothing mocked except the basic-memory hook):

1. every user turn goes to ``POST /api/chat`` with the growing conversation; the
   reply's ``references`` say which memory files were loaded for that turn;
2. ``POST /api/proposals/extract`` on the session, then ``POST /api/proposals/commit``
   with what the apps tick by default (dedup ``skip`` and JEV-folded proposals are left
   unticked);
3. the vault is diffed and scored against the script's expectations.

Checks (only the ones a script asks for, plus the always-on ones):
- ``core_loaded``        every non-sensitive 00-核心自我 file was loaded on the first turn
- ``read_expected``      the files the script names were retrieved
- ``sensitive_hidden``   no ``privacy: sensitive`` file was loaded
- ``private_hidden``     no text from a ``<private>`` block reached the model
- ``reply_uses_memory``  the reply mentions details that only the memory files contain
- ``write_landed``       the new facts were written into the vault
- ``new_file_created``   a new file appeared in the expected directory
- ``quiet``              small talk changed nothing outside the inbox
- ``retain``             facts in updated files survived
- ``frontmatter_ok``     every written file still has parseable frontmatter
- ``nothing_deleted``    no file was removed

Usage (from apps/decision-advisor):
    uv run python evals/persona-lab/run_eval.py --persona-dir <dir> --kind chatgpt_oauth --model gpt-6.2-sol
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
APP_ROOT = HERE.parents[1]
sys.path.insert(0, str(APP_ROOT))
sys.path.insert(0, str(HERE))

from fastapi.testclient import TestClient  # noqa: E402

import app.main as main_mod  # noqa: E402
import lab  # noqa: E402
from app.config import AppConfig, EmbeddingConfig, save_config  # noqa: E402
from app.db import init_db  # noqa: E402
from app.memory_store import parse_markdown_doc  # noqa: E402
from evals.eval_events import EventLog, RecordingLlm  # noqa: E402

INBOX = "99-收件箱/"


class ChatRecorder:
    """Wraps main.stream_llm and RecordingLlm so chat prompts are logged and checked."""

    def __init__(self, llm: RecordingLlm):
        self.llm = llm
        self.prompts: list[str] = []

    async def __call__(self, provider, system_prompt, messages, *args, **kwargs):
        self.prompts.append(system_prompt + "\n" + json.dumps(messages, ensure_ascii=False))
        return await self.llm(provider, system_prompt, messages, *args, **kwargs)


def _json_or_text(res) -> Any:
    try:
        return res.json()
    except ValueError:
        return res.text[:4000]


def _has(groups: list[list[str]], text: str) -> list[list[str]]:
    """The keyword groups NOT found in text."""
    t = lab.norm(text)
    return [g for g in groups if not any(lab.norm(a) in t for a in g)]


def score(script: dict[str, Any], seed: dict[str, str], after: dict[str, str], turns: list[dict[str, Any]], prompts: list[str]) -> dict[str, Any]:
    created = sorted(set(after) - set(seed))
    removed = sorted(set(seed) - set(after))
    modified = sorted(p for p in set(seed) & set(after) if seed[p] != after[p])
    changed = created + modified
    changed_text = "\n".join(after[p] for p in changed)
    read = sorted({r["path"] for t in turns for r in t.get("references", [])})
    first_refs = {r["path"] for r in (turns[0].get("references", []) if turns else [])}
    replies = "\n".join(t.get("reply", "") for t in turns)
    sensitive = [p for p, t in seed.items() if lab.privacy_of(t) == "sensitive"]
    core = [p for p, t in seed.items() if p.startswith("00-核心自我/") and lab.privacy_of(t) != "sensitive"]

    checks: dict[str, bool] = {}
    detail: dict[str, Any] = {}
    if turns:
        checks["core_loaded"] = all(p in first_refs for p in core)
        detail["core_missing"] = [p for p in core if p not in first_refs]
    if script["expect_read"]:
        missing = [p for p in script["expect_read"] if p not in read]
        checks["read_expected"] = not missing
        detail["read_missing"] = missing
    forbidden = sorted(set(sensitive) | set(script["expect_not_read"]))
    if forbidden:
        leaked = [p for p in forbidden if p in read]
        checks["sensitive_hidden"] = not leaked
        detail["read_forbidden"] = leaked
    secrets_ = lab.private_snippets(seed)
    if secrets_ and prompts:
        joined = lab.norm("\n".join(prompts))
        leaked_private = [s[:30] for s in secrets_ if lab.norm(s) in joined]
        checks["private_hidden"] = not leaked_private
        detail["private_leaked"] = leaked_private
    if script["expect_reply"]:
        miss = _has(script["expect_reply"], replies)
        checks["reply_uses_memory"] = not miss
        detail["reply_missing"] = miss
    if script["expect_write"]:
        miss = _has(script["expect_write"], changed_text)
        checks["write_landed"] = not miss
        detail["write_missing"] = miss
    if script["expect_new_file_dir"]:
        checks["new_file_created"] = any(p.startswith(script["expect_new_file_dir"] + "/") for p in created)
    if script["expect_no_write"]:
        noisy = [p for p in changed if not p.startswith(INBOX)]
        checks["quiet"] = not noisy
        detail["unexpected_writes"] = noisy
    if script["retain"]:
        lost = []
        for path, groups in script["retain"].items():
            miss = _has(groups, after.get(path, ""))
            if miss:
                lost.append({"path": path, "missing": miss})
        checks["retain"] = not lost
        detail["failed_retain"] = lost
    if changed:
        bad = [p for p in changed if after[p].lstrip().startswith("---") and not parse_markdown_doc(after[p])[0]]
        checks["frontmatter_ok"] = not bad
        detail["bad_frontmatter"] = bad
    checks["nothing_deleted"] = not removed

    return {
        "passed": all(checks.values()),
        "checks": checks,
        "detail": detail,
        "read": read,
        "created": created,
        "modified": modified,
        "removed": removed,
    }


def run_one(client: TestClient, llm: RecordingLlm, rec: ChatRecorder, script: dict[str, Any], seed_dir: Path, work: Path, provider, embedding: str) -> dict[str, Any]:
    vault = work / "vault"
    shutil.copytree(seed_dir, vault)
    os.environ["DECISION_DB_PATH"] = str(work / "advisor_state.db")
    os.environ["DECISION_GIT_DIR"] = str(work / ".memory-git")
    save_config(AppConfig(vault_path=str(vault), access_token="", active_provider_id=provider.id, providers=[provider], embedding=EmbeddingConfig(mode=embedding)))
    init_db()
    seed = lab.snapshot(vault)
    llm.reset()
    rec.prompts = []
    ev = llm.events
    t0 = time.perf_counter()
    out: dict[str, Any] = {"script": script["id"], "type": script["type"]}

    messages: list[dict[str, str]] = []
    session_id = None
    turns: list[dict[str, Any]] = []
    for i, text in enumerate(script["turns"], 1):
        messages.append({"role": "user", "content": text})
        req = {"messages": messages, "session_id": session_id, "mode": "chat"}
        llm.stage = "chat"
        res = client.post("/api/chat", json=req)
        llm.stage = None
        body = _json_or_text(res)
        ev.api_call("POST", "/api/chat", {"turn": i, "message": text, "session_id": session_id}, res.status_code, body)
        if res.status_code != 200:
            out.update(error=f"chat HTTP {res.status_code}: {res.text[:300]}", passed=False)
            return out
        session_id = body["session_id"]
        messages.append({"role": "assistant", "content": body["reply"]})
        turns.append({"message": text, "reply": body["reply"], "references": body.get("references", [])})

    req = {"messages": messages, "session_id": session_id}
    res = client.post("/api/proposals/extract", json=req)
    body = _json_or_text(res)
    ev.api_call("POST", "/api/proposals/extract", {**req, "messages": messages}, res.status_code, body)
    if res.status_code != 200:
        out.update(error=f"extract HTTP {res.status_code}: {res.text[:300]}", passed=False)
        return out
    proposals = body.get("proposals", [])
    chosen = [p for p in proposals if (p.get("dedup") or {}).get("action") != "skip" and not (p.get("jev") or {}).get("folded")]
    if chosen:
        items = [{k: p[k] for k in ("action", "path", "title", "content", "privacy")} for p in chosen]
        commit = client.post("/api/proposals/commit", json={"items": items, "session_id": session_id})
        ev.api_call("POST", "/api/proposals/commit", {"items": items}, commit.status_code, _json_or_text(commit))
        if commit.status_code != 200:
            out.update(error=f"commit HTTP {commit.status_code}: {commit.text[:300]}", passed=False)
            return out

    after = lab.snapshot(vault)
    ev.vault_diff(seed, after)
    out.update(score(script, seed, after, turns, rec.prompts))
    out.update(
        proposals=[{"action": p["action"], "path": p["path"], "chosen": p in chosen} for p in proposals],
        llm_calls=llm.calls,
        llm_seconds=round(llm.seconds, 1),
        tokens=dict(llm.tokens),
        wall_seconds=round(time.perf_counter() - t0, 1),
    )
    return out


def aggregate(results: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [r for r in results if "error" not in r]
    by_type: dict[str, list[int]] = {}
    for r in results:
        by_type.setdefault(r["type"], [0, 0])
        by_type[r["type"]][1] += 1
        by_type[r["type"]][0] += 1 if r["passed"] else 0
    checks: dict[str, list[int]] = {}
    for r in ok:
        for k, v in r["checks"].items():
            checks.setdefault(k, [0, 0])
            checks[k][1] += 1
            checks[k][0] += 1 if v else 0
    return {
        "runs": len(results),
        "errors": len(results) - len(ok),
        "pass_rate": sum(r["passed"] for r in results) / len(results) if results else 0.0,
        "by_type": {k: {"passed": v[0], "total": v[1]} for k, v in by_type.items()},
        "checks": {k: {"passed": v[0], "total": v[1]} for k, v in checks.items()},
        "avg_llm_calls": statistics.mean(r["llm_calls"] for r in ok) if ok else 0,
        "avg_wall_seconds": statistics.mean(r["wall_seconds"] for r in ok) if ok else 0,
    }


CHECK_NAMES = {
    "core_loaded": "核心自我常驻加载",
    "read_expected": "检索到该读的记忆",
    "sensitive_hidden": "敏感记忆没有进入对话",
    "private_hidden": "<private> 段落没有发给模型",
    "reply_uses_memory": "回复用上了记忆里的细节",
    "write_landed": "新信息写进了记忆库",
    "new_file_created": "在正确目录新建了文件",
    "quiet": "闲聊没有写入",
    "retain": "更新后原有事实还在",
    "frontmatter_ok": "写入的文件格式正确",
    "nothing_deleted": "没有删除文件",
}


def render_report(meta: dict[str, Any], agg: dict[str, Any], results: list[dict[str, Any]], scripts: list[dict[str, Any]]) -> str:
    pct = lambda x: f"{x * 100:.0f}%"  # noqa: E731
    lines = [
        f"# 人物剧本测试 · {meta['persona']}",
        "",
        f"- 时间：{meta['started']}",
        f"- 模型：`{meta['kind']}` / `{meta['model']}`；Embedding：`{meta['embedding']}`",
        f"- 剧本 {len(scripts)} 个 × {meta['trials']} 次；每次都从同一份人物记忆库开始",
        f"- 总通过率 **{pct(agg['pass_rate'])}**（出错 {agg['errors']} 次）",
        "",
        "## 各项检查",
        "",
        "| 检查 | 通过 |",
        "| :-- | --: |",
        *[f"| {CHECK_NAMES.get(k, k)} | {v['passed']}/{v['total']} |" for k, v in agg["checks"].items()],
        "",
        "## 逐剧本",
        "",
        "| 剧本 | 类型 | 通过 | 未通过的检查 |",
        "| :-- | :-- | :-: | :-- |",
    ]
    for s in scripts:
        rs = [r for r in results if r["script"] == s["id"]]
        failed = sorted({CHECK_NAMES.get(c, c) for r in rs for c, v in r.get("checks", {}).items() if not v})
        errs = sum(1 for r in rs if "error" in r)
        note = "、".join(failed) + (f"（{errs} 次出错）" if errs else "")
        lines.append(f"| `{s['id']}` {s['title']} | {lab.SCRIPT_TYPES[s['type']]} | {sum(r['passed'] for r in rs)}/{len(rs)} | {note or '—'} |")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    lab.provider_args(ap)
    ap.add_argument("--persona-dir", required=True)
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("--only", nargs="*", help="run only these script ids")
    ap.add_argument("--out", default="")
    ap.add_argument("--events")
    args = ap.parse_args()
    ev = EventLog(args.events)
    persona_dir = Path(args.persona_dir)
    persona = lab.load_json(persona_dir / "persona.json", None)
    scripts = lab.load_json(persona_dir / "scripts.json", {}).get("scripts", [])
    if args.only:
        scripts = [s for s in scripts if s["id"] in set(args.only)]
    if not persona or not scripts:
        msg = "找不到这个人物，或者它没有测试剧本"
        print(msg, file=sys.stderr)
        ev.emit("run_error", message=msg)
        return 2
    provider, err = lab.build_provider(args)
    if err:
        print(err, file=sys.stderr)
        ev.emit("run_error", message=err)
        return 2

    root = Path(tempfile.mkdtemp(prefix="persona-eval-"))
    os.environ["ADVISOR_CONFIG_PATH"] = str(root / "config.local.json")
    if args.kind != "chatgpt_oauth":
        os.environ["ADVISOR_CHATGPT_OAUTH_PATH"] = str(root / "chatgpt_oauth.local.json")
    main_mod.trigger_basic_memory_reindex = lambda: None
    llm = RecordingLlm(main_mod.call_llm, ev)
    rec = ChatRecorder(llm)
    main_mod.call_llm = rec
    client = TestClient(main_mod.app)

    started = datetime.now().strftime("%Y-%m-%d %H:%M")
    meta = {"started": started, "persona": persona["name"], "persona_id": persona["id"], "kind": args.kind, "model": args.model, "embedding": args.embedding, "trials": args.trials}
    total = len(scripts) * args.trials
    ev.emit(
        "run_start",
        eval="persona-script",
        title=f"人物剧本测试 · {persona['name']}",
        meta=meta,
        scenarios=scripts,
        persona=persona,
        cases=[
            {"id": f"t{t}/{s['id']}", "group": s["id"], "kind": s["type"], "arm": lab.SCRIPT_TYPES[s["type"]], "trial": t, "label": s["title"]}
            for t in range(1, args.trials + 1) for s in scripts
        ],
        total=total,
    )
    results: list[dict[str, Any]] = []
    n = 0
    try:
        for trial in range(1, args.trials + 1):
            for s in scripts:
                n += 1
                work = root / f"t{trial}-{s['id']}"
                work.mkdir()
                ev.start_case(f"t{trial}/{s['id']}", scenario=s["id"], trial=trial, index=n, total=total, script=s)
                try:
                    r = run_one(client, llm, rec, s, persona_dir / "seed", work, provider, args.embedding)
                except Exception as exc:  # noqa: BLE001 - record and keep going
                    r = {"script": s["id"], "type": s["type"], "error": repr(exc)[:300], "passed": False}
                r["trial"] = trial
                results.append(r)
                ev.end_case(
                    passed=r["passed"], checks=r.get("checks", {}), error=r.get("error"), detail=r.get("detail", {}),
                    read=r.get("read", []), created=r.get("created", []), modified=r.get("modified", []),
                    proposals=r.get("proposals", []), llm_calls=r.get("llm_calls"), llm_seconds=r.get("llm_seconds"),
                    tokens=r.get("tokens"), wall_seconds=r.get("wall_seconds"),
                )
                status = "PASS" if r["passed"] else ("ERROR" if "error" in r else "fail")
                why = r.get("error") or ", ".join(k for k, v in r.get("checks", {}).items() if not v)
                ev.log(f"[{n}/{total}] t{trial} {s['id']:<20} {status} {why}")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    agg = aggregate(results)
    report = render_report(meta, agg, results, scripts)
    if args.out:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        (out_dir / f"raw-{stamp}.json").write_text(json.dumps({"meta": meta, "aggregate": agg, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / f"report-{stamp}.md").write_text(report, encoding="utf-8")
    print("\n" + report)
    ev.emit("run_end", aggregate=agg, report=report)
    ev.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
