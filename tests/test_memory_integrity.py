"""Link and date integrity of memory writes, plus the journey judge fixes that go with them."""

from __future__ import annotations

import asyncio
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.event_dates as event_dates
import app.main as main_mod
from app.db import append_message, create_session
from app.event_dates import check_event_date, check_event_dates, date_mentions
from app.main import app
from app.memory_links import LinkIndex, broken_links, check_proposal_links, link_target, repair_links
from app.memory_store import MemoryStore

from tests.test_app import temp_env  # noqa: F401  (pytest fixture re-export)
from tests.test_proposal_dedup import FakeLlm

LAB_DIR = Path(__file__).resolve().parents[1] / "evals" / "persona-lab"
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

TODAY = date(2026, 12, 2)
# What the simulated user said in the 周砚秋 run: the second date has no year of its own.
SAID = "想到的是2024年11月12号，我临时接手一场三天的清仓……11月26号她在苏州办公室的小会议室说，可以让我牵头明年春促。"
CALENDAR = "02-经历与感受/2026/2026-11-29-在苏州对日历.md"


class _Today(date):
    @classmethod
    def today(cls) -> date:  # type: ignore[override]
        return cls(TODAY.year, TODAY.month, TODAY.day)


# ---------- links ----------


def test_link_target_strips_alias_heading_and_extension():
    assert link_target(" 03-重要关系/陈屿|陈屿 ") == "03-重要关系/陈屿"
    assert link_target("00-核心自我/values#什么才算升职") == "00-核心自我/values"
    assert link_target("00-核心自我/values.md") == "00-核心自我/values"


def test_parsed_wikilinks_resolve_with_aliases(tmp_path: Path):
    rel = "04-决策实验室/进行中/x.md"
    (tmp_path / rel).parent.mkdir(parents=True)
    (tmp_path / rel).write_text("---\ntitle: x\n---\n\n见 [[03-重要关系/陈屿|陈屿]]、[[00-核心自我/values#升职]]、[[03-重要关系/陈屿]]", encoding="utf-8")
    assert MemoryStore(tmp_path).read_doc(rel).wikilinks == ["03-重要关系/陈屿", "00-核心自我/values"]


def test_repair_renamed_event_link_keeps_alias():
    index = LinkIndex(["03-重要关系/陈屿.md", CALENDAR, "02-经历与感受/2026/2026-08-19-陪爸爸第一次术后复诊.md"])
    text = "- [[02-经历与感受/2026/2026-11-29-划掉两个周末后又看车票|那次对日历]]\n- [[03-重要关系/陈屿]]\n- [[03-重要关系/许蔓]]"
    out, fixed, broken = repair_links(text, index)
    assert "[[02-经历与感受/2026/2026-11-29-在苏州对日历|那次对日历]]" in out
    assert "[[03-重要关系/陈屿]]" in out
    assert fixed == [{"from": "02-经历与感受/2026/2026-11-29-划掉两个周末后又看车票", "to": CALENDAR[:-3]}]
    assert broken == ["03-重要关系/许蔓"]


def test_same_day_ambiguity_is_not_guessed():
    index = LinkIndex(["02-经历与感受/2026/2026-11-29-a.md", "02-经历与感受/2026/2026-11-29-b.md"])
    out, fixed, broken = repair_links("[[02-经历与感受/2026/2026-11-29-c]]", index)
    assert out == "[[02-经历与感受/2026/2026-11-29-c]]" and not fixed and broken == ["02-经历与感受/2026/2026-11-29-c"]


def test_batch_links_follow_dedup_redirects():
    proposals: list[dict[str, Any]] = [
        {"path": CALENDAR, "action": "update", "exists": True, "content": "---\ntitle: 对日历\n---\n正文",
         "dedup": {"action": "merge", "original_path": "02-经历与感受/2026/2026-12-02-划掉周末.md", "target_path": CALENDAR}},
        {"path": "03-重要关系/陈屿.md", "action": "create", "exists": False,
         "content": "关联：[[02-经历与感受/2026/2026-12-02-划掉周末]]、[[04-决策实验室/进行中/2026-12-02-offer]]"},
        {"path": "04-决策实验室/进行中/2026-12-02-offer.md", "action": "create", "exists": False, "content": "[[03-重要关系/陈屿]]"},
    ]
    totals = check_proposal_links(proposals, [CALENDAR], diff=lambda *a: "DIFF")
    assert totals == {"fixed": 1, "broken": 0}
    assert proposals[1]["content"] == f"关联：[[{CALENDAR[:-3]}]]、[[04-决策实验室/进行中/2026-12-02-offer]]"
    assert proposals[1]["links"]["fixed"][0]["to"] == CALENDAR[:-3]
    assert "links" not in proposals[2]


def test_commit_repairs_links_and_reports_dead_ones(temp_env):  # noqa: F811
    vault: Path = temp_env["vault"]
    (vault / CALENDAR).write_text("---\ntitle: 对日历\n---\n\n正文\n", encoding="utf-8")
    client = TestClient(app)
    body = {"items": [{
        "path": "03-重要关系/陈屿.md", "action": "create", "title": "陈屿", "privacy": "private",
        "content": "---\ntitle: 陈屿\nprivacy: private\n---\n\n- [[02-经历与感受/2026/2026-11-29-划掉两个周末后又看车票]]\n- [[03-重要关系/杜衡]]\n",
    }]}
    res = client.post("/api/proposals/commit", json=body).json()
    text = (vault / "03-重要关系/陈屿.md").read_text(encoding="utf-8")
    assert f"[[{CALENDAR[:-3]}]]" in text and "划掉两个周末" not in text
    assert res["links"]["fixed"][0]["path"] == "03-重要关系/陈屿.md"
    assert res["links"]["broken"] == {"03-重要关系/陈屿.md": ["03-重要关系/杜衡"]}


def test_broken_links_snapshot():
    files = {"a.md": "[[b]] [[c|别名]]", "b.md": "[[a]]"}
    assert broken_links(files) == {"a.md": ["c"]}


# ---------- dates ----------


def test_date_mentions_keep_only_the_year_actually_said():
    got = [(m["year"], m["month"], m["day"]) for m in date_mentions(SAID, TODAY)]
    assert got == [(2024, 11, 12), (None, 11, 26)]
    assert [m["year"] for m in date_mentions("去年11月26号、2025-03-04", TODAY)] == [2025, 2025]


def test_carried_over_year_is_flagged_with_anchored_suggestion():
    w = check_event_date("02-经历与感受/2024/2024-11-26-与许蔓谈牵头春促.md", [SAID], TODAY)
    assert w and w["suggested"] == "2026-11-26" and w["said"] == "11月26号"
    # The date that did carry its year is fine, and so is the correctly anchored one.
    assert check_event_date("02-经历与感受/2024/2024-11-12-临时接手三天清仓.md", [SAID], TODAY) is None
    assert check_event_date("02-经历与感受/2026/2026-11-26-与许蔓谈牵头春促.md", [SAID], TODAY) is None


def test_stated_and_relative_years_win():
    assert check_event_date("02-经历与感受/2025/2025-11-26-x.md", ["去年11月26号我们吵了一架"], TODAY) is None
    w = check_event_date("02-经历与感受/2026/2026-03-04-x.md", ["2025年3月4日那天"], TODAY)
    assert w and w["suggested"] == "2025-03-04"
    # No month/day in the words ("上周"): nothing to check against.
    assert check_event_date("02-经历与感受/2024/2024-11-26-x.md", ["上周她找我谈了"], TODAY) is None
    # Not an event file.
    assert check_event_date("03-重要关系/许蔓.md", [SAID], TODAY) is None


def test_check_event_dates_marks_frontmatter_and_summary():
    p = {
        "path": "02-经历与感受/2024/2024-11-26-与许蔓谈牵头春促.md", "summary": "许蔓提议牵头春促", "source_message_ids": [7],
        "content": "---\ntitle: 与许蔓谈牵头春促\nevent_time: \"2024-11-26\"\nprivacy: private\n---\n\n正文\n",
    }
    msgs = [{"id": 6, "role": "assistant", "content": "2024年11月26日那次谈话"}, {"id": 7, "role": "user", "content": SAID}]
    assert check_event_dates([p], msgs, today=TODAY) == 1
    assert p["date_check"]["suggested"] == "2026-11-26"
    assert p["summary"].startswith("⚠️ 日期待确认") and p["summary"].endswith("许蔓提议牵头春促")
    assert 'event_time: "2024-11-26"\nevent_time_confidence: inferred\n' in p["content"]
    # Idempotent on the frontmatter.
    check_event_dates([p], msgs, today=TODAY)
    assert p["content"].count("event_time_confidence") == 1


def test_extract_endpoint_flags_guessed_year(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    monkeypatch.setattr(event_dates, "date", _Today)
    sid = create_session()["id"]
    uid = append_message(sid, "user", SAID)["id"]
    append_message(sid, "assistant", "排期到底谁拍板？")
    proposal = {
        "action": "create", "path": "02-经历与感受/2024/2024-11-26-与许蔓谈牵头春促.md", "title": "与许蔓谈牵头春促",
        "summary": "提议牵头春促", "source_message_ids": [uid],
        "content": "---\ntitle: 与许蔓谈牵头春促\nevent_time: 2024-11-26\n---\n\n见 [[03-重要关系/许蔓]]\n",
    }
    monkeypatch.setattr(main_mod, "call_llm", FakeLlm({"proposals": [proposal]}))
    res = TestClient(app).post("/api/proposals/extract", json={
        "messages": [{"role": "user", "content": "x"}], "session_id": sid, "dedup": False, "jev_gate": False,
    }).json()
    p = res["proposals"][0]
    assert p["date_check"]["suggested"] == "2026-11-26"
    assert "event_time_confidence: inferred" in p["content"]
    assert p["links"]["broken"] == ["03-重要关系/许蔓"] and res["links"] == {"fixed": 0, "broken": 1}


def test_extraction_prompt_anchors_dates(temp_env):  # noqa: F811
    from app.prompts import build_extraction_prompts

    system, _ = build_extraction_prompts(MemoryStore(temp_env["vault"]), [{"id": 1, "role": "user", "content": "hi"}], [])
    assert "不要沿用别的日期的年份" in system and "event_time_confidence: inferred" in system


# ---------- journey judge ----------


def test_file_view_shows_changed_sections_and_outlines_the_rest():
    import journey

    head = "---\ntitle: offer\n---\n\n"
    old = head + "## 已知条件\n" + "旧" * 3000 + "\n\n## 当前状态\n未定\n"
    new = old + "## 陪诊\n每月预留半天\n"
    view = journey._file_view(new, old, 1000)
    assert "## 陪诊\n每月预留半天" in view
    assert "## 已知条件\n…（本节未展示" in view and "## 当前状态\n未定" in view
    assert journey._file_view("短文件", None, 1000) == "短文件"


def test_probe_retry_waits_out_overload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import journey

    pdir = tmp_path / "p"
    (pdir / "journey").mkdir(parents=True)
    (pdir / "sandbox" / "vault").mkdir(parents=True)
    j = journey.Journey(pdir, None, "tok", SimpleNamespace(stage=None), SimpleNamespace(model="m"))
    calls: list[str] = []

    async def flaky(probe: dict[str, Any]) -> None:
        calls.append(probe["id"])
        if len(calls) == 1:
            raise RuntimeError("/api/chat 返回 HTTP 502：Our servers are currently overloaded.")

    async def no_sleep(_s: float) -> None:
        return None

    monkeypatch.setattr(j, "run_probe", flaky)
    monkeypatch.setattr(journey.asyncio, "sleep", no_sleep)
    asyncio.run(j.run_probe_retrying({"id": "q08"}))
    assert calls == ["q08", "q08"]

    async def broken(probe: dict[str, Any]) -> None:
        raise RuntimeError("judge 模型没有返回合法 JSON")

    monkeypatch.setattr(j, "run_probe", broken)
    with pytest.raises(RuntimeError, match="合法 JSON"):
        asyncio.run(j.run_probe_retrying({"id": "q09"}))
