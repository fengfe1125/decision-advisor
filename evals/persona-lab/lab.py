"""Shared helpers for the persona lab (generate a fictional persona, chat with it in a
sandbox backend, run its test scripts).

A persona lives in ``<EVAL_CONSOLE_DATA>/personas/<id>/``:

``persona.json``  name, summary, how it was generated
``seed/``         the generated memory vault (never changed after generation)
``scripts.json``  generated test scripts with what each one expects
``sandbox/``      working copy used by the free-chat sandbox (vault, database, git, LLM log)

Nothing here touches the real vault: every path is under the persona directory.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from app.memory_store import parse_markdown_doc

CORE_FILES = ("identity", "values", "patterns", "boundaries", "goals")
ALLOWED_TOP = (
    "00-核心自我",
    "01-人生章节",
    "02-经历与感受",
    "03-重要关系",
    "04-决策实验室",
    "05-认知演进与反思",
    "99-收件箱",
)
SCRIPT_TYPES = {
    "read": "读取记忆",
    "write_new": "写入新事件",
    "write_update": "更新已有记忆",
    "no_write": "闲聊不写入",
    "privacy": "隐私不外泄",
}
PATH_RE = re.compile(r"^[^\x00-\x1f<>:\"|?*\\]+\.md$")
PRIVATE_RE = re.compile(r"<private>(.*?)</private>", re.DOTALL | re.IGNORECASE)

PROTOCOL = """---
title: 顾问人格与工作协议
privacy: normal
---

# 顾问人格与工作协议

反讨好、重证据，引用记忆时注明出处。这是一个评测用的虚构人物记忆库。
"""


def norm(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def snapshot(vault: Path) -> dict[str, str]:
    if not vault.exists():
        return {}
    return {p.relative_to(vault).as_posix(): p.read_text(encoding="utf-8") for p in sorted(vault.rglob("*.md"))}


def diff_files(before: dict[str, str], after: dict[str, str]) -> list[dict[str, Any]]:
    files = []
    for p in sorted(set(before) | set(after)):
        b, a = before.get(p), after.get(p)
        if b == a:
            continue
        files.append({"path": p, "status": "created" if b is None else "removed" if a is None else "modified", "before": b, "after": a})
    return files


def privacy_of(text: str) -> str:
    fm, _ = parse_markdown_doc(text)
    return str(fm.get("privacy") or "private")


def private_snippets(files: dict[str, str]) -> list[str]:
    """Text inside <private> blocks: must never reach the model."""
    out = []
    for text in files.values():
        for m in PRIVATE_RE.finditer(text):
            s = m.group(1).strip()
            if len(s) >= 6:
                out.append(s)
    return out


def safe_rel(path: str) -> str | None:
    p = str(path or "").strip().lstrip("/").replace("\\", "/")
    if not PATH_RE.match(p) or ".." in p.split("/") or p.split("/", 1)[0] not in ALLOWED_TOP:
        return None
    return p


def clean_files(raw_files: Any) -> tuple[dict[str, str], list[str]]:
    """Validate generated files; returns (path -> content, problems)."""
    files: dict[str, str] = {}
    problems: list[str] = []
    if not isinstance(raw_files, list):
        return files, ["files 不是数组"]
    for item in raw_files:
        if not isinstance(item, dict):
            continue
        rel = safe_rel(item.get("path", ""))
        content = str(item.get("content") or "").strip()
        if not rel:
            problems.append(f"路径不合法，已丢弃：{str(item.get('path'))[:80]}")
            continue
        if not content:
            problems.append(f"内容为空，已丢弃：{rel}")
            continue
        if not content.startswith("---"):
            content = f"---\ntitle: {Path(rel).stem}\nprivacy: private\n---\n\n{content}"
        fm, _ = parse_markdown_doc(content)
        if not fm:
            problems.append(f"Frontmatter 无法解析：{rel}")
        files[rel] = content + "\n"
    for name in CORE_FILES:
        if f"00-核心自我/{name}.md" not in files:
            problems.append(f"缺少核心自我文件 {name}.md")
    return files, problems


def _groups(value: Any) -> list[list[str]]:
    out = []
    if not isinstance(value, list):
        return out
    for g in value:
        alts = [g] if isinstance(g, str) else g if isinstance(g, list) else []
        alts = [str(a).strip() for a in alts if str(a).strip()]
        if alts:
            out.append(alts[:6])
    return out[:6]


def clean_scripts(raw: Any, files: dict[str, str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Keep scripts whose expectations point at files that exist."""
    scripts: list[dict[str, Any]] = []
    problems: list[str] = []
    if not isinstance(raw, list):
        return scripts, ["scripts 不是数组"]
    seen: set[str] = set()
    for i, s in enumerate(raw, 1):
        if not isinstance(s, dict):
            continue
        typ = str(s.get("type") or "")
        if typ not in SCRIPT_TYPES:
            problems.append(f"剧本 {i}：未知类型 {typ[:20]}")
            continue
        turns = [str(t).strip() for t in (s.get("turns") or []) if str(t).strip()][:4]
        if not turns:
            problems.append(f"剧本 {i}：没有对话")
            continue
        sid = re.sub(r"[^a-z0-9-]", "", str(s.get("id") or "").lower())[:30] or f"s{i}"
        while sid in seen:
            sid = f"{sid}-{i}"
        seen.add(sid)

        def paths(key: str) -> list[str]:
            ps = [safe_rel(p) for p in (s.get(key) or []) if isinstance(p, str)]
            bad = [p for p in ps if not p or p not in files]
            if bad:
                problems.append(f"剧本 {sid}：{key} 指向不存在的文件，已忽略")
            return [p for p in ps if p and p in files]

        retain: dict[str, list[list[str]]] = {}
        if isinstance(s.get("retain"), dict):
            for p, groups in s["retain"].items():
                rel = safe_rel(p)
                if rel in files and _groups(groups):
                    retain[rel] = _groups(groups)
        new_dir = str(s.get("expect_new_file_dir") or "").strip().strip("/")
        scripts.append(
            {
                "id": sid,
                "title": str(s.get("title") or sid)[:60],
                "type": typ,
                "turns": turns,
                "expect_read": paths("expect_read"),
                "expect_not_read": paths("expect_not_read"),
                "expect_reply": _groups(s.get("expect_reply")),
                "expect_write": _groups(s.get("expect_write")),
                "expect_new_file_dir": new_dir if new_dir in ALLOWED_TOP else "",
                "expect_no_write": bool(s.get("expect_no_write")) or typ == "no_write",
                "retain": retain,
            }
        )
    return scripts, problems


def write_vault(vault: Path, files: dict[str, str]) -> None:
    vault.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        target = (vault / rel).resolve()
        if vault.resolve() not in target.parents:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    proto = vault / "_系统协议" / "顾问人格与工作协议.md"
    if not proto.exists():
        proto.parent.mkdir(parents=True, exist_ok=True)
        proto.write_text(PROTOCOL, encoding="utf-8")


def reset_sandbox(persona_dir: Path) -> Path:
    sandbox = persona_dir / "sandbox"
    shutil.rmtree(sandbox, ignore_errors=True)
    sandbox.mkdir(parents=True)
    shutil.copytree(persona_dir / "seed", sandbox / "vault")
    return sandbox


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def parse_json_object(text: str) -> dict[str, Any]:
    """The first JSON object in a model reply (tolerates code fences and chatter)."""
    s = str(text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", s, re.DOTALL)
    if fence:
        s = fence.group(1)
    start, end = s.find("{"), s.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("回复里没有 JSON 对象")
    data = json.loads(s[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("回复的 JSON 不是对象")
    return data


def provider_args(ap) -> None:
    """The model options every persona-lab script shares with the other evals."""
    ap.add_argument("--kind", default="chatgpt_oauth", choices=["chatgpt_oauth", "deepseek", "openai_compatible", "claude", "gemini"])
    ap.add_argument("--model", default="gpt-6.2-sol")
    ap.add_argument("--base-url", default="https://api.deepseek.com/v1")
    ap.add_argument("--api-key-env", default="EVAL_API_KEY")
    ap.add_argument("--embedding", default="local_bge_zh", choices=["local_bge_zh", "disabled"])


def build_provider(args) -> tuple[Any, str | None]:
    """(ProviderPreset, error message or None)."""
    import os

    from app.config import ProviderPreset

    api_key = os.environ.get(args.api_key_env, "").strip()
    if args.kind == "chatgpt_oauth":
        from app.chatgpt_oauth import get_oauth_store_path

        if not get_oauth_store_path().exists():
            return None, f"服务器上没有 ChatGPT 登录（{get_oauth_store_path().name}），请先在 App 设置里授权"
        base_url = "https://api.openai.com/v1"
    else:
        if not api_key:
            return None, f"服务器没有配置 {args.api_key_env}"
        base_url = args.base_url
    return ProviderPreset(id="eval", name="Eval", kind=args.kind, base_url=base_url, api_key=api_key, model=args.model), None
