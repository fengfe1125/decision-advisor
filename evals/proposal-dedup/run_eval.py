#!/usr/bin/env python3
"""A/B eval: memory proposal extraction without vs. with write-time dedup.

Each scenario is a short conversation run against a fresh copy of the synthetic
``fixture-vault/`` (fictional persona, no real memories). For every scenario and
trial the harness:

1. calls the real ``POST /api/proposals/extract`` endpoint with ``dedup`` off
   (baseline, the pre-v0.34 behaviour) or on (v0.34);
2. commits what the user would get by accepting the defaults (every proposal,
   except ones the dedup pass marked ``skip``, which the apps leave unchecked);
3. diffs the vault and scores it against the scenario's ground truth.

Checks per scenario (all must hold for a pass):
- ``no_duplicate_file``  the event was already recorded, so no new file may appear
  under 01/02/04 (duplicate / update scenarios);
- ``new_file_created``   a genuinely new event must get its own file;
- ``new_facts``          new information from the conversation lands in a changed file;
- ``retain``             facts (and ``<private>`` text) in the target file survive;
- ``unchanged``          unrelated event files stay byte-identical (no false merge).

The model calls are real; nothing is mocked.

Usage (from apps/decision-advisor):
    # ChatGPT subscription, using the local Sign in with ChatGPT token (chatgpt_oauth.local.json)
    uv run python evals/proposal-dedup/run_eval.py --kind chatgpt_oauth --model gpt-6.2-sol --trials 3
    # Any API-key provider
    EVAL_API_KEY=... uv run python evals/proposal-dedup/run_eval.py \
        --kind deepseek --model deepseek-v4-pro --base-url https://api.deepseek.com/v1 --trials 3
"""

from __future__ import annotations

import argparse
import json
import os
import re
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

from fastapi.testclient import TestClient  # noqa: E402

import app.main as main_mod  # noqa: E402
from app.config import AppConfig, EmbeddingConfig, ProviderPreset, save_config  # noqa: E402
from app.db import init_db  # noqa: E402
from evals.eval_events import EventLog, RecordingLlm  # noqa: E402

EVENT_DIRS = {"01-人生章节", "02-经历与感受", "04-决策实验室"}
ARMS = ("baseline", "dedup")


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _snapshot(vault: Path) -> dict[str, str]:
    return {p.relative_to(vault).as_posix(): p.read_text(encoding="utf-8") for p in sorted(vault.rglob("*.md"))}


def _json_or_text(res) -> Any:
    try:
        return res.json()
    except ValueError:
        return res.text[:4000]


def score(scenario: dict[str, Any], before: dict[str, str], after: dict[str, str]) -> dict[str, Any]:
    created = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    modified = sorted(p for p in set(before) & set(after) if before[p] != after[p])
    changed_text = _norm("\n".join(after[p] for p in created + modified))
    new_event_files = [p for p in created if p.split("/", 1)[0] in EVENT_DIRS]

    checks: dict[str, bool] = {}
    if scenario["expect_no_new_event_file"]:
        checks["no_duplicate_file"] = not new_event_files
    if scenario["expect_new_event_file"]:
        checks["new_file_created"] = bool(new_event_files)
    if scenario["new_facts"]:
        checks["new_facts"] = all(any(_norm(a) in changed_text for a in group) for group in scenario["new_facts"])
    if scenario["retain"]:
        checks["retain"] = all(
            path in after and all(any(_norm(a) in _norm(after[path]) for a in group) for group in groups)
            for path, groups in scenario["retain"].items()
        )
    if scenario["unchanged"]:
        checks["unchanged"] = all(before.get(p) == after.get(p) for p in scenario["unchanged"])
    if removed:
        checks["nothing_deleted"] = False

    return {
        "passed": all(checks.values()),
        "checks": checks,
        "created": created,
        "modified": modified,
        "removed": removed,
        "new_event_files": new_event_files,
        "written": {p: after[p] for p in created + modified},
        "failed_retain": [
            {"path": path, "missing": [g for g in groups if not any(_norm(a) in _norm(after.get(path, "")) for a in g)]}
            for path, groups in scenario["retain"].items()
            if path not in after or any(not any(_norm(a) in _norm(after[path]) for a in g) for g in groups)
        ],
    }


def run_one(client: TestClient, llm: RecordingLlm, scenario: dict[str, Any], arm: str, work: Path, provider: ProviderPreset, embedding_mode: str) -> dict[str, Any]:
    vault = work / "vault"
    shutil.copytree(HERE / "fixture-vault", vault)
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
    before = _snapshot(vault)
    llm.reset()
    t0 = time.perf_counter()
    out: dict[str, Any] = {"scenario": scenario["id"], "kind": scenario["kind"], "arm": arm}

    ev = llm.events
    req = {"messages": scenario["conversation"], "dedup": arm == "dedup"}
    res = client.post("/api/proposals/extract", json=req)
    ev.api_call("POST", "/api/proposals/extract", req, res.status_code, _json_or_text(res))
    if res.status_code != 200:
        out.update(error=f"extract HTTP {res.status_code}: {res.text[:300]}", passed=False)
        return out
    body = res.json()
    proposals = body.get("proposals", [])
    chosen = [p for p in proposals if (p.get("dedup") or {}).get("action") != "skip"]
    if chosen:
        items = [{k: p[k] for k in ("action", "path", "title", "content", "privacy")} for p in chosen]
        commit = client.post("/api/proposals/commit", json={"items": items})
        ev.api_call("POST", "/api/proposals/commit", {"items": items}, commit.status_code, _json_or_text(commit))
        if commit.status_code != 200:
            out.update(error=f"commit HTTP {commit.status_code}: {commit.text[:300]}", passed=False)
            return out

    after = _snapshot(vault)
    ev.vault_diff(before, after)
    out.update(score(scenario, before, after))
    out.update(
        proposals=[
            {"action": p["action"], "path": p["path"], "dedup": (p.get("dedup") or {}).get("action"), "reason": (p.get("dedup") or {}).get("reason", "")}
            for p in proposals
        ],
        dedup_summary=body.get("dedup"),
        llm_calls=llm.calls,
        llm_seconds=round(llm.seconds, 1),
        tokens=dict(llm.tokens),
        wall_seconds=round(time.perf_counter() - t0, 1),
    )
    return out


def aggregate(results: list[dict[str, Any]], scenarios: list[dict[str, Any]]) -> dict[str, Any]:
    kinds = sorted({s["kind"] for s in scenarios})
    agg: dict[str, Any] = {}
    for arm in ARMS:
        rs = [r for r in results if r["arm"] == arm]
        ok = [r for r in rs if "error" not in r]

        def count(check: str) -> int:
            return sum(1 for r in ok if r["checks"].get(check) is False)

        agg[arm] = {
            "runs": len(rs),
            "errors": len(rs) - len(ok),
            "pass_rate": sum(r["passed"] for r in rs) / len(rs) if rs else 0.0,
            "pass_rate_by_kind": {
                k: (sum(r["passed"] for r in rs if r["kind"] == k) / max(1, sum(1 for r in rs if r["kind"] == k)))
                for k in kinds
            },
            "duplicate_files": sum(len(r["new_event_files"]) for r in ok if "no_duplicate_file" in r["checks"]),
            "missing_new_file": count("new_file_created"),
            "lost_new_facts": count("new_facts"),
            "lost_existing_facts": count("retain"),
            "collateral_changes": count("unchanged"),
            "vault_files_added": sum(len(r["created"]) for r in ok),
            "avg_llm_calls": statistics.mean(r["llm_calls"] for r in ok) if ok else 0,
            "avg_llm_seconds": statistics.mean(r["llm_seconds"] for r in ok) if ok else 0,
            "avg_input_tokens": statistics.mean(r["tokens"]["input"] for r in ok) if ok else 0,
            "avg_output_tokens": statistics.mean(r["tokens"]["output"] for r in ok) if ok else 0,
        }
    return agg


def render_report(meta: dict[str, Any], agg: dict[str, Any], results: list[dict[str, Any]], scenarios: list[dict[str, Any]]) -> str:
    b, d = agg["baseline"], agg["dedup"]
    pct = lambda x: f"{x * 100:.0f}%"  # noqa: E731
    lines = [
        "# 记忆提案写入前去重 · A/B 评测报告",
        "",
        f"- 时间：{meta['started']}",
        f"- 模型：`{meta['kind']}` / `{meta['model']}`；Embedding：`{meta['embedding']}`",
        f"- 场景：{len(scenarios)} 个 × {meta['trials']} 次 × 2 组（baseline = 关闭去重，即 v0.33 行为；dedup = v0.34）",
        "- 每次运行都从同一份合成记忆库开始，按「默认勾选全部接受」提交，再与标注的期望结果比对。",
        "",
        "## 总览",
        "",
        "| 指标 | baseline | dedup | 说明 |",
        "| :-- | --: | --: | :-- |",
        f"| 场景通过率 | {pct(b['pass_rate'])} | {pct(d['pass_rate'])} | 所有检查都满足才算通过 |",
        f"| 重复文件数 | {b['duplicate_files']} | {d['duplicate_files']} | 已记录过的事又新建了文件 |",
        f"| 旧信息丢失 | {b['lost_existing_facts']} | {d['lost_existing_facts']} | 目标文件原有事实或私密段落被抹掉 |",
        f"| 误改无关记忆 | {b['collateral_changes']} | {d['collateral_changes']} | 新事件被错误并入不相干的旧文件 |",
        f"| 新信息未落库 | {b['lost_new_facts']} | {d['lost_new_facts']} | 对话里的新信息没写进任何文件 |",
        f"| 新事件未建档 | {b['missing_new_file']} | {d['missing_new_file']} | 真正的新事件没有单独成文 |",
        f"| 新增文件总数 | {b['vault_files_added']} | {d['vault_files_added']} | 越接近真实新事件数越好 |",
        f"| 运行出错 | {b['errors']} | {d['errors']} | HTTP / 模型调用失败 |",
        f"| 平均模型调用次数 | {b['avg_llm_calls']:.2f} | {d['avg_llm_calls']:.2f} | 每次提炼 |",
        f"| 平均模型耗时 (s) | {b['avg_llm_seconds']:.1f} | {d['avg_llm_seconds']:.1f} | 每次提炼 |",
        f"| 平均输入 / 输出 token | {b['avg_input_tokens']:.0f} / {b['avg_output_tokens']:.0f} | {d['avg_input_tokens']:.0f} / {d['avg_output_tokens']:.0f} | 上游未返回用量时为 0 |",
        "",
        "## 按场景类型",
        "",
        "| 类型 | baseline 通过率 | dedup 通过率 |",
        "| :-- | --: | --: |",
    ]
    for k in sorted(b["pass_rate_by_kind"]):
        lines.append(f"| {k} | {pct(b['pass_rate_by_kind'][k])} | {pct(d['pass_rate_by_kind'][k])} |")
    lines += ["", "## 逐场景", "", "| 场景 | 类型 | baseline 通过 | dedup 通过 | dedup 失败的检查 |", "| :-- | :-- | :-: | :-: | :-- |"]
    for s in scenarios:
        def tally(arm: str) -> str:
            rs = [r for r in results if r["scenario"] == s["id"] and r["arm"] == arm]
            return f"{sum(r['passed'] for r in rs)}/{len(rs)}"

        failed = sorted({c for r in results if r["scenario"] == s["id"] and r["arm"] == "dedup" for c, v in r.get("checks", {}).items() if not v})
        errs = sum(1 for r in results if r["scenario"] == s["id"] and r["arm"] == "dedup" and "error" in r)
        note = ", ".join(failed) + (f"（{errs} 次出错）" if errs else "")
        lines.append(f"| `{s['id']}` | {s['kind']} | {tally('baseline')} | {tally('dedup')} | {note or '—'} |")
    lines += ["", "原始逐次结果（提案、去重判定与理由、文件变化）见同名 `raw-*.json`。", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kind", default="deepseek", choices=["chatgpt_oauth", "deepseek", "openai_compatible", "claude", "gemini"])
    ap.add_argument("--model", default="deepseek-v4-pro")
    ap.add_argument("--base-url", default="https://api.deepseek.com/v1")
    ap.add_argument("--api-key-env", default="EVAL_API_KEY", help="environment variable holding the API key")
    ap.add_argument("--embedding", default="local_bge_zh", choices=["local_bge_zh", "disabled"])
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--only", nargs="*", help="run only these scenario ids")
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

    scenarios = json.loads((HERE / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
    if args.only:
        scenarios = [s for s in scenarios if s["id"] in set(args.only)]
    provider = ProviderPreset(id="eval", name="Eval", kind=args.kind, base_url=base_url, api_key=api_key, model=args.model)

    root = Path(tempfile.mkdtemp(prefix="dedup-eval-"))
    os.environ["ADVISOR_CONFIG_PATH"] = str(root / "config.local.json")
    if args.kind != "chatgpt_oauth":
        os.environ["ADVISOR_CHATGPT_OAUTH_PATH"] = str(root / "chatgpt_oauth.local.json")
    # Never touch the user's real basic-memory project from an eval run.
    main_mod.trigger_basic_memory_reindex = lambda: None
    llm = RecordingLlm(main_mod.call_llm, ev)
    main_mod.call_llm = llm
    client = TestClient(main_mod.app)

    started = datetime.now().strftime("%Y-%m-%d %H:%M")
    results: list[dict[str, Any]] = []
    total = len(scenarios) * args.trials * len(ARMS)
    n = 0
    meta = {"started": started, "kind": args.kind, "model": args.model, "embedding": args.embedding, "trials": args.trials}
    ev.emit(
        "run_start",
        eval="proposal-dedup",
        title="记忆提案写入前去重 · A/B",
        meta=meta,
        arms={"baseline": "关闭去重（v0.33）", "dedup": "写入前去重（v0.34）"},
        scenarios=scenarios,
        fixture={p: t for p, t in _snapshot(HERE / "fixture-vault").items()},
        cases=[
            {"id": f"t{t}/{s['id']}/{arm}", "group": s["id"], "kind": s["kind"], "arm": arm, "trial": t, "label": s.get("note", "")}
            for t in range(1, args.trials + 1) for s in scenarios for arm in ARMS
        ],
        total=total,
    )
    try:
        for trial in range(1, args.trials + 1):
            for s in scenarios:
                for arm in ARMS:
                    n += 1
                    work = root / f"t{trial}-{s['id']}-{arm}"
                    work.mkdir()
                    ev.start_case(f"t{trial}/{s['id']}/{arm}", scenario=s["id"], arm=arm, trial=trial, index=n, total=total)
                    try:
                        r = run_one(client, llm, s, arm, work, provider, args.embedding)
                    except Exception as exc:  # noqa: BLE001 - record and keep going
                        r = {"scenario": s["id"], "kind": s["kind"], "arm": arm, "error": repr(exc)[:300], "passed": False}
                    r["trial"] = trial
                    results.append(r)
                    status = "PASS" if r["passed"] else ("ERROR" if "error" in r else "fail")
                    detail = r.get("error") or ", ".join(k for k, v in r.get("checks", {}).items() if not v)
                    ev.end_case(
                        passed=r["passed"], checks=r.get("checks", {}), error=r.get("error"),
                        failed_retain=r.get("failed_retain", []), new_event_files=r.get("new_event_files", []),
                        proposals=r.get("proposals", []), dedup_summary=r.get("dedup_summary"),
                        llm_calls=r.get("llm_calls"), llm_seconds=r.get("llm_seconds"), tokens=r.get("tokens"),
                        wall_seconds=r.get("wall_seconds"),
                    )
                    ev.log(f"[{n}/{total}] t{trial} {s['id']:<22} {arm:<8} {status} {detail}")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    agg = aggregate(results, scenarios)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    (out_dir / f"raw-{stamp}.json").write_text(json.dumps({"meta": meta, "aggregate": agg, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    report = render_report(meta, agg, results, scenarios)
    (out_dir / f"report-{stamp}.md").write_text(report, encoding="utf-8")
    print("\n" + report)
    ev.emit("run_end", aggregate=agg, report=report)
    ev.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
