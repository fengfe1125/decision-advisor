# Agent 开发者与维护指南 (`agent.md`)

> **项目名称**：成长决策顾问（Decision Advisor）  
> **当前版本**：`v0.50`\
> **核心定位**：Local-First 个人成长决策顾问与双时间轴长期记忆引擎（原生 macOS SwiftUI 客户端 + 内置/远程 VPS 双模 FastAPI 后端 + 4 路中文混合检索 + 官方 ChatGPT OAuth 订阅直连 & Remote MCP）

本文档面向参与本项目的 AI Coding Agent 与开发者，详细梳理**后端架构设计、核心模块职责、数据库与 API 规范**以及**目前程序的整体现状与运维工作流**。

---

## 〇、版本号规范与发版记录（每次修改必做）

> **一句话：每次修改都要升级版本号；用户没有指定版本号时，默认在当前版本上 +0.01。macOS 客户端与 VPS 后端共用同一个版本号，同步升级；发版后必须在 `changelogs/` 写一份版本变更记录。**

| 规则 | 说明 |
| :--- | :--- |
| 格式 | `X.YY`（两位小数），如 `0.12` → `0.13` → … → `0.99` → `1.00`；标签写作 `v0.13` |
| 默认步长 | 每个合入 `main` 的功能 / 修复 / 文档改动 PR **+0.01**；用户明确给出版本号（如“这次发 0.20”）时以用户为准 |
| 统一范围 | macOS 客户端（`CFBundleShortVersionString`）、VPS 后端（`GET /` 与 `/api/health` 返回的 `version`、MCP `serverInfo.version`）始终一致。只改了其中一端也一起升级 |
| 唯一真源 | `app/config.py` 中的 `APP_VERSION`。**不要手改各处**，统一执行 `./bump-version.sh`（默认 +0.01）或 `./bump-version.sh 0.20`，脚本会同步改写 `app/config.py`、`pyproject.toml`、`uv.lock`、`macos/build_app.sh` 与本文件顶部「当前版本」 |
| Build 号 | `CFBundleVersion` 由版本号自动推导（`0.13` → `13`，`1.00` → `100`），无需手改 |
| 一个 PR 一次 | 同一个功能分支只升级一次版本号；在分支内首次提交时执行 `./bump-version.sh`，PR 标题/描述中注明新版本号 |

发版与生效顺序（合并 PR 之后）：

1. **VPS**：在已合并的 `main` 上运行 `./deploy/deploy-vps.sh`，`/api/health` 应返回新版本号。
2. **本机 macOS**：`./macos/build_app.sh --install` 覆盖安装 `/Applications/成长决策顾问.app`（第 3 步的 `--package` 也会顺带安装，发版时可省略本步）。
3. **公开发布（供 App 内「检查更新」使用）**：`scripts/sync-mirror.sh decision-advisor --push` 同步镜像 → `./macos/build_app.sh --package` 生成 `macos/dist/DecisionAdvisor-v<X.YY>-macOS.zip` → 在 monorepo 打 `decision-advisor/v<X.YY>` 标签，在公开仓库打 `v<X.YY>` 标签并发布 Release，**附件名必须是 `DecisionAdvisor-v<X.YY>-macOS.zip`**（App 内更新器按此名称查找安装包，并用 GitHub 提供的 SHA-256 校验）。
4. **清理旧安装包**：Release 发布成功后，`macos/dist/` 里旧版本的 `DecisionAdvisor-v*-macOS.zip` 已无用（都已上传到对应 Release），只保留当前版本：
   ```bash
   find macos/dist -name 'DecisionAdvisor-v*-macOS.zip' ! -name "DecisionAdvisor-v$(./bump-version.sh --show)-macOS.zip" -delete
   ```

### 发版变更记录规范（`changelogs/`，每次发版必做）

每次版本更新并在发版（PR 合并 / 部署 VPS / 打标签）后，**必须**在独立目录 `changelogs/`（在 monorepo 中为 `apps/decision-advisor/changelogs/`）新增一份以版本号命名的记录文件 `changelogs/v<X.YY>.md`（如 `changelogs/v0.41.md`），并同步更新 `changelogs/README.md` 索引表：

- **命名规则**：`changelogs/v<X.YY>.md`，与 `APP_VERSION` 严格一致。
- **必填结构（四项缺一不可）**：
  1. **修改文件清单**：按「新增 / 修改 / 删除」逐一列出相对路径与简要作用。
  2. **新增内容（Added）**：新增的功能、模块、API 端点、页面入口、配置项或测试。
  3. **更新与改动（Changed）**：已有行为、界面交互、架构流程、配置或文档的调整说明。
  4. **修复与验证部署（Fixed & Verification）**：修复的问题、执行的测试命令与真实通过结果、VPS / 客户端 / 镜像发布状态。

---

## 一、目前程序的现状总览

当前项目已形成**「纯 API 后端 + 原生 macOS / iOS 客户端 + 24/7 远程 VPS + 独立测试后端与评测控制台 + 离线 Demo MVP」**完整闭环：

| 子系统 | 目录 / 位置 | 当前状态 | 关键现状说明 |
| :--- | :--- | :--- | :--- |
| **1. 核心纯 API 后端** | `app/` | ✅ **生产就绪** | 基于 FastAPI + SQLite (WAL) + FastEmbed (`BAAI/bge-small-zh-v1.5`)。**生产后端已下线内置 Web 页面**（`GET /` 仅返回服务状态 JSON），专注于提供 REST/SSE 接口、ChatGPT OAuth 2.0 登录与 Remote MCP 服务。 |
| **2. 原生 macOS / iOS 客户端** | `macos/`、`ios/` | ✅ **生产就绪** | Swift 6.0 + SwiftUI（macOS 14.0+ / iOS），内置对话、记忆与图谱、10 秒收件箱、模型与设置，连接 24/7 远程 VPS 后端（`https://decision.sakuramu.edu.kg`）。 |
| **3. 24/7 远程 VPS 服务** | `deploy/`<br/>主机 `murmur-new-vps` | ✅ **在线运行** | 部署于 VPS `/opt/decision-advisor`，由 `systemd` (`decision-advisor.service`) 守护在 `127.0.0.1:8789`，前端由 Caddy 提供自动 HTTPS 反代（`https://decision.sakuramu.edu.kg`），供 macOS / iOS 客户端与 ChatGPT Remote MCP 24/7 访问。 |
| **4. 测试后端与评测控制台** | `evals/`<br/>线上：`https://eval.sakuramu.edu.kg` | ✅ **在线运行** | 独立 `systemd` 服务（`decision-advisor-eval.service`，监听 `127.0.0.1:8791`），与生产数据完全隔离。提供 A/B 去重评测、JEV 评测、测试人物实验室（沙盒对话 + 剧本测试）、建档旅程（`/j` & `/m`）、全量导出、思维导图、GPT 生图与整体报告。 |
| **5. 记忆库唯一真源** | 本机 iCloud：`~/Library/Mobile Documents/com~apple~CloudDocs/决策`<br/>VPS：`/opt/decision-advisor/data/vault` | ✅ **双向可同步** | 100% 纯净 Markdown 文件，包含 8 大分类目录。Git 版本库（`.memory-git`）与状态库（`advisor_state.db`）物理外置，彻底杜绝 iCloud 同步冲突。支持通过 `./deploy/deploy-vps.sh --sync-vault` 推送至云端，或在客户端一键打包 `.zip` 备份回本机。 |
| **6. 离线交互式 Demo** | `demo-mvp/` | ✅ **独立归档** | 原 Web 前端已改造为零后端依赖、纯内存 Mock 数据的静态演示原型，直接打开 `demo-mvp/index.html` 即可体验完整交互。 |
| **7. 自动化测试套件** | `tests/` | ✅ **自动化测试** | 覆盖核心后端与检索/隐私/MCP（`test_app.py`）、MCP 写入守则/审计日志/撤销/记忆概览（`test_mcp_audit.py`）、多模型重试（`test_provider_retry.py`）、提案去重（`test_proposal_dedup.py`）、增量检查点与 JEV（`test_extraction_checkpoint.py` / `test_jev_gate.py`）、用量与日历统计（`test_usage_stats.py` / `test_chat_calendar.py`）、账号与图片（`test_accounts_status_images.py`）、评测控制台与全量导出（`test_eval_console.py` / `test_eval_export.py`）。 |
| **8. 发版变更记录** | `changelogs/` | ✅ **随版维护** | 每次版本更新与发版后在 `changelogs/v<X.YY>.md` 归档修改文件清单、新增内容、更新改动、修复与验证部署记录。 |

---

## 二、后端架构深度解析 (`app/`)

后端采用 **FastAPI + SQLite (WAL + FTS5) + 本地 ONNX 向量引擎 (FastEmbed) + 外置 Bare Git** 架构，共由 10 个核心模块组成：

```text
app/
├── main.py            # FastAPI 路由总入口、鉴权中间件、SSE 流式对话、提案提取与落盘、ChatGPT OAuth 路由
├── config.py          # 双模部署环境感知、5 类模型预设、Embedding 配置、敏感凭据掩码脱敏、网络地址探测
├── db.py              # SQLite (advisor_state.db) 连接管理、会话/消息持久化、向量/FTS5/图谱表、OAuth 2.1 表
├── memory_store.py    # Markdown 记忆库读写、路径防穿越、四级隐私防火墙、<private> 剥离、三级写权限与 Diff
├── search_index.py    # 4 路中文混合检索引擎（BGE 向量 + 词法 CJK + 图谱 1-Hop + 双时间 as_of 与显著性）
├── onboarding.py      # 核心自我 5 槽位完整度体检、3 分钟快速建档融合、槽位感知冷启动访谈引导
├── memory_importer.py # 跨 Agent 记忆导入解析引擎（提示词粘贴、ChatGPT/Claude 导出 JSON/ZIP、Mem0/PAM/Letta JSON）
├── prompts.py         # 4 大对话模式指令（含 9 步反讨好决策与槽位感知访谈）、对话/跨 Agent 导入提案 Prompt 与 JSON 解析
├── proposal_dedup.py  # 提案写入前去重：混合检索召回相似旧记忆 → LLM 批量判定 store/skip/update/merge（含补录时间守则与私密段落保护）
├── providers.py       # 多模型统一 HTTP/SSE 调用层（OpenAI Responses API / DeepSeek / OpenAI / Claude / Gemini）
├── chatgpt_oauth.py   # OpenAI 官方 Sign in with ChatGPT (OAuth 2.0 PKCE + 动态客户端注册 + 自动刷新 + 模型发现)
├── mcp_server.py      # 官方 ChatGPT Developer Mode 远程 MCP (Streamable HTTP POST /mcp + OAuth 2.1 PKCE)
└── git_backup.py      # 外置 .memory-git 自动快照与历史查询 + basic-memory 异步触发
```

### 1. 部署模式与配置管理 (`app/config.py`)

- **双部署模式 (`DeploymentMode`)**：
  - `embedded_local`（默认）：供本机调试（端口 `8789`）或 macOS App 内置引擎（端口 `18789`）使用，默认记忆库指向本机 iCloud `~/Library/Mobile Documents/com~apple~CloudDocs/决策`。
  - `remote_vps`：当环境变量 `ADVISOR_DEPLOYMENT_MODE=remote_vps` 时激活，默认记忆库指向 `$ADVISOR_DATA_DIR/vault`（在 VPS 上为 `/opt/decision-advisor/data/vault`）。
- **五大模型提供商类型 (`ProviderKind`)**：
  1. `chatgpt_oauth`：通过 OpenAI 官方 Sign in with ChatGPT 授权令牌直连 `https://api.openai.com/v1/responses`，默认模型 `gpt-5.4`。
  2. `deepseek`：DeepSeek 官方或兼容接口（默认 `deepseek-v4-pro`）。
  3. `openai_compatible`：OpenAI 官方或兼容中转站（默认 `gpt-6.2-sol`）。
  4. `claude`：Anthropic 原生 `/v1/messages` 接口（默认 `claude-sonnet-5-5`）。
  5. `gemini`：Google Gemini 原生 `/v1beta/models/{model}:streamGenerateContent` 接口（默认 `gemini-4-neon`）。
- **凭据安全原则**：
  - `config.local.json` 与 `chatgpt_oauth.local.json` 落盘时强制 `chmod 0600`。
  - `serialize_public_config()` 向前端/客户端返回配置时，所有 `api_key` 均清空为 `""`，仅返回 `has_api_key: bool` 与 `api_key_masked: "sk-xxxx...xxxx"`；更新配置时若前端未传新 key 且未传 `clear_api_key: true`，自动保留已有密钥。

### 2. SQLite 状态与索引数据库 (`app/db.py`)

数据库文件 `advisor_state.db` 开启 `PRAGMA journal_mode=WAL` 与 `PRAGMA foreign_keys=ON`，包含以下 7 张核心表：

1. **`sessions`**：对话会话列表（`id`, `title`, `mode`, `provider_id`, `created_at`, `updated_at`）。
2. **`messages`**：会话消息流（`id`, `session_id`, `role`, `content`, `reasoning`, `model`, `provider_name`, `references_json`, `created_at`）。支持跨设备恢复完整思考链与每轮引用的记忆胶囊。
3. **`proposals_log`**：半自动记忆提案审计日志（记录每次提取的 `proposals_json`、状态 `pending`/`committed` 及实际落盘的 `committed_paths_json`）。
4. **`doc_index`**：Markdown 记忆主索引表：
   - 基础元数据：`rel_path` (PK), `sha256`, `title`, `category`, `category_label`, `privacy`, `importance` (1~10), `mtime`, `indexed_at`
   - **双时间轴字段**：`event_time`（事件实际发生时间）、`recorded_at`（记录时间）、`valid_from`（认知生效时间）、`invalid_at`（认知失效时间）、`superseded_by`（被哪篇新认知迭代）
   - 结构化 JSON 字段：`emotions_json`、`people_json`、`chapters_json`、`observations_json`（提取正文中 `- [标签] 内容`）、`wikilinks_json`（提取正文中 `[[双链]]`）
   - 向量字段：`embedding_blob` (`float32` 归一化字节流)、`embedding_dim`、`embedding_model`
5. **`doc_fts`**：基于 SQLite `fts5` 的全文检索虚表（索引 `title`, `body_text`, `people_text`, `emotions_text`, `observations_text`）。
6. **`graph_edges`**：知识图谱关联边表（`src_path`, `dst_key`, `dst_path`, `relation_type`, `weight`），支持三类边：
   - `wikilink`（显式 `[[双链]]` 引用，权重 `1.0`）
   - `shared_person`（共同出现的人物，权重 `0.7`）
   - `shared_chapter`（共同归属的人生章节，权重 `0.6`）
7. **`oauth_clients` / `oauth_codes` / `oauth_tokens`**：内置 OAuth 2.1 授权服务器持久化表，供 ChatGPT Developer Mode 远程 MCP 动态注册客户端、校验 PKCE `code_challenge` 并签发有效期 30 天的 `da_mcp_*` 访问令牌（数据库仅存 SHA-256 哈希）。

### 3. Markdown 记忆真源与四级隐私防火墙 (`app/memory_store.py`)

- **8 大标准目录 (`CATEGORY_ORDER`)**：
  - `00-核心自我`（每次对话常驻全量加载：`identity.md`、`values.md`、`patterns.md`、`boundaries.md`、`goals.md`）
  - `01-人生章节`、`02-经历与感受`、`03-重要关系`、`04-决策实验室`（含 `进行中/` 与 `已复盘/`）、`05-认知演进与反思`（含 `观点演变日志.md`）、`99-收件箱`（`inbox.md`）、`_系统协议`（`顾问人格与工作协议.md`）。
- **四级隐私与 `<private>` 物理剥离**：
  - 文档 Frontmatter 支持 `privacy: public | normal | private | sensitive`（缺省为 `private`）。
  - 凡标记为 `privacy: sensitive` 的文档，在默认对话（`allow_sensitive=False`）及所有远程 MCP 调用中**物理排除**，绝不进入 Prompt。
  - 任何文档正文中被 `<private>...</private>` 包裹的段落，在调用 `sanitize_for_llm()` 时一律在本地被正则替换为 `[已根据本地隐私规则隐藏]`。
- **三级写入权限 (`infer_write_level`) 与 Diff 预览**：
  - **Level 1**：`99-收件箱/` 追加速记，低摩擦直接写入。
  - **Level 2**：常规经历、关系、决策实验室的新建或更新，需半自动提案确认。
  - **Level 3**：涉及 `00-核心自我`、`01-人生章节`、`05-认知演进与反思` 的修改或任何删除操作，提案弹窗强制生成并展示 `unified_diff` 前后对比与触发证据 (`evidence`)。
- **写入前去重 (`app/proposal_dedup.py`，v0.34)**：思路参考 TencentDB Agent Memory 的 L1 冲突检测（MIT）。
  - 只检查「新建文件」类提案（`00-核心自我`、`99-收件箱`、`_系统协议` 及显式 update/append 不参与）。每条用 `hybrid_search` 召回最多 3 篇相似旧记忆：有向量时按语义相似度 ≥ 0.55 过滤，未启用 Embedding 时退回关键词命中。
  - 所有待查提案合并为一次 LLM 调用，逐条判定 `store / skip / update / merge`。`update/merge` 把提案改写为对目标文件的更新并重算 `level` 与 `diff`，`privacy` 沿用目标文件；`skip` 保留提案但客户端默认不勾选。
  - 代码层守则：目标必须在该提案的召回候选内，同一目标每批只能被一条提案改写；提案 `event_time` 早于候选（补录旧信息）时 `update` 降级标为 `merge`；目标含 `<private>` 或超过 6000 字符时模型看不到完整原文，改为把新正文追加到末尾；LLM 失败时全部按原提案保留并在 `dedup.error` 说明。
  - **防盲改**：提炼 Prompt 只看得到文件路径、看不到正文，提炼出的 `update`（01–05 目录下已存在的文件）若直接写入会覆盖原文里它不知道的内容（A/B 评测实测会丢人物、情绪与 `id`）。这类提案锁定原文件、附上完整原文一起交给去重判定，只允许 merge 或 skip（`dedup.blind_update: true`，响应汇总计入 `guarded`）；skip、判定失败、合并结果不可用或目标含私密段落时，一律改为把提案正文追加到末尾，绝不整篇覆盖。核心自我的 update 仍由提炼 Prompt 中的核心档案预览负责，不走这一步。

### 4. 4 路中文混合检索与双时间回溯 (`app/search_index.py`)

- **增量同步 (`sync_vault_index`)**：每次检索或写操作后自动扫描记忆库，比对文件 `sha256`；仅当文件新增、内容变化或 Embedding 模型变更时才调用 `EmbeddingEngine` 计算向量，随后重建 `graph_edges`。
- **4 路混合打分与 RRF 融合 (`hybrid_search`)**：
  1. **Way 1 · 中文语义向量**：默认使用 FastEmbed 本地离线 `BAAI/bge-small-zh-v1.5`（支持切换为 OpenAI 兼容 `/v1/embeddings` 或 `disabled`），将标题、分类、时间、人物、情绪、观察标签与正文拼接后向量化，按余弦相似度排序并计入 RRF（`1.6 / (30 + rank)`）。
  2. **Way 2 · 词法与结构化元数据**：采用零外部依赖的中文 CJK Bigram + 英文词元分词器 (`_tokenize`)，分别对标题（权重 `3.5`）、人物/情绪/观察（权重 `2.6`）、正文（权重 `0.75`）计算重合度并计入 RRF（`1.2 / (30 + rank)`）。
  3. **Way 3 · 知识图谱 1-Hop 扩散**：取前两路融合后的 Top-3 种子文档，沿 `graph_edges` 向一跳邻居（双链文档、共同人物文档、同一章节文档）扩散分数（`+0.018 * weight`），从而在用户只提到某个人或某个事件时，连带召回相关的深层背景。
  4. **Way 4 · 双时间回溯 (`as_of`) 与显著性加权**：
     - 支持从查询词中自动识别时间切片（如 `2024年以前` → `as_of=2024-12-31`）或接收显式 `as_of` 参数。
     - 当启用 `as_of` 时，严格过滤掉 `doc_start > as_of`（未来才发生的事件）以及 `invalid_at <= as_of`（当时已失效的认知），还原历史时间点的真实自我状态。
     - 常态检索（未指定 `as_of`）下，若某条旧认知已有 `superseded_by` 或 `invalid_at`，其得分自动乘以 `0.65` 降权并标注 `历史已演化认知`；高显著度事件（`importance >= 8`）与 `观点演变日志.md` 获得额外加权。

### 5. 多模型协议栈与官方 ChatGPT OAuth 订阅直连 (`app/providers.py` & `app/chatgpt_oauth.py`)

- **官方 Sign in with ChatGPT (`app/chatgpt_oauth.py`)**：
  - 完整实现 OpenAI 官方 OAuth 2.0 PKCE + 动态客户端注册协议：
    - 首次发起授权 (`POST /api/chatgpt-oauth/start`) 使用 `client_id=dynamic_agent_client`、`agent_name_hint=DecisionAdvisor`、安装级持久化 `ext_agent_host_id` (`urn:uuid:...`)，请求 `scope="openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"` 与 `resource="https://api.openai.com/v1"`。
    - 回调地址严格遵循 OpenAI Loopback 规范：`http://127.0.0.1:<port>/auth/callback`。
    - 换取 Token 成功后，自动解析 `id_token` / `access_token` JWT 声明（提取邮箱、套餐类型 `chatgpt_plan_type`、校验 `iss` 与 `nonce`），保存签发的专属 `client_id`（`oaiapp_...`）与 `refresh_token`，并立即请求 `GET https://api.openai.com/v1/models` 同步可用模型列表（过滤 `visibility == "list"`）。
    - 内置 `asyncio.Lock` 保护的 `get_valid_access_token()`：在 Token 过期前 120 秒或上游返回 HTTP 401 时自动使用 `refresh_token` 轮换续期。
- **多模型推理协议自适应 (`app/providers.py`)**：
  - `chatgpt_oauth`：使用 OpenAI Responses API (`POST /v1/responses`)，固定 `store: false, stream: true`，系统提示词放入 `instructions`，历史消息转换为 `input_text` / `output_text` 内容块；流式提取 `response.output_text.delta` 与 `response.reasoning_summary_text.delta`。
  - `deepseek` / `openai_compatible`：自动检测 `gpt-5+` / `gpt-6+` / `o1+` 切换 `max_completion_tokens`；自动检测推理模型（`gpt-5+`, `o1+`, `deepseek-reasoner`, `deepseek-v4`, `deepseek-flash`）省略不兼容的 `temperature` 字段。
  - `claude`：自动检测 Claude 4.7+（如 `claude-sonnet-5-5`）省略被弃用的 `temperature` 字段，支持 `thinking_delta` 流式解析。
  - `gemini`：自动检测 Gemini 4+（如 `gemini-4-neon`）省略 `temperature` 字段，支持 `thought: true` 思考块提取。

### 6. Remote MCP 服务端与 OAuth 2.1 PKCE (`app/mcp_server.py`)

- 遵循 MCP `2025-03-26` Streamable HTTP 规范（`POST /mcp`）及 RFC 9728 / RFC 8414 标准。
- 未认证访问 `/mcp` 时返回 `401 Unauthorized` 及 `WWW-Authenticate: Bearer resource_metadata="https://<base>/.well-known/oauth-protected-resource"`，引导 ChatGPT Web / iPhone App 自动发现 `/.well-known/oauth-authorization-server`、调用 `/oauth/register` 动态注册并弹出 `/oauth/authorize` 个人访问密码授权页。
- 提供 8 个记忆工具：读 `get_core_self`、`search_memories`、`get_memory`、`list_memories`（v0.49，按分类分页浏览）、`get_timeline`；写 `add_inbox_note`、`save_memory`、`edit_memory`（v0.49，`old_text` → `new_text` 唯一精确替换）。获聊天原文授权的连接另有 3 个对话工具。`initialize` 返回 `instructions` 说明使用顺序与隐私规则。
- **写入守则（v0.49）**：只能写 7 个标准分类目录（`_系统协议/` 与根目录文件拒绝）；`sensitive` 文档不能读也不能改；`save_memory(action=create)` 遇同名文件失败而不是覆盖；含 `<private>` 段落的文件禁止 `update` 整篇覆盖，`edit_memory` 的替换区间不能与私密段落重叠；内容里出现隐私占位符 `[已根据本地隐私规则隐藏]` 视为从隐藏版本复制，拒绝整篇写入。
- **调用审计与撤销（`app/mcp_audit.py`，v0.49）**：每次 `initialize` / `tools/call` 写入 SQLite `mcp_audit_log`（客户端身份来自 OAuth 令牌对应的 `oauth_clients.client_name`，或「访问密码直连」；长参数截断为 300 字预览；记录耗时、结果字数、错误）。写入类调用另存写入前后原文与去隐私 diff。`POST /api/mcp/logs/{id}/revert` 在文件当前内容与那次写入结果一致时恢复原文（新建文件则删除），否则返回 409；撤销本身也记一行（`tool=revert`，`source` 为 `admin`/`macos`/`ios`）。表最多保留约 5000 行。
- **入口**：网页后台 `/admin` 的「记忆可视化」「MCP 记录」两页；macOS 侧边栏「MCP 记录」；iOS「设置 → MCP 记录」。三端都能查看参数与 diff、撤销写入、打开那篇记忆编辑。Claude Code 接入：`claude mcp add --transport http decision-memory https://<域名>/mcp`（自动走 OAuth，授权页输入访问密码）。

---

## 三、后端 API 端点全景速查表

除 `GET /`、`GET /api/auth/status`、`GET /auth/callback`、`/.well-known/*`、`/oauth/*` 外，其余 `/api/*` 端点均受 `require_auth` 保护（当 `config.local.json` 设置了 `access_token` 时，需在 Header 传入 `X-Access-Token: <token>` 或 `Authorization: Bearer <token>`）。

| 分类 | 方法 & 路径 | 功能描述 |
| :--- | :--- | :--- |
| **服务与鉴权** | `GET /` | 返回纯 API 服务状态、版本号（`app/config.py` 中的 `APP_VERSION`）、`deployment_mode` |
| | `GET /api/auth/status` | 检查是否需要密码及当前 Header 是否已通过认证 |
| | `POST /api/auth/verify` | 校验访问密码连通性（供客户端连接测试使用） |
| | `GET /api/health` | 返回服务健康状态、能力列表 (`capabilities`)、记忆分类统计、向量与图谱索引统计 |
| | `GET /api/stats` | API 用量统计（`range=all\|30d\|7d`、`mode`、`tz`=客户端 IANA 时区）：会话与消息、按模式分布、记忆引用排行、Token 用量（v0.25 起按回复记录于 `messages.usage_json`） |
| | `GET /api/stats/calendar` | 聊天日历（`month=YYYY-MM` 默认本月、`tz`=客户端 IANA 时区）：每天聊天次数（当天发过言的会话数）与消息数，以及今天 / 当月 / 累计次数、最早有聊天的月份 |
| | `POST /api/index/rebuild` | 强制全量重建 SQLite 向量索引、FTS5 全文表与知识图谱边 |
| **会话与流式对话** | `GET /api/sessions` | 获取 SQLite 历史会话列表（按 `updated_at` 倒序，含 `message_count`） |
| | `POST /api/sessions` | 手动创建新会话 |
| | `GET /api/sessions/{session_id}` | 获取单次会话详情及完整历史消息（含 `reasoning` 与 `references`） |
| | `PATCH /api/sessions/{session_id}` | 更新会话标题、模式 (`mode`) 或关联模型 (`provider_id`) |
| | `DELETE /api/sessions/{session_id}` | 删除指定会话及级联消息 |
| | `POST /api/chat` | 非流式顾问对话（自动加载 `00-核心自我` + 4 路混合检索 + 写入 SQLite） |
| | `POST /api/chat/stream` | **核心 SSE 流式对话**，依次推送 `meta` → `reasoning` → `text` → `done` 事件 |
| **半自动记忆提案** | `POST /api/proposals/extract` | 从最近 16 条对话中提炼结构化 Markdown 变更提案，自动计算写入级别 (`level` 1~3) 与 `diff`；默认执行写入前去重（`dedup: false` 可关闭），每条提案附 `dedup` 结论，响应附 `dedup` 汇总 |
| | `POST /api/proposals/commit` | 将用户勾选确认的提案落盘为 Markdown，自动生成外置 Git 快照并增量更新索引 |
| **初始化引导与导入** | `GET /api/onboarding/status` | 体检 `00-核心自我/` 5 个核心槽位完整度与引导状态 |
| | `POST /api/onboarding/state` | 更新引导状态（`completed` / `dismissed` / 重置）存入 SQLite `app_meta` |
| | `POST /api/onboarding/quick-profile` | 3 分钟快速画像建档（支持仅预览 Diff 或非破坏性融合写入 + Git 快照） |
| | `POST /api/onboarding/interview/start` | 顾问主动破冰开启槽位感知冷启动访谈（无 Key 时自动降级内置开场白） |
| | `GET /api/import/prompts` | 获取内置可复制的跨平台记忆提取提示词（ChatGPT / Claude / Gemini / DeepSeek 通用） |
| | `POST /api/import/preview` | 纯本地零额度解析粘贴文本、ChatGPT/Claude `.json`/`.zip`、Mem0/PAM/Letta JSON 并按个人相关性打分 |
| | `POST /api/import/extract` | 对筛选片段脱敏后由 LLM 去重提炼为标准记忆提案，复用半自动 Diff 确认流与写入前去重（同上） |
| **记忆库、图谱与导出** | `GET /api/memories` | 按分类 (`category`)、关键词 (`q`)、情绪 (`emotion`)、最低显著度 (`min_importance`) 筛选记忆 |
| | `GET /api/memories/search` | 4 路中文混合检索接口（支持 `q`、`top_k`、`as_of` 历史时间切片、`allow_sensitive`） |
| | `GET /api/memories/timeline` | 获取按发生时间排序的人生章节、经历、决策与认知演进时间轴 |
| | `GET /api/memories/graph` | 获取知识图谱节点 (`nodes`) 与关联边 (`edges`: `wikilink`/`shared_person`/`shared_chapter`) |
| | `GET /api/memories/file` | 按相对路径读取单篇记忆的 Frontmatter、正文、原始 Markdown 与详细情绪结构 |
| | `PUT /api/memories/file` | 在线保存/更新单篇 Markdown 记忆（自动触发外置 Git 快照与索引刷新） |
| | `DELETE /api/memories/file` | 删除单篇 Markdown 记忆（自动触发外置 Git 快照与索引清理） |
| | `POST /api/inbox` | 10 秒速记追加至 `99-收件箱/inbox.md`（支持携带 `mood` 情绪标签） |
| | `GET /api/vault/export` | 将整个记忆库打包为 `decision-vault-backup.zip` 下载流 |
| **配置、Git 与 OAuth** | `GET /api/git/history` | 查询外置 `.memory-git` 最近提交快照历史 |
| | `GET /api/config` | 获取脱敏后的全局配置、网络地址信息与 ChatGPT OAuth 状态 |
| | `PUT /api/config` | 更新模型预设、激活模型、Embedding 配置、公网域名或访问密码 |
| | `POST /api/config/test` | 测试指定模型提供商连通性 |
| | `GET /api/chatgpt-oauth/status` | 查询 ChatGPT OAuth 授权状态、已发现模型列表与指定 `state` 的授权流进度 |
| | `POST /api/chatgpt-oauth/start` | 生成 OpenAI 官方 Sign in with ChatGPT 授权链接（支持传入客户端自定义 `redirect_port`） |
| | `GET /auth/callback` | 本机 Loopback 浏览器回调页（自动完成 Code 换 Token 并同步模型） |
| | `POST /api/chatgpt-oauth/complete-callback` | 供远程 VPS 模式下由客户端回传完整 `callback_url` 完成 Token 交换 |
| | `POST /api/chatgpt-oauth/models/refresh` | 使用已授权 OAuth 令牌重新拉取账号可用 GPT 模型目录 |
| | `POST /api/chatgpt-oauth/logout` | 调用 OpenAI RFC 7009 接口撤销令牌并清理本地会话 |
| **Remote MCP** | `POST /mcp` | 官方 ChatGPT Developer Mode 远程 MCP JSON-RPC 2.0 端点 |
| | `GET /.well-known/oauth-*` | OAuth 2.1 受保护资源与授权服务器元数据发现端点 |
| | `POST /oauth/register` | OAuth 2.1 动态客户端注册 |
| | `GET/POST /oauth/authorize` | OAuth 2.1 密码确认授权页与 Authorization Code 签发 |
| | `POST /oauth/token` | OAuth 2.1 PKCE 校验与 Bearer Token 换取 |
| **MCP 审计（v0.49）** | `GET /api/mcp/logs` | MCP 调用记录（最新在前）：`kind=read\|write\|connect`、`status=ok\|error`、`tool`、`client`、`path` 过滤，`before_id` 翻页；列表不含 diff |
| | `GET /api/mcp/logs/{id}` | 单条详情：`args_pretty`、去隐私 `diff`、`can_revert` / `revert_block_reason`、`path_exists` |
| | `POST /api/mcp/logs/{id}/revert` | 撤销一次 MCP 写入（body `{"source": "admin\|macos\|ios"}`）；之后又被改过返回 409 |
| | `GET /api/mcp/stats` | 近 `days`（默认 14）天按日读/写/失败、工具与客户端分布、p95、最近调用时间；`tz` 为 IANA 时区 |
| | `GET /api/memories/overview` | 后台可视化概览：分类/月份/人物/情绪/显著性分布、带度数与摘要的知识图谱、最近快照；`include_sensitive` 默认 `false` |

---

## 四、环境变量与目录映射规范

后端通过环境变量灵活切换本地开发、macOS App 内置引擎与远程 VPS 三种运行环境：

| 环境变量 | 默认值（本地开发） | macOS App 内置引擎 (`embedded_local`) | 远程 VPS (`remote_vps`) |
| :--- | :--- | :--- | :--- |
| `ADVISOR_DEPLOYMENT_MODE` | `embedded_local` | `embedded_local` | `remote_vps` |
| `ADVISOR_PORT` | `8789` | `18789` | `8789` |
| `ADVISOR_DATA_DIR` | 仓库根目录 | `~/Library/Application Support/DecisionAdvisor/local-data` | `/opt/decision-advisor/data` |
| `DECISION_VAULT_PATH` | `~/Library/Mobile Documents/com~apple~CloudDocs/决策` | 同左（读取本机 iCloud 记忆真源） | `/opt/decision-advisor/data/vault` |
| `ADVISOR_CONFIG_PATH` | `$ADVISOR_DATA_DIR/config.local.json` | `$ADVISOR_DATA_DIR/config.local.json` | `/opt/decision-advisor/data/config.local.json` |
| `ADVISOR_CHATGPT_OAUTH_PATH` | `$ADVISOR_DATA_DIR/chatgpt_oauth.local.json` | `$ADVISOR_DATA_DIR/chatgpt_oauth.local.json` | `/opt/decision-advisor/data/chatgpt_oauth.local.json` |
| `DECISION_DB_PATH` | `$ADVISOR_DATA_DIR/advisor_state.db` | `$ADVISOR_DATA_DIR/advisor_state.db` | `/opt/decision-advisor/data/advisor_state.db` |
| `DECISION_GIT_DIR` | `$ADVISOR_DATA_DIR/.memory-git` | `$ADVISOR_DATA_DIR/.memory-git` | `/opt/decision-advisor/data/.memory-git` |

---

## 五、测试后端与评测控制台架构 (`evals/`)

测试后端是与生产服务完全分离的独立 FastAPI 进程，用于在线运行记忆评测、虚拟人物沙盒对话、冷启动建档旅程与全量诊断导出。

### 1. 定位、隔离与资源约束

- **独立进程与地址**：由 `systemd` 服务 `decision-advisor-eval.service` 守护，监听 `127.0.0.1:8791`，通过 Caddy 反代为 `https://eval.sakuramu.edu.kg`；鉴权通过调用主服务 `http://127.0.0.1:8789/api/admin/accounts` 核验管理员账号（`EVAL_CONSOLE_AUTH=none` 可用于本地免登录调试）。
- **物理数据隔离**：绝不读写正式记忆库（`data/vault`）、正式数据库（`data/advisor_state.db`）或正式配置（`data/config.local.json`）；所有运行记录、测试人物与沙盒数据均存于 `EVAL_CONSOLE_DATA`（VPS 上为 `/opt/decision-advisor/data/evals`）。仅共享 `chatgpt_oauth.local.json`，并通过文件锁（`fcntl.flock`）串行化 Refresh Token 轮换。
- **2 GB VPS 互斥约束**：服务配置 `Nice=10`、`MemoryMax=900M`；**同一时间只运行一个评测子进程或一个人物沙盒后端**，启动新评测会自动停止空闲沙盒，沙盒闲置超过 `EVAL_SANDBOX_IDLE`（默认 1200 秒）后自动回收（建档旅程运行中会自动续期）。

### 2. 目录与核心模块

```text
evals/
├── eval_events.py                 # EventLog + RecordingLlm（JSONL 事件流、LLM 调用与完整提示词/Token/耗时录制）
├── console/
│   ├── server.py                  # 评测控制台 FastAPI 入口、鉴权代理、评测子进程管理、沙盒生命周期/SSE 代理、导出与生图接口
│   ├── exporter.py                # 离线聚合、聊天/工具/提示词注入导出、思维导图、三层策略 GPT 生图、HTML/MD 整体报告与 ZIP 打包
│   ├── index.html                 # 桌面版评测控制台（`/`）：A/B 评测启动与时间线对比、人物与评测包导出
│   ├── mobile.html                # 手机版控制台（`/m`，iOS App 同款界面 + 电脑端右侧实时进程窗 + 导出与报告中心）
│   └── journey.html               # 建档旅程桌面三栏视图（`/j`）：左真相档案、中对话与压测、右后台写入与评审
├── persona-lab/
│   ├── lab.py                     # 人物目录规范、Markdown 校验、剧本清洗、私密段落扫描与模型构造辅助
│   ├── generate.py                # 生成虚构测试人物（完整记忆库 + 测试剧本）
│   ├── run_eval.py                # 人物剧本测试执行器（读取/写入/不写入/隐私泄漏核验）
│   ├── sandbox.py                 # 独立沙盒后端（将 app.main 环境变量重定向到 <persona>/sandbox/ 后在随机端口拉起）
│   └── journey.py                 # 建档旅程状态机与路由（/lab/journey/*：真相档案 → 逐步访谈与写入评审 → 4 类召回压测 → 总评）
├── proposal-dedup/                # 写入前去重 A/B 评测（scenarios.json + run_eval.py）
└── extraction-checkpoint-jev/     # 多轮会话增量检查点与核心自我变化分类 JEV 评测（scenarios.json + run_eval.py）
```

### 3. 评测数据目录结构 (`$EVAL_CONSOLE_DATA`)

```text
data/evals/
├── <run_id>/                      # 常规评测运行（YYYYMMDD-HHMMSS-<4hex>）
│   ├── meta.json, events.jsonl, stdout.log, results/
└── personas/<pid>/                # 测试人物 / 建档旅程（pYYYYMMDD-HHMMSS-<4hex>）
    ├── persona.json               # 人物元数据与启动模型参数
    ├── seed/                      # 初始记忆库（建档旅程仅含 _系统协议/顾问人格与工作协议.md）
    ├── scripts.json               # 剧本列表（仅完整生成人物）
    ├── sandbox/                   # 沙盒工作区（vault/、advisor_state.db、.memory-git/、llm.jsonl、server.log）
    ├── journey/                   # 建档旅程真源（profile.json、state.json、events.jsonl）
    └── exports/                   # GPT 生成图片（poster.png / poster.svg + generated_image.json）
```

### 4. 测试后端 API 端点速查表

除页面路由（`GET /`、`/m`、`/j`、`/manifest.webmanifest`、`/m/icon.svg`）及 `GET /api/ping`、`POST /api/login`、`POST /api/logout` 外，其余 `/api/*` 端点均受 `require_admin` 保护：

| 分类 | 方法 & 路径 | 功能描述 |
| :--- | :--- | :--- |
| **配置与常规评测** | `GET /api/config` | 返回可用评测项、提供商、凭据状态、OAuth 模型列表与当前运行状态 |
| | `GET /api/runs`、`POST /api/runs` | 列出评测运行 / 启动评测或人物生成子进程 |
| | `GET /api/runs/{run_id}`、`DELETE /api/runs/{run_id}` | 读取运行元信息与进度 / 删除已结束运行 |
| | `GET /api/runs/{run_id}/events`、`GET /api/runs/{run_id}/log`、`POST /api/runs/{run_id}/stop` | 按字节偏移增量读取 `events.jsonl`、查看 `stdout.log`、手动停止评测 |
| | `GET /api/runs/{run_id}/export` | 打包下载常规评测完整 ZIP（`meta.json`、`report.md`、`tool-calls.md`、`prompt-injections.md/.json`、`events.jsonl`、`stdout.log`） |
| **测试人物与沙盒** | `GET /api/personas`、`GET/DELETE /api/personas/{pid}` | 列出/获取/删除测试人物及沙盒状态 |
| | `GET /api/personas/{pid}/files`、`GET /api/personas/{pid}/file` | 列出记忆文件及沙盒 Diff 状态 / 读取单篇初始与当前全文 |
| | `POST /api/personas/{pid}/reset`、`GET /api/personas/{pid}/llm` | 重置沙盒回 `seed/`（同步清理 `exports/`） / 按偏移读取 `sandbox/llm.jsonl` |
| | `POST /api/personas/{pid}/sandbox`、`GET/DELETE /api/sandbox` | 唤醒或复用人物沙盒 / 查询或停止沙盒 |
| | `POST /api/personas/{pid}/chat`、`extract`、`commit`、`GET sessions/{sid}` | 代理转发至沙盒后端的 SSE 对话、提炼、提交与会话查询 |
| **建档旅程** | `GET /api/journeys`、`POST /api/journeys` | 列出建档旅程 / 创建空白建档旅程并在后台线程启动沙盒生成真相档案 |
| | `GET /api/journeys/{pid}`、`GET /api/journeys/{pid}/events` | 读取档案与状态 / 按偏移增量读取 `journey/events.jsonl` |
| | `POST /api/journeys/{pid}/action`、`stop`、`reset` | 执行 `profile`/`step`/`plan`/`probe`/`report`、暂停、重置（保留真相档案并清理 `exports/`） |
| **导出、导图、GPT 生图与整体报告** | `GET /api/personas/{pid}/export` | 仅导出当前记忆库 Markdown ZIP（与主服务 `/api/vault/export` 同格式） |
| | `GET /api/personas/{pid}/export/summary` | 返回人物与旅程统计摘要、模型调用分阶段统计及已生成图片元数据 |
| | `GET /api/personas/{pid}/export/chat` | 导出全部聊天记录（`?format=md\|json`，含访谈、压测与 SQLite 完整会话） |
| | `GET /api/personas/{pid}/export/tools` | 导出对话工具与流水线调用记录（`?format=md\|json`，含检索、去重/JEV、Diff 与 LLM 台账） |
| | `GET /api/personas/{pid}/export/prompts` | 导出提示词注入记录（`?format=md\|json`，完整未截断 System/Messages/Reasoning/Response 与注入文件解析） |
| | `GET /api/personas/{pid}/export/mindmap` | 导出思维导图（`?format=html\|svg\|md\|mmd\|json`） |
| | `GET /api/personas/{pid}/export/report` | 导出整体报告（`?format=html\|md`，离线交互式 HTML 含图表、导图、GPT 图片与全量明细） |
| | `GET/POST /api/personas/{pid}/export/image`、`GET /api/personas/{pid}/export/image/file` | 查询或调用 GPT 生成视觉图片（`style=infographic\|portrait\|mindmap_art`；支持原生 Images API / OAuth Responses `image_generation` / GPT 矢量 SVG 兜底）并下载文件 |
| | `GET /api/personas/{pid}/export/full` | 一键打包导出全部内容完整 ZIP（报告 + 导图 + GPT 图片 + 聊天 + 工具 + 提示词注入 + 记忆库 + 原始日志） |

### 5. 测试后端环境变量

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `EVAL_CONSOLE_DATA` | `evals/.runs` | 评测运行、测试人物、沙盒与建档旅程数据目录（VPS 上为 `/opt/decision-advisor/data/evals`） |
| `EVAL_CONSOLE_AUTH` | `main` | `main` 向主服务校验管理员 Token；`none` 免登录（仅限本机 `127.0.0.1` 调试） |
| `ADVISOR_MAIN_URL` | `http://127.0.0.1:8789` | 主服务地址（用于登录与管理员权限校验） |
| `EVAL_CONSOLE_KEEP` | `30` | 自动保留最近多少次已结束的常规评测运行 |
| `EVAL_SANDBOX_IDLE` | `1200` | 人物沙盒闲置自动停止秒数 |
| `EVAL_API_KEY` | 空 | 非 OAuth 提供商（DeepSeek / OpenAI 兼容 / Claude / Gemini）API Key |
| `EVAL_IMAGE_API_KEY` / `OPENAI_API_KEY` | 空 | 可选：用于优先走原生 OpenAI `/v1/images/generations` 生图 |
| `EVAL_IMAGE_BASE_URL` | `https://api.openai.com/v1` | 原生生图接口基地址 |
| `ADVISOR_CHATGPT_OAUTH_PATH` | `chatgpt_oauth.local.json` | 与主服务共享的 ChatGPT OAuth 凭据路径 |

---

## 六、原生 macOS 客户端与后端协同机制 (`macos/`)

macOS 客户端已精简为**纯远程客户端**（不再在 `.app` 内打包或拉起本地 Python 后端），与 iOS 端及 Remote MCP 共用 24/7 远程 VPS 后端（`https://decision.sakuramu.edu.kg`）：

1. **轻量原生打包 (`macos/build_app.sh`)**：
   - 执行 `./macos/build_app.sh --install` 时，使用完整 Xcode 工具链编译 Release 二进制，注入 `LC_BUILD_VERSION` 与 `AppIcon.icns`，签名并覆盖安装 `/Applications/成长决策顾问.app`；不再向 `Application Support` 同步 `.venv`。
   - App 图标源文件为 Icon Composer 格式 `macos/Assets/AppIcon.icon`（全出血画布，背景由 `icon.json` 的 `fill` 提供），由 `actool` 编译为 `Assets.car` + `AppIcon.icns` 并写入 `CFBundleIconName`，macOS 26+ 会套用系统圆角遮罩，图标占满 Dock / 访达中的位置（不再被缩小放进灰色底板）。无 Xcode `actool` 时回退到 `Assets/AppIcon.png` + `iconutil`。
   - 设置页保留「一键备份回本机 iCloud」（调用 `GET /api/vault/export` 解压至本机 iCloud 目录），也支持填写自定义服务器地址以便开发调试。
2. **远程 VPS 模式下的 ChatGPT OAuth 跨机回调 (`LocalOAuthCallbackCatcher.swift`)**：
   - OpenAI 官方 Sign in with ChatGPT 强制要求 `redirect_uri` 必须是 `http://127.0.0.1:<port>/auth/callback`。
   - `AppState.startChatGPTLogin()` 会在 Mac 本机通过 `NWListener` 随机绑定一个 `127.0.0.1` 临时端口，将该端口作为 `redirect_port` 传给远程 VPS 的 `/api/chatgpt-oauth/start`。
   - 用户在 Mac 浏览器完成 OpenAI 授权后，浏览器重定向回本机 `127.0.0.1:<port>/auth/callback`，由 `LocalOAuthCallbackCatcher` 捕获完整 URL 并自动 POST 给远程 VPS 的 `/api/chatgpt-oauth/complete-callback`，实现零手动复制的无感跨机授权（同时 UI 保留「手动粘贴回调链接」兜底）。
3. **应用内检查更新 (`UpdateChecker.swift`)**：
   - 请求公开仓库 `GET https://api.github.com/repos/fengfe1125/decision-advisor/releases/latest`，按点分数字比较 `tag_name`（去掉 `v`）与本机 `CFBundleShortVersionString`。
   - 入口：菜单「成长决策顾问 → 检查更新…」、设置页「关于与更新」；默认启动时自动检查（每 12 小时最多一次，可关闭，支持“跳过此版本”）。
   - 「下载并安装」会下载 `DecisionAdvisor-v<X.YY>-macOS.zip`，校验 SHA-256、Bundle ID 与版本号后，由独立 shell 进程在 App 退出后替换当前 `.app`（失败自动回滚）并重新打开。
4. **界面多语言（简体中文 / English，macOS 与 iOS 共用同一套做法）**：
   - 中文是源语言：界面文案直接写中文，字符串键就是中文原文；英文译文放在 String Catalog——macOS 为 `macos/Resources/Localizable.xcstrings`（`build_app.sh` 用 `xcstringstool compile` 编进 `zh-Hans.lproj` / `en.lproj`），iOS 为 `ios/Sources/Localizable.xcstrings`（Xcode 构建时自动编译与同步）。App 名称的译名在同目录的 `InfoPlist.xcstrings`。
   - `Text("…")`、`Button("…")`、`.help("…")` 等 SwiftUI 字面量会自动本地化；**传给 `String` 参数或存进变量的文案必须写成 `String(localized: "…")`**（横幅、错误信息、自定义组件的 `title:` 等），否则编译器提取不到、英文界面会显示中文。
   - 写进 Markdown / 发给后端的数据（记忆路径、分类目录名、frontmatter `type`、`commit_message`、枚举 `rawValue`）**保持中文不翻译**；需要显示的枚举用 `title` 计算属性。服务器返回的固定中文标签（分类名、核心档案槽位、顾问风格）用 `L(_:)` 查表翻译，新增这类标签时要在字符串表里手动加键。
   - 改完 macOS 文案后运行 `./macos/sync-strings.sh`：它会全量编译提取文案、同步进字符串表并列出缺英文的键；iOS 在 Xcode 中构建即可同步，打开 `.xcstrings` 补译文。
   - 语言切换：默认跟随系统；设置 →「关于与更新 → 界面语言」可单独指定（写入 `AppleLanguages`，macOS 可一键重启生效，iOS 需重开 App，也可用系统「设置 → 成长顾问 → 语言」）。`AppLanguage.isChineseUI` / `AppLanguage.locale` 用于数字与日期格式（中文用万/亿，英文用 K/M）。

---

## 七、常用开发、测试与部署命令（Agent 操作手册）

### 1. 运行自动化测试
```bash
cd apps/decision-advisor   # 在 monorepo 根目录执行；独立镜像仓库中直接在根目录执行

# 标准运行
uv run pytest -v

# 若在受限沙箱或无 Xcode GUI 会话下遇到 git / xcode-select 报错，请显式指定 DEVELOPER_DIR：
DEVELOPER_DIR=/Library/Developer/CommandLineTools ./.venv/bin/pytest tests/test_app.py -v
```

### 2. 启动本机后端与测试控制台（仅本地开发调试用）
```bash
cd apps/decision-advisor   # 在 monorepo 根目录执行；独立镜像仓库中直接在根目录执行
./start.sh                 # 主服务，默认监听 http://127.0.0.1:8789/api/health

# 启动测试后端与评测控制台（免登录本机调试，默认监听 http://127.0.0.1:8791）
EVAL_CONSOLE_AUTH=none uv run uvicorn evals.console.server:app --port 8791
```

### 3. 编译并安装原生 macOS 客户端
```bash
cd apps/decision-advisor   # 在 monorepo 根目录执行；独立镜像仓库中直接在根目录执行
./macos/build_app.sh --install
# 编译产物位于 macos/dist/成长决策顾问.app，并自动覆盖安装至 /Applications/成长决策顾问.app

# 生成供 GitHub Release / 应用内更新使用的安装包，并同时覆盖安装至 /Applications
./macos/build_app.sh --package
# 产物：macos/dist/DecisionAdvisor-v<X.YY>-macOS.zip
```

### 3b. 升级版本号（每次修改必做，见「〇、版本号规范」）
```bash
./bump-version.sh          # 默认 +0.01
./bump-version.sh 0.20     # 用户指定版本
./bump-version.sh --show   # 查看当前版本
```

### 4. 部署或同步至远程 24/7 VPS (`murmur-new-vps`)
```bash
cd apps/decision-advisor   # 在 monorepo 根目录执行；独立镜像仓库中直接在根目录执行

# 仅更新 VPS 上的 Python 后端代码并重启 systemd 服务（保留云端现有数据与配置）
./deploy/deploy-vps.sh

# 将本机 iCloud 记忆库与 config.local.json 一并同步至 VPS
./deploy/deploy-vps.sh --sync-vault
```

---

## 八、Agent 代码修改守则（Guardrails）

1. **严禁破坏隐私防火墙**：任何新增的检索、对话、摘要或 MCP 工具，必须默认 `allow_sensitive=False`，且在发往外部 LLM 前必须经过 `store.sanitize_for_llm()` 剥离 `<private>...</private>` 块。
2. **严禁在记忆库目录内初始化 `.git` 或写入数据库**：所有状态文件（`advisor_state.db`、`.memory-git`、`config.local.json`、`chatgpt_oauth.local.json`）必须保持物理外置，确保 Markdown 记忆库 100% 纯净。
3. **每次记忆写删操作必须闭环**：任何对 Markdown 记忆的新增、修改、追加或删除，必须依次调用 `create_snapshot()`（外置 Git 快照）→ `sync_vault_index()`（增量更新 SQLite 向量/FTS/图谱）→ `trigger_basic_memory_reindex()`。
4. **保持多模型推理参数兼容**：新增或修改 LLM 调用时，务必通过 `app/providers.py` 的 `build_provider_request()` / `call_llm()` / `stream_llm()`，切勿硬编码 `temperature` 或 `max_tokens`（以免导致 GPT-5/6、o1/o3、DeepSeek-Reasoner/V4、Claude 4.7+、Gemini 4+ 或 ChatGPT Responses API 报错）。
