from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from .memory_store import MemoryDoc, MemoryStore, strip_private_blocks
from .onboarding import build_interview_slot_guidance

# Messages taken from an ad-hoc extraction request that has no stored session history.
EXTRACTION_LEGACY_WINDOW = 16
# Background (already processed) messages are context only; long replies are cut to this.
EXTRACTION_BACKGROUND_CHARS = 600

MODE_INSTRUCTIONS: dict[str, str] = {
    "chat": (
        "【当前激活模式：💬 日常倾诉与情绪陪伴】\n"
        "- 优先倾听、共情、帮我理清思绪与真实感受，不急于说教；\n"
        "- 若联想到我过往的真实经历或情绪模式，自然引用 [[路径]] 帮我看见规律；\n"
        "- 话题自然展开后，如有值得沉淀的经历或情绪，可在结尾轻声提示我点击「✨ 提炼记忆提案」做半自动确认入库。"
    ),
    "decision": (
        "【当前激活模式：🧭 9 步反讨好决策顾问】\n"
        "严格按协议中的 9 步决策流程输出：\n"
        "1) 问题重述与判断标准；2) 结合 00-核心自我 价值观/底线/模式；3) 引用高显著历史经历；\n"
        "4) 回溯同类历史决策；5) 至少 3 个选项（必含「暂缓/不做决定」与「低成本小步试错」）；\n"
        "6) 价值观体检与红线/情绪干扰警告；\n"
        "7) 强制反方（Critic）：至少引用 1 条过往失败/后悔/消耗经历（无记录则明确声明）、提出 1 个反对我当前倾向的强论点、明确区分「事实 / 推断 / 价值判断」；\n"
        "8) 排序建议 + [[文件]] 证据引用 + 不确定性 + 1 周内最小验证动作；\n"
        "9) 提示我点击「✨ 提炼记忆提案」将本次推演半自动建档至 04-决策实验室/进行中/。"
    ),
    "interview": (
        "【当前激活模式：🎙️ 冷启动深度访谈（槽位感知孵化）】\n"
        "- 每次只问 1～2 个温和、具体、有画面感的问题，绝不一次丢一长串问卷；\n"
        "- 严格参考下方「当前核心自我档案体检」，优先围绕标注为 ⬜ 空白 或 🟡 待充实 的维度循序渐进地了解我；\n"
        "- 先用 1～2 句真诚回应我上一轮说的细节或情绪，再自然切入下一个小问题；\n"
        "- 每聊出足够素材（覆盖 1～2 个核心维度或一段深刻经历）后，提醒我可以点「✨ 提炼记忆」把聊出来的内容半自动写入核心档案和经历库。"
    ),
    "reflect": (
        "【当前激活模式：🔍 周期反思与收件箱整理】\n"
        "- 结合收件箱（99-收件箱/inbox.md）和近期经历，帮我提炼高频情绪、触发因素、能量充能/消耗来源、新旧观点变化；\n"
        "- 指出哪些内容值得归档为正式事件、哪些值得更新进 00-核心自我/ 或追加到 05-认知演进与反思/观点演变日志.md。"
    ),
}


def build_chat_system_prompt(
    store: MemoryStore,
    mode: str,
    core_docs: list[MemoryDoc],
    retrieved_docs: list[MemoryDoc],
    allow_sensitive: bool = False,
    focus_slot: str | None = None,
    hit_excerpts: dict[str, str] | None = None,
) -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    protocol = store.read_protocol_prompt()
    mode_block = MODE_INSTRUCTIONS.get(mode, MODE_INSTRUCTIONS["chat"])

    sections = [
        f"当前日期：{today}",
        protocol,
        (
            "补充表达与证据忠实守则：\n"
            "1. 性别中性：当记忆库与当前对话未明确说明某人的性别时，请直接用姓名或称呼指代，不要臆测使用「他」或「她」。\n"
            "2. 引用只指向本轮可见文件：只能把下方「一、核心自我档案」或「二、本次召回的历史记忆」中实际展示的文件路径当作已查阅依据引用；"
            "如果某个文件名只出现在核心自我正文的 `[[双链]]` 里、但本次并未召回该文件原文，只可说明依据来自对应核心自我文件，严禁把未召回的文件当作已核对出处。\n"
            "3. 多轮防自我污染（区分原文与建议）：复述用户的截止日期、金额、口径或原话时，严格以记忆库原文为准；"
            "绝不把顾问自己在前几轮对话中提出的建议提醒日、估算或行动提议混写成用户原本记录的期限或约定（例如明确区分「对方希望的答复期限」与「顾问建议提前设置的提醒日」）。\n"
            "4. 克制无依据补写：复述身体感受或历史经历时，只陈述材料中确有记载的细节，不擅自补充未记录的持续时长、频率（如「咬紧一阵」「每次都这样」）或未自述的情绪标签。"
        ),
        "---",
        mode_block,
    ]
    if mode == "interview":
        sections.append(build_interview_slot_guidance(store, focus_slot=focus_slot))
    sections.append("---")
    sections.append("## 一、我的核心自我档案（00-核心自我，全量常驻记忆）")
    if core_docs:
        for doc in core_docs:
            sanitized = store.sanitize_for_llm(doc, allow_sensitive=allow_sensitive)
            sections.append(f"### [[{doc.rel_path}]]（{doc.title}）\n{sanitized[:2500]}")
    else:
        sections.append("（核心自我档案暂为空，可温和引导用户通过冷启动访谈逐步建立。）")

    sections.append("## 二、本次按相关性与显著性召回的历史记忆")
    if retrieved_docs:
        for doc in retrieved_docs:
            custom_excerpt = (hit_excerpts or {}).get(doc.rel_path)
            if custom_excerpt and not (doc.privacy == "sensitive" and not allow_sensitive):
                body_view = strip_private_blocks(custom_excerpt)[:2600]
            else:
                body_view = store.sanitize_for_llm(doc, allow_sensitive=allow_sensitive)[:2400]
            sections.append(
                f"### [[{doc.rel_path}]]（{doc.category_label} | 发生时间:{doc.event_time or '未知'} | 显著性:{doc.importance}/10）\n"
                f"{body_view}"
            )
    else:
        sections.append("（记忆库中暂未检索到历史事件，请诚实告知暂无历史证据，严禁编造。）")

    return "\n\n".join(sections)


def build_extraction_prompts(
    store: MemoryStore,
    messages: list[dict[str, Any]],
    existing_paths: list[str],
    allow_sensitive: bool = False,
    *,
    background: list[dict[str, Any]] | None = None,
) -> tuple[str, list[dict[str, str]]]:
    """Build the extraction prompt.

    ``messages`` are the **new** messages to extract from; each may carry an ``id`` (the
    stored message id, or a positional id for ad-hoc requests). ``background`` are earlier,
    already-processed messages shown only so the model understands the context.
    """
    today = datetime.now().strftime("%Y-%m-%d")
    core_docs = store.load_core_self(allow_sensitive=allow_sensitive)
    core_preview = "\n\n".join(
        f"### {d.rel_path}\n{store.sanitize_for_llm(d, allow_sensitive=allow_sensitive)[:1200]}"
        for d in core_docs
    )
    if all(m.get("id") for m in messages):
        numbered = list(messages)
    else:  # ad-hoc request without stored ids: keep the legacy recent window, number by position
        numbered = [dict(m, id=idx + 1) for idx, m in enumerate(messages[-EXTRACTION_LEGACY_WINDOW:])]
    background = background or []

    system_prompt = f"""你是个人成长记忆库的「结构化记忆整理引擎」。当前日期是 {today}。
你的任务是阅读用户的最近对话，提炼出**真正值得长期保存的记忆变更提案**（供用户半自动审核确认后写入 Markdown 文件）。

对话分为两部分，每条消息前都有消息编号 `[#编号]`：
- 【背景消息】：之前已经提炼过的旧消息，**只用来帮助理解上下文**，严禁从中提取新的记忆提案（其中的内容已经处理过）。
- 【新消息】：本次需要提炼的消息，**只能从这里提取**。
每条提案必须给出 `source_message_ids`：支撑这条提案的【新消息】编号数组（整数）。如果某条信息只出现在背景消息里、新消息没有新增内容，就不要为它生成提案。

严格遵守以下规则：
1. 只提取有实质价值的经历、真实情绪感受、重要人物、人生章节、重大决策推演或核心认知变化；闲聊废话不要硬凑提案（如果没有值得保存的内容，返回空数组 `[]`）。
2. **发言人归属与忠于原话（严禁歪曲立场）**：
   - 用户的立场、底线、条件、行动计划**只能提炼自 `[#编号]【我】` 的原话**；`【顾问】` 的转述、算法、假设或建议，未经用户明确采纳，**严禁**写成用户已确认的结论或行动计划（若确需记录，必须显式注明「顾问建议，待用户确认」）。
   - 严禁改变条件的逻辑性质（例如用户说「仅有签字权还不够」，绝不能写成「签字权不是必要条件」）；单方提出的期限（如「对方希望 16 号前答复」）不要写成「双方约定」。
   - 不写多余的防御性元话术（例如不要写「未提及当时情绪」「不据此认定为惯常反应」这类审计评语）。
3. 目标路径规范（必须使用相对路径，以 `.md` 结尾）：
   - 经历与感受：`02-经历与感受/{today[:4]}/YYYY-MM-DD-简短标题.md`（若记录多年前的事，年份目录与前缀用事件发生年份，并填准 `event_time` 与 `recorded_at: {today}`）
   - **日期按今天（{today}）锚定，不要沿用别的日期的年份**：用户说「11月26号」「上周二」而没说年份时，取不晚于今天的最近那一天；「去年/前年/明年」按今天换算。同一句话里另一件事带了年份（如「2024年11月12号……11月26号……」），不能把那个年份套到没写年份的日期上。年份确实拿不准时，仍按上面的规则取最近的过去日期，并在 frontmatter 加 `event_time_confidence: inferred`，正文注明「年份是推算的」。**如果用户只说了「最近 / 前阵子 / 之前」而没有任何具体日期**，`event_time` 留空（`""` 或 `null`）、只填 `recorded_at: {today}`，不要把记录日冒充事件发生日。
   - 重要人物：`03-重要关系/规范姓名.md`（文件名优先直接用人物姓名，如 `03-重要关系/沈秋梅.md`，不要把「妈妈」「前同事」等称呼拼在姓名前面；关系称呼写在标题或正文中）
   - 人生章节：`01-人生章节/YYYY-YYYY-章节名.md`
   - 进行中决策：`04-决策实验室/进行中/{today}-决策简称.md`
   - 核心自我更新：`00-核心自我/identity.md` / `values.md` / `patterns.md` / `boundaries.md` / `goals.md`：
     - **所有核心自我文件（无论新建或更新）必须带 YAML frontmatter（至少含 `title` 和 `privacy: private`），并统一使用 `## ` 作为一级分节标题**；
     - 更新已有文件时 `action` 用 `"update"`，完整保留所有既有分节并在相应小节融合更新，不抹除历史；
     - `identity.md` 应保留用户自述的称呼偏好、年龄、所在城市、工作角色及现职收入/关键生活基线；
     - `patterns.md` 每条模式按「触发情境 → 当下习惯反应与原话 → 事后觉察（如有）→ 应对做法（如有）」记录，**新增应对做法时必须完整保留原有的行为模式**，绝不用应对做法替换原模式；
     - **核心自我必须同步落位且自包含关键锚点（不能只写抽象口号再甩一个双链）**：当用户在讨论决策或讲述经历时明确表达了①硬性红线/绝不接受的条件/资金或时间底线（→ `00-核心自我/boundaries.md`）、②反复出现的行为习惯/情绪触发反应/决策卡点（→ `00-核心自我/patterns.md`）、③长期坚持的价值观与取舍原则（→ `00-核心自我/values.md`），**必须同步生成对应 `00-核心自我/` 文件的更新提案**；每条核心规则除了写清原则本身，还必须**用 1 句自包含其关键锚定事实**（例如关键金额/分摊口径、特定对象姓名、标志性实证或当下具体表现），再用 `[[双链]]` 指向关联经历或决策，绝不能把核心数字、对象或例证全部留到关联文件里、让核心自我只剩一句空泛概括。同一小节内同一个 `[[双链]]` 只列一次，不要重复。
   - 观点演变：`05-认知演进与反思/观点演变日志.md`（action 用 `"append"`）
   - **具体事件一律新建经历文件**：用户讲述的一件**已经实际发生过的具体事件**（有日期/时间、人物、真实经过或当时感受，如“今天某某帮我做了某事，我很惊喜，帮我记下来”），必须生成 `create` 到 `02-经历与感受/` 的提案；**严禁**把冗长的事件经过直接堆进 `00-核心自我/` 文件，也不要把没有独立事件的未来设想或创作愿望硬拆成 `02-经历与感受/`（这类内容应写入 `00-核心自我/goals.md` 或对应核心文件）。只有当这件事让价值观/底线/模式/身份/目标出现了**新的**变化时，才另外给核心自我文件一条 update，写出含关键锚点的精炼结论并用 `[[经历文件路径]]` 引用这件事。
4. 情绪必须是一等公民：凡是 `02-经历与感受/` 文档，YAML Frontmatter 必须包含 `id`、`title`、`event_time`、`recorded_at`、`type`、`importance`（1-10）、`people`（**只填除用户本人以外的其他人物规范姓名**，如 `["沈秋梅", "周楠"]`，**严禁写入用户自己的名字或「我」**，也不要把称呼拼在姓名前面）、`emotions`（数组，含 `name`、`intensity`、`valence`、`trigger`、`body`、`thought`；**用户未自评情绪强度时 `intensity` 必须填 `null`，不要自行估分**；身体感受如「肩膀松了」「胃里发紧」「耳朵发烫」务必如实填入 `body`）、`privacy`（默认 `"private"`）、`source: chat`，正文必须包含 `## 发生了什么`、`## 我当时怎么想 & 什么感受`、`## 现在回看`、`## 关键观察 (Observations)`（带 `- [感受]` 等标签）和 `## 关联记忆 (Relations)`（带 `[[双链]]`）。
5. 仅输出**纯 JSON**，不要包裹多余解释文字，格式如下：
{{
  "proposals": [
    {{
      "action": "create",
      "path": "02-经历与感受/2026/2026-11-21-示例.md",
      "title": "简短清晰标题",
      "summary": "2-3行精简说明：记录什么事、核心情绪是什么、为什么值得存入记忆库",
      "importance": 8,
      "emotions": ["焦虑", "释然"],
      "relations": ["00-核心自我/values"],
      "privacy": "private",
      "evidence": "触发本条记录的用户原话要点",
      "source_message_ids": [12, 14],
      "content": "完整规范的 Markdown 内容（含 YAML frontmatter）"
    }}
  ]
}}

当前已有文件列表（供双链引用或决定 update/append）：
{chr(10).join('- ' + p for p in existing_paths[:80])}

当前核心自我文件内容参考：
{core_preview}
"""

    def render(m: dict[str, Any], limit: int | None = None) -> str:
        content = str(m.get("content", ""))
        if limit and len(content) > limit:
            content = content[:limit] + "……（已截断）"
        return f"[#{m['id']}]【{'我' if m.get('role') == 'user' else '顾问'}】：{content}"

    parts = []
    if background:
        parts.append(
            "【背景消息】（已提炼过，仅供理解上下文，不要从中提取）\n\n"
            + "\n\n".join(render(m, EXTRACTION_BACKGROUND_CHARS) for m in background)
        )
    parts.append("【新消息】（只从这里提取）\n\n" + "\n\n".join(render(m) for m in numbered))
    user_messages = [
        {
            "role": "user",
            "content": "请从下面对话的【新消息】中提炼值得保存的记忆提案，并严格返回 JSON：\n\n" + "\n\n".join(parts),
        }
    ]
    return system_prompt, user_messages


def parse_proposals_json(raw_text: str) -> list[dict[str, Any]]:
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        start_obj = cleaned.find("{")
        start_arr = cleaned.find("[")
        starts = [i for i in (start_obj, start_arr) if i != -1]
        if starts:
            cleaned = cleaned[min(starts) :]
            end_obj = cleaned.rfind("}")
            end_arr = cleaned.rfind("]")
            end = max(end_obj, end_arr)
            if end != -1:
                cleaned = cleaned[: end + 1]

    data = json.loads(cleaned)
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict) and isinstance(data.get("proposals"), list):
        return [item for item in data["proposals"] if isinstance(item, dict)]
    return []


def build_interview_kickoff_prompts(
    store: MemoryStore,
    *,
    focus_slot: str | None = None,
    allow_sensitive: bool = False,
) -> tuple[str, list[dict[str, str]]]:
    """Build prompts for advisor-initiated opening message in cold-start interview."""
    core_docs = store.load_core_self(allow_sensitive=allow_sensitive)
    system_prompt = build_chat_system_prompt(
        store,
        "interview",
        core_docs,
        [],
        allow_sensitive=allow_sensitive,
        focus_slot=focus_slot,
    )
    user_messages = [
        {
            "role": "user",
            "content": (
                "（系统内部触发：用户刚刚开启了一次「冷启动访谈」希望你主动破冰，请不要提及这条系统触发说明。"
                "请直接以温和、克制、真诚的语气向用户打个简短招呼，说明你们会循序渐进地互相了解，并紧扣上方档案体检里最优先的维度提出 1～2 个轻松、有画面感的问题，全文控制在 180 字以内。）"
            ),
        }
    ]
    return system_prompt, user_messages


def build_import_extraction_prompts(
    store: MemoryStore,
    batch_text: str,
    source_label: str,
    existing_paths: list[str],
    allow_sensitive: bool = False,
) -> tuple[str, list[dict[str, str]]]:
    """Build prompts that synthesize external Agent memories (ChatGPT/Claude/Mem0/PAM/MD) into our vault schema."""
    today = datetime.now().strftime("%Y-%m-%d")
    core_docs = store.load_core_self(allow_sensitive=allow_sensitive)
    core_preview = "\n\n".join(
        f"### {d.rel_path}\n{store.sanitize_for_llm(d, allow_sensitive=allow_sensitive)[:1200]}"
        for d in core_docs
    ) or "（当前核心自我档案为空）"

    safe_batch = strip_private_blocks(batch_text)

    system_prompt = f"""你是个人成长记忆库的「跨 Agent 记忆迁移编译引擎」。当前日期是 {today}，导入来源是「{source_label}」。
你的任务是阅读用户从其他 AI / Agent 导入的记忆或历史对话片段，**去噪、去重、合并**，提炼出真正值得长期保存在本地成长决策顾问记忆库中的结构化变更提案（供用户逐条审核 Diff 后确认写入）。

严格遵守以下规则：
1. **高信噪比去噪**：彻底忽略一次性代码报错、语法查询、翻译、纯百科问答或无实质个人信息的闲聊；只提炼真正反映用户是谁、价值观、红线底线、情绪/决策模式、阶段目标、重要人物、高显著经历或认知演进的内容。如果没有值得沉淀的内容，返回 `{{"proposals": []}}`。
2. **与现有档案平滑融合（防重复覆盖）**：
   - 先对照下方「当前核心自我文件内容参考」和「当前已有文件列表」；
   - 若要更新已存在的 `00-核心自我/*.md`，`action` 必须用 `"update"`，**完整保留原有内容**并在对应小节或新增小节中自然融合新信息，绝不删抹已有记录；
   - 严禁编造素材中未提及的事实、日期或情绪。
3. **目标路径规范（必须相对路径且以 `.md` 结尾）**：
   - 核心自我：`00-核心自我/identity.md`（身份、阶段、沟通风格偏好）/ `values.md`（核心价值观）/ `boundaries.md`（底线红线）/ `patterns.md`（情绪与决策模式）/ `goals.md`（当下课题与目标）
   - 人生章节：`01-人生章节/YYYY-YYYY-章节名.md`
   - 经历与感受：`02-经历与感受/YYYY/YYYY-MM-DD-简短标题.md`（不知具体日期则用 `YYYY-01-01` 并在正文注明大致时间；YAML Frontmatter 必须包含 `title`、`event_time`、`recorded_at: {today}`、`importance`、`people`、`emotions`、`privacy: private`、`source: import`、`imported_from: "{source_label}"`）
   - 重要人物：`03-重要关系/人物称呼.md`
   - 过往或进行中决策：`04-决策实验室/进行中/{today}-决策简称.md` 或 `04-决策实验室/已复盘/YYYY-MM-DD-决策简称.md`
   - 观点演变：`05-认知演进与反思/观点演变日志.md`（`action` 用 `"append"`）
4. **隐私保护**：所有提案默认 `privacy: "private"`；绝不把密码、密钥、银行卡号或证件号写入内容。
5. **仅输出纯 JSON**，不要包裹额外解释文字，格式如下：
{{
  "proposals": [
    {{
      "action": "create",
      "path": "00-核心自我/identity.md",
      "title": "核心身份与沟通偏好",
      "summary": "2-3行说明：从外部记忆中提炼出哪些关于用户背景或偏好的信息",
      "importance": 9,
      "emotions": [],
      "relations": ["00-核心自我/values"],
      "privacy": "private",
      "evidence": "触发本条提案的外部记忆原话/片段要点",
      "content": "完整规范的 Markdown 内容（含 YAML frontmatter，标注 source: import）"
    }}
  ]
}}

当前已有文件列表（供双链引用或决定 update/append）：
{chr(10).join('- ' + p for p in existing_paths[:80]) or '（暂无已有记忆文件）'}

当前核心自我文件内容参考：
{core_preview}
"""

    user_messages = [
        {
            "role": "user",
            "content": (
                f"以下是用户从「{source_label}」导出的记忆/对话素材，请按规范去噪提炼为结构化记忆提案 JSON：\n\n"
                f"{safe_batch}"
            ),
        }
    ]
    return system_prompt, user_messages
