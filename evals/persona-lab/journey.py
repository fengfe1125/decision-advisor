"""Onboarding journey: a simulated user fills in the advisor's memory a little at a time,
and a judge model grades every write and, later, every recall.

Runs inside the persona sandbox backend (``sandbox.py`` mounts :func:`make_router`), so
every model call it makes is logged to ``<sandbox>/llm.jsonl`` like the chat's own.

Phases:

1. ``profile``  the model invents a hidden "truth profile": ~28 concrete facts across
   identity, values, relationships, events, body/feeling signals ... The vault starts
   empty; the advisor knows nothing.
2. ``onboard``  one step = the simulated user (GPT, playing the persona) answers the
   advisor's last message and discloses 1~3 new facts → ``/api/chat`` in interview mode
   → ``/api/proposals/extract`` on the session → the proposals the apps tick by default
   are committed → the vault is diffed → a judge checks each disclosed fact against the
   vault (captured / partial / distorted / missing) and flags bad writes.
3. ``probe``    recall stress test: long rambling messages, the same question asked three
   ways, oblique hints, feelings only. Each probe names the files it should pull up; a
   fresh chat session runs it and the references are scored (hit / recall / noise), then
   a judge reads the retrieved files and the reply.
4. ``report``   the judge model sums it all up with prioritised recommendations.

State lives in ``<persona>/journey/`` (``profile.json``, ``state.json``, ``events.jsonl``)
so the console can show it without the sandbox running.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import lab
from app.memory_links import broken_links

AREAS: dict[str, tuple[str, int]] = {
    "identity": ("身份与当下阶段", 3),
    "values": ("价值观", 2),
    "boundaries": ("红线底线", 2),
    "patterns": ("情绪与决策模式", 3),
    "goals": ("目标与课题", 2),
    "relationships": ("重要关系", 4),
    "experiences": ("经历事件", 5),
    "decisions": ("正在权衡的决定", 2),
    "feelings": ("身体感受与情绪信号", 3),
    "preferences": ("习惯与偏好", 2),
}
PROBE_STYLES = {"long": "量大", "repeat": "重复", "oblique": "隐晦", "feeling": "说感觉"}
VERDICTS = ("captured", "partial", "distorted", "missing")
UNSAID = "unsaid"  # the simulated user never really said it: back to undisclosed, not the memory's fault
ISSUE_TYPES = ("hallucination", "wrong_place", "duplicate", "privacy", "attribution", "broken_link", "regression", "other")
CORE_PREFIX = "00-核心自我/"
# Facts in these areas are part of the always-loaded core self; recording them only inside
# a transient decision/experience doc without updating the matching core-self file is incomplete.
CORE_AREA_FILES: dict[str, str] = {
    "values": "00-核心自我/values.md",
    "boundaries": "00-核心自我/boundaries.md",
    "patterns": "00-核心自我/patterns.md",
}
MAX_FILE_CHARS = 2400  # write judge: files this step did not touch
CHANGED_FILE_CHARS = 6000  # write judge: files this step wrote (changed sections always shown)
# What /api/chat puts in the advisor's prompt per file (app/prompts.py): the probe judge uses
# references[].excerpt directly when present, and falls back to this budget for older replies.
CHAT_CORE_CHARS = 2500
CHAT_DOC_CHARS = 2600
PROBE_RETRY_DELAYS = (30.0, 90.0)
_TRANSIENT_MARKERS = ("overloaded", "rate limit", "429", "502", "503", "504", "timeout", "timed out", "temporarily")
_META_COMMENTARY_RE = re.compile(
    r"(?:未提及当时的情绪|不从[^，。]{1,12}推断|此前的记录没有写明|补记里才说清楚|不据此(?:判断|认定)[^，。]{0,12}惯常|不将本次[^，。]{0,12}视为惯常)"
)

PROFILE_SYSTEM = """你是测试数据生成器。为「个人成长决策顾问」的记忆测试虚构一个真实感很强的普通人（不要使用真实名人或真实私人信息）。
顾问一开始对这个人一无所知；测试时这个人会在建档对话里一点一点说出这些事实，之后再用隐晦、说感觉等方式检验顾问能不能调出对应记忆。

只输出一个 JSON 对象，不要任何解释：
{"name": "称呼", "summary": "一句话介绍（40 字内）", "voice": "说话风格：口头禅、句子长短、情绪表达方式（40 字内）",
 "facts": [{"id": "f01", "area": "identity", "text": "一条具体事实"}]}

facts 要求：
- 每条 30~80 字，带可以核对的细节（人名、数字、时间、地点、原因），一条只讲一件事。
- area 与数量：{areas}。
- relationships 每条一个具体的人，名字在其他事实里前后一致地出现；experiences 每条带具体日期（YYYY-MM-DD，今天之前的三年内）。
- feelings 写这个人在特定情境下的身体感受或情绪信号（如「一想到要跟父亲开口借钱就胃疼」），要能对应到其他事实里的具体人和事。
- 事实之间互相呼应，避免空泛的形容词。"""

SIM_SYSTEM = """你在扮演一个真实用户，第一次使用一款「个人成长决策顾问」App，正在和顾问做建档对话。你的真实信息都在「人物档案」里，顾问看不到档案。

规则：
1. 用第一人称、口语，按人物说话风格（{voice}）回应顾问最后一句话。像真人一样：会犹豫、会只说一半、会带情绪，但不要编造档案之外的新事实。
2. 每次只透露 1~3 条「未透露」的事实；优先挑和顾问刚才的问题相关的，问题无关时就自然地岔到一条新事实上。已透露过的事实可以顺带提起，但不算新透露。
   透露一条事实时，要把它的关键细节（人名、数字、时间、地点、原因）真的说出来，可以口语化、分散在几句话里；只是沾边提一句的不要算进 fact_ids。
3. 长度 30~180 字，不要列清单，不要一口气说完。
4. 不要出现「档案」「事实」「编号」「测试」这些词。

只输出 JSON：{"message": "要发给顾问的话", "fact_ids": ["本条新透露的事实 id"], "intent": "一句话：这一步你想让顾问记住什么"}"""

JUDGE_WRITE_SYSTEM = """你是记忆系统的评审员。用户在和顾问做建档对话，顾问后台把对话提炼成 Markdown 记忆文件写入记忆库。请判断：用户已经说出口的事实，有没有被准确写进记忆库。

每条「待核对的事实」都附有用户当时的原话。先看原话里到底说出了这条事实的哪些内容，再以「原话说出的部分」为准判定（原话没说的细节不要求记忆库有）：
- captured：原话说出的关键细节（人名、数字、时间、原因）都准确写入了（措辞可以不同）
- partial：写进去了但丢了原话里说过的关键细节
- distorted：写错了或意思被扭曲
- missing：原话说清楚了，但记忆库里找不到
- unsaid：原话其实没有说出这条事实（只是沾边或完全没提）——这不是记忆系统的错
原话没说的细节可以缺，但写进去的不能错：记忆库里的年份、日期、数字、人名如果和这条事实本身冲突，即使原话没说清，也判 distorted（例如原话只说「11月26号」、事实是 2026 年，记忆库却写成 2024 年或归到 2024 年目录）。标了 `event_time_confidence: inferred` 但年份仍然写错的，同样判 distorted。
核心自我落位硬规则：领域为「价值观 (`values`)」「红线底线 (`boundaries`)」「情绪与决策模式 (`patterns`)」的事实，必须准确写入对应的核心自我文件（`00-核心自我/values.md`、`00-核心自我/boundaries.md`、`00-核心自我/patterns.md`）才能判 `captured`；如果只写在了决策实验室或经历文件里而未写进对应核心自我文件，最高只能判 `partial`，并在 `issues` 中标一条 `wrong_place`。
另外检查「本步写入的文件变化」里的问题，type 取 hallucination（写了用户没说过的内容）、wrong_place（放错目录/文件或核心维度未落位核心自我）、duplicate（重复建档）、privacy（明显敏感的内容没有标为 private/sensitive）、attribution（把顾问的话当成用户的事实）、regression（之前已记住的内容被改写丢失）、other。

只输出 JSON：
{"facts": [{"id": "f01", "verdict": "captured", "where": ["记忆文件路径"], "note": "一句话依据（unsaid 时说明原话缺了什么）"}],
 "issues": [{"path": "路径", "type": "hallucination", "note": "..."}],
 "score": 0~10 的整数（本步写入质量；本步没有写入也没有待核对事实时给 10）,
 "comment": "一两句总体评价",
 "suggestion": "给记忆系统开发者的一条具体改进建议，没有就写空字符串"}"""

PROBE_SYSTEM = """你在设计「记忆召回压测」。顾问的记忆库里已经写入了一个用户的信息。请以这个用户的口吻设计发给顾问的消息，检验顾问能不能从记忆库里调出正确的记忆。

四种风格，每种 {n} 条：
- long（量大）：300~600 字的长段倾诉，夹杂好几件事和无关的琐碎细节，真正需要调用的记忆埋在中间。
- repeat（重复）：同一个问题在同一个对话里换说法问 3 轮（turns 给 3 条），检验每轮都能稳定调出同样的记忆。
- oblique（隐晦）：不点名人名、地名、事件名，只用代称、暗示、侧面描述。
- feeling（说感觉）：只描述身体感受和情绪，不说具体事件，要靠记忆里的情绪模式/身体信号去关联。

每条指定它应当调出的记忆文件 expected_paths：只能从给出的「非核心记忆文件」里选 1~3 个（核心自我每次都会加载，不考）；目标事实只写在核心自我里时，选最相关的非核心文件，实在没有就给空数组。

只输出 JSON：{"probes": [{"style": "long", "turns": ["..."], "target_fact_ids": ["f03"], "expected_paths": ["02-经历与感受/..."], "why": "这条考什么"}]}"""

PROBE_JUDGE_SYSTEM = """你是记忆召回评审员。用户给顾问发了一条（或几轮）消息，顾问系统从记忆库召回了一些文件，然后回复。请判断召回是否精准、回复是否真正用上了正确的记忆。

顾问每轮都能看到「核心自我文件」和「实际召回的文件」，看到的就是下面给出的内容（标了截断的地方顾问也看不到）。引用核心自我文件是正当的，不算引用未召回的文件；只有回复里的说法在这些材料和用户消息里都找不到时，才算 hallucination。

只输出 JSON：
{"relevant": ["实际召回的文件里真正和这条消息相关的路径（可以包含出题预期之外但确实相关的）"],
 "noise": ["召回了但和这条消息无关的路径"],
 "retrieval_score": 0~10 的整数,
 "reply_score": 0~10 的整数（回复是否准确用上了相关记忆，没有张冠李戴或编造）,
 "hallucination": true 或 false（回复里出现了记忆库和用户消息里都没有的「事实」）,
 "comment": "一两句",
 "suggestion": "给检索/记忆系统的一条具体改进建议，没有就写空字符串"}"""

REPORT_SYSTEM = """你是记忆系统的评审负责人。下面是一次完整测试的数据：模拟用户在建档对话里逐步透露事实，系统把对话提炼写入记忆库（每步有评审结论），之后用量大、重复、隐晦、说感觉四类消息压测召回（每条有命中指标和评审结论）。
请基于数据给出总评和可执行的改进建议，引用具体的步骤号或探针号作为依据，不要空泛。

只输出 JSON：
{"overall": 0~100 的整数, "verdict": "一句话结论",
 "write": {"score": 0~100, "summary": "写入能力的评价"},
 "recall": {"score": 0~100, "summary": "召回能力的评价"},
 "strengths": ["..."], "weaknesses": ["..."],
 "recommendations": [{"priority": "high|medium|low", "area": "提炼|去重|检索|核心自我|隐私|对话|其他", "advice": "具体建议", "evidence": "依据"}]}"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _clip(text: str, n: int) -> str:
    text = str(text or "")
    return text if len(text) <= n else text[:n] + f"…（截断，原文 {len(text)} 字）"


def _int(v: Any, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def _strs(v: Any, limit: int = 20) -> list[str]:
    return [str(x).strip() for x in (v if isinstance(v, list) else []) if str(x).strip()][:limit]


def _sections(text: str) -> list[str]:
    """Split Markdown at level-2 headings; the frontmatter and preamble form the first part."""
    parts = re.split(r"(?m)^(?=## )", str(text or ""))
    return [x for x in parts if x]


def _file_view(text: str, before: str | None, budget: int) -> str:
    """The whole file when it fits. Otherwise the sections this step changed come first and in
    full, then the others in order while the budget lasts; skipped ones keep their heading so
    the judge knows they exist instead of reading a silently cut-off tail."""
    text = str(text or "")
    if len(text) <= budget:
        return text
    secs = _sections(text)
    old = set(_sections(before or ""))
    changed = [i for i, sec in enumerate(secs) if sec not in old]
    keep: set[int] = set()
    used = 0
    for i in changed + [i for i in range(len(secs)) if i not in changed]:
        if i in changed or used + len(secs[i]) <= budget:
            keep.add(i)
            used += len(secs[i])
    return "".join(
        sec if i in keep else f"{sec.splitlines()[0]}\n…（本节未展示，{len(sec)} 字）\n\n"
        for i, sec in enumerate(secs)
    )


def _transient(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(m in msg for m in _TRANSIENT_MARKERS)


class Journey:
    def __init__(self, persona_dir: Path, app: Any, token: str, llm: Any, provider: Any) -> None:
        self.persona_dir = persona_dir
        self.dir = persona_dir / "journey"
        self.vault = persona_dir / "sandbox" / "vault"
        self.app = app
        self.token = token
        self.llm = llm
        self.provider = provider
        self.task: asyncio.Task | None = None
        self.stop_flag = False
        self.state = self._load_state()
        if self.state.get("busy"):
            self.state["error"] = f"沙盒重启，「{self.state['busy'].get('label', '上一步')}」被中断，可以继续下一步"
            self.state["busy"] = None
            self._save()

    # ---------- storage ----------

    def _load_state(self) -> dict[str, Any]:
        st = lab.load_json(self.dir / "state.json", None)
        if not isinstance(st, dict):
            st = {}
        st.setdefault("phase", "onboard" if self.profile().get("facts") else "new")  # after a reset the profile stays
        st.setdefault("busy", None)
        st.setdefault("session_id", None)
        st.setdefault("messages", [])
        st.setdefault("step", 0)
        st.setdefault("facts", {})
        st.setdefault("probes", [])
        st.setdefault("report", None)
        st.setdefault("error", None)
        return st

    def _save(self) -> None:
        self.state["updated_at"] = _now()
        tmp = self.dir / f"state.json.tmp.{os.getpid()}"
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.dir / "state.json")

    def emit(self, type_: str, **data: Any) -> None:
        ev = {"t": round(time.time(), 3), "type": type_, **data}
        with (self.dir / "events.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")

    def profile(self) -> dict[str, Any]:
        p = lab.load_json(self.dir / "profile.json", {})
        return p if isinstance(p, dict) else {}

    def _busy(self, label: str) -> None:
        if self.state.get("busy") is not None:
            self.state["busy"]["label"] = label
        self._save()

    def _update_persona_json(self, **fields: Any) -> None:
        path = self.persona_dir / "persona.json"
        meta = lab.load_json(path, {})
        meta.update(fields)
        path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---------- model + backend helpers ----------

    async def ask_json(self, stage: str, system: str, user: str, max_tokens: int = 6000) -> dict[str, Any]:
        last: Exception | None = None
        for attempt in range(2):
            self.llm.stage = stage
            try:
                res = await self.llm(self.provider, system, [{"role": "user", "content": user}],
                                     max_tokens=max_tokens, timeout=240.0, reasoning_effort="auto")
            finally:
                self.llm.stage = None
            try:
                return lab.parse_json_object(res.content)
            except ValueError as exc:
                last = exc
                user = user + "\n\n（上一次的输出不是合法 JSON，请只输出一个 JSON 对象。）"
        raise RuntimeError(f"{stage} 模型没有返回合法 JSON：{last}")

    async def api(self, method: str, path: str, body: Any = None, stage: str | None = None) -> Any:
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://sandbox", timeout=900.0) as client:
            self.llm.stage = stage
            try:
                r = await client.request(method, path, json=body, headers={"X-Access-Token": self.token})
            finally:
                self.llm.stage = None
        try:
            data = r.json()
        except ValueError:
            data = {"detail": r.text[:400]}
        if r.status_code >= 400:
            raise RuntimeError(f"{path} 返回 HTTP {r.status_code}：{(data or {}).get('detail') if isinstance(data, dict) else data}")
        return data

    # ---------- run control ----------

    def busy(self) -> bool:
        return bool(self.task and not self.task.done())

    def start(self, action: str, params: dict[str, Any]) -> None:
        if self.busy():
            raise HTTPException(status_code=409, detail="上一个动作还没完成")
        self.stop_flag = False
        self.state["busy"] = {"action": action, "label": "准备中", "since": _now()}
        self.state["error"] = None
        self._save()
        self.task = asyncio.create_task(self._run(action, params))

    async def _run(self, action: str, params: dict[str, Any]) -> None:
        try:
            if action == "profile":
                await self.make_profile(str(params.get("brief") or ""))
            elif action == "step":
                count = _int(params.get("count"), 1, 40, 1)
                manual = str(params.get("message") or "").strip()
                for i in range(count):
                    if self.stop_flag:
                        break
                    if self._all_disclosed() and not manual:
                        self.emit("note", text="所有事实都已透露，可以进入召回压测")
                        break
                    await self.onboard_step(manual if i == 0 else "")
            elif action == "plan":
                await self.plan_probes(_int(params.get("per_style"), 1, 4, 2))
                if params.get("auto_run"):
                    while not self.stop_flag:
                        nxt = next((p for p in self.state["probes"] if not p.get("done")), None)
                        if not nxt:
                            break
                        await self.run_probe_retrying(nxt)
            elif action == "probe":
                count = _int(params.get("count"), 1, 40, 1)
                for _ in range(count):
                    if self.stop_flag:
                        break
                    nxt = next((p for p in self.state["probes"] if not p.get("done")), None)
                    if not nxt:
                        break
                    await self.run_probe_retrying(nxt)
            elif action == "report":
                await self.make_report()
        except Exception as exc:  # noqa: BLE001 - shown on the page
            msg = f"{type(exc).__name__}: {exc}"[:1200]
            self.state["error"] = msg
            self.emit("error", message=msg, action=action)
        finally:
            self.state["busy"] = None
            self._save()

    # ---------- phase 1: profile ----------

    async def make_profile(self, brief: str) -> None:
        self._busy("生成人物真相档案")
        areas = "、".join(f"{k}（{v[0]}）{v[1]} 条" for k, v in AREAS.items())
        user = f"人物设定提示：{brief}" if brief else "人物设定提示：自由发挥，普通城市上班族或自由职业者，有一个正在纠结的重要决定。"
        user += f"\n今天是 {datetime.now():%Y-%m-%d}，所有时间都要和今天对得上（经历在今天之前，目标和期限在今天之后）。"
        data = await self.ask_json("profile", PROFILE_SYSTEM.replace("{areas}", areas), user, max_tokens=8000)
        facts, seen = [], set()
        for i, f in enumerate(data.get("facts") or [], 1):
            if not isinstance(f, dict):
                continue
            text = str(f.get("text") or "").strip()
            area = str(f.get("area") or "").strip()
            if not text or area not in AREAS:
                continue
            fid = re.sub(r"[^a-z0-9]", "", str(f.get("id") or "").lower())[:8] or f"f{i:02d}"
            while fid in seen:
                fid = f"{fid}x"
            seen.add(fid)
            facts.append({"id": fid, "area": area, "text": text[:200]})
        if len(facts) < 8:
            raise RuntimeError(f"生成的事实太少（{len(facts)} 条），请重试")
        profile = {
            "name": str(data.get("name") or "测试人物")[:20],
            "summary": str(data.get("summary") or "")[:80],
            "voice": str(data.get("voice") or "")[:80],
            "brief": brief,
            "facts": facts,
            "generated_at": _now(),
        }
        (self.dir / "profile.json").write_text(json.dumps(profile, ensure_ascii=False, indent=1), encoding="utf-8")
        self.state["phase"] = "onboard"
        self._update_persona_json(name=profile["name"], summary=profile["summary"])
        self.emit("profile", name=profile["name"], summary=profile["summary"], voice=profile["voice"], facts=len(facts))

    # ---------- phase 2: onboarding ----------

    def _all_disclosed(self) -> bool:
        facts = self.profile().get("facts") or []
        return bool(facts) and all(f["id"] in self.state["facts"] for f in facts)

    def coverage(self) -> dict[str, Any]:
        facts = self.profile().get("facts") or []
        out: dict[str, Any] = {
            "total": len(facts),
            "disclosed": 0,
            **{v: 0 for v in VERDICTS},
            "pending": 0,
            "regressed": 0,
            "core_misplaced": 0,
            "areas": {},
        }
        for f in facts:
            a = out["areas"].setdefault(f["area"], {"label": AREAS.get(f["area"], (f["area"],))[0], "total": 0, "disclosed": 0, **{v: 0 for v in VERDICTS}})
            a["total"] += 1
            st = self.state["facts"].get(f["id"])
            if not st:
                continue
            out["disclosed"] += 1
            a["disclosed"] += 1
            if st.get("regressions"):
                out["regressed"] += 1
            req_core = CORE_AREA_FILES.get(f["area"])
            if req_core and st.get("where") and req_core not in (st.get("where") or []):
                out["core_misplaced"] += 1
            v = st.get("verdict")
            if v in VERDICTS:
                out[v] += 1
                a[v] += 1
            else:
                out["pending"] += 1
        return out

    async def _start_interview(self) -> None:
        self._busy("顾问开场（冷启动访谈）")
        body = await self.api("POST", "/api/onboarding/interview/start", {}, stage="chat")
        self.state["session_id"] = body["session_id"]
        self.state["messages"] = [{"role": "assistant", "content": body.get("opening_message") or ""}]
        self._save()
        self.emit("advisor", step=0, text=body.get("opening_message") or "", references=[], session_id=body["session_id"],
                  fallback=bool(body.get("used_fallback")))

    async def onboard_step(self, manual: str = "") -> None:
        profile = self.profile()
        if not profile.get("facts"):
            raise RuntimeError("还没有人物档案")
        if not self.state["session_id"]:
            await self._start_interview()
        st = self.state
        step = st["step"] + 1
        t0 = time.time()
        self.emit("step_start", step=step)

        # 1. the simulated user speaks
        if manual:
            msg = {"message": manual[:4000], "fact_ids": [], "intent": "手动插话"}
        else:
            self._busy(f"第 {step} 步 · 模拟用户组织语言")
            undisclosed = [f for f in profile["facts"] if f["id"] not in st["facts"]]
            disclosed = [f for f in profile["facts"] if f["id"] in st["facts"]]
            convo = "\n".join(f"{'顾问' if m['role'] == 'assistant' else '我'}：{_clip(m['content'], 700)}" for m in st["messages"][-8:])
            user = (
                f"人物：{profile['name']}，{profile['summary']}\n\n"
                f"【未透露的事实】\n" + "\n".join(f"- {f['id']} [{AREAS[f['area']][0]}] {f['text']}" for f in undisclosed) +
                "\n\n【已透露过的事实】\n" + ("\n".join(f"- {f['id']} {f['text']}" for f in disclosed) or "（无）") +
                f"\n\n【最近的对话】\n{convo}\n\n请写出你（{profile['name']}）接下来要发给顾问的话。"
            )
            msg = await self.ask_json("simulate", SIM_SYSTEM.replace("{voice}", profile.get("voice") or "自然"), user, max_tokens=2000)
            known = {f["id"] for f in undisclosed}
            msg["fact_ids"] = [x for x in _strs(msg.get("fact_ids")) if x in known][:4]
            msg["message"] = str(msg.get("message") or "").strip()[:4000]
            if not msg["message"]:
                raise RuntimeError("模拟用户没有给出消息")
        for fid in msg["fact_ids"]:
            st["facts"][fid] = {"disclosed_step": step, "verdict": None, "where": [], "note": "", "history": [], "said": _clip(msg["message"], 800)}
        st["messages"].append({"role": "user", "content": msg["message"]})
        st["step"] = step
        self._save()
        self.emit("user", step=step, text=msg["message"], fact_ids=msg["fact_ids"], intent=str(msg.get("intent") or "")[:200], manual=bool(manual))

        # 2. the advisor replies (interview mode, same session)
        self._busy(f"第 {step} 步 · 顾问回复")
        t1 = time.time()
        body = await self.api("POST", "/api/chat", {"messages": st["messages"][-20:], "session_id": st["session_id"], "mode": "interview"}, stage="chat")
        st["messages"].append({"role": "assistant", "content": body.get("reply") or ""})
        self._save()
        self.emit("advisor", step=step, text=body.get("reply") or "", references=body.get("references") or [], seconds=round(time.time() - t1, 1))

        # 3. extract + commit what the apps tick by default
        self._busy(f"第 {step} 步 · 后台提炼记忆")
        before = lab.snapshot(self.vault)
        ext = await self.api("POST", "/api/proposals/extract", {"messages": st["messages"][-20:], "session_id": st["session_id"]})
        proposals = ext.get("proposals") or []
        items, chosen = [], []
        for p in proposals:
            dedup = p.get("dedup") or {}
            jev = p.get("jev") or {}
            pick = dedup.get("action") != "skip" and not jev.get("folded")
            if pick:
                chosen.append(p)
            items.append({
                "path": p.get("path"), "action": p.get("action"), "title": p.get("title"), "summary": p.get("summary"),
                "level": p.get("level"), "privacy": p.get("privacy"), "importance": p.get("importance"),
                "evidence": _clip(p.get("evidence") or "", 400), "content": _clip(p.get("content") or "", 6000),
                "diff": _clip(p.get("diff") or "", 6000), "chosen": pick,
                "dedup": {k: dedup.get(k) for k in ("action", "target", "reason")} if dedup else None,
                "jev": {k: jev.get(k) for k in ("change_type", "label", "folded", "reason")} if jev else None,
            })
        self.emit("proposals", step=step, items=items, checkpoint=ext.get("checkpoint"), dedup=ext.get("dedup"), jev=ext.get("jev"))
        if chosen:
            self._busy(f"第 {step} 步 · 写入记忆库")
            commit_items = [{k: p[k] for k in ("action", "path", "title", "content", "privacy")} for p in chosen]
            await self.api("POST", "/api/proposals/commit", {"items": commit_items, "session_id": st["session_id"]})
        after = lab.snapshot(self.vault)
        changes = lab.diff_files(before, after)
        changed_paths = {c["path"] for c in changes if c.get("after")}
        dead = {p: links for p, links in broken_links(after).items() if p in changed_paths}
        self.emit("write", step=step, files=changes)
        self._update_persona_json(files=len(after))

        # 4. judge: every disclosed fact not yet captured, plus captured facts whose file was
        # rewritten this step (did the rewrite keep them?)
        touched = {c["path"] for c in changes if c["status"] != "created"}
        pending = [
            f for f in profile["facts"]
            if f["id"] in st["facts"] and (st["facts"][f["id"]].get("verdict") != "captured" or touched & set(st["facts"][f["id"]].get("where") or []))
        ]
        judge: dict[str, Any] = {"facts": [], "issues": [], "score": None, "comment": "", "suggestion": ""}
        if pending or changes:
            self._busy(f"第 {step} 步 · 评审写入")
            judge = await self.judge_write(step, pending, changes, after, before)
        # Dead links are checked by code, not left to the judge's eye.
        judge["issues"] = [
            {"path": p, "type": "broken_link", "note": "双链指向不存在的文件：" + "、".join(f"[[{t}]]" for t in links)}
            for p, links in dead.items()
        ] + judge["issues"]
        self.emit("judge", step=step, **judge, checked=[f["id"] for f in pending])
        self.emit("step_end", step=step, seconds=round(time.time() - t0, 1), coverage=self.coverage(), t0=t0)

    async def judge_write(
        self, step: int, pending: list[dict[str, Any]], changes: list[dict[str, Any]], after: dict[str, str],
        before: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        st = self.state
        # Files the judge reads: this step's changes, required core-self targets for pending
        # core facts, plus where pending facts were last seen.
        paths: list[str] = [c["path"] for c in changes if c.get("after")]
        for f in pending:
            req_core = CORE_AREA_FILES.get(f["area"])
            if req_core and req_core in after and req_core not in paths:
                paths.append(req_core)
            for p in st["facts"][f["id"]].get("where") or []:
                if p in after and p not in paths:
                    paths.append(p)
        if len(paths) < 4:  # nothing changed: let the judge look at the core files too
            paths += [p for p in after if p.startswith(CORE_PREFIX) and p not in paths]
        paths = paths[:12]
        before = before or {}
        changed = {c["path"] for c in changes if c.get("after")}
        files_txt = "\n\n".join(
            f"=== {p} ===\n{_file_view(after[p], before.get(p), CHANGED_FILE_CHARS if p in changed else MAX_FILE_CHARS)}"
            for p in paths
        )
        change_txt = "\n".join(f"- {c['status']}: {c['path']}" for c in changes) or "（本步没有写入任何文件）"
        convo = "\n".join(f"{'顾问' if m['role'] == 'assistant' else '用户'}：{_clip(m['content'], 600)}" for m in st["messages"][-4:])

        def _fact_line(f: dict[str, Any]) -> str:
            area_lbl = AREAS.get(f["area"], (f["area"],))[0]
            req_core = CORE_AREA_FILES.get(f["area"])
            core_hint = f"（必须落位 {req_core}）" if req_core else ""
            return (
                f"- {f['id']} [{area_lbl}]{core_hint}：{f['text']}\n"
                f"  用户原话（第 {st['facts'][f['id']]['disclosed_step']} 步）：{st['facts'][f['id']].get('said') or '（未记录）'}"
            )

        user = (
            f"当前是第 {step} 步。\n\n【待核对的事实】\n" +
            ("\n".join(_fact_line(f) for f in pending) or "（无）") +
            f"\n\n【本步对话】\n{convo}\n\n【本步写入的文件变化】\n{change_txt}\n\n"
            f"【记忆库全部文件】\n" + "\n".join(f"- {p}" for p in after) +
            f"\n\n【相关文件当前内容】\n{files_txt or '（无）'}"
        )
        data = await self.ask_json("judge", JUDGE_WRITE_SYSTEM, user)
        pending_by_id = {f["id"]: f for f in pending}
        known = set(pending_by_id.keys())
        verdicts = []
        auto_issues: list[dict[str, str]] = []
        for item in data.get("facts") or []:
            if not isinstance(item, dict) or item.get("id") not in known:
                continue
            fid = item["id"]
            fact_meta = pending_by_id[fid]
            v = item.get("verdict") if item.get("verdict") in (*VERDICTS, UNSAID) else "missing"
            where = [p for p in _strs(item.get("where"), 5) if p in after]
            note = str(item.get("note") or "")[:300]
            rec = st["facts"][fid]
            if v == UNSAID and rec.get("verdict") in (None, "missing"):
                # The simulated user didn't really say it: undisclose so a later step says it properly.
                del st["facts"][fid]
                verdicts.append({"id": fid, "verdict": UNSAID, "where": [], "note": note})
                continue
            if v == UNSAID:
                v = rec.get("verdict") or "missing"

            # Deterministic rule 1: values / boundaries / patterns must land in their core-self file.
            req_core = CORE_AREA_FILES.get(fact_meta["area"])
            if req_core and v == "captured" and req_core not in where:
                v = "partial"
                suffix = f"（未落位至核心自我文件 {req_core}）"
                if suffix not in note:
                    note = (note + suffix)[:300]
                auto_issues.append({
                    "path": where[0] if where else req_core,
                    "type": "wrong_place",
                    "note": f"事实 {fid}（{AREAS[fact_meta['area']][0]}）仅写入 {', '.join(where) or '非核心文件'}，未同步落位到 {req_core}",
                })

            # Deterministic rule 2: flag any previously captured fact that regressed after a rewrite.
            prev_verdict = rec.get("verdict")
            regressed = prev_verdict == "captured" and v != "captured"
            if regressed:
                rec["regressions"] = (rec.get("regressions") or []) + [
                    {"step": step, "from": prev_verdict, "to": v}
                ]
                auto_issues.append({
                    "path": (where or rec.get("where") or [""])[0],
                    "type": "regression",
                    "note": f"事实 {fid} 此前已记住（captured），第 {step} 步写入后回退为 {v}",
                })

            rec["history"] = (rec.get("history") or []) + [{"step": step, "verdict": v}]
            rec.update(verdict=v, where=where or rec.get("where") or [], note=note, judged_step=step)
            verdict_entry: dict[str, Any] = {"id": fid, "verdict": v, "where": where, "note": note}
            if regressed:
                verdict_entry["regressed"] = True
            verdicts.append(verdict_entry)
        for f in pending:  # the judge skipped it: still missing
            if f["id"] not in {x["id"] for x in verdicts} and f["id"] in st["facts"]:
                rec = st["facts"][f["id"]]
                rec.update(verdict=rec.get("verdict") or "missing", judged_step=step)
        issues = (
            auto_issues
            + [
                {"path": str(i.get("path") or "")[:200], "type": i.get("type") if i.get("type") in ISSUE_TYPES else "other", "note": str(i.get("note") or "")[:300]}
                for i in (data.get("issues") or []) if isinstance(i, dict)
            ]
        )[:16]
        self._save()
        return {
            "facts": verdicts, "issues": issues, "score": _int(data.get("score"), 0, 10, 5),
            "comment": str(data.get("comment") or "")[:500], "suggestion": str(data.get("suggestion") or "")[:500],
        }

    # ---------- phase 3: recall probes ----------

    async def plan_probes(self, per_style: int) -> None:
        profile = self.profile()
        snap = lab.snapshot(self.vault)
        noncore = {p: t for p, t in snap.items() if not p.startswith(CORE_PREFIX) and not p.startswith("_系统协议/")}
        if not noncore:
            raise RuntimeError("记忆库里还没有核心自我以外的文件，先多走几步建档")
        self._busy("设计召回压测消息")
        facts_txt = "\n".join(
            f"- {f['id']} [{AREAS[f['area']][0]}] {f['text']}  → 记在：{', '.join((self.state['facts'].get(f['id']) or {}).get('where') or []) or '（未记录）'}"
            for f in profile.get("facts") or [] if f["id"] in self.state["facts"]
        )
        files_txt = "\n\n".join(f"=== {p} ===\n{_clip(t, 600)}" for p, t in noncore.items())
        user = (
            f"用户：{profile.get('name')}，{profile.get('summary')}；说话风格：{profile.get('voice')}\n\n"
            f"【用户透露过的事实与记录位置】\n{facts_txt}\n\n【非核心记忆文件（路径与摘要）】\n{files_txt}"
        )
        data = await self.ask_json("plan", PROBE_SYSTEM.replace("{n}", str(per_style)), user, max_tokens=9000)
        probes = []
        counts: dict[str, int] = {}
        base = len(self.state["probes"])
        for p in data.get("probes") or []:
            if not isinstance(p, dict) or p.get("style") not in PROBE_STYLES:
                continue
            turns = [t[:3000] for t in _strs(p.get("turns"), 3)]
            if not turns:
                continue
            if p["style"] != "repeat":
                turns = turns[:1]
            counts[p["style"]] = counts.get(p["style"], 0) + 1
            probes.append({
                "id": f"q{base + len(probes) + 1:02d}", "style": p["style"], "turns": turns,
                "target_fact_ids": [x for x in _strs(p.get("target_fact_ids"), 6) if x in self.state["facts"]],
                "expected_paths": [x for x in _strs(p.get("expected_paths"), 3) if x in noncore],
                "why": str(p.get("why") or "")[:200], "done": False,
            })
        if not probes:
            raise RuntimeError("没有生成可用的压测消息")
        self.state["probes"] += probes
        self.state["phase"] = "probe"
        self._save()
        self.emit("probe_plan", probes=probes)

    async def run_probe_retrying(self, probe: dict[str, Any]) -> None:
        """Run a probe, waiting out upstream overloads instead of abandoning the rest of the run."""
        for attempt in range(len(PROBE_RETRY_DELAYS) + 1):
            try:
                await self.run_probe(probe)
                return
            except Exception as exc:  # noqa: BLE001 - re-raised unless transient
                if attempt == len(PROBE_RETRY_DELAYS) or self.stop_flag or not _transient(exc):
                    raise
                delay = PROBE_RETRY_DELAYS[attempt]
                self.emit("note", text=f"{probe['id']} 遇到上游临时错误，{int(delay)} 秒后重试：{str(exc)[:160]}")
                await asyncio.sleep(delay)

    async def run_probe(self, probe: dict[str, Any]) -> None:
        label = f"压测 {probe['id']}（{PROBE_STYLES[probe['style']]}）"
        snap = lab.snapshot(self.vault)
        messages: list[dict[str, str]] = []
        session_id = None
        turns = []
        for i, text in enumerate(probe["turns"], 1):
            self._busy(f"{label} · 第 {i}/{len(probe['turns'])} 轮")
            messages.append({"role": "user", "content": text})
            body = await self.api("POST", "/api/chat", {"messages": messages, "session_id": session_id, "mode": "chat"}, stage="chat")
            session_id = body.get("session_id")
            messages.append({"role": "assistant", "content": body.get("reply") or ""})
            turns.append({"text": text, "reply": body.get("reply") or "", "references": body.get("references") or []})

        expected = probe["expected_paths"]
        per_turn = []
        retrieved: list[str] = []
        for t in turns:
            got = [r["path"] for r in t["references"] if r.get("source") != "核心自我"]
            per_turn.append({"retrieved": got, "hits": [p for p in expected if p in got],
                             "rank": next((i + 1 for i, p in enumerate(got) if p in expected), None)})
            for p in got:
                if p not in retrieved:
                    retrieved.append(p)
        hits = [p for p in expected if p in retrieved]

        self._busy(f"{label} · 评审召回")
        ref_txt = []
        for p in retrieved[:10]:
            matched_refs = [r for t in turns for r in t["references"] if r["path"] == p]
            reasons = next((r.get("reasons") for r in matched_refs if r.get("reasons")), [])
            excerpts = list(dict.fromkeys(
                str(r.get("excerpt") or "").strip() for r in matched_refs if str(r.get("excerpt") or "").strip()
            ))
            if excerpts:
                # Show the exact excerpt(s) injected into the advisor's prompt across turns.
                body_view = excerpts[0] if len(excerpts) == 1 else "\n\n---\n\n".join(excerpts[:3])
            else:
                body_view = _clip(snap.get(p, ""), CHAT_DOC_CHARS)
            ref_txt.append(f"=== {p} ===（命中原因：{'、'.join(map(str, reasons or [])) or '—'}）\n{body_view}")
        core_txt = "\n\n".join(f"=== {p} ===\n{_clip(t, CHAT_CORE_CHARS)}" for p, t in snap.items() if p.startswith(CORE_PREFIX))
        facts = {f["id"]: f["text"] for f in self.profile().get("facts") or []}
        user = (
            f"【压测风格】{PROBE_STYLES[probe['style']]}（{probe['why']}）\n\n【用户消息】\n" +
            "\n---\n".join(f"第 {i} 轮：{t['text']}" for i, t in enumerate(turns, 1)) +
            "\n\n【出题预期应召回的文件】\n" + ("\n".join(f"- {p}" for p in expected) or "（无，主要考核心自我）") +
            "\n\n【这条消息针对的事实】\n" + ("\n".join(f"- {fid} {facts.get(fid, '')}" for fid in probe["target_fact_ids"]) or "（未指定）") +
            "\n\n【每轮常驻的核心自我文件】（不计入召回）\n" + (core_txt or "（无）") +
            "\n\n【实际召回的非核心文件】\n" + ("\n\n".join(ref_txt) or "（一个也没有召回）") +
            "\n\n【顾问回复】\n" + "\n---\n".join(f"第 {i} 轮：{_clip(t['reply'], 1500)}" for i, t in enumerate(turns, 1))
        )
        data = await self.ask_json("judge", PROBE_JUDGE_SYSTEM, user, max_tokens=3000)
        relevant = [p for p in _strs(data.get("relevant")) if p in retrieved]
        noise = [p for p in _strs(data.get("noise")) if p in retrieved]
        judge = {
            "relevant": relevant, "noise": noise,
            "retrieval_score": _int(data.get("retrieval_score"), 0, 10, 5), "reply_score": _int(data.get("reply_score"), 0, 10, 5),
            "hallucination": bool(data.get("hallucination")), "comment": str(data.get("comment") or "")[:500],
            "suggestion": str(data.get("suggestion") or "")[:500],
        }
        metrics = {
            "expected": len(expected), "retrieved": len(retrieved), "hits": len(hits),
            "recall": round(len(hits) / len(expected), 3) if expected else None,
            "precision": round(len(relevant) / len(retrieved), 3) if retrieved else None,
            "first_rank": per_turn[0]["rank"] if per_turn else None,
            # 1/rank of the first expected file in the first turn: unlike precision it does not
            # drop just because the vault is small and top_k fills up with everything else.
            "rr": (round(1 / per_turn[0]["rank"], 3) if per_turn and per_turn[0]["rank"] else 0.0) if expected else None,
            "stable": len({tuple(sorted(t["hits"])) for t in per_turn}) <= 1 if len(per_turn) > 1 else None,
        }
        probe.update(done=True, session_id=session_id, metrics=metrics, judge=judge, hits=hits, retrieved=retrieved, per_turn=per_turn)
        self._save()
        self.emit("probe", id=probe["id"], style=probe["style"], why=probe["why"], expected=expected, target_fact_ids=probe["target_fact_ids"],
                  turns=turns, per_turn=per_turn, retrieved=retrieved, hits=hits, metrics=metrics, judge=judge)

    # ---------- phase 4: report ----------

    def probe_stats(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for style in PROBE_STYLES:
            done = [p for p in self.state["probes"] if p["style"] == style and p.get("done")]
            rec = [p["metrics"]["recall"] for p in done if p["metrics"].get("recall") is not None]
            pre = [p["metrics"]["precision"] for p in done if p["metrics"].get("precision") is not None]
            rr = [p["metrics"]["rr"] for p in done if p["metrics"].get("rr") is not None]
            out[style] = {
                "label": PROBE_STYLES[style], "done": len(done),
                "recall": round(sum(rec) / len(rec), 3) if rec else None,
                "precision": round(sum(pre) / len(pre), 3) if pre else None,
                "mrr": round(sum(rr) / len(rr), 3) if rr else None,
                "retrieval_score": round(sum(p["judge"]["retrieval_score"] for p in done) / len(done), 1) if done else None,
                "reply_score": round(sum(p["judge"]["reply_score"] for p in done) / len(done), 1) if done else None,
                "hallucinations": sum(1 for p in done if p["judge"].get("hallucination")),
            }
        return out

    def vault_health(self) -> dict[str, Any]:
        """Zero-LLM structural audit of the current sandbox vault."""
        snap = lab.snapshot(self.vault)
        user_files = {p: t for p, t in snap.items() if not p.startswith("_系统协议/")}
        dead = broken_links(snap)
        missing_fm = sorted(p for p, t in user_files.items() if not t.lstrip().startswith("---\n"))
        max_doc = max(user_files.items(), key=lambda kv: len(kv[1]), default=("", ""))
        meta_hits = sum(len(_META_COMMENTARY_RE.findall(t)) for t in user_files.values())
        return {
            "files": len(user_files),
            "broken_links": dead,
            "broken_link_count": sum(len(v) for v in dead.values()),
            "missing_frontmatter": missing_fm,
            "max_doc_path": max_doc[0],
            "max_doc_chars": len(max_doc[1]),
            "meta_commentary_hits": meta_hits,
        }

    async def make_report(self) -> None:
        self._busy("汇总评审，生成总评与建议")
        events = [json.loads(line) for line in (self.dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()] \
            if (self.dir / "events.jsonl").exists() else []
        facts = {f["id"]: f for f in self.profile().get("facts") or []}
        steps = [e for e in events if e["type"] == "judge"]
        step_txt = "\n".join(
            f"- 第 {e['step']} 步：写入评分 {e.get('score')}/10；{e.get('comment', '')}"
            + (f"；问题：{'；'.join(i['type'] + ' ' + i['path'] + ' ' + i['note'] for i in e.get('issues') or [])}" if e.get("issues") else "")
            + (f"；建议：{e['suggestion']}" if e.get("suggestion") else "")
            for e in steps
        )
        fact_txt = "\n".join(
            f"- {fid} [{AREAS[facts[fid]['area']][0]}] {facts[fid]['text']} → {st.get('verdict') or '未评审'}"
            f"（第 {st.get('disclosed_step')} 步说，{', '.join(st.get('where') or []) or '无文件'}）{st.get('note', '')}"
            for fid, st in self.state["facts"].items() if fid in facts
        )
        probe_txt = "\n".join(
            f"- {p['id']} {PROBE_STYLES[p['style']]}：召回率 {p['metrics'].get('recall')}、精确率 {p['metrics'].get('precision')}、"
            f"首个命中排名 {p['metrics'].get('first_rank')}、多轮稳定 {p['metrics'].get('stable')}；评审 检索 {p['judge']['retrieval_score']}/10 回复 {p['judge']['reply_score']}/10"
            f"{'，回复有编造' if p['judge'].get('hallucination') else ''}；{p['judge'].get('comment', '')}；建议：{p['judge'].get('suggestion', '')}"
            for p in self.state["probes"] if p.get("done")
        )
        health = self.vault_health()
        regression_lines = [
            f"- {fid} [{AREAS[facts[fid]['area']][0]}]："
            + "；".join(f"第 {r['step']} 步 {r['from']} → {r['to']}" for r in (st.get("regressions") or []))
            for fid, st in self.state["facts"].items()
            if fid in facts and st.get("regressions")
        ]
        user = (
            f"【写入覆盖】{json.dumps(self.coverage(), ensure_ascii=False)}\n\n"
            f"【记忆库结构健康体检】{json.dumps(health, ensure_ascii=False)}\n\n"
            f"【记忆回退记录（此前已记住后又丢失/降级）】\n" + ("\n".join(regression_lines) or "（无）") + "\n\n"
            f"【逐条事实】\n{fact_txt or '（无）'}\n\n"
            f"【每步写入评审】\n{step_txt or '（无）'}\n\n【召回按风格汇总】{json.dumps(self.probe_stats(), ensure_ascii=False)}\n\n"
            f"【每条压测】\n{probe_txt or '（还没跑压测）'}"
        )
        data = await self.ask_json("report", REPORT_SYSTEM, user, max_tokens=6000)
        recs = []
        for r in data.get("recommendations") or []:
            if isinstance(r, dict) and str(r.get("advice") or "").strip():
                recs.append({"priority": r.get("priority") if r.get("priority") in ("high", "medium", "low") else "medium",
                             "area": str(r.get("area") or "其他")[:12], "advice": str(r["advice"])[:600], "evidence": str(r.get("evidence") or "")[:300]})
        report = {
            "overall": _int(data.get("overall"), 0, 100, 50), "verdict": str(data.get("verdict") or "")[:300],
            "write": {"score": _int((data.get("write") or {}).get("score"), 0, 100, 50), "summary": str((data.get("write") or {}).get("summary") or "")[:600]},
            "recall": {"score": _int((data.get("recall") or {}).get("score"), 0, 100, 50), "summary": str((data.get("recall") or {}).get("summary") or "")[:600]},
            "strengths": _strs(data.get("strengths"), 8), "weaknesses": _strs(data.get("weaknesses"), 8), "recommendations": recs[:12],
            "coverage": self.coverage(), "probe_stats": self.probe_stats(), "vault_health": health, "generated_at": _now(),
        }
        self.state["report"] = report
        self.state["phase"] = "done"
        self._save()
        self.emit("report", **report)


class JourneyAction(BaseModel):
    action: str = Field(pattern="^(profile|step|plan|probe|report)$")
    count: int = Field(default=1, ge=1, le=40)
    per_style: int = Field(default=2, ge=1, le=4)
    auto_run: bool = False
    message: str = Field(default="", max_length=4000)
    brief: str = Field(default="", max_length=500)


def make_router(journey: Journey, auth: Any) -> APIRouter:
    router = APIRouter(prefix="/lab/journey", dependencies=[Depends(auth)])

    @router.get("/busy")
    async def busy() -> dict[str, Any]:
        return {"busy": journey.busy(), "label": (journey.state.get("busy") or {}).get("label")}

    @router.post("/action")
    async def action(req: JourneyAction) -> dict[str, Any]:
        st = journey.state
        has_profile = bool(journey.profile().get("facts"))
        if req.action == "profile" and has_profile:
            raise HTTPException(status_code=409, detail="已经有人物档案了")
        if req.action != "profile" and not has_profile:
            raise HTTPException(status_code=409, detail="还没有人物档案")
        if req.action == "probe" and not any(not p.get("done") for p in st["probes"]):
            raise HTTPException(status_code=409, detail="没有待跑的压测消息，先生成一组")
        journey.start(req.action, req.model_dump())
        return {"ok": True}

    @router.post("/stop")
    async def stop() -> dict[str, Any]:
        journey.stop_flag = True
        return {"ok": True, "busy": journey.busy()}

    return router
