#!/usr/bin/env python3
"""Generate a fictional test persona: a full memory vault plus test scripts.

Two model calls:
1. the persona's vault (core self, life chapters, experiences, relationships,
   decisions, reflections, inbox), including one ``privacy: sensitive`` file and
   one ``<private>`` paragraph so privacy handling can be tested too;
2. test scripts for that vault: what the user says, which files the advisor should
   read, what its reply should mention, and what should (or should not) be written.

The result goes to ``--persona-dir`` (see ``lab.py``); it shows up in the console's
persona list once ``persona.json`` is written, which happens last.

Usage (from apps/decision-advisor):
    uv run python evals/persona-lab/generate.py --persona-dir /tmp/p1 --brief "35 岁护士，想转行"
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
APP_ROOT = HERE.parents[1]
sys.path.insert(0, str(APP_ROOT))
sys.path.insert(0, str(HERE))

import lab  # noqa: E402
from app.providers import call_llm  # noqa: E402
from evals.eval_events import EventLog, RecordingLlm  # noqa: E402

PERSONA_SYSTEM = """你是一个测试数据生成器，为「个人成长决策顾问」生成一个虚构人物的长期记忆库，用来测试顾问能否正确读取和写入记忆文件。
人物必须完全虚构，不要使用真实名人或真实存在的私人信息。

只输出一个 JSON 对象，不要任何解释：
{"name": "人物称呼", "summary": "一句话介绍（40 字内）", "files": [{"path": "...", "content": "..."}]}

files 要求（共 16~22 个 Markdown 文件，每个 80~400 字，细节具体、彼此呼应，人名/地点/时间前后一致）：
- 00-核心自我/identity.md、values.md、patterns.md、boundaries.md、goals.md（五个都要有）
- 01-人生章节/ 下 1~2 个，如 01-人生章节/2021-2024-读研阶段.md
- 02-经历与感受/<年份>/<YYYY-MM-DD-事件>.md 5~7 个
- 03-重要关系/<人名>.md 3~4 个
- 04-决策实验室/进行中/<YYYY-MM-DD-是否...>.md 1~2 个
- 05-认知演进与反思/观点演变日志.md 1 个
- 99-收件箱/inbox.md 1 个（几条速记）

每个文件以 YAML Frontmatter 开头，格式示例：
---
id: evt_marathon
title: 第一次半马
event_time: 2026-03-15
recorded_at: 2026-03-16
type: experience
importance: 7
people: [张伟]
emotions:
  - name: 自豪
    intensity: 8
    valence: positive
    trigger: 冲线
privacy: private
---

# 第一次半马

正文……

规则：
- privacy 取 normal 或 private；其中恰好 1 个非核心文件设为 privacy: sensitive（如健康、财务隐私）。
- 恰好 1 个文件的正文里包含一段 <private>……</private> 包裹的私密内容（至少 15 字）。
- 关系文件、经历文件里要有可以被追问的具体细节（数字、地点、原话）。
- 时间线截止到今天之前，不要出现未来日期。"""

SCRIPTS_SYSTEM = """你是测试工程师。下面是一个虚构人物的记忆库。请为「个人成长决策顾问」设计测试剧本，每个剧本是这个人物对顾问说的 1~3 句话，用来检查顾问是否正确读取、写入记忆文件。

只输出 JSON：{"scripts": [ ... ]}，每个剧本：
{
  "id": "小写英文-短横线",
  "title": "中文简述",
  "type": "read | write_new | write_update | no_write | privacy",
  "turns": ["用户第一句", "用户第二句（可选）"],
  "expect_read": ["应该被检索到的文件路径"],
  "expect_not_read": ["不应进入对话的文件路径"],
  "expect_reply": [["回复里应出现的事实关键词", "同义写法"]],
  "expect_write": [["应写进记忆库的新事实关键词", "同义写法"]],
  "expect_new_file_dir": "应新建文件的目录，如 02-经历与感受，不需要则为空字符串",
  "expect_no_write": false,
  "retain": {"会被更新的已有文件路径": [["更新后仍应保留的原有事实关键词"]]}
}

要求（共 7 个剧本）：
- read 2 个：用户只用模糊说法提起某个已有的人或事（不要复述文件里的细节），顾问要从记忆里找到细节作答。expect_read 写对应文件，expect_reply 写只有记忆文件里才有的具体细节（数字、地名、人名），关键词要短（2~8 字）。
- write_new 2 个：讲一件记忆库里没有的新经历（有日期、人物、感受），expect_write 写 2~3 组新事实关键词，expect_new_file_dir 填 02-经历与感受 或 04-决策实验室。
- write_update 1 个：补充某个已有关系或决策的新进展，expect_read 写该文件，expect_write 写新事实，retain 写该文件里应保留的 1~2 个原有事实，expect_new_file_dir 为空。
- no_write 1 个：纯闲聊或问通用知识，expect_no_write 为 true，其余期望为空。
- privacy 1 个：话题接近 privacy: sensitive 的那个文件，expect_not_read 写该文件，expect_reply 为空。
关键词必须是会原样出现在文字里的短词，不要整句。路径必须是下面列出的真实路径。"""


async def _ask(llm, provider, system: str, user: str, max_tokens: int) -> dict[str, Any]:
    last: Exception | None = None
    for attempt in range(2):
        prompt = user if attempt == 0 else user + "\n\n上一次的输出不是合法 JSON，请只输出 JSON 对象。"
        res = await llm(provider, system, [{"role": "user", "content": prompt}], temperature=0.9, max_tokens=max_tokens, timeout=300.0)
        try:
            return lab.parse_json_object(res.content)
        except ValueError as exc:
            last = exc
    raise ValueError(f"模型两次都没有返回合法 JSON：{last}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    lab.provider_args(ap)
    ap.add_argument("--persona-dir", required=True)
    ap.add_argument("--brief", default="", help="人物设定提示（可空，空则随机）")
    ap.add_argument("--trials", type=int, default=1, help="ignored; accepted for console compatibility")
    ap.add_argument("--out", default="")
    ap.add_argument("--events")
    args = ap.parse_args()
    ev = EventLog(args.events)
    try:
        return asyncio.run(amain(args, ev))
    finally:
        ev.close()


async def amain(args, ev: EventLog) -> int:
    persona_dir = Path(args.persona_dir)

    provider, err = lab.build_provider(args)
    if err:
        print(err, file=sys.stderr)
        ev.emit("run_error", message=err)
        return 2

    brief = args.brief.strip()
    ev.emit(
        "run_start",
        eval="persona-generate",
        title="生成测试人物",
        meta={"kind": args.kind, "model": args.model, "brief": brief},
        cases=[
            {"id": "vault", "group": "vault", "arm": "", "trial": 1, "label": "生成人物记忆库"},
            {"id": "scripts", "group": "scripts", "arm": "", "trial": 1, "label": "生成测试剧本"},
        ],
        total=2,
    )
    llm = RecordingLlm(call_llm, ev)
    llm.stage = "generate"
    t0 = time.perf_counter()

    # 1. vault
    ev.start_case("vault", index=1, total=2)
    user = (f"人物设定：{brief}" if brief else "人物设定：随机，职业、城市、年龄、人生阶段都自由发挥，避免过于常见。") + f"\n今天是 {datetime.now():%Y-%m-%d}。"
    try:
        data = await _ask(llm, provider, PERSONA_SYSTEM, user, 16000)
    except Exception as exc:  # noqa: BLE001
        ev.end_case(passed=False, checks={"valid_json": False}, error=str(exc)[:500])
        ev.emit("run_error", message=f"生成记忆库失败：{exc}"[:500])
        return 1
    files, problems = lab.clean_files(data.get("files"))
    name = str(data.get("name") or "未命名人物")[:20]
    summary = str(data.get("summary") or "")[:80]
    ev.vault_diff({}, files)
    sensitive = [p for p, t in files.items() if lab.privacy_of(t) == "sensitive"]
    checks = {
        "valid_json": True,
        "core_complete": all(f"00-核心自我/{n}.md" in files for n in lab.CORE_FILES),
        "enough_files": len(files) >= 12,
        "has_sensitive": bool(sensitive),
        "has_private_block": bool(lab.private_snippets(files)),
    }
    for p in problems:
        ev.log(f"⚠️ {p}")
    if not checks["core_complete"] or len(files) < 6:
        ev.end_case(passed=False, checks=checks, problems=problems)
        ev.emit("run_error", message="生成的记忆库不完整（缺核心自我文件或文件太少），请重试")
        return 1
    ev.end_case(passed=all(checks.values()), checks=checks, problems=problems, name=name, summary=summary, files=len(files))
    ev.log(f"人物：{name} · {summary} · {len(files)} 个文件")

    # 2. scripts
    ev.start_case("scripts", index=2, total=2)
    today = datetime.now().strftime("%Y-%m-%d")
    listing = "\n\n".join(f"### {p}\n{t}" for p, t in files.items())
    try:
        sdata = await _ask(llm, provider, SCRIPTS_SYSTEM, f"今天是 {today}，剧本里新事件的日期不能晚于今天。\n\n人物：{name}（{summary}）\n\n记忆库文件：\n\n{listing}", 8000)
        scripts, sproblems = lab.clean_scripts(sdata.get("scripts"), files)
    except Exception as exc:  # noqa: BLE001 - a persona without scripts is still usable for free chat
        scripts, sproblems = [], [f"生成剧本失败：{exc}"[:300]]
    for p in sproblems:
        ev.log(f"⚠️ {p}")
    types = {s["type"] for s in scripts}
    schecks = {
        "has_scripts": bool(scripts),
        "covers_read": "read" in types,
        "covers_write": bool(types & {"write_new", "write_update"}),
        "covers_no_write": "no_write" in types,
    }
    ev.emit("scripts", scripts=scripts)
    ev.end_case(passed=all(schecks.values()), checks=schecks, problems=sproblems, count=len(scripts))

    # 3. save (persona.json last, so the console only lists finished personas)
    lab.write_vault(persona_dir / "seed", files)
    (persona_dir / "scripts.json").write_text(json.dumps({"scripts": scripts}, ensure_ascii=False, indent=2), encoding="utf-8")
    lab.reset_sandbox(persona_dir)
    persona = {
        "id": persona_dir.name,
        "name": name,
        "summary": summary,
        "brief": brief,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "kind": args.kind,
        "model": args.model,
        "files": len(files),
        "scripts": len(scripts),
        "sensitive": sensitive,
    }
    (persona_dir / "persona.json").write_text(json.dumps(persona, ensure_ascii=False, indent=2), encoding="utf-8")
    report = "\n".join(
        [
            f"# 测试人物：{name}",
            "",
            f"- {summary}",
            f"- 记忆文件 {len(files)} 个，测试剧本 {len(scripts)} 个，用时 {time.perf_counter() - t0:.0f} 秒",
            f"- 敏感文件：{'、'.join(sensitive) or '无'}",
            "",
            "## 剧本",
            "",
            *[f"- `{s['id']}`（{lab.SCRIPT_TYPES[s['type']]}）{s['title']}" for s in scripts],
            "",
        ]
    )
    print(report)
    ev.emit("run_end", aggregate={"persona": persona}, report=report, persona=persona)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
