"""Wikilink checks for memory writes.

A ``[[target]]`` in a memory file may point at a file that never got written under that
name: the extraction proposed one path, dedup redirected the proposal into an existing
file, or a later rewrite renamed the event. This module resolves links against the vault
(plus the files a batch is about to write), repairs the ones that point at a redirected or
renamed file, and reports the rest instead of silently leaving dead edges in the graph.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any

LINK_RE = re.compile(r"\[\[([^\[\]]+?)\]\]")
_DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})-")


def link_target(raw: str) -> str:
    """``path|alias`` / ``path#heading`` / ``path.md`` → ``path``."""
    target = raw.split("|", 1)[0].split("#", 1)[0].strip()
    return target[:-3] if target.endswith(".md") else target


def _split_link(raw: str) -> tuple[str, str]:
    """Return (target, suffix) where suffix keeps ``#heading`` and ``|alias`` verbatim."""
    target = link_target(raw)
    stripped = raw.strip()
    cut = min((i for i in (stripped.find("|"), stripped.find("#")) if i >= 0), default=len(stripped))
    return target, stripped[cut:]


class LinkIndex:
    """Resolves link targets the same way the search graph does: full path, then file name."""

    def __init__(self, paths: Iterable[str]) -> None:
        self.paths = sorted({p for p in paths if p.endswith(".md")})
        self._by_path = {p[:-3]: p for p in self.paths}
        by_name: dict[str, list[str]] = {}
        for p in self.paths:
            by_name.setdefault(p[:-3].rsplit("/", 1)[-1], []).append(p)
        self._by_name = by_name

    def resolve(self, raw: str) -> str | None:
        target = link_target(raw)
        if not target:
            return None
        if target in self._by_path:
            return self._by_path[target]
        named = self._by_name.get(target.rsplit("/", 1)[-1]) or []
        return named[0] if named else None

    def guess(self, raw: str) -> str | None:
        """A broken dated link → the only file with the same date in the same folder."""
        target = link_target(raw)
        folder, _, name = target.rpartition("/")
        m = _DATE_PREFIX.match(name)
        if not m:
            return None
        same_day = [
            p for p in self.paths
            if p[:-3].rsplit("/", 1)[-1].startswith(m.group(1) + "-")
            and (not folder or p.rsplit("/", 1)[0] == folder)
        ]
        return same_day[0] if len(same_day) == 1 else None


def repair_links(
    content: str,
    index: LinkIndex,
    redirects: dict[str, str] | None = None,
) -> tuple[str, list[dict[str, str]], list[str]]:
    """Rewrite links to redirected/renamed files; return (content, fixed, broken)."""
    redirects = {link_target(k): v for k, v in (redirects or {}).items()}
    fixed: list[dict[str, str]] = []
    broken: list[str] = []

    def sub(m: re.Match[str]) -> str:
        raw = m.group(1)
        target, suffix = _split_link(raw)
        new_path = redirects.get(target)
        if not new_path and index.resolve(raw):
            return m.group(0)
        new_path = new_path or index.guess(raw)
        if not new_path:
            if target and target not in broken:
                broken.append(target)
            return m.group(0)
        new_target = new_path[:-3] if new_path.endswith(".md") else new_path
        if new_target == target:
            return m.group(0)
        fixed.append({"from": target, "to": new_target})
        return f"[[{new_target}{suffix}]]"

    return LINK_RE.sub(sub, content), fixed, broken


def check_proposal_links(
    proposals: list[dict[str, Any]],
    existing_paths: Iterable[str],
    diff: Callable[[str, str, str], str] | None = None,
) -> dict[str, int]:
    """Repair links inside a batch of proposals before the user reviews them.

    Links may point at existing files or at files this batch creates. A proposal that dedup
    redirected (or marked as a duplicate of an existing file) leaves links to its original
    path; those are rewritten to where the content actually goes. Each proposal gets a
    ``links`` entry when something was fixed or is still broken.
    """
    redirects: dict[str, str] = {}
    batch_paths: list[str] = []
    for p in proposals:
        info = p.get("dedup") or {}
        original, target = str(info.get("original_path") or ""), str(info.get("target_path") or "")
        if original and target and original != target:
            redirects[original] = target
        if info.get("action") != "skip":
            batch_paths.append(str(p.get("path") or ""))
    index = LinkIndex([*existing_paths, *batch_paths])
    totals = {"fixed": 0, "broken": 0}
    for p in proposals:
        content = str(p.get("content") or "")
        new_content, fixed, broken = repair_links(content, index, redirects)
        if new_content != content:
            p["content"] = new_content
            if diff and p.get("exists"):
                p["diff"] = diff(str(p["path"]), new_content, str(p.get("action") or "update"))
        if fixed or broken:
            p["links"] = {"fixed": fixed, "broken": broken}
        totals["fixed"] += len(fixed)
        totals["broken"] += len(broken)
    return totals


def broken_links(files: dict[str, str]) -> dict[str, list[str]]:
    """Every unresolvable link in a ``{path: text}`` snapshot, by source file."""
    index = LinkIndex(files)
    out: dict[str, list[str]] = {}
    for path, text in files.items():
        missing = [link_target(raw) for raw in LINK_RE.findall(text) if not index.resolve(raw)]
        missing = list(dict.fromkeys(t for t in missing if t))
        if missing:
            out[path] = missing
    return out
