from __future__ import annotations

import difflib
import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from .memory_links import link_target

PRIVATE_BLOCK_RE = re.compile(r"<private>.*?</private>", re.DOTALL | re.IGNORECASE)
WIKILINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)
# Trailing annotations only: `周建民（爸爸）`, `周建民｜爸爸`, `周建民 / 爸爸`, `周建民 - 爸爸`. `·` and a bare
# hyphen are part of names (`安娜·卡列尼娜`, `Jean-Paul`), so they are not separators.
_PERSON_ANNOTATION_RE = re.compile(r"(?:[（(]([^）)]*)[）)]|\s*[|｜/／—]\s*(.*)|\s+-\s+(.*))$")

# Common Chinese relationship/role prefixes attached directly in front of a person's name
# (e.g. `妈妈沈秋梅` -> role `妈妈` + canonical `沈秋梅`, `前同事罗嘉` -> `前同事` + `罗嘉`).
# Ordered longest-first so compound prefixes match before shorter ones.
_RELATION_PREFIXES: tuple[str, ...] = (
    "直属主管",
    "直属领导",
    "前同事",
    "男朋友",
    "女朋友",
    "咨询师",
    "合伙人",
    "妈妈",
    "母亲",
    "老妈",
    "我妈",
    "爸爸",
    "父亲",
    "老爸",
    "我爸",
    "爷爷",
    "奶奶",
    "外公",
    "外婆",
    "姥姥",
    "姥爷",
    "哥哥",
    "姐姐",
    "弟弟",
    "妹妹",
    "伴侣",
    "老公",
    "老婆",
    "男友",
    "女友",
    "爱人",
    "妻子",
    "丈夫",
    "对象",
    "好友",
    "闺蜜",
    "发小",
    "朋友",
    "同事",
    "主管",
    "领导",
    "上司",
    "老板",
    "导师",
    "老师",
    "师父",
    "医生",
    "室友",
    "房东",
    "客户",
)

_CJK_NAME_RE = re.compile(r"^[\u4e00-\u9fff]{2,4}$")

_KINSHIP_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("妈妈", "母亲", "老妈", "我妈"),
    ("爸爸", "父亲", "老爸", "我爸"),
    ("伴侣", "对象", "爱人"),
    ("老公", "丈夫"),
    ("老婆", "妻子"),
    ("男友", "男朋友"),
    ("女友", "女朋友"),
    ("爷爷", "祖父"),
    ("奶奶", "祖母"),
    ("外公", "姥爷"),
    ("外婆", "姥姥"),
)

_KINSHIP_SYNONYM_MAP: dict[str, tuple[str, ...]] = {
    alias: group for group in _KINSHIP_SYNONYM_GROUPS for alias in group
}

# Only high-specificity roles (family/partner) are safe to resolve from a bare title like `妈妈` -> `沈秋梅`
# when unique in the vault; generic roles like `同事`/`朋友` are kept literal unless explicitly paired.
_UNIQUE_RESOLVABLE_ROLES: frozenset[str] = frozenset(_KINSHIP_SYNONYM_MAP.keys()) | frozenset(
    {"哥哥", "姐姐", "弟弟", "妹妹", "直属主管", "直属领导"}
)

_SELF_PRONOUNS: frozenset[str] = frozenset({"我", "本人", "自己", "用户", "我本人"})

_NON_SELF_NAME_WORDS: frozenset[str] = frozenset(
    {
        "自己", "本人", "用户", "目前", "现在", "平时", "主要", "负责", "一个", "本地",
        "自由", "上班", "全职", "兼职", "售后", "运营", "交付", "跟单", "员工", "女生",
        "男生", "男人", "女人", "孩子", "学生", "老师", "医生", "主管", "经理", "总监",
        "程序", "设计", "产品", "妈妈", "爸爸", "母亲", "父亲", "伴侣", "对象", "朋友",
        "同事", "领导", "老板", "就行", "就好", "即可", "可以", "比较", "自在", "名字",
    }
)

_SELF_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:叫我|称呼我(?:为)?)[「「“\"'\s]*([\u4e00-\u9fff]{2,3})(?=(?:就好|就行|即可|就可以|都可以|也行|吧|了|[」”\"'，。、！？\s]|$))"),
    re.compile(r"我叫[「“\"'\s]*([\u4e00-\u9fff]{2,4})(?=(?:[」”\"'，。、！？\s]|今年|\d+岁|在|是|$))"),
    re.compile(r"(?:姓名|称呼(?:偏好)?)[：:\s]+[「“\"']*([\u4e00-\u9fff]{2,4})(?=(?:[」”\"'，。、！？\s]|$))"),
    re.compile(r"我是[「“\"'\s]*([\u4e00-\u9fff]{2,3})(?=(?:[，。、]|今年|\d+岁))"),
)

_RELATION_BODY_ROLE_RE = re.compile(
    r"(?:^|[，。；\n\s])(?:([\u4e00-\u9fff]{2,4})\s*是\s*(?:我的?|用户的?)\s*(妈妈|母亲|老妈|爸爸|父亲|老爸|伴侣|对象|爱人|老公|老婆|丈夫|妻子|男友|女友|男朋友|女朋友|直属主管|直属领导|哥哥|姐姐|弟弟|妹妹))"
)


def split_person_role_and_name(name: str) -> tuple[str, list[str]]:
    """Split a raw person label into ``(canonical_name, roles)``.

    Examples:
    - ``周建民（爸爸）`` -> ``("周建民", ["爸爸"])``
    - ``周建民｜爸爸`` -> ``("周建民", ["爸爸"])``
    - ``妈妈沈秋梅`` -> ``("沈秋梅", ["妈妈"])``
    - ``妈妈`` -> ``("妈妈", ["妈妈"])``
    - ``安娜·卡列尼娜`` -> ``("安娜·卡列尼娜", [])``
    """
    raw = str(name or "").strip()
    if not raw:
        return "", []

    roles: list[str] = []
    cleaned = raw
    m = _PERSON_ANNOTATION_RE.search(cleaned)
    if m:
        note = next((g.strip() for g in m.groups() if g and g.strip()), "")
        if note:
            for part in re.split(r"[、，,/／|｜\s]+", note):
                part = part.strip()
                if part and part not in roles:
                    roles.append(part)
        stripped = cleaned[: m.start()].strip()
        if stripped:
            cleaned = stripped

    for prefix in _RELATION_PREFIXES:
        if cleaned.startswith(prefix) and len(cleaned) > len(prefix):
            rest = cleaned[len(prefix) :].lstrip("：: ·-")
            if _CJK_NAME_RE.match(rest):
                if prefix not in roles:
                    roles.append(prefix)
                cleaned = rest
                break

    if cleaned in _UNIQUE_RESOLVABLE_ROLES and cleaned not in roles:
        roles.append(cleaned)
    return cleaned or raw, roles


def normalize_person_name(name: str) -> str:
    """Strip relationship annotations and prefixes: `周建民（爸爸）` -> `周建民`, `妈妈沈秋梅` -> `沈秋梅`."""
    canonical, _ = split_person_role_and_name(name)
    return canonical


def extract_self_names(docs: list[MemoryDoc]) -> set[str]:
    """Extract the user's own name / preferred form of address from ``00-核心自我/identity.md``."""
    names: set[str] = set()
    for d in docs:
        if d.rel_path != "00-核心自我/identity.md":
            continue
        text = strip_private_blocks(d.body)
        for pat in _SELF_NAME_PATTERNS:
            for m in pat.finditer(text):
                cand = m.group(1).strip()
                # Trim accidental trailing modal particles if a shorter 2-char name had one attached
                cand = re.sub(r"(?:就好|就行|即可|也行)$", "", cand).strip()
                if len(cand) < 2 or len(cand) > 4:
                    continue
                if cand in _NON_SELF_NAME_WORDS or cand in _RELATION_PREFIXES:
                    continue
                if any(cand.startswith(bad) for bad in ("一个", "目前", "现在", "平时", "今年")):
                    continue
                names.add(cand)
    return names


@dataclass
class PersonRegistry:
    """Vault-wide canonical person entities, unambiguous role aliases, and user self-names."""

    canonical_to_path: dict[str, str] = field(default_factory=dict)
    alias_to_canonical: dict[str, str] = field(default_factory=dict)
    canonical_aliases: dict[str, set[str]] = field(default_factory=dict)
    self_names: set[str] = field(default_factory=set)

    def is_self(self, name: str) -> bool:
        raw = str(name or "").strip()
        if not raw:
            return True
        if raw in _SELF_PRONOUNS or raw in self.self_names:
            return True
        norm = normalize_person_name(raw)
        return norm in _SELF_PRONOUNS or norm in self.self_names

    def resolve(self, name: str) -> str:
        """Resolve a raw person mention to its canonical name, or ``""`` if it is the user."""
        raw = str(name or "").strip()
        if not raw or self.is_self(raw):
            return ""
        if raw in self.alias_to_canonical:
            resolved = self.alias_to_canonical[raw]
            return "" if resolved in self.self_names else resolved
        norm = normalize_person_name(raw)
        if not norm or norm in _SELF_PRONOUNS or norm in self.self_names:
            return ""
        if norm in self.alias_to_canonical:
            resolved = self.alias_to_canonical[norm]
            return "" if resolved in self.self_names else resolved
        return norm

    def clean_people(self, raw_people: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for item in raw_people:
            resolved = self.resolve(str(item))
            if resolved and resolved not in seen:
                seen.add(resolved)
                out.append(resolved)
        return out


def build_person_registry(docs: list[MemoryDoc]) -> PersonRegistry:
    """Build a deterministic person entity & alias registry from vault documents."""
    canonical_to_path: dict[str, str] = {}
    alias_candidates: dict[str, set[str]] = {}
    canonical_aliases: dict[str, set[str]] = {}

    def _add_alias(alias: str, canonical: str) -> None:
        a = alias.strip()
        if not a or a == canonical or a in _SELF_PRONOUNS:
            return
        alias_candidates.setdefault(a, set()).add(canonical)

    for d in docs:
        if d.category != "03-重要关系":
            continue
        stem = Path(d.rel_path).stem
        stem_canon, stem_roles = split_person_role_and_name(stem)
        title_canon, title_roles = split_person_role_and_name(d.title)
        # Prefer a real person name over a bare role word
        if stem_canon and stem_canon not in _UNIQUE_RESOLVABLE_ROLES:
            canonical = stem_canon
        elif title_canon and title_canon not in _UNIQUE_RESOLVABLE_ROLES:
            canonical = title_canon
        else:
            canonical = stem_canon or title_canon

        # Also check body opener like `沈秋梅是我的妈妈`
        body_roles: list[str] = []
        body_head = strip_private_blocks(d.body)[:400]
        for m in _RELATION_BODY_ROLE_RE.finditer(body_head):
            b_name, b_role = m.group(1).strip(), m.group(2).strip()
            if not canonical or canonical in _UNIQUE_RESOLVABLE_ROLES:
                canonical = b_name
            if b_name == canonical or b_name in (stem_canon, title_canon):
                if b_role not in body_roles:
                    body_roles.append(b_role)

        if not canonical or len(canonical) < 2:
            continue

        canonical_to_path[canonical] = d.rel_path
        canonical_aliases.setdefault(canonical, set()).add(canonical)
        for raw_variant in (stem, d.title, stem_canon, title_canon):
            if raw_variant and raw_variant != canonical:
                _add_alias(raw_variant, canonical)

        roles = list(dict.fromkeys(stem_roles + title_roles + body_roles))
        for role in roles:
            if role in _UNIQUE_RESOLVABLE_ROLES:
                _add_alias(role, canonical)
                for syn in _KINSHIP_SYNONYM_MAP.get(role, ()):
                    _add_alias(syn, canonical)
                # Also map combined prefix forms like `妈妈沈秋梅` -> `沈秋梅`
                _add_alias(f"{role}{canonical}", canonical)

    # Keep only 1-to-1 unambiguous aliases
    alias_to_canonical: dict[str, str] = {}
    for alias, targets in alias_candidates.items():
        if len(targets) == 1:
            target = next(iter(targets))
            alias_to_canonical[alias] = target
            canonical_aliases.setdefault(target, set()).add(alias)

    # Extract user self-names, never colliding with a known relationship person
    self_names = extract_self_names(docs) - set(canonical_to_path.keys())
    return PersonRegistry(
        canonical_to_path=canonical_to_path,
        alias_to_canonical=alias_to_canonical,
        canonical_aliases=canonical_aliases,
        self_names=self_names,
    )


def normalize_frontmatter_people(content: str, registry: PersonRegistry | None = None) -> str:
    """Deterministically normalize the ``people`` list in YAML frontmatter (remove self-names,
    strip role prefixes/annotations, map unambiguous kinship aliases to canonical names)."""
    text = (content or "").lstrip("\ufeff")
    match = FRONTMATTER_RE.match(text)
    if not match:
        return content
    fm_raw, body = match.group(1), match.group(2)
    try:
        fm = yaml.safe_load(fm_raw)
        if not isinstance(fm, dict) or "people" not in fm:
            return content
    except Exception:
        return content

    raw_people = fm.get("people")
    if isinstance(raw_people, str):
        raw_list = [raw_people] if raw_people.strip() else []
    elif isinstance(raw_people, list):
        raw_list = [str(x).strip() for x in raw_people if str(x).strip()]
    else:
        return content

    reg = registry or PersonRegistry()
    cleaned = reg.clean_people(raw_list)
    if cleaned == raw_list:
        return content

    fm["people"] = cleaned
    dumped = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False).strip()
    return f"---\n{dumped}\n---\n{body}"

CATEGORY_ORDER = [
    ("00-核心自我", "核心自我"),
    ("01-人生章节", "人生章节"),
    ("02-经历与感受", "经历与感受"),
    ("03-重要关系", "重要关系"),
    ("04-决策实验室", "决策实验室"),
    ("05-认知演进与反思", "认知演进"),
    ("99-收件箱", "收件箱"),
    ("_系统协议", "系统协议"),
]

CORE_DIRS = {"00-核心自我", "01-人生章节", "05-认知演进与反思"}
SYSTEM_PREFIX = "_系统协议"


@dataclass
class MemoryDoc:
    rel_path: str
    title: str
    category: str
    category_label: str
    privacy: str
    importance: int
    event_time: str
    recorded_at: str
    emotions: list[dict[str, Any]] = field(default_factory=list)
    people: list[str] = field(default_factory=list)
    wikilinks: list[str] = field(default_factory=list)
    frontmatter: dict[str, Any] = field(default_factory=dict)
    body: str = ""
    raw: str = ""
    mtime: float = 0.0

    def to_summary(self) -> dict[str, Any]:
        emotion_names = []
        for em in self.emotions:
            if isinstance(em, dict) and em.get("name"):
                emotion_names.append(str(em["name"]))
            elif isinstance(em, str):
                emotion_names.append(em)
        snippet = re.sub(r"\s+", " ", self.body.strip())[:140]
        return {
            "path": self.rel_path,
            "title": self.title,
            "category": self.category,
            "category_label": self.category_label,
            "privacy": self.privacy,
            "importance": self.importance,
            "event_time": self.event_time,
            "recorded_at": self.recorded_at,
            "emotions": emotion_names,
            "people": self.people,
            "wikilinks": self.wikilinks,
            "snippet": snippet,
            "updated_ts": self.mtime,
        }


def strip_private_blocks(text: str) -> str:
    return PRIVATE_BLOCK_RE.sub("[已根据本地隐私规则隐藏]", text)


def parse_markdown_doc(raw: str) -> tuple[dict[str, Any], str]:
    match = FRONTMATTER_RE.match(raw)
    if not match:
        return {}, raw
    fm_text, body = match.group(1), match.group(2)
    try:
        parsed = yaml.safe_load(fm_text)
        if not isinstance(parsed, dict):
            parsed = {}
    except Exception:
        parsed = {}
    return parsed, body


_CORE_DEFAULT_TITLES: dict[str, str] = {
    "00-核心自我/identity.md": "我是谁与当下阶段",
    "00-核心自我/values.md": "核心价值观",
    "00-核心自我/boundaries.md": "边界与红线",
    "00-核心自我/patterns.md": "情绪与决策模式",
    "00-核心自我/goals.md": "当下课题与目标",
}

_STRICT_PRIVATE_DIRS = {"00-核心自我", "03-重要关系"}


def ensure_frontmatter(
    rel_path: str,
    content: str,
    *,
    title: str = "",
    privacy: str = "",
    recorded_at: str = "",
) -> str:
    """Deterministically ensure a memory markdown file carries valid YAML frontmatter
    and privacy metadata (e.g. ``00-核心自我/values.md`` created without ``---``).

    Skips ``_系统协议/`` and preserves existing frontmatter fields and exact body text.
    """
    text = (content or "").lstrip("\ufeff")
    if not text.strip():
        return content
    norm_path = rel_path.strip().lstrip("/").replace("\\", "/")
    top_dir = norm_path.split("/", 1)[0]
    if top_dir == "_系统协议":
        return content

    today = recorded_at or datetime.now().strftime("%Y-%m-%d")
    req_privacy = privacy.strip().lower() if privacy else ""
    if req_privacy not in {"public", "normal", "private", "sensitive"}:
        req_privacy = ""

    match = FRONTMATTER_RE.match(text)
    if match:
        fm_raw, body = match.group(1), match.group(2)
        try:
            fm = yaml.safe_load(fm_raw)
            if not isinstance(fm, dict):
                fm = {}
        except Exception:
            fm = {}
        extra_lines: list[str] = []
        if not fm.get("title"):
            resolved_title = _CORE_DEFAULT_TITLES.get(norm_path) or title or _extract_title({}, body, norm_path)
            extra_lines.append(f"title: {yaml.safe_dump(resolved_title, allow_unicode=True).strip()}")
        cur_priv = str(fm.get("privacy") or "").strip().lower()
        target_priv = cur_priv or req_privacy or "private"
        if top_dir in _STRICT_PRIVATE_DIRS and target_priv not in {"private", "sensitive"}:
            target_priv = "private"
        if not cur_priv:
            extra_lines.append(f"privacy: {target_priv}")
        elif target_priv != cur_priv:
            fm_raw = re.sub(
                r"(?m)^privacy:\s*.*$",
                f"privacy: {target_priv}",
                fm_raw,
                count=1,
            )
        if top_dir in {"02-经历与感受", "04-决策实验室"} and not fm.get("recorded_at"):
            extra_lines.append(f"recorded_at: {today}")
        if not extra_lines and target_priv == cur_priv:
            return content
        new_fm = fm_raw.rstrip("\n")
        if extra_lines:
            new_fm = (new_fm + "\n" if new_fm else "") + "\n".join(extra_lines)
        return f"---\n{new_fm}\n---\n{body}"

    # No frontmatter block at all: prepend a clean, minimal YAML header.
    resolved_title = _CORE_DEFAULT_TITLES.get(norm_path) or title or _extract_title({}, text, norm_path)
    final_priv = req_privacy or "private"
    if top_dir in _STRICT_PRIVATE_DIRS and final_priv not in {"private", "sensitive"}:
        final_priv = "private"
    fm_lines = [
        f"title: {yaml.safe_dump(resolved_title, allow_unicode=True).strip()}",
        f"privacy: {final_priv}",
    ]
    if top_dir not in {"00-核心自我"}:
        fm_lines.append(f"recorded_at: {today}")
    if top_dir in {"02-经历与感受", "04-决策实验室"}:
        fm_lines.append("source: chat")
    header = "---\n" + "\n".join(fm_lines) + "\n---\n\n"
    return header + text.lstrip("\n")


def _infer_category(rel_path: str) -> tuple[str, str]:
    top = rel_path.split("/", 1)[0]
    for prefix, label in CATEGORY_ORDER:
        if top == prefix:
            return prefix, label
    return "root", "根目录"


def _extract_title(frontmatter: dict[str, Any], body: str, rel_path: str) -> str:
    if frontmatter.get("title"):
        return str(frontmatter["title"])
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("# "):
            return s[2:].strip()
    return Path(rel_path).stem


def _safe_int(value: Any, default: int = 5) -> int:
    try:
        return max(1, min(10, int(value)))
    except Exception:
        return default


def _stringify_date(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()[:10]
    return str(value)[:10]


def _tokenize(text: str) -> set[str]:
    text = text.lower()
    tokens: set[str] = set()
    for word in re.findall(r"[a-z0-9_]{2,}", text):
        tokens.add(word)
    # Chinese character bigrams + single chars for robust zero-dependency CJK matching
    cjk_runs = re.findall(r"[\u4e00-\u9fff]+", text)
    for run in cjk_runs:
        if len(run) == 1:
            tokens.add(run)
        else:
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
            if len(run) <= 4:
                tokens.add(run)
    return tokens


class MemoryStore:
    def __init__(self, vault_path: str | Path):
        self.vault_path = Path(vault_path).expanduser().resolve()

    def resolve_safe_path(self, rel_path: str) -> Path:
        cleaned = rel_path.strip().lstrip("/").replace("\\", "/")
        if not cleaned or ".." in Path(cleaned).parts:
            raise ValueError("非法的记忆文件路径")
        if not cleaned.endswith(".md"):
            cleaned += ".md"
        candidate = (self.vault_path / cleaned).resolve()
        if self.vault_path != candidate and self.vault_path not in candidate.parents:
            raise ValueError("路径超出记忆库安全边界")
        for part in candidate.relative_to(self.vault_path).parts:
            if part.startswith("."):
                raise ValueError("禁止访问隐藏目录或隐藏文件")
        return candidate

    def scan_all(self, include_system: bool = False) -> list[MemoryDoc]:
        if not self.vault_path.exists():
            return []
        docs: list[MemoryDoc] = []
        for path in sorted(self.vault_path.rglob("*.md")):
            rel = path.relative_to(self.vault_path).as_posix()
            if any(part.startswith(".") for part in path.relative_to(self.vault_path).parts):
                continue
            if not include_system and (rel.startswith(f"{SYSTEM_PREFIX}/") or rel in {"CLAUDE.md", "AGENTS.md", "README.md"}):
                continue
            doc = self._load_file(path, rel)
            if doc:
                docs.append(doc)
        return docs

    def _load_file(self, full_path: Path, rel_path: str) -> MemoryDoc | None:
        try:
            raw = full_path.read_text(encoding="utf-8")
            stat = full_path.stat()
        except Exception:
            return None
        fm, body = parse_markdown_doc(raw)
        cat, label = _infer_category(rel_path)
        title = _extract_title(fm, body, rel_path)
        privacy = str(fm.get("privacy", "private")).lower().strip()
        if privacy not in {"public", "normal", "private", "sensitive"}:
            privacy = "private"
        importance = _safe_int(fm.get("importance"), default=7 if cat == "00-核心自我" else 5)
        event_time = _stringify_date(fm.get("event_time") or fm.get("date") or fm.get("period") or fm.get("updated_at"))
        recorded_at = _stringify_date(fm.get("recorded_at") or fm.get("updated_at"))
        raw_emotions = fm.get("emotions") or []
        if isinstance(raw_emotions, str):
            raw_emotions = [{"name": raw_emotions}]
        elif not isinstance(raw_emotions, list):
            raw_emotions = []
        raw_people = fm.get("people") or fm.get("key_people") or []
        if isinstance(raw_people, str):
            raw_people = [raw_people]
        people = [str(p) for p in raw_people if p]
        wikilinks = list(dict.fromkeys(t for t in (link_target(m) for m in WIKILINK_RE.findall(body)) if t))
        return MemoryDoc(
            rel_path=rel_path,
            title=title,
            category=cat,
            category_label=label,
            privacy=privacy,
            importance=importance,
            event_time=event_time,
            recorded_at=recorded_at,
            emotions=raw_emotions,
            people=people,
            wikilinks=wikilinks,
            frontmatter=fm,
            body=body,
            raw=raw,
            mtime=stat.st_mtime,
        )

    def read_doc(self, rel_path: str) -> MemoryDoc:
        full_path = self.resolve_safe_path(rel_path)
        if not full_path.exists():
            raise FileNotFoundError(f"记忆不存在: {rel_path}")
        actual_rel = full_path.relative_to(self.vault_path).as_posix()
        doc = self._load_file(full_path, actual_rel)
        if not doc:
            raise RuntimeError(f"无法读取记忆: {rel_path}")
        return doc

    def write_doc(self, rel_path: str, content: str, action: str = "update") -> str:
        full_path = self.resolve_safe_path(rel_path)
        full_path.parent.mkdir(parents=True, exist_ok=True)
        if action == "append" and full_path.exists():
            existing = full_path.read_text(encoding="utf-8")
            sep = "\n\n" if existing and not existing.endswith("\n\n") else ""
            final_text = f"{existing}{sep}{content.strip()}\n"
        else:
            final_text = content if content.endswith("\n") else content + "\n"
        full_path.write_text(final_text, encoding="utf-8")
        return full_path.relative_to(self.vault_path).as_posix()

    def delete_doc(self, rel_path: str) -> str:
        full_path = self.resolve_safe_path(rel_path)
        if not full_path.exists():
            raise FileNotFoundError(f"记忆不存在: {rel_path}")
        actual_rel = full_path.relative_to(self.vault_path).as_posix()
        full_path.unlink()
        return actual_rel

    def export_vault_zip_bytes(self) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if self.vault_path.exists():
                for path in sorted(self.vault_path.rglob("*.md")):
                    rel = path.relative_to(self.vault_path)
                    if any(part.startswith(".") for part in rel.parts):
                        continue
                    zf.write(path, arcname=rel.as_posix())
        return buf.getvalue()

    def append_inbox(self, text: str, mood: str = "") -> str:
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        mood_tag = f" `[情绪: {mood.strip()}]`" if mood.strip() else ""
        entry = f"### {now}{mood_tag}\n{text.strip()}"
        return self.write_doc("99-收件箱/inbox.md", entry, action="append")

    def compute_diff(self, rel_path: str, new_content: str, action: str = "update") -> str:
        try:
            full_path = self.resolve_safe_path(rel_path)
        except ValueError:
            return ""
        if not full_path.exists():
            return ""
        old_text = full_path.read_text(encoding="utf-8")
        if action == "append":
            sep = "\n\n" if old_text and not old_text.endswith("\n\n") else ""
            target = f"{old_text}{sep}{new_content.strip()}\n"
        else:
            target = new_content if new_content.endswith("\n") else new_content + "\n"
        diff_lines = difflib.unified_diff(
            old_text.splitlines(),
            target.splitlines(),
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
            lineterm="",
            n=2,
        )
        return "\n".join(list(diff_lines)[:120])

    def read_protocol_prompt(self) -> str:
        proto = self.vault_path / "_系统协议" / "顾问人格与工作协议.md"
        if proto.exists():
            return proto.read_text(encoding="utf-8")
        return "你是我的个人成长决策顾问与记忆共建者。请先理解我的核心自我与历史经历，反讨好、重证据，写入记忆前必须让我半自动确认。"

    def load_core_self(self, allow_sensitive: bool = False) -> list[MemoryDoc]:
        docs = [d for d in self.scan_all(include_system=False) if d.category == "00-核心自我"]
        filtered = []
        for d in docs:
            if d.privacy == "sensitive" and not allow_sensitive:
                continue
            filtered.append(d)
        return filtered

    def retrieve_relevant(
        self,
        query: str,
        top_k: int = 6,
        allow_sensitive: bool = False,
        include_inbox: bool = False,
    ) -> list[MemoryDoc]:
        all_docs = self.scan_all(include_system=False)
        candidates = []
        for d in all_docs:
            if d.category == "00-核心自我":
                continue
            if d.category == "99-收件箱" and not include_inbox:
                continue
            if d.privacy == "sensitive" and not allow_sensitive:
                continue
            candidates.append(d)

        if not candidates:
            return []

        q_tokens = _tokenize(query)
        scored: list[tuple[float, MemoryDoc]] = []
        by_stem: dict[str, MemoryDoc] = {}
        for d in candidates:
            by_stem[Path(d.rel_path).stem] = d
            by_stem[d.rel_path[:-3]] = d

        for d in candidates:
            title_tokens = _tokenize(d.title)
            emo_text = " ".join(
                str(e.get("name", "")) + " " + str(e.get("trigger", ""))
                for e in d.emotions
                if isinstance(e, dict)
            )
            meta_tokens = _tokenize(" ".join(d.people) + " " + emo_text)
            body_tokens = _tokenize(d.body[:3000])

            overlap_title = len(q_tokens & title_tokens)
            overlap_meta = len(q_tokens & meta_tokens)
            overlap_body = len(q_tokens & body_tokens)

            # Generative-Agents inspired scoring: relevance + importance + slight recency
            relevance = overlap_title * 3.0 + overlap_meta * 2.5 + min(overlap_body, 15) * 0.8
            importance_bonus = (d.importance / 10.0) * 1.8
            if d.rel_path.endswith("观点演变日志.md"):
                importance_bonus += 0.8
            score = relevance + importance_bonus
            scored.append((score, d))

        scored.sort(key=lambda item: (item[0], item[1].importance, item[1].mtime), reverse=True)
        selected = [d for _, d in scored[:top_k]]

        # 1-hop wikilink neighbor boost (up to 2 extra docs)
        selected_paths = {d.rel_path for d in selected}
        extras: list[MemoryDoc] = []
        for d in selected:
            for link in d.wikilinks:
                target = by_stem.get(link) or by_stem.get(link.split("/")[-1])
                if target and target.rel_path not in selected_paths:
                    selected_paths.add(target.rel_path)
                    extras.append(target)
                    if len(extras) >= 2:
                        break
            if len(extras) >= 2:
                break

        return selected + extras

    def sanitize_for_llm(self, doc: MemoryDoc, allow_sensitive: bool = False) -> str:
        if doc.privacy == "sensitive" and not allow_sensitive:
            return "[该文档标记为 sensitive，已按隐私规则拦截]"
        return strip_private_blocks(doc.raw)

    def get_stats(self) -> dict[str, Any]:
        docs = self.scan_all(include_system=False)
        counts: dict[str, int] = {k: 0 for k, _ in CATEGORY_ORDER if k != SYSTEM_PREFIX}
        sensitive_count = 0
        high_importance = 0
        for d in docs:
            if d.category in counts:
                counts[d.category] += 1
            if d.privacy == "sensitive":
                sensitive_count += 1
            if d.importance >= 7 and d.category != "00-核心自我":
                high_importance += 1
        return {
            "total": len(docs),
            "by_category": counts,
            "high_importance_events": high_importance,
            "sensitive_protected": sensitive_count,
            "vault_path": str(self.vault_path),
        }

    def infer_write_level(self, rel_path: str, action: str = "create") -> int:
        cleaned = rel_path.strip().lstrip("/")
        if cleaned.startswith("99-收件箱/"):
            return 1
        top = cleaned.split("/", 1)[0]
        if top in CORE_DIRS or action == "delete":
            return 3
        return 2
