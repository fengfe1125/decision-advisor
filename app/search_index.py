from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from .config import EmbeddingConfig, load_config
from .db import get_conn
from .memory_links import LINK_RE, LinkIndex, link_target
from .memory_store import (
    MemoryDoc,
    MemoryStore,
    PersonRegistry,
    _tokenize,
    build_person_registry,
    normalize_person_name,
    strip_private_blocks,
)

OBSERVATION_RE = re.compile(r"^\s*-\s*\[([^\]]+)\]\s*(.+)$", re.MULTILINE)
YEAR_RE = re.compile(r"(20\d{2})\s*年?")
DATE_RE = re.compile(r"(20\d{2}-\d{2}(?:-\d{2})?)")
_CHUNK_HEADING_RE = re.compile(r"(?m)^(#{2,3})[ \t]+(.+?)\s*$")

LONG_DOC_CHUNK_THRESHOLD = 1400
MAX_CHUNK_CHARS = 1200
EXCERPT_MAX_CHARS = 2600
SEMANTIC_RRF_FLOOR = 0.40
SEMANTIC_RELEVANT_MIN = 0.45

# Common Chinese function words / filler bigrams that otherwise create false lexical overlap
# across unrelated personal memories (e.g. "我捋一下", "之前", "怎么", "哪一块").
_ZH_STOP_TOKENS = frozenset({
    "的", "了", "是", "我", "你", "他", "她", "它", "在", "有", "和", "就", "不", "也", "都", "还", "要", "会", "能", "把", "被", "让", "给", "对", "到", "说", "看", "想", "做", "去", "来", "这", "那", "个", "很", "又", "但", "而", "或", "比", "从", "向", "以", "与", "为", "吗", "呢", "吧", "啊", "呀", "嘛",
    "一下", "一个", "一些", "一点", "一次", "一直", "一起", "一样", "一种", "两种", "已经", "以后", "以前", "之前", "之后", "现在", "当时", "时候", "刚才", "这次", "那次", "上次", "上回", "这回", "那回", "一回", "如果", "因为", "所以", "但是", "不过", "只是", "就是", "还是", "不是", "没有", "不会", "不能", "不要", "可以", "可能", "应该", "觉得", "知道", "记得", "得我", "我记", "什么", "怎么", "怎样", "哪里", "哪个", "哪些", "多少", "自己", "我们", "他们", "她们", "这个", "那个", "这些", "那些", "这样", "那样", "这里", "那里", "这么", "那么", "其实", "或者", "而且", "虽然", "然后", "接着", "最后", "开始", "事情", "问题", "意思", "说话", "确实", "真的", "有点", "并且", "关于", "对于", "通过", "进行", "需要", "还有", "另一", "一会", "一阵", "回事",
    "哪一", "一块", "哪块", "一件", "哪件", "一句", "哪句", "哪次", "那位", "这位", "那边", "这边", "那儿", "这儿", "这种", "那种", "哪种", "哪样", "具体", "大概", "好像", "似乎", "本来", "反正", "顺手", "来着", "捋一", "我捋", "想起", "说过", "提到", "问过", "讲过", "那阵", "前阵", "触发", "情境", "当下", "习惯", "反应", "原话", "觉察", "应对", "做法", "关联", "记忆",
})


# Canonical anatomical body-part groups so somatic queries match the same body region
# (e.g. "后槽牙" / "后面那几颗牙" -> "teeth"; "胃里倏地一紧" -> "stomach") and never
# cross-match different body parts via generic sensation words like "发紧".
_BODY_PART_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("stomach", re.compile(r"胃|肚子|腹部|小腹|肠胃")),
    ("shoulder", re.compile(r"肩膀|肩颈|肩背|双肩|左肩|右肩|肩头|(?<![并])肩")),
    ("teeth", re.compile(r"后槽牙|牙关|牙齿|咬牙|牙床|下颌|腮帮|牙(?![膏刷签医科])")),
    ("chest", re.compile(r"胸口|胸闷|胸腔|心脏|心跳|心口")),
    ("throat", re.compile(r"喉咙|嗓子|咽喉|喉头|哽咽")),
    ("head", re.compile(r"太阳穴|后脑|脑门|额头|头皮|头痛|头疼|头晕")),
    ("neck", re.compile(r"脖子|脖颈|颈部|后颈")),
    ("back", re.compile(r"后背|脊背|腰背|背部|腰疼|腰酸")),
    ("hand", re.compile(r"手心|掌心|指尖|拳头|手背|手抖")),
    ("eye", re.compile(r"眼眶|眼角|眼皮|发红发酸")),
    ("ear", re.compile(r"耳朵|耳根|耳鸣")),
    ("face", re.compile(r"脸颊|面颊|嘴唇|嘴角|眉心|眉头")),
)

# Generic somatic sensation words that carry no anatomical specificity by themselves.
_GENERIC_SOMATIC_TOKENS: frozenset[str] = frozenset({
    "发紧", "一紧", "缩紧", "绷紧", "收紧", "紧绷", "发沉", "发凉", "发烫", "发热",
    "发酸", "发麻", "发抖", "发虚", "发木", "发慌", "发闷", "发软", "发胀", "发痛",
    "松了", "一松", "一沉", "一凉", "一热", "一缩", "抽紧", "揪紧", "攥紧",
    "放松", "紧张", "绷着", "卡着", "堵着", "悬着", "有点紧", "很紧",
})

_OBLIQUE_PERSON_RE = re.compile(
    r"(?:那位|那个人|那人|另一边|那边|跟她|和他|替她|替他|向她|向他|找那个人|和她|跟她|那位.{1,12}人)"
)

_CORE_BRIDGE_NOISE_TOKENS: frozenset[str] = frozenset({
    "触发", "情境", "当下", "习惯", "反应", "原话", "事后", "觉察", "应对", "做法",
    "关联", "记忆", "经历", "决策", "讨论", "模式", "原则", "底线", "目标", "价值",
})


def _extract_body_parts(text: str) -> set[str]:
    if not text:
        return set()
    return {part for part, pat in _BODY_PART_PATTERNS if pat.search(text)}


def _extract_emotion_body_raw(emotions_json: str) -> str:
    if not emotions_json:
        return ""
    try:
        items = json.loads(emotions_json)
    except Exception:
        return ""
    if not isinstance(items, list):
        return ""
    return " ".join(
        str(em.get("body") or "").strip()
        for em in items
        if isinstance(em, dict) and str(em.get("body") or "").strip()
    )


# Single Chinese function/particle characters. A 2-gram whose BOTH characters are function
# characters (e.g. "了一", "的一", "了个", "在一", "是我") carries no topical or somatic meaning
# and otherwise causes false positives (e.g. "肩膀松了一点" matching "住了一宿" via "了一").
_ZH_FUNC_CHARS = frozenset(
    "的了着过一在有和就不也都还要会能把被让给对到说看想做去来这那个很太挺又再才只却而但与或为以从向吗呢吧啊呀嘛我你他她它"
)


def _is_stop_token(tok: str) -> bool:
    if tok in _ZH_STOP_TOKENS:
        return True
    if len(tok) == 2 and tok[0] in _ZH_FUNC_CHARS and tok[1] in _ZH_FUNC_CHARS:
        return True
    return False


def _content_tokens(text: str) -> set[str]:
    """Tokenize text while filtering out high-frequency Chinese stop words and function-char bigrams."""
    return {t for t in _tokenize(text) if not _is_stop_token(t)}


_CLAUSE_SEP_RE = re.compile(r"[。！？!?\n；;]+")
_CLAUSE_CONTRAST_RE = re.compile(r"(?:但是|不过|然而|另一方面|另一股|另一边|与此同时|[，,]\s*可|[，,]\s*但|[，,]\s*而)")
_META_QUESTION_RE = re.compile(r"(?:你记得|帮我翻翻|帮我查|连在一起|哪样|哪两|分别是|怎么回事)")


def _split_query_clauses(query: str) -> list[str]:
    """Split a short-to-medium compound query into 2-3 substantive sub-clauses (0 LLM calls).

    Long noisy narratives (>180 chars) are not split so incidental filler sentences do not
    amplify irrelevant matches.
    """
    text = (query or "").strip()
    if len(text) < 16 or len(text) > 180:
        return []
    raw_parts = [p.strip() for p in _CLAUSE_SEP_RE.split(text) if p.strip()]
    clauses: list[str] = []
    for part in raw_parts:
        sub = [s.strip(" ，,、：:") for s in _CLAUSE_CONTRAST_RE.split(part) if s.strip(" ，,、：:")]
        if len(sub) > 1 and all(len(s) >= 6 for s in sub):
            clauses.extend(sub)
        else:
            clauses.append(part)

    # Merge short consecutive fragments belonging to the same feeling/topic when helpful,
    # and drop pure meta-questions ("你记得我之前这两种感觉各是跟什么连在一起的吗").
    filtered: list[str] = []
    for c in clauses:
        if len(c) < 6:
            continue
        toks = _content_tokens(c)
        if len(toks) < 2:
            continue
        if _META_QUESTION_RE.search(c) and len(toks) <= 8:
            continue
        filtered.append(c)

    if len(filtered) < 2:
        return []
    # Keep up to 3 clauses, preserving original order while preferring higher information density.
    if len(filtered) > 3:
        ranked = sorted(range(len(filtered)), key=lambda i: len(_content_tokens(filtered[i])), reverse=True)[:3]
        filtered = [filtered[i] for i in sorted(ranked)]
    return filtered


def _extract_emotion_body_tokens(emotions_json: str) -> set[str]:
    """Extract content tokens specifically from structured ``emotions[].body`` fields."""
    if not emotions_json:
        return set()
    try:
        items = json.loads(emotions_json)
    except Exception:
        return set()
    if not isinstance(items, list):
        return set()
    parts: list[str] = []
    for em in items:
        if isinstance(em, dict):
            body = str(em.get("body") or "").strip()
            if body:
                parts.append(body)
    return _content_tokens(" ".join(parts)) if parts else set()

_LOCAL_EMBEDDER_CACHE: dict[str, Any] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _extract_observations(body: str) -> list[dict[str, str]]:
    items = []
    for m in OBSERVATION_RE.finditer(body):
        items.append({"tag": m.group(1).strip(), "text": m.group(2).strip()})
    return items


def _normalize_date(val: Any) -> str:
    if val is None:
        return ""
    if hasattr(val, "isoformat"):
        return val.isoformat()[:10]
    s = str(val).strip()
    m = DATE_RE.search(s)
    if m:
        d = m.group(1)
        return d if len(d) == 10 else f"{d}-01"
    ym = YEAR_RE.search(s)
    if ym:
        return f"{ym.group(1)}-01-01"
    return ""


def _parse_temporal_hint(query: str) -> tuple[str | None, str | None]:
    """Extract optional (year_prefix, as_of_cutoff) hint from natural language query."""
    m_before = re.search(r"(20\d{2})\s*年?(?:以前|之前|底前|底)", query)
    if m_before:
        return m_before.group(1), f"{m_before.group(1)}-12-31"
    m_year = YEAR_RE.search(query)
    if m_year:
        return m_year.group(1), None
    if "去年" in query:
        prev_year = str(datetime.now().year - 1)
        return prev_year, None
    return None, None


class EmbeddingEngine:
    """Supports local Chinese BGE (fastembed ONNX) or optional OpenAI-compatible Embedding API."""

    def __init__(self, cfg: EmbeddingConfig | None = None):
        self.cfg = cfg or load_config().embedding

    @property
    def model_id(self) -> str:
        if self.cfg.mode == "disabled":
            return "disabled"
        if self.cfg.mode == "openai_compatible":
            return f"api:{self.cfg.api_model}"
        return f"local:{self.cfg.local_model}"

    def _get_local_model(self):
        key = self.cfg.local_model
        if key not in _LOCAL_EMBEDDER_CACHE:
            from fastembed import TextEmbedding

            _LOCAL_EMBEDDER_CACHE[key] = TextEmbedding(model_name=key)
        return _LOCAL_EMBEDDER_CACHE[key]

    def embed_texts(self, texts: list[str]) -> list[np.ndarray | None]:
        if not texts or self.cfg.mode == "disabled":
            return [None] * len(texts)

        if self.cfg.mode == "openai_compatible":
            if not self.cfg.api_key.strip():
                return [None] * len(texts)
            base = self.cfg.api_base_url.strip().rstrip("/")
            url = base if base.endswith("/embeddings") else (f"{base}/embeddings" if base.endswith("/v1") else f"{base}/v1/embeddings")
            try:
                resp = httpx.post(
                    url,
                    headers={"Authorization": f"Bearer {self.cfg.api_key}", "Content-Type": "application/json"},
                    json={"model": self.cfg.api_model, "input": [t[:4000] for t in texts]},
                    timeout=45.0,
                )
                resp.raise_for_status()
                data = resp.json().get("data") or []
                data.sort(key=lambda item: item.get("index", 0))
                out: list[np.ndarray | None] = []
                for item in data:
                    vec = np.asarray(item["embedding"], dtype=np.float32)
                    norm = np.linalg.norm(vec)
                    out.append(vec / norm if norm > 0 else vec)
                return out if len(out) == len(texts) else [None] * len(texts)
            except Exception:
                return [None] * len(texts)

        # Default: local Chinese BGE via fastembed
        try:
            model = self._get_local_model()
            out = []
            for vec in model.embed([t[:2000] for t in texts]):
                arr = np.asarray(vec, dtype=np.float32)
                norm = np.linalg.norm(arr)
                out.append(arr / norm if norm > 0 else arr)
            return out
        except Exception:
            return [None] * len(texts)


def _doc_embedding_text(doc: MemoryDoc, observations: list[dict[str, str]]) -> str:
    emo_str = " ".join(
        f"{e.get('name', '')} {e.get('body', '')} {e.get('trigger', '')} {e.get('thought', '')}"
        for e in doc.emotions
        if isinstance(e, dict)
    )
    obs_str = " ".join(f"{o['tag']}:{o['text']}" for o in observations)
    people_str = " ".join(doc.people)
    safe_body = strip_private_blocks(doc.body)
    return f"{doc.title}\n分类:{doc.category_label}\n时间:{doc.event_time}\n人物:{people_str}\n情绪:{emo_str}\n观察:{obs_str}\n{safe_body[:2200]}"


def _split_long_block(heading: str, block: str, max_chars: int = MAX_CHUNK_CHARS) -> list[dict[str, str]]:
    block = block.strip()
    if not block:
        return []
    if len(block) <= max_chars:
        return [{"heading": heading, "content": block}]
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", block) if p.strip()]
    out: list[dict[str, str]] = []
    cur: list[str] = []
    cur_len = 0
    for para in paragraphs:
        if cur and cur_len + len(para) + 2 > max_chars:
            out.append({"heading": heading, "content": "\n\n".join(cur)})
            cur = [para]
            cur_len = len(para)
        else:
            cur.append(para)
            cur_len += len(para) + 2
    if cur:
        out.append({"heading": heading, "content": "\n\n".join(cur)})
    return out


def _split_doc_chunks(body: str, *, force_sections: bool = False) -> list[dict[str, str]]:
    """Split long Markdown bodies (or core-self files when ``force_sections=True``) into
    heading-aware chunks so tail sections and individual core patterns stay searchable."""
    text = body.strip()
    if not text:
        return []
    matches = list(_CHUNK_HEADING_RE.finditer(text))
    if not force_sections and len(text) <= LONG_DOC_CHUNK_THRESHOLD:
        return [{"heading": "", "content": text}]
    if not matches:
        return [{"heading": "", "content": text}] if len(text) <= LONG_DOC_CHUNK_THRESHOLD else _split_long_block("", text)

    chunks: list[dict[str, str]] = []
    preamble = text[: matches[0].start()].strip()
    if preamble:
        chunks.extend(_split_long_block("", preamble))

    current_h2 = ""
    for idx, m in enumerate(matches):
        level = len(m.group(1))
        title = m.group(2).strip()
        if level == 2:
            current_h2 = title
            heading = title
        else:
            heading = f"{current_h2} > {title}" if current_h2 else title
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        block = text[m.start() : end].strip()
        chunks.extend(_split_long_block(heading, block))
    return chunks or [{"heading": "", "content": text}]


def _chunk_embedding_text(doc: MemoryDoc, chunk: dict[str, str]) -> str:
    heading = chunk.get("heading") or ""
    header = f"{doc.title} · {heading}" if heading else doc.title
    safe_content = strip_private_blocks(chunk.get("content") or "")
    return f"{header}\n分类:{doc.category_label}\n时间:{doc.event_time}\n{safe_content[:1800]}"


def _excerpt_meta_line(doc: MemoryDoc) -> str:
    """People and structured emotions live in the frontmatter, which the body excerpt drops;
    keep them visible to the advisor (feelings probes depend on body/trigger/thought)."""
    parts: list[str] = []
    people = [p for p in (str(x).strip() for x in doc.people) if p]
    if people:
        parts.append("人物：" + "、".join(people[:6]))
    emos: list[str] = []
    for em in doc.emotions[:4]:
        if isinstance(em, dict):
            name = str(em.get("name") or "").strip()
            details = [
                f"{label}：{str(em.get(key)).strip()}"
                for key, label in (("body", "身体"), ("trigger", "触发"), ("thought", "念头"))
                if em.get(key) and str(em.get(key)).strip()
            ]
            if name or details:
                emos.append(name + (f"（{'；'.join(details)}）" if details else ""))
        elif str(em).strip():
            emos.append(str(em).strip())
    if emos:
        parts.append("情绪：" + "、".join(emos))
    return strip_private_blocks("｜".join(parts))[:400]


def _build_hit_excerpt(
    doc: MemoryDoc,
    chunks: list[dict[str, Any]],
    ranked_chunk_indices: list[int],
    *,
    allow_sensitive: bool = False,
    max_chars: int = EXCERPT_MAX_CHARS,
) -> str:
    """Build a prompt-ready excerpt that preserves the document opening and top matched sections."""
    if doc.privacy == "sensitive" and not allow_sensitive:
        return "[敏感级记忆：未经你本轮明确授权，内容未向模型开放]"
    meta = _excerpt_meta_line(doc)
    if meta:
        meta = f"【{meta}】\n\n"
        max_chars = max(200, max_chars - len(meta))
    safe_body = strip_private_blocks(doc.body).strip()
    if len(safe_body) <= max_chars or len(chunks) <= 1:
        return meta + safe_body[:max_chars]

    selected: list[int] = []
    used = 0
    # Keep top matched sections first; if a matched section is a subsection ("Parent > Child"),
    # also prefer high-scoring sibling subsections under the same parent so tables & formulas stay together.
    for idx in ranked_chunk_indices:
        if idx in selected or idx < 0 or idx >= len(chunks):
            continue
        c_text = strip_private_blocks(str(chunks[idx].get("content") or "")).strip()
        if not c_text:
            continue
        # Fill the budget in rank order: a small but relevant section further down the ranking
        # must not be dropped just because a count cap was reached first.
        if not selected or used + len(c_text) + 20 <= max_chars:
            selected.append(idx)
            used += len(c_text) + 20

    # Include the document opening (chunk 0) when budget allows so core framing stays visible.
    if 0 not in selected and chunks:
        intro = strip_private_blocks(str(chunks[0].get("content") or "")).strip()
        if intro and used + min(len(intro), 500) + 30 <= max_chars:
            selected.append(0)

    selected.sort()
    parts: list[str] = []
    prev_idx = -1
    for idx in selected:
        if prev_idx != -1 and idx > prev_idx + 1:
            parts.append("……（已略去与本问无关的小节）……")
        elif prev_idx == -1 and idx > 0:
            parts.append("……（已略去前文与本问无关的小节）……")
        c_text = strip_private_blocks(str(chunks[idx].get("content") or "")).strip()
        parts.append(c_text)
        prev_idx = idx
    if prev_idx < len(chunks) - 1:
        parts.append("……（后续小节已略）……")

    joined = "\n\n".join(parts)
    return meta + (joined if len(joined) <= max_chars else joined[:max_chars] + "……")


def sync_vault_index(
    store: MemoryStore,
    embedder: EmbeddingEngine | None = None,
    force_rebuild: bool = False,
) -> dict[str, Any]:
    """Incrementally sync Markdown vault into local SQLite vector + section chunks + FTS5 + graph tables."""
    embedder = embedder or EmbeddingEngine()
    docs = store.scan_all(include_system=False)
    person_registry = build_person_registry(docs)
    current_paths = {d.rel_path for d in docs}
    model_id = embedder.model_id

    with get_conn() as conn:
        existing_rows = conn.execute(
            "SELECT rel_path, sha256, embedding_model, embedding_dim FROM doc_index"
        ).fetchall()
        existing_map = {r["rel_path"]: dict(r) for r in existing_rows}
        chunk_counts = {
            r["rel_path"]: (int(r["cnt"] or 0), int(r["headed"] or 0))
            for r in conn.execute(
                "SELECT rel_path, COUNT(*) AS cnt, SUM(CASE WHEN heading != '' THEN 1 ELSE 0 END) AS headed "
                "FROM doc_chunks GROUP BY rel_path"
            ).fetchall()
        }
        chunk_paths = set(chunk_counts.keys())

        # Delete stale entries
        stale = [p for p in existing_map if p not in current_paths]
        for p in stale:
            conn.execute("DELETE FROM doc_index WHERE rel_path = ?", (p,))
            conn.execute("DELETE FROM doc_fts WHERE rel_path = ?", (p,))
            conn.execute("DELETE FROM doc_chunks WHERE rel_path = ?", (p,))

    to_index: list[tuple[MemoryDoc, str, list[dict[str, str]], list[dict[str, str]]]] = []
    for d in docs:
        sha = hashlib.sha256(d.raw.encode("utf-8")).hexdigest()
        prev = existing_map.get(d.rel_path)
        c_cnt, c_headed = chunk_counts.get(d.rel_path, (0, 0))
        core_needs_rechunk = (
            d.category == "00-核心自我"
            and c_headed == 0
            and bool(_CHUNK_HEADING_RE.search(d.body))
        )
        needs_embed = (
            force_rebuild
            or not prev
            or prev["sha256"] != sha
            or (d.rel_path not in chunk_paths and bool(d.body.strip()))  # empty bodies have no chunks
            or core_needs_rechunk
            or (model_id != "disabled" and (prev["embedding_model"] != model_id or prev["embedding_dim"] == 0))
        )
        if needs_embed:
            to_index.append(
                (
                    d,
                    sha,
                    _extract_observations(d.body),
                    _split_doc_chunks(d.body, force_sections=(d.category == "00-核心自我")),
                )
            )

    vectors: list[np.ndarray | None] = []
    chunk_vectors_by_doc: dict[str, list[np.ndarray | None]] = {}
    if to_index:
        texts = [_doc_embedding_text(d, obs) for d, _, obs, _ in to_index]
        vectors = embedder.embed_texts(texts)

        # Only compute separate chunk embeddings for multi-chunk long documents;
        # short single-chunk docs reuse their document vector at zero extra cost.
        extra_chunk_texts: list[str] = []
        extra_chunk_refs: list[tuple[str, int]] = []
        for (d, _, _, chunks), doc_vec in zip(to_index, vectors):
            if len(chunks) <= 1:
                chunk_vectors_by_doc[d.rel_path] = [doc_vec] * len(chunks)
            else:
                chunk_vectors_by_doc[d.rel_path] = [None] * len(chunks)
                for idx, ch in enumerate(chunks):
                    extra_chunk_texts.append(_chunk_embedding_text(d, ch))
                    extra_chunk_refs.append((d.rel_path, idx))
        if extra_chunk_texts:
            extra_vecs = embedder.embed_texts(extra_chunk_texts)
            for (rel_path, idx), cvec in zip(extra_chunk_refs, extra_vecs):
                chunk_vectors_by_doc[rel_path][idx] = cvec

    now = _now_iso()
    indexed_count = 0
    with get_conn() as conn:
        for (d, sha, obs, chunks), vec in zip(to_index, vectors):
            fm = d.frontmatter
            event_time = _normalize_date(fm.get("event_time") or fm.get("date") or fm.get("period") or fm.get("updated_at"))
            recorded_at = _normalize_date(fm.get("recorded_at") or fm.get("updated_at"))
            valid_from = _normalize_date(fm.get("valid_from") or event_time or recorded_at)
            invalid_at = _normalize_date(fm.get("invalid_at"))
            superseded_by = str(fm.get("superseded_by") or "").strip()
            raw_chapters = fm.get("chapters") or fm.get("related_chapters") or []
            if isinstance(raw_chapters, str):
                raw_chapters = [raw_chapters]
            chapters = [str(c) for c in raw_chapters if c]

            emb_blob = vec.astype(np.float32).tobytes() if vec is not None else None
            emb_dim = int(vec.shape[0]) if vec is not None else 0
            emb_model = model_id if vec is not None else ""

            clean_people = person_registry.clean_people(d.people)
            if d.category == "03-重要关系":
                for canon, rpath in person_registry.canonical_to_path.items():
                    if rpath == d.rel_path:
                        if canon not in clean_people:
                            clean_people.insert(0, canon)
                        break

            conn.execute(
                """
                INSERT INTO doc_index (
                    rel_path, sha256, title, category, category_label, privacy, importance,
                    event_time, recorded_at, valid_from, invalid_at, superseded_by,
                    emotions_json, people_json, chapters_json, observations_json, wikilinks_json,
                    body_text, embedding_blob, embedding_dim, embedding_model, mtime, indexed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(rel_path) DO UPDATE SET
                    sha256=excluded.sha256, title=excluded.title, category=excluded.category,
                    category_label=excluded.category_label, privacy=excluded.privacy,
                    importance=excluded.importance, event_time=excluded.event_time,
                    recorded_at=excluded.recorded_at, valid_from=excluded.valid_from,
                    invalid_at=excluded.invalid_at, superseded_by=excluded.superseded_by,
                    emotions_json=excluded.emotions_json, people_json=excluded.people_json,
                    chapters_json=excluded.chapters_json, observations_json=excluded.observations_json,
                    wikilinks_json=excluded.wikilinks_json, body_text=excluded.body_text,
                    embedding_blob=excluded.embedding_blob, embedding_dim=excluded.embedding_dim,
                    embedding_model=excluded.embedding_model, mtime=excluded.mtime,
                    indexed_at=excluded.indexed_at
                """,
                (
                    d.rel_path,
                    sha,
                    d.title,
                    d.category,
                    d.category_label,
                    d.privacy,
                    d.importance,
                    event_time,
                    recorded_at,
                    valid_from,
                    invalid_at,
                    superseded_by,
                    json.dumps(d.emotions, ensure_ascii=False),
                    json.dumps(clean_people, ensure_ascii=False),
                    json.dumps(chapters, ensure_ascii=False),
                    json.dumps(obs, ensure_ascii=False),
                    json.dumps(d.wikilinks, ensure_ascii=False),
                    d.body,
                    emb_blob,
                    emb_dim,
                    emb_model,
                    d.mtime,
                    now,
                ),
            )

            conn.execute("DELETE FROM doc_chunks WHERE rel_path = ?", (d.rel_path,))
            cvecs = chunk_vectors_by_doc.get(d.rel_path) or []
            for idx, ch in enumerate(chunks):
                cvec = cvecs[idx] if idx < len(cvecs) else None
                c_blob = cvec.astype(np.float32).tobytes() if cvec is not None else None
                c_dim = int(cvec.shape[0]) if cvec is not None else 0
                c_model = model_id if cvec is not None else ""
                conn.execute(
                    """
                    INSERT INTO doc_chunks (
                        rel_path, chunk_idx, heading, content, embedding_blob, embedding_dim, embedding_model
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (d.rel_path, idx, ch["heading"], ch["content"], c_blob, c_dim, c_model),
                )

            emo_text = " ".join(
                f"{e.get('name', '')} {e.get('trigger', '')} {e.get('body', '')} {e.get('thought', '')}"
                for e in d.emotions
                if isinstance(e, dict)
            )
            obs_text = " ".join(f"{o['tag']} {o['text']}" for o in obs)
            fts_people = list(clean_people)
            if d.category == "03-重要关系":
                for canon in clean_people:
                    for al in sorted(person_registry.canonical_aliases.get(canon, set())):
                        if al not in fts_people:
                            fts_people.append(al)
            conn.execute("DELETE FROM doc_fts WHERE rel_path = ?", (d.rel_path,))
            conn.execute(
                "INSERT INTO doc_fts (rel_path, title, body_text, people_text, emotions_text, observations_text) VALUES (?, ?, ?, ?, ?, ?)",
                (d.rel_path, d.title, d.body, " ".join(fts_people), emo_text, obs_text),
            )
            indexed_count += 1

        # Rebuild knowledge graph edges cleanly whenever anything changed
        if to_index or stale or force_rebuild:
            _rebuild_graph_edges(conn, docs, registry=person_registry)

        stats_row = conn.execute(
            "SELECT COUNT(*) AS total, SUM(CASE WHEN embedding_dim > 0 THEN 1 ELSE 0 END) AS embedded FROM doc_index"
        ).fetchone()
        edge_count = conn.execute("SELECT COUNT(*) AS c FROM graph_edges").fetchone()["c"]
        chunk_count = conn.execute("SELECT COUNT(*) AS c FROM doc_chunks").fetchone()["c"]

    return {
        "total_docs": int(stats_row["total"] or 0),
        "embedded_docs": int(stats_row["embedded"] or 0),
        "total_chunks": int(chunk_count or 0),
        "updated_now": indexed_count,
        "deleted_stale": len(stale),
        "graph_edges": int(edge_count or 0),
        "embedding_model": model_id,
    }


def _rebuild_graph_edges(conn, docs: list[MemoryDoc], registry: PersonRegistry | None = None) -> None:
    conn.execute("DELETE FROM graph_edges")
    reg = registry or build_person_registry(docs)
    by_stem: dict[str, str] = {}
    people_to_docs: dict[str, set[str]] = {}
    chapter_to_docs: dict[str, set[str]] = {}
    relation_people: set[str] = set(reg.canonical_to_path.keys())

    for canon, rel_path in reg.canonical_to_path.items():
        people_to_docs.setdefault(canon, set()).add(rel_path)

    for d in docs:
        stem = Path(d.rel_path).stem
        by_stem[stem] = d.rel_path
        by_stem[d.rel_path[:-3]] = d.rel_path
        by_stem[d.title] = d.rel_path
        if d.category == "03-重要关系":
            norm_stem = normalize_person_name(stem)
            if norm_stem and norm_stem not in by_stem:
                by_stem[norm_stem] = d.rel_path

        for person in d.people:
            resolved = reg.resolve(person)
            if resolved:
                people_to_docs.setdefault(resolved, set()).add(d.rel_path)
        raw_ch = d.frontmatter.get("chapters") or d.frontmatter.get("related_chapters") or []
        if isinstance(raw_ch, str):
            raw_ch = [raw_ch]
        for ch in raw_ch:
            if ch:
                chapter_to_docs.setdefault(str(ch), set()).add(d.rel_path)

    # Link non-core docs (e.g. decision files missing `people` frontmatter or mentioning only a
    # kinship title like `妈妈`) that reference a known relationship person from `03-重要关系/`.
    if relation_people:
        for d in docs:
            if d.category == "00-核心自我":
                continue
            haystack = f"{d.title}\n{strip_private_blocks(d.body)}"
            for person in relation_people:
                aliases = reg.canonical_aliases.get(person) or {person}
                if any(len(term) >= 2 and term in haystack for term in aliases):
                    people_to_docs.setdefault(person, set()).add(d.rel_path)

    edge_rows: list[tuple[str, str, str, str, float]] = []
    seen: set[tuple[str, str, str]] = set()

    for d in docs:
        for link in d.wikilinks:
            clean = link_target(link)
            if not clean:
                continue
            target = by_stem.get(clean) or by_stem.get(clean.split("/")[-1]) or ""
            if target == d.rel_path:
                continue
            key = (d.rel_path, target or clean, "wikilink")
            if key not in seen:
                seen.add(key)
                edge_rows.append((d.rel_path, clean, target, "wikilink", 1.0))

    total_noncore = sum(1 for d in docs if d.category != "00-核心自我")
    for person, path_set in people_to_docs.items():
        paths = sorted(path_set)
        if len(paths) < 2:
            continue
        # Fallback guard: skip self-referential protagonist names not in `03-重要关系/` that
        # appear across most of the vault even if `identity.md` did not state a name.
        if person not in relation_people and total_noncore >= 5 and len(paths) >= max(5, int(total_noncore * 0.55)):
            continue
        for i, src in enumerate(paths):
            for dst in paths[i + 1 :]:
                for a, b in ((src, dst), (dst, src)):
                    key = (a, b, f"person:{person}")
                    if key not in seen:
                        seen.add(key)
                        edge_rows.append((a, person, b, "shared_person", 0.7))

    for chapter, path_set in chapter_to_docs.items():
        paths = sorted(path_set)
        if len(paths) < 2:
            continue
        for i, src in enumerate(paths):
            for dst in paths[i + 1 :]:
                for a, b in ((src, dst), (dst, src)):
                    key = (a, b, f"chapter:{chapter}")
                    if key not in seen:
                        seen.add(key)
                        edge_rows.append((a, chapter, b, "shared_chapter", 0.6))

    if edge_rows:
        conn.executemany(
            "INSERT INTO graph_edges (src_path, dst_key, dst_path, relation_type, weight) VALUES (?, ?, ?, ?, ?)",
            edge_rows,
        )


def hybrid_search(
    store: MemoryStore,
    query: str,
    *,
    top_k: int = 6,
    allow_sensitive: bool = False,
    include_core: bool = False,
    include_inbox: bool = False,
    as_of: str | None = None,
    embedder: EmbeddingEngine | None = None,
    min_relevance: bool = True,
) -> list[dict[str, Any]]:
    """4-Way Hybrid Retrieval: Section-aware Chinese Semantic Vector + Full Lexical CJK
    + Hub-dampened Graph 1-Hop + Bi-Temporal & Dynamic Relevance Cutoff."""
    embedder = embedder or EmbeddingEngine()
    sync_vault_index(store, embedder=embedder, force_rebuild=False)

    year_hint, auto_as_of = _parse_temporal_hint(query)
    effective_as_of = _normalize_date(as_of) if as_of else auto_as_of

    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM doc_index").fetchall()
        chunk_rows = conn.execute(
            "SELECT rel_path, chunk_idx, heading, content, embedding_blob, embedding_dim "
            "FROM doc_chunks ORDER BY rel_path, chunk_idx"
        ).fetchall()
        edge_rows = conn.execute(
            "SELECT src_path, dst_path, relation_type, weight FROM graph_edges WHERE dst_path != ''"
        ).fetchall()

    candidates: dict[str, dict[str, Any]] = {}
    core_docs_map: dict[str, dict[str, Any]] = {}
    for r in rows:
        d = dict(r)
        if d["privacy"] == "sensitive" and not allow_sensitive:
            continue
        if d["category"] == "00-核心自我":
            core_docs_map[d["rel_path"]] = d
            if not include_core:
                continue
        if not include_inbox and d["category"] == "99-收件箱":
            continue

        # Bi-temporal as_of filter: show what existed & was valid at `effective_as_of`
        if effective_as_of:
            doc_start = d["event_time"] or d["valid_from"] or d["recorded_at"]
            if doc_start and doc_start > effective_as_of:
                continue
            if d["invalid_at"] and d["invalid_at"] <= effective_as_of:
                continue

        candidates[d["rel_path"]] = d

    if not candidates:
        return []

    chunks_by_path: dict[str, list[dict[str, Any]]] = {}
    core_chunks_by_path: dict[str, list[dict[str, Any]]] = {}
    for cr in chunk_rows:
        p = cr["rel_path"]
        if p in candidates:
            chunks_by_path.setdefault(p, []).append(dict(cr))
        elif not include_core and p in core_docs_map:
            core_chunks_by_path.setdefault(p, []).append(dict(cr))

    # Detect explicit person mentions in the query vs oblique references
    query_stripped = (query or "").strip()
    is_long_query = len(query_stripped) > 160
    relation_names_by_path: dict[str, set[str]] = {}
    explicit_query_people: set[str] = set()
    for p, d in candidates.items():
        try:
            ppl = [str(x).strip() for x in json.loads(d.get("people_json") or "[]") if str(x).strip()]
        except Exception:
            ppl = []
        if d["category"] == "03-重要关系":
            stem_name = normalize_person_name(Path(p).stem)
            names = set(ppl)
            if stem_name:
                names.add(stem_name)
            relation_names_by_path[p] = names
            for n in names:
                if len(n) >= 2 and n in query_stripped:
                    explicit_query_people.add(n)
    has_explicit_person = bool(explicit_query_people)
    has_oblique_person_cue = (
        not is_long_query
        and not has_explicit_person
        and bool(_OBLIQUE_PERSON_RE.search(query_stripped))
    )

    # --- Way 1: Chinese Semantic Vector Search (doc-level + section chunks + compound clauses) ---
    clauses = _split_query_clauses(query)
    has_contrast_clause = bool(_CLAUSE_CONTRAST_RE.search(query_stripped))
    embed_inputs = [query, *clauses]
    all_q_vecs = embedder.embed_texts(embed_inputs)
    q_vec = all_q_vecs[0] if all_q_vecs else None
    clause_vecs = all_q_vecs[1:] if len(all_q_vecs) > 1 else []

    sem_scores: dict[str, float] = {}
    chunk_sem_by_path: dict[str, list[float]] = {}
    clause_sem_by_idx: list[dict[str, float]] = [{} for _ in clause_vecs]
    if q_vec is not None:
        q_dim = int(q_vec.shape[0])
        for path, d in candidates.items():
            best_sim = -1.0
            doc_vec = None
            if d["embedding_blob"] and d["embedding_dim"] == q_dim:
                doc_vec = np.frombuffer(d["embedding_blob"], dtype=np.float32)
                best_sim = float(np.dot(q_vec, doc_vec))
            c_sims: list[float] = []
            chunk_vecs: list[np.ndarray | None] = []
            for ch in chunks_by_path.get(path) or []:
                if ch["embedding_blob"] and ch["embedding_dim"] == q_dim:
                    cvec = np.frombuffer(ch["embedding_blob"], dtype=np.float32)
                    chunk_vecs.append(cvec)
                    csim = float(np.dot(q_vec, cvec))
                    c_sims.append(csim)
                    if csim > best_sim:
                        best_sim = csim
                else:
                    chunk_vecs.append(None)
                    c_sims.append(0.0)
            if c_sims:
                chunk_sem_by_path[path] = c_sims
            if best_sim > -1.0:
                sem_scores[path] = best_sim

            for ci, cl_vec in enumerate(clause_vecs):
                cbest = float(np.dot(cl_vec, doc_vec)) if doc_vec is not None else -1.0
                for cvec in chunk_vecs:
                    if cvec is not None:
                        cs = float(np.dot(cl_vec, cvec))
                        if cs > cbest:
                            cbest = cs
                if cbest > -1.0:
                    clause_sem_by_idx[ci][path] = cbest

    # --- Way 2: Lexical (Stopword-filtered CJK Bigrams + Body-Part-Aware Signals + Rare-token IDF) ---
    q_tokens = _content_tokens(query) or _tokenize(query)
    q_body_parts = _extract_body_parts(query_stripped) if not is_long_query else set()
    lex_scores: dict[str, float] = {}
    chunk_lex_by_path: dict[str, list[float]] = {}
    body_matched: set[str] = set()
    body_conflicted: set[str] = set()
    doc_all_tokens: dict[str, set[str]] = {}
    doc_body_tokens: dict[str, set[str]] = {}
    doc_body_parts_map: dict[str, set[str]] = {}
    doc_people_map: dict[str, set[str]] = {}
    token_df: dict[str, int] = {}

    for path, d in candidates.items():
        title_t = _content_tokens(d["title"])
        meta_t = _content_tokens(d["people_json"] + " " + d["emotions_json"] + " " + d["observations_json"])
        emo_body_raw = _extract_emotion_body_raw(d["emotions_json"])
        emo_body_t = {
            t for t in _extract_emotion_body_tokens(d["emotions_json"])
            if len(t) >= 2 and t not in _GENERIC_SOMATIC_TOKENS
        }
        doc_body_tokens[path] = emo_body_t

        d_body_parts = _extract_body_parts(emo_body_raw)
        if not d_body_parts and d["category"] == "02-经历与感受":
            d_body_parts = _extract_body_parts(d["title"])
        doc_body_parts_map[path] = d_body_parts

        try:
            d_people = {str(x).strip() for x in json.loads(d.get("people_json") or "[]") if str(x).strip()}
        except Exception:
            d_people = set()
        if path in relation_names_by_path:
            d_people |= relation_names_by_path[path]
        doc_people_map[path] = d_people

        shared_body_parts = q_body_parts & d_body_parts
        specific_body_hits = q_tokens & emo_body_t
        if shared_body_parts or specific_body_hits:
            body_matched.add(path)
        elif (
            q_body_parts
            and d_body_parts
            and not shared_body_parts
            and not (explicit_query_people & d_people)
        ):
            body_conflicted.add(path)

        base_score = (
            len(q_tokens & title_t) * 3.5
            + len(q_tokens & meta_t) * 2.6
            + len(shared_body_parts) * 5.0
            + len(specific_body_hits) * 4.0
        )
        doc_chunks = chunks_by_path.get(path) or []
        all_doc_t = title_t | meta_t | emo_body_t
        if doc_chunks:
            c_lex: list[float] = []
            for ch in doc_chunks:
                ch_t = _content_tokens(f"{ch.get('heading', '')} {ch.get('content', '')}")
                all_doc_t |= ch_t
                c_lex.append(min(len(q_tokens & ch_t), 20) * 0.75)
            chunk_lex_by_path[path] = c_lex
            sorted_clex = sorted(c_lex, reverse=True)
            body_score = sorted_clex[0] + (0.35 * sorted_clex[1] if len(sorted_clex) > 1 else 0.0)
        else:
            body_t = _content_tokens(d["body_text"])
            all_doc_t |= body_t
            body_score = min(len(q_tokens & body_t), 20) * 0.75

        doc_all_tokens[path] = all_doc_t
        for tok in all_doc_t:
            if len(tok) >= 2:
                token_df[tok] = token_df.get(tok, 0) + 1

        score = base_score + body_score
        if score > 0:
            lex_scores[path] = score

    rare_df_cap = max(2, int(len(candidates) * 0.20))
    rare_hits: dict[str, int] = {}
    for path, all_t in doc_all_tokens.items():
        r_ov = [t for t in (q_tokens & all_t) if len(t) >= 2 and token_df.get(t, 0) <= rare_df_cap]
        if r_ov:
            rare_hits[path] = len(r_ov)
            lex_scores[path] = lex_scores.get(path, 0.0) + min(len(r_ov), 6) * 1.1

    semantic_available = bool(sem_scores)
    top_sem = max(sem_scores.values()) if sem_scores else 0.0

    # Multi-clause top-1 evidence preservation: only trigger when a clause has real distinct
    # grounding (a matching somatic body part, a contrast/multi-signal clause, or >=2 rare tokens)
    # so single-topic questions never pull unrelated docs past the relevance cutoff.
    clause_top_matches: set[str] = set()
    if clauses:
        for ci, cl_text in enumerate(clauses):
            cl_toks = _content_tokens(cl_text)
            if not cl_toks:
                continue
            cl_body_parts = _extract_body_parts(cl_text)
            cl_sems = clause_sem_by_idx[ci] if ci < len(clause_sem_by_idx) else {}
            best_p = ""
            best_cl_score = 0.0
            best_cl_sem = 0.0
            best_cl_rare = 0
            best_cl_ov = 0
            best_cl_body = False
            for path in candidates:
                if path in body_conflicted:
                    continue
                all_t = doc_all_tokens.get(path, set())
                ov = {t for t in (cl_toks & all_t) if len(t) >= 2}
                r_cnt = sum(1 for t in ov if token_df.get(t, 0) <= rare_df_cap)
                d_bparts = doc_body_parts_map.get(path, set())
                b_hit = bool((cl_body_parts & d_bparts) or (cl_toks & doc_body_tokens.get(path, set())))
                if cl_body_parts and d_bparts and not (cl_body_parts & d_bparts):
                    continue
                c_sem = cl_sems.get(path, 0.0)
                cl_score = c_sem * 2.0 + len(ov) * 0.14 + r_cnt * 0.18 + (0.45 if b_hit else 0.0)
                if cl_score > best_cl_score:
                    best_cl_score = cl_score
                    best_p = path
                    best_cl_sem = c_sem
                    best_cl_rare = r_cnt
                    best_cl_ov = len(ov)
                    best_cl_body = b_hit
            if best_p:
                if cl_sems:
                    full_sim = max(sem_scores.get(best_p, 0.0), best_cl_sem)
                    strong_clause_sem = best_cl_sem >= max(0.54, top_sem - 0.08) and best_cl_ov >= 2
                    strong_clause_rare = best_cl_rare >= 2 and full_sim >= max(SEMANTIC_RRF_FLOOR, top_sem - 0.10)
                    if full_sim >= SEMANTIC_RRF_FLOOR and (
                        best_cl_body
                        or strong_clause_rare
                        or (has_contrast_clause and strong_clause_sem)
                    ):
                        clause_top_matches.add(best_p)
                        if best_cl_sem > sem_scores.get(best_p, 0.0):
                            sem_scores[best_p] = best_cl_sem
                elif best_cl_body or best_cl_rare >= 2:
                    clause_top_matches.add(best_p)

    # Recompute top_sem after clause updates
    top_sem = max(sem_scores.values()) if sem_scores else 0.0

    # --- Core-Self Section Bridge (when `00-核心自我/` is loaded separately in prompt) ---
    # Somatic reactions or recurring habits are sometimes recorded only in `00-核心自我/patterns.md`
    # while linked experiences/relations live outside core-self without repeating the somatic phrase.
    # Match individual core sections internally and bridge their explicit links + distinctive clues
    # to non-core candidates without returning core files themselves.
    core_bridged: set[str] = set()
    core_bridge_boost: dict[str, float] = {}
    if not include_core and core_chunks_by_path and not is_long_query:
        link_idx = LinkIndex(candidates.keys())
        matched_core_sections: list[tuple[float, str, dict[str, Any], bool]] = []
        q_dim_core = int(q_vec.shape[0]) if q_vec is not None else 0
        for core_path, c_list in core_chunks_by_path.items():
            # Focus bridging on patterns / values / boundaries where rules link to concrete events.
            if not core_path.endswith(("patterns.md", "values.md", "boundaries.md")):
                continue
            for ch in c_list:
                ch_text = f"{ch.get('heading', '')}\n{ch.get('content', '')}".strip()
                if not ch_text:
                    continue
                ch_bparts = _extract_body_parts(ch_text)
                ch_shared_body = q_body_parts & ch_bparts
                if q_body_parts and ch_bparts and not ch_shared_body:
                    continue
                ch_sem = 0.0
                if q_vec is not None and ch.get("embedding_blob") and ch.get("embedding_dim") == q_dim_core:
                    cvec = np.frombuffer(ch["embedding_blob"], dtype=np.float32)
                    ch_sem = float(np.dot(q_vec, cvec))
                ch_toks = _content_tokens(ch_text) - _CORE_BRIDGE_NOISE_TOKENS
                ch_head_toks = _content_tokens(str(ch.get("heading") or "")) - _CORE_BRIDGE_NOISE_TOKENS
                ch_lex = len(q_tokens & ch_head_toks) * 2.0 + len(q_tokens & ch_toks) * 0.8
                body_bridge_ok = bool(ch_shared_body) and (not semantic_available or ch_sem >= 0.40)
                sem_bridge_ok = (
                    semantic_available
                    and ch_sem >= max(0.58, top_sem - 0.01)
                    and ch_lex >= 4.0
                    and (top_sem < 0.58 or bool(q_body_parts))
                )
                if body_bridge_ok or sem_bridge_ok:
                    score_c = ch_sem * 2.0 + ch_lex * 0.12 + (1.2 if ch_shared_body else 0.0)
                    matched_core_sections.append((score_c, core_path, ch, bool(ch_shared_body)))

        matched_core_sections.sort(key=lambda x: x[0], reverse=True)
        # Keep top 1 section (or up to 2 when query mentions multiple distinct body parts).
        max_core_sections = 2 if len(q_body_parts) >= 2 else 1
        for _, core_path, ch, is_body_bridge in matched_core_sections[:max_core_sections]:
            ch_text = f"{ch.get('heading', '')}\n{ch.get('content', '')}"
            ch_prose = LINK_RE.sub("", ch_text)
            ch_links = [link_idx.resolve(raw) for raw in LINK_RE.findall(ch_text)]
            resolved_links = [p for p in dict.fromkeys(ch_links) if p and p in candidates]

            # Collect people referenced by this matched core section (from prose or explicit
            # `03-重要关系/` links only — never from filenames inside decision/experience wikilinks).
            bridge_people: set[str] = set()
            for rel_p, names in relation_names_by_path.items():
                if rel_p in resolved_links or any(len(n) >= 2 and n in ch_prose for n in names):
                    bridge_people |= names
                else:
                    # Also match relation doc title aliases (e.g. "妈妈" in "何素琴（妈妈）")
                    rel_title = candidates[rel_p]["title"]
                    for tok in _content_tokens(rel_title):
                        if len(tok) >= 2 and tok in ch_prose:
                            bridge_people |= names
                            break

            # Distinctive tokens from this specific core section's prose to find unlinked/indirect events
            sec_toks = {
                t for t in (_content_tokens(ch_prose) - _CORE_BRIDGE_NOISE_TOKENS)
                if len(t) >= 2 and token_df.get(t, 0) <= max(4, int(len(candidates) * 0.30))
            }

            for target_p in resolved_links:
                if target_p in body_conflicted:
                    continue
                cat = candidates[target_p]["category"]
                if cat in ("03-重要关系", "02-经历与感受"):
                    boost = 0.068 if is_body_bridge else 0.042
                    core_bridge_boost[target_p] = max(core_bridge_boost.get(target_p, 0.0), boost)
                    core_bridged.add(target_p)
                elif cat == "04-决策实验室" and not is_body_bridge:
                    core_bridge_boost[target_p] = max(core_bridge_boost.get(target_p, 0.0), 0.025)

            # Find non-core experiences/relations sharing both the section's person AND specific clues
            if bridge_people and sec_toks:
                core_stem = Path(core_path).stem
                for cand_p, cand_d in candidates.items():
                    if cand_p in body_conflicted or cand_p in core_bridged:
                        continue
                    if cand_d["category"] not in ("02-经历与感受", "03-重要关系"):
                        continue
                    if not (doc_people_map.get(cand_p, set()) & bridge_people):
                        continue
                    clue_ov = sec_toks & doc_all_tokens.get(cand_p, set())
                    links_back_core = core_stem in (cand_d.get("wikilinks_json") or "")
                    if len(clue_ov) >= 2 or (len(clue_ov) >= 1 and links_back_core):
                        boost = 0.072 if is_body_bridge else 0.045
                        core_bridge_boost[cand_p] = max(core_bridge_boost.get(cand_p, 0.0), boost)
                        core_bridged.add(cand_p)

    # Compute RRF fusion of Way 1 + Way 2 with adaptive semantic floor
    direct_rrf: dict[str, float] = {p: 0.0 for p in candidates}
    rrf: dict[str, float] = {p: 0.0 for p in candidates}
    reasons: dict[str, list[str]] = {p: [] for p in candidates}
    year_matched: set[str] = set()

    # Adapt to narrow-cone embedding spaces (e.g. bge-small-zh where unrelated docs often score 0.42-0.52)
    adaptive_sem_floor = max(SEMANTIC_RRF_FLOOR, top_sem - 0.14) if top_sem >= 0.56 else SEMANTIC_RRF_FLOOR
    adaptive_sem_rel = max(SEMANTIC_RELEVANT_MIN, top_sem - 0.11) if top_sem >= 0.56 else SEMANTIC_RELEVANT_MIN

    if sem_scores:
        above_floor = [
            (p, sim)
            for p, sim in sem_scores.items()
            if sim >= adaptive_sem_floor or (sim >= SEMANTIC_RRF_FLOOR and (p in body_matched or p in clause_top_matches))
        ]
        ranked_sem = sorted(above_floor, key=lambda x: x[1], reverse=True)
        for rank, (p, sim) in enumerate(ranked_sem, start=1):
            # Combine rank RRF with strong continuous similarity separation
            gain = 1.6 / (30.0 + rank) + max(0.0, sim - SEMANTIC_RRF_FLOOR) * 0.24
            direct_rrf[p] += gain
            rrf[p] += gain
            if sim >= adaptive_sem_rel:
                reasons[p].append(f"中文语义 {sim:.2f}")

    if lex_scores:
        ranked_lex = sorted(lex_scores.items(), key=lambda x: x[1], reverse=True)
        top_lex = ranked_lex[0][1]
        for rank, (p, sc) in enumerate(ranked_lex, start=1):
            # Ignore incidental 1-bigram overlap when semantic vectors are available
            if semantic_available and sc < 1.5 and sc < top_lex * 0.35 and p not in body_matched:
                continue
            gain = 1.2 / (30.0 + rank) + min(sc, 16.0) * 0.0022
            direct_rrf[p] += gain
            rrf[p] += gain
            if p in body_matched and "身体信号命中" not in reasons[p]:
                reasons[p].append("身体信号命中")
            if rank <= 6 and sc >= 1.5:
                reasons[p].append("关键词命中")

    for p in clause_top_matches:
        direct_rrf[p] += 0.025
        rrf[p] += 0.025
        if p in body_matched and "身体信号命中" not in reasons[p]:
            reasons[p].append("身体信号命中")
        elif "子句精准命中" not in reasons[p]:
            reasons[p].append("子句精准命中")

    for p, b_boost in core_bridge_boost.items():
        direct_rrf[p] += b_boost
        rrf[p] += b_boost
        if "核心模式桥接" not in reasons[p]:
            reasons[p].append("核心模式桥接")

    # Dampen documents whose structured somatic body part conflicts with the queried body part
    for p in body_conflicted:
        direct_rrf[p] *= 0.55
        rrf[p] *= 0.55

    # --- Way 4: Temporal + Importance Weighting ---
    for path, d in candidates.items():
        if year_hint and (d["event_time"].startswith(year_hint) or year_hint in d["title"]):
            year_matched.add(path)
            rrf[path] += 0.035
            direct_rrf[path] += 0.035
            reasons[path].append(f"时间匹配 {year_hint}")
        if direct_rrf[path] > 0:
            imp = int(d["importance"] or 5)
            rrf[path] += (imp / 10.0) * 0.008
            if imp >= 8:
                reasons[path].append(f"高显著 {imp}/10")
            if path.endswith("观点演变日志.md"):
                rrf[path] += 0.012
        if not effective_as_of and (d["superseded_by"] or d["invalid_at"]):
            # Down-rank superseded cognition unless historically queried
            rrf[path] *= 0.65
            reasons[path].append("历史已演化认知")

    # --- Way 3: Hub-Dampened Graph 1-Hop Expansion + Conditional Explicit Wikilink Recall ---
    adj: dict[str, list[tuple[str, str, float]]] = {}
    out_wikilinks: dict[str, list[str]] = {}
    for er in edge_rows:
        src, dst, rel_type, weight = er["src_path"], er["dst_path"], er["relation_type"], float(er["weight"])
        adj.setdefault(src, []).append((dst, rel_type, weight))
        adj.setdefault(dst, []).append((src, rel_type, weight * 0.85))
        if rel_type == "wikilink" and dst in candidates:
            out_wikilinks.setdefault(src, []).append(dst)

    direct_seeds = [
        (p, sc)
        for p, sc in sorted(direct_rrf.items(), key=lambda x: x[1], reverse=True)
        if sc > 0 and p not in body_conflicted
    ]
    chosen_seeds: list[tuple[str, float]] = []
    if direct_seeds:
        top_direct = direct_seeds[0][1]
        for p, sc in direct_seeds[:2]:
            if not chosen_seeds or sc >= top_direct * 0.68:
                chosen_seeds.append((p, sc))

    # Oblique person resolution: when the query uses oblique person cues (no explicit name),
    # rank `03-重要关系/` profiles primarily by semantic affinity (avoiding incidental bigram
    # hijacks like "一张嘴" vs "一张海报") and bridge the matched person to their linked experience.
    oblique_rel_seed: str | None = None
    if has_oblique_person_cue:
        rel_cands = [p for p in candidates if candidates[p]["category"] == "03-重要关系"]
        if semantic_available:
            rel_ranked = sorted(
                rel_cands,
                key=lambda p: (sem_scores.get(p, 0.0), lex_scores.get(p, 0.0), direct_rrf.get(p, 0.0)),
                reverse=True,
            )
        else:
            rel_ranked = sorted(
                rel_cands,
                key=lambda p: (lex_scores.get(p, 0.0), direct_rrf.get(p, 0.0)),
                reverse=True,
            )
        if rel_ranked:
            top_rel = rel_ranked[0]
            top_rel_sim = sem_scores.get(top_rel, 0.0)
            second_rel_sim = sem_scores.get(rel_ranked[1], 0.0) if len(rel_ranked) > 1 else 0.0
            if (semantic_available and top_rel_sim >= max(0.45, top_sem - 0.06) and top_rel_sim >= second_rel_sim + 0.008) or (
                not semantic_available and lex_scores.get(top_rel, 0.0) >= 2.0
            ):
                oblique_rel_seed = top_rel
                if all(p != top_rel for p, _ in chosen_seeds):
                    chosen_seeds.append((top_rel, direct_rrf.get(top_rel, 0.0)))

    graph_boost: dict[str, float] = {p: 0.0 for p in candidates}
    focused_graph_neighbors: set[str] = set()
    linked_relation_neighbors: set[str] = set()
    oblique_event_neighbors: set[str] = set()
    seed_cap: dict[str, float] = {}
    if oblique_rel_seed:
        oblique_event_neighbors.add(oblique_rel_seed)
        linked_relation_neighbors.add(oblique_rel_seed)
        graph_boost[oblique_rel_seed] = max(graph_boost[oblique_rel_seed], 0.036)
        if "隐晦人物定位" not in reasons[oblique_rel_seed]:
            reasons[oblique_rel_seed].append("隐晦人物定位")
    for seed_path, _ in chosen_seeds:
        # Separate wikilink degree from shared_person degree so noisy shared_person cliques
        # cannot suppress explicit author-written wikilinks (especially to relationship profiles).
        wiki_nbrs = {
            nbr for nbr, rt, _ in adj.get(seed_path, [])
            if rt == "wikilink" and nbr in candidates and nbr != seed_path
        }
        other_nbrs = {
            nbr for nbr, rt, _ in adj.get(seed_path, [])
            if rt != "wikilink" and nbr in candidates and nbr != seed_path
        }
        wiki_deg = len(wiki_nbrs)
        other_deg = len(other_nbrs)
        wiki_hub = 1.0 / (max(1.0, wiki_deg / 2.5) ** 0.85)
        other_hub = 1.0 / (max(1.0, other_deg / 2.0) ** 0.95)
        seed_total = rrf[seed_path]
        per_nbr_boost: dict[str, float] = {}
        per_nbr_wiki: set[str] = set()

        for nbr, rel_type, w in adj.get(seed_path, []):
            if nbr not in candidates or nbr == seed_path or nbr in body_conflicted:
                continue
            if rel_type == "wikilink":
                delta = 0.018 * w * wiki_hub
                max_b = 0.026 * wiki_hub
                per_nbr_wiki.add(nbr)
            else:
                delta = 0.012 * w * other_hub
                max_b = 0.018 * other_hub
            per_nbr_boost[nbr] = min(max_b, per_nbr_boost.get(nbr, 0.0) + delta)
            label = "双链图谱" if rel_type == "wikilink" else ("共同人物" if rel_type == "shared_person" else "同一人生章节")
            if label not in reasons[nbr]:
                reasons[nbr].append(label)

        for nbr, boost in per_nbr_boost.items():
            graph_boost[nbr] += boost
            # Focused explicit wikilinks bypass weak-tail pruning: tight 1-2 link leaves stay
            # visible for graph 1-hop recall (except redundant named-person or somatic padding),
            # while broader 3-4 link hubs require minimal query affinity.
            nbr_is_named_rel = bool(explicit_query_people & relation_names_by_path.get(nbr, set()))
            nbr_has_affinity = (
                (not semantic_available and lex_scores.get(nbr, 0.0) > 0)
                or sem_scores.get(nbr, 0.0) >= max(0.45, top_sem - 0.11)
                or lex_scores.get(nbr, 0.0) >= 2.5
            )
            tight_leaf_ok = wiki_deg <= 2 and boost >= 0.014 and not nbr_is_named_rel and not q_body_parts
            if nbr in per_nbr_wiki and wiki_deg <= 4 and boost >= 0.010 and (tight_leaf_ok or nbr_has_affinity):
                focused_graph_neighbors.add(nbr)
            # A graph-boosted neighbor with weaker direct score must never overtake its own seed.
            if direct_rrf[nbr] < direct_rrf[seed_path]:
                cap = seed_total * 0.94
                seed_cap[nbr] = max(seed_cap.get(nbr, 0.0), cap)

        # Follow outgoing explicit wikilinks from strong seeds to `03-重要关系/` profiles so
        # obliquely referenced experiences carry their linked person context (ranked below the
        # seed). When the query ALREADY names that person explicitly or is a somatic query with
        # a single strong experience hit, require real direct relevance so we do not pad noise.
        seed_cat = candidates[seed_path]["category"]
        seed_rel_links = [
            dst for dst in dict.fromkeys(out_wikilinks.get(seed_path, []))
            if dst != seed_path and candidates[dst]["category"] == "03-重要关系" and dst not in body_conflicted
        ]
        if seed_cat == "04-决策实验室" and len(seed_rel_links) > 1:
            seed_rel_links = []
        seed_rel_links.sort(
            key=lambda p: (sem_scores.get(p, 0.0), lex_scores.get(p, 0.0), candidates[p]["importance"]),
            reverse=True,
        )
        for rel_dst in seed_rel_links[:2]:
            rel_sim = sem_scores.get(rel_dst, 0.0)
            rel_lex = lex_scores.get(rel_dst, 0.0)
            rel_named_in_query = bool(explicit_query_people & relation_names_by_path.get(rel_dst, set()))
            # Skip redundant relation profile padding when the query already names the person or
            # is a pure somatic feeling query (unless the relation doc itself has strong relevance).
            if rel_named_in_query and (
                (semantic_available and rel_sim < max(0.52, top_sem - 0.06))
                or (not semantic_available and rel_lex < 3.0)
            ):
                continue
            if q_body_parts and rel_dst not in core_bridged and (
                (semantic_available and rel_sim < max(0.52, top_sem - 0.06))
                or (not semantic_available and rel_lex < 3.0)
            ):
                continue
            if semantic_available and rel_sim < SEMANTIC_RRF_FLOOR and rel_lex <= 0:
                continue
            linked_relation_neighbors.add(rel_dst)
            graph_boost[rel_dst] = max(graph_boost[rel_dst], 0.016)
            if direct_rrf[rel_dst] < direct_rrf[seed_path]:
                rel_cap = seed_total * 0.88
                seed_cap[rel_dst] = max(seed_cap.get(rel_dst, 0.0), rel_cap)
            if "双链人物补充" not in reasons[rel_dst]:
                reasons[rel_dst].append("双链人物补充")

        # Oblique relation -> linked experience expansion: when an oblique query identifies a
        # person profile (`03-重要关系/`), surface its best matching linked experience.
        if seed_cat == "03-重要关系" and (has_oblique_person_cue or seed_path == oblique_rel_seed):
            rel_exp_links = [
                dst for dst in dict.fromkeys(out_wikilinks.get(seed_path, []))
                if dst != seed_path and candidates[dst]["category"] == "02-经历与感受" and dst not in body_conflicted
            ]
            if rel_exp_links:
                # Prefer earliest event when query uses onboarding/first-time temporal cues
                early_cue = bool(re.search(r"(?:刚去|刚入职|第一周|第一次|头一回|初次|起初|最早|刚进|刚到)", query_stripped))
                def _exp_key(ep: str) -> tuple[float, float, str]:
                    e_sim = sem_scores.get(ep, 0.0)
                    e_lex = lex_scores.get(ep, 0.0)
                    et = candidates[ep]["event_time"] or "9999-99-99"
                    early_bonus = 0.08 if (early_cue and et != "9999-99-99") else 0.0
                    # Invert date slightly when early_cue is present so earlier dated events win ties
                    date_order = -int(et[:4]) if (early_cue and et[:4].isdigit()) else 0
                    return (e_sim + min(e_lex, 8.0) * 0.015 + early_bonus, float(date_order), ep)
                rel_exp_links.sort(key=_exp_key, reverse=True)
                best_exp = rel_exp_links[0]
                if not semantic_available or sem_scores.get(best_exp, 0.0) >= 0.36 or lex_scores.get(best_exp, 0.0) > 0:
                    oblique_event_neighbors.add(best_exp)
                    graph_boost[best_exp] = max(graph_boost[best_exp], 0.028)
                    if "人物关联经历" not in reasons[best_exp]:
                        reasons[best_exp].append("人物关联经历")

    for nbr, boost in graph_boost.items():
        if boost > 0:
            new_score = rrf[nbr] + boost
            if nbr in seed_cap:
                new_score = min(new_score, seed_cap[nbr])
            rrf[nbr] = max(rrf[nbr], new_score)

    ranked_candidates = sorted(
        rrf.items(),
        key=lambda x: (x[1], candidates[x[0]]["importance"], candidates[x[0]]["mtime"]),
        reverse=True,
    )

    # --- Dynamic Relevance Cutoff (avoid stuffing top_k with low-relevance noise) ---
    top_lex_score = max(lex_scores.values()) if lex_scores else 0.0
    strong_lex_min = max(7.5, top_lex_score * 0.65) if is_long_query else max(5.5, top_lex_score * 0.55)
    if min_relevance and ranked_candidates:
        kept: list[tuple[str, float]] = []
        top1_path, top1_score = ranked_candidates[0]
        top1_sem = sem_scores.get(top1_path, 0.0)
        high_conf_top1 = semantic_available and top1_sem >= 0.60
        sem_margin = 0.055 if high_conf_top1 else 0.075
        weak_tail_ratio = 0.74 if high_conf_top1 else 0.70

        for idx, (path, score) in enumerate(ranked_candidates):
            if score <= 0:
                continue
            sim = sem_scores.get(path, 0.0)
            lex = lex_scores.get(path, 0.0)
            has_core_bridge = path in core_bridged
            has_focused_graph = (
                path in focused_graph_neighbors
                or path in linked_relation_neighbors
                or path in oblique_event_neighbors
            )
            has_year = path in year_matched

            if path in body_conflicted and idx > 0:
                continue

            if semantic_available:
                strong_sem = sim >= max(SEMANTIC_RELEVANT_MIN, top_sem - sem_margin) if top_sem >= 0.56 else sim >= SEMANTIC_RELEVANT_MIN
                strong_lex = lex >= strong_lex_min and sim >= max(0.42, top_sem - 0.12)
                has_signal_match = (
                    (path in body_matched and sim >= SEMANTIC_RRF_FLOOR)
                    or (path in clause_top_matches and sim >= SEMANTIC_RRF_FLOOR)
                    or (rare_hits.get(path, 0) >= 3 and sim >= max(0.44, top_sem - 0.12))
                )
                if idx > 0 and not (strong_sem or strong_lex or has_focused_graph or has_year or has_signal_match or has_core_bridge):
                    continue
                if idx > 0 and top1_score > 0:
                    weak_tail = (
                        score < top1_score * weak_tail_ratio
                        and not has_focused_graph
                        and not has_year
                        and not has_signal_match
                        and not has_core_bridge
                    )
                    if weak_tail:
                        continue
            else:
                # Lexical-only mode (embedding: disabled): keep any real lexical hit or focused
                # graph neighbor, only trimming pure zero-lexical weak tails.
                has_signal_match = path in body_matched or path in clause_top_matches
                if idx > 0 and top1_score > 0 and lex == 0 and not has_focused_graph and not has_year and not has_signal_match and not has_core_bridge:
                    continue
                if idx > 0 and top1_score > 0 and score < top1_score * 0.35 and not has_focused_graph and not has_year and not has_signal_match and not has_core_bridge:
                    continue
            kept.append((path, score))

        if not kept:
            # Safe fallback: keep top-1 if it still has a minimal signal (never return empty on real hits)
            best_p, best_sc = ranked_candidates[0]
            if best_sc > 0 and (
                sem_scores.get(best_p, 0.0) >= 0.32
                or lex_scores.get(best_p, 0.0) > 0
                or best_p in year_matched
                or best_p in focused_graph_neighbors
                or best_p in linked_relation_neighbors
                or best_p in core_bridged
            ):
                kept = [(best_p, best_sc)]
        ranked_all = kept[:top_k]
        # If an explicitly wikilinked relationship profile survived cutoff but sat beyond top_k,
        # keep it if top_k has a non-direct tail slot or fewer than top_k items.
        if linked_relation_neighbors and len(kept) > top_k:
            present = {p for p, _ in ranked_all}
            for rel_p, rel_sc in kept[top_k:]:
                if rel_p in linked_relation_neighbors and rel_p not in present:
                    # Replace the weakest non-seed item only if it has no direct semantic/signal dominance
                    if (
                        len(ranked_all) >= 2
                        and ranked_all[-1][0] not in {s for s, _ in chosen_seeds}
                        and ranked_all[-1][0] not in linked_relation_neighbors
                        and ranked_all[-1][0] not in core_bridged
                    ):
                        ranked_all[-1] = (rel_p, rel_sc)
                        present.add(rel_p)
                        break
    else:
        ranked_all = [(p, sc) for p, sc in ranked_candidates if sc > 0][:top_k] or ranked_candidates[:top_k]

    results = []
    for path, final_score in ranked_all:
        d = candidates[path]
        try:
            doc = store.read_doc(path)
        except Exception:
            continue
        doc_chunks = chunks_by_path.get(path) or []
        c_sims = chunk_sem_by_path.get(path) or [0.0] * len(doc_chunks)
        c_lex = chunk_lex_by_path.get(path) or [0.0] * len(doc_chunks)
        ranked_chunk_indices = sorted(
            range(len(doc_chunks)),
            key=lambda i: (
                (c_sims[i] if i < len(c_sims) else 0.0) * 2.0
                + min(c_lex[i] if i < len(c_lex) else 0.0, 12.0) * 0.15
            ),
            reverse=True,
        )
        matched_headings: list[str] = []
        for ci in ranked_chunk_indices[:3]:
            h = str(doc_chunks[ci].get("heading") or "").strip()
            if h and h not in matched_headings:
                matched_headings.append(h)
        excerpt = _build_hit_excerpt(
            doc,
            doc_chunks,
            ranked_chunk_indices,
            allow_sensitive=allow_sensitive,
            max_chars=EXCERPT_MAX_CHARS,
        )
        hit_reasons = list(reasons[path])
        if len(doc_chunks) > 1 and matched_headings:
            hit_reasons.append(f"命中段落：{matched_headings[0]}")
        results.append(
            {
                "doc": doc,
                "score": round(final_score, 4),
                "semantic": round(sem_scores.get(path, 0.0), 3),
                "reasons": hit_reasons[:3] or [f"显著性 {d['importance']}/10"],
                "matched_sections": matched_headings,
                "excerpt": excerpt,
            }
        )
    return results


def get_index_stats() -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total, SUM(CASE WHEN embedding_dim > 0 THEN 1 ELSE 0 END) AS embedded, MAX(embedding_model) AS model, MAX(indexed_at) AS last_sync FROM doc_index"
        ).fetchone()
        edges = conn.execute("SELECT COUNT(*) AS c FROM graph_edges").fetchone()["c"]
    return {
        "total_docs": int(row["total"] or 0),
        "embedded_docs": int(row["embedded"] or 0),
        "embedding_model": row["model"] or "尚未构建",
        "last_sync": row["last_sync"] or "",
        "graph_edges": int(edges or 0),
    }


def get_timeline(
    store: MemoryStore,
    *,
    start_date: str = "",
    end_date: str = "",
    allow_sensitive: bool = False,
) -> list[dict[str, Any]]:
    sync_vault_index(store)
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT rel_path, title, category, category_label, privacy, importance,
                   event_time, recorded_at, valid_from, invalid_at, superseded_by,
                   emotions_json, people_json, body_text
            FROM doc_index
            WHERE category IN ('01-人生章节', '02-经历与感受', '04-决策实验室', '05-认知演进与反思')
            ORDER BY CASE WHEN event_time != '' THEN event_time ELSE recorded_at END DESC, importance DESC
            """
        ).fetchall()

    items = []
    for r in rows:
        d = dict(r)
        if d["privacy"] == "sensitive" and not allow_sensitive:
            continue
        t = d["event_time"] or d["recorded_at"]
        if start_date and t and t < start_date:
            continue
        if end_date and t and t > end_date:
            continue
        try:
            emos = [e.get("name", "") for e in json.loads(d["emotions_json"]) if isinstance(e, dict) and e.get("name")]
        except Exception:
            emos = []
        try:
            people = json.loads(d["people_json"])
        except Exception:
            people = []
        items.append(
            {
                "path": d["rel_path"],
                "title": d["title"],
                "category": d["category"],
                "category_label": d["category_label"],
                "event_time": d["event_time"],
                "recorded_at": d["recorded_at"],
                "valid_from": d["valid_from"],
                "invalid_at": d["invalid_at"],
                "superseded_by": d["superseded_by"],
                "importance": d["importance"],
                "privacy": d["privacy"],
                "emotions": emos,
                "people": people,
                "snippet": re.sub(r"\s+", " ", d["body_text"].strip())[:140],
            }
        )
    return items


def get_knowledge_graph(store: MemoryStore, allow_sensitive: bool = False) -> dict[str, Any]:
    sync_vault_index(store)
    with get_conn() as conn:
        docs = conn.execute(
            "SELECT rel_path, title, category, category_label, importance, privacy, emotions_json FROM doc_index"
        ).fetchall()
        edges = conn.execute(
            "SELECT src_path, dst_key, dst_path, relation_type, weight FROM graph_edges WHERE dst_path != ''"
        ).fetchall()

    allowed = set()
    nodes = []
    for r in docs:
        if r["privacy"] == "sensitive" and not allow_sensitive:
            continue
        allowed.add(r["rel_path"])
        try:
            emos = [e.get("name", "") for e in json.loads(r["emotions_json"]) if isinstance(e, dict) and e.get("name")]
        except Exception:
            emos = []
        nodes.append(
            {
                "id": r["rel_path"],
                "title": r["title"],
                "category": r["category"],
                "category_label": r["category_label"],
                "importance": r["importance"],
                "emotions": emos,
            }
        )

    links = []
    seen_pairs = set()
    for e in edges:
        if e["src_path"] in allowed and e["dst_path"] in allowed:
            pair = tuple(sorted([e["src_path"], e["dst_path"]])) + (e["relation_type"],)
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                links.append(
                    {
                        "source": e["src_path"],
                        "target": e["dst_path"],
                        "label": e["dst_key"],
                        "relation_type": e["relation_type"],
                        "weight": e["weight"],
                    }
                )
    return {"nodes": nodes, "edges": links}
