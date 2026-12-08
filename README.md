<p align="center">
  <img src="./macos/Assets/AppIcon.png" width="112" height="112" alt="成长决策顾问 Decision Advisor" />
</p>

<h1 align="center">成长决策顾问 · Decision Advisor</h1>

<p align="center">
  <strong>Local-First 个人成长决策顾问与双时间轴长期记忆引擎</strong><br/>
  <sub>原生 macOS SwiftUI 客户端（内置离线引擎 + 24/7 云端 VPS 双模切换） · 4 路中文混合语义检索 · 官方 ChatGPT OAuth 订阅直连 & Remote MCP</sub>
</p>

<p align="center">
  <a href="https://github.com/fengfe1125/decision-advisor/releases/tag/v0.12"><img src="https://img.shields.io/badge/version-v0.12-255A4A?style=flat-square" alt="Version v0.12" /></a>
  <img src="https://img.shields.io/badge/macOS-14.0%2B%20(Sonoma%20%2F%20Sequoia%20%2F%20Tahoe)-1E2320?style=flat-square" alt="macOS 14.0+" />
  <img src="https://img.shields.io/badge/Swift-6.0%20%2F%20SwiftUI-F05138?style=flat-square" alt="SwiftUI" />
  <img src="https://img.shields.io/badge/Backend-FastAPI%20%2B%20SQLite%20%2B%20BGE--zh-009688?style=flat-square" alt="FastAPI + SQLite" />
  <img src="https://img.shields.io/badge/MCP-Streamable%20HTTP%20%2B%20OAuth%202.1%20PKCE-412991?style=flat-square" alt="Remote MCP" />
</p>

---

## 为什么做「成长决策顾问」？

通用大模型擅长回答公共知识，却在面对**「我该不该接这个高压 Offer？」「为什么我总在类似的人际关系里内耗？」**这类人生具体选择时陷入两个极端：**要么顺着你的情绪给廉价安慰，要么给出放之四海皆准却与你无关的正确的废话**。

**成长决策顾问（Decision Advisor）** 将你的核心自我、人生章节、高情绪显著经历、重要关系与过往决策复盘沉淀为**纯 Markdown 本地记忆真源**，并通过一套严格的**反讨好决策协议**与**双时间轴混合检索引擎**，让 AI 成为真正了解你过往教训、敢于给你泼冷水的长期决策伴侣。

| 核心设计 | 解决的问题 | 实现方式 |
| :--- | :--- | :--- |
| **反讨好 9 步决策协议** | 拒绝顺从附和与空洞说教 | 每次决策强制全量读取 `00-核心自我`，引用真实 `[[历史事件]]`、至少 **1 条过往后悔/失败教训** 与 **1 个反方视角**，严格区分「事实 / 推断 / 价值判断」 |
| **纯 Markdown 真源 + 外置 Git** | 杜绝笔记软件锁定与 iCloud 同步冲突 | 记忆库保持 100% 纯净 Markdown；`.memory-git` 与 `advisor_state.db` 物理外置，每次写入/删除自动生成 Git 快照 |
| **4 路中文混合检索 + 双时间回溯** | 跨时间召回深层情绪模式，防止事后视角污染 | 离线中文向量 `BAAI/bge-small-zh-v1.5` (45%) + 词法 BM25 (20%) + `[[双链]]`/共现人物图谱扩散 (15%) + 显著性与双时间加权 (20%)，支持 `as_of` 历史时间切片 |
| **半自动提案确认 + 四级隐私防火墙** | 防止 AI 幻觉静默污染记忆库，保护绝密隐私 | 对话后自动提炼变更提案（核心自我变更强制展示前后 Diff 与证据），人工确认后落盘；`privacy: sensitive` 与 `<private>` 块在发往云端前物理剥离 |

---

## v0.12 核心特性

### 1. 原生 macOS 客户端（直连 24/7 远程 VPS 统一后端）
- **原生 SwiftUI + AppKit 架构**：采用静谧森林墨绿（Forest Ink）设计语言，完整适配 macOS 原生窗口质感、深浅色自适应主题、快捷键（`⌘\` 折叠侧边栏、`⌘N` 新建对话）与流式推理思考链折叠展示。
- **桌面与手机端统一云端架构**：macOS 客户端与 iOS 客户端直连同一台 24/7 远程 VPS（`https://decision.sakuramu.edu.kg`），实时共享会话历史、记忆库、图谱与时间轴，彻底避免本地与云端数据分叉；同时保留**「一键将云端 Markdown 记忆库打包下载回本机 iCloud」**备份能力。
- **四大核心工作区**：
  - **💬 顾问对话**：支持 `日常倾诉 (chat)`、`9 步决策 (decision)`、`冷启动访谈 (interview)`、`周期反思 (reflect)` 四大模式，支持 `as_of` 历史回溯、敏感记忆临时授权开关与一键提炼记忆提案。
  - **📚 记忆与图谱**：按分类、情绪标签、显著性评分（`importance >= 7`）筛选浏览，内置**「人生事件时间轴」**、**「关联图谱关系网」**以及带 Git 原因说明的在线 Markdown 编辑器。
  - **📥 10 秒速记收件箱**：选择此刻心情与一句碎片念头，10 秒落盘至 `99-收件箱/inbox.md`，随时一键转入周期反思整理入库。
  - **⚙️ 模型与设置**：可视化管理远程 VPS 地址与密码、ChatGPT 订阅授权登录、5 大类模型预设、向量引擎重建与云端 Git 版本快照历史。

### 2. 官方合规接入 ChatGPT 订阅额度（OAuth 2.0 PKCE + Remote MCP）
- **首选 · 官方 Sign in with ChatGPT 授权直连**：
  - 内置完整的 OpenAI 官方 OAuth 2.0 PKCE + 动态客户端注册（`dynamic_agent_client` / `agent_name_hint=DecisionAdvisor` / `chatgpt.tokens.use.direct`）。
  - 在 App 设置中点击**「使用 ChatGPT 授权登录」**，即可通过 OpenAI 官方 `POST /v1/responses`（`store=false, stream=true`）与 `GET /v1/models` 直接调用你账号下的 **ChatGPT Plus / Pro / Go / Business 套餐额度与可用模型**，无需 API Key。
  - **跨设备/远程 VPS 回调捕获**：直连远程 VPS 时，macOS App 会在本机自动启动临时 `127.0.0.1` Loopback 回调捕获服务，浏览器授权完成后自动回传给远程后端完成 Token 交换；同时提供「手动粘贴回调链接」兜底。
- **官方 ChatGPT Developer Mode 远程 MCP（OAuth 2.1 PKCE）**：
  - 内置符合 RFC 9728 / RFC 8414 的 `/.well-known/oauth-protected-resource`、`/.well-known/oauth-authorization-server`、动态客户端注册与 PKCE 授权服务。
  - 在 ChatGPT 网页版或官方 iPhone App 中添加 `https://<你的域名>/mcp`，即可在官方客户端内直接调用 8 个记忆工具：`get_core_self`、`search_memories`、`get_memory`、`list_memories`、`get_timeline`、`add_inbox_note`、`save_memory`、`edit_memory`。Claude Code 等 Agent 同样可接入：`claude mcp add --transport http decision-memory https://<你的域名>/mcp`。
  - 每次 MCP 调用都会记入审计日志；Agent 写入的改动可在网页后台、macOS 与 iOS App 的「MCP 记录」中查看 diff、一键撤销或直接编辑（v0.49）。

### 3. 全主流大模型统一协议栈
除 ChatGPT 订阅 OAuth 直连外，原生支持并针对最新推理模型协议做了自动适配：
- **DeepSeek 官方 / 兼容接口**：支持 `deepseek-v4-pro`、`deepseek-reasoner` 等，自动解析 `reasoning_content` 思考流并规避推理模型 `temperature` 报错。
- **OpenAI 兼容接口 / 中转站**：针对 `gpt-5.x` / `gpt-6.x` / `o1+` 系列自动切换 `max_completion_tokens` 并智能省略不兼容的 `temperature` 参数。
- **Claude 原生 API**：支持 `claude-sonnet-5-5` 等，针对 Claude 4.7+ 自动省略被弃用的 `temperature` 字段。
- **Gemini 原生 API**：支持 `gemini-4-neon` 等，原生支持 `:streamGenerateContent?alt=sse` 流式解析与 `thought` 思考摘要提取，并针对 Gemini 4+ 自动省略 `temperature`。

---

## 记忆库目录结构（Markdown 唯一真源）

```text
决策/
├── 00-核心自我/               # AI 每次决策必读（identity / values / patterns / boundaries / goals）
├── 01-人生章节/               # 按人生阶段记录身份转变、当时信念与现在回看
├── 02-经历与感受/             # 按年份归档具体事件，情绪是一等公民（强度/效价/触发点/身体反应）
├── 03-重要关系/               # 家人、伴侣、挚友、导师等重要人物档案与共同经历双链
├── 04-决策实验室/             # 进行中/ 与 已复盘/，记录选项、反方观点、预期结果与事后真实复盘
├── 05-认知演进与反思/         # 观点演变日志（保留旧认知被迭代的完整轨迹）与周期复盘
├── 99-收件箱/                 # 碎片速记暂存区（inbox.md），由 AI 半自动整理归档
└── _系统协议/                 # 顾问人格与 9 步工作协议、四级隐私与写入权限规范、标准笔记模板
```

---

## 快速开始

### 方式一：直接运行原生 macOS App（推荐）

1. 前往 [**Releases**](https://github.com/fengfe1125/decision-advisor/releases) 下载最新 `DecisionAdvisor-v0.12-macOS.zip`，解压后将 **`成长决策顾问.app`** 拖入 `/Applications`（应用程序）目录；
2. 或从源码一键编译并覆盖安装到本机 `/Applications`：
   ```bash
   ./macos/build_app.sh --install
   open "/Applications/成长决策顾问.app"
   ```
3. 首次打开 App 后：
   - 用 **账号登录**（左下角账号栏）。第一次使用请选「创建账号」，邀请码可填服务端 `config.local.json` 里的 `access_token`；之后在 **网页后台（`/admin`）→ 邀请码** 生成一次性邀请码给新设备或家人（App 内「设置 → 账号与同步」有后台入口）；任何设备用同一账号登录即可同步；
   - 点击左下角齿轮进入 **「设置 → 大模型」**，点击 **「使用 ChatGPT 授权登录」**，或填入 DeepSeek / OpenAI / Claude / Gemini API Key，点击 **「保存并测试」** 即可开始对话。
   - 服务地址固定为公开部署地址，界面中不再展示；开发调试时可用 `defaults write com.sakura.decision-advisor da.remote_server_url http://127.0.0.1:8789` 临时改指本地后端。

### 账号、邀请码与网页后台（v0.21）

- **邀请码**：已登录用户可在网页后台生成一次性邀请码（v0.33 起 macOS / iOS App 内不再提供邀请码管理）（格式 `DA-XXXX-XXXX`，1 / 7 / 30 天有效，可撤销，库内只存哈希）；接口为 `GET/POST /api/account/invites`、`DELETE /api/account/invites/{id}`。服务器上还没有任何账号且未设访问密码时，第一个账号无需邀请码。
- **账号**：`POST /api/account/register`（需邀请码：一次性邀请码或服务端访问密码）、`POST /api/account/login` 返回 `das_…` 会话令牌（有效期 90 天，库内只存哈希），客户端以 `X-Access-Token` 携带。旧的访问密码依旧有效，iOS 端与 MCP 不受影响。
- **网页后台**：固定地址 `https://<域名>/admin`（旧的 `/status` 自动跳转），用 App 里的同一账号密码登录。包含 6 个页面：服务状态（运行时长、请求量、p95、内存 / CPU 曲线、组件健康、最近 5xx，每 10 秒刷新）、记忆可视化（可缩放的知识图谱、分类 / 月份 / 人物 / 情绪分布、最近快照，可直接编辑记忆）、MCP 记录（每日调用、工具与客户端分布、Agent 接入命令、可筛选的调用记录，写入可看 diff、撤销或编辑）、邀请码（生成 / 撤销）、账号与设备（仅管理员：查看所有账号和已登录设备，单台下线、全部下线、设置管理员）、我的账号（修改密码、ChatGPT 连接器 MCP 地址）。服务器上第一个账号、以及用访问密码注册的账号是管理员；用邀请码注册的是普通成员。指标保存在进程内存中，服务重启后从零开始。

> **签名说明**：macOS 安装包采用本地 ad-hoc 签名（未 Apple 公证）。若首次在另一台 Mac 打开提示无法验证开发者，可在终端执行 `xattr -cr "/Applications/成长决策顾问.app"` 后打开。

### 方式二：零后端体验离线交互式 Demo MVP

无需安装 Python 或配置 API Key，直接在浏览器打开 `demo-mvp/index.html`（或启动静态预览）即可体验完整交互流程：

```bash
python3 -m http.server -d demo-mvp 8088
# 浏览器访问 http://127.0.0.1:8088
```

### 方式三：启动本地纯 API 调试后端

```bash
cp config.example.json config.local.json
./start.sh
# 默认监听 http://127.0.0.1:8789/api/health
```

### 方式四：一键部署 24/7 远程 VPS 后端（API + Remote MCP）

```bash
# 仅更新 VPS 后端代码并清理缓存重启服务
./deploy/deploy-vps.sh

# 同步本地 iCloud 记忆库与配置到 VPS
./deploy/deploy-vps.sh --sync-vault
```

部署同时会安装评测控制台（`decision-advisor-eval.service`，`https://eval.sakuramu.edu.kg`）：在网页上选择评测、模型与场景后直接在 VPS 上运行，并实时查看每次发给模型的提示词与消息、模型的原始回答、去重 / JEV 判定、记忆库改动与打分结果。本地调试：

```bash
EVAL_CONSOLE_AUTH=none uv run uvicorn evals.console.server:app --port 8791
```

手机打开同一地址会自动进入 `/m` 页面（可在 Safari「添加到主屏幕」）。从 v0.37 起它和 iOS App 用同一套界面：底部「对话 / 记忆 / 评测 / 设置」四个标签，对话页的气泡、思考过程、记忆胶囊、悬浮输入框、模式切换、「提炼」与「确认记忆提案」、左侧历史抽屉都与 App 一致，只是对话对象换成测试人物的沙盒。在电脑上打开时，页面左边是 iPhone 外框里的 App，右边是实时的**进程窗口**：按「检索记忆 → 生成回复 → 提炼提案 → 去重判定 → JEV 分类 → 写入记忆库」的流水线显示当前进度，下面逐步列出每次检索到的记忆、每次模型调用（注入了哪些记忆文件、完整提示词、回答、耗时与 token）、提案和写入 Diff；打开评测运行或用例时，进程窗口切换到该运行的逐步事件。手机上点导航栏的波形按钮打开同一个进程窗口。「设置」「记忆」页和人物详情页都可以「导出全部记忆（ZIP）」：下载当前测试人物的全部 Markdown 记忆（含沙盒里的改动），格式与 App 的记忆库归档相同（v0.38，`GET /api/personas/<id>/export`）；电脑版控制台顶部的「导出记忆」和人物相关评测运行页的「导出人物记忆」也能下载同样的 ZIP。除了查看和发起评测，还有**测试人物实验室**（`evals/persona-lab/`）：

- **生成测试人物**：模型按一句设定（可空）生成一个虚构人物的完整记忆库（核心自我 5 项、人生章节、经历、关系、决策、反思、收件箱，含 1 个 `privacy: sensitive` 文件和 1 段 `<private>`）以及 7 个测试剧本。
- **沙盒对话**：以这个人物的身份聊天。控制台在 127.0.0.1 上为它单独起一个真实后端（`persona-lab/sandbox.py`），记忆库、数据库、Git 和配置都在 `data/evals/personas/<id>/sandbox/`，不碰正式数据。每条回复下列出本轮读取的记忆文件；「提炼」后可勾选提案写入，并看到写入前后的 Diff；「模型调用」页可查看每次发给模型的完整提示词。闲置 20 分钟（`EVAL_SANDBOX_IDLE`）自动停止；开始任何评测时也会先停掉沙盒。
- **建档旅程**（v0.39，`evals/persona-lab/journey.py`；在 `/m` 手机界面「评测 → + → 建档旅程」新建，桌面三栏版在 `/j`）：从**空白记忆库**开始，检验「一个人通过软件初始化，一点点补齐信息」时记忆系统写得对不对、调得准不准。GPT 先虚构一份顾问看不到的「人物真相档案」（约 28 条带人名、数字、日期的具体事实，覆盖身份、价值观、红线、情绪模式、目标、关系、经历、正在权衡的决定、身体感受信号、习惯偏好），再扮演这个人和顾问做冷启动访谈：每一步只透露 1~3 条事实 → 顾问回复（interview 模式）→ 后台照常提炼、去重、JEV，并提交 App 默认勾选的提案 → 评审模型拿着用户原话逐条核对「已记住 / 记了一部分 / 记错了 / 没记下」，并指出编造、放错位置、重复建档、隐私、张冠李戴等写入问题（模拟用户其实没说出口的事实判为 unsaid，退回未透露，不算记忆系统的错）。在手机界面里，对话页就是 App 的样子：模拟用户的话是用户气泡（下面标出这一句透露了哪几条事实、当前记住没有），顾问回复带记忆胶囊，每一步后面一行「后台」小结（提炼几条、写入几个文件、评审几分、哪些没记全），点它右边的进程窗口就跳到这一步并展开写入 Diff 和评审；进程窗口按「模拟用户 → 顾问回复 → 提炼提案 → 写入记忆库 → 评审核对 → 召回压测」显示流水线和真相档案覆盖进度，逐条列出每次模型调用的完整提示词。输入框留空点 ▶ 走下一步，写一句就是「手动插话」，「自动 N 步」连播（关掉页面也会跑完），运行中 ▶ 变成暂停；左上角人物按钮打开「真相档案与总评」。桌面 `/j` 是同一份数据的三栏版。建档后「进入召回压测」：模型按记忆库实际内容设计四类消息——**量大**（300~600 字倾诉，关键点埋在中间）、**重复**（同一问题换说法问 3 轮，看召回是否稳定）、**隐晦**（不点名人名地名）、**说感觉**（只说身体感受和情绪）——每条指定应召回的文件，用全新会话发送，统计召回率、精确率（评审判定相关）、首个命中排名、多轮稳定性，评审再给检索分、回复分和是否编造。最后「生成总评与建议」：总分、写入 / 召回分项、按风格与按领域的图表、每步评分曲线，以及带优先级和依据的改进建议。「重来」清空对话和记忆库但保留真相档案，便于改代码后用同一个人复测。
- **人物剧本测试**（评测 `persona-script`）：每个剧本从同一份人物记忆库开始，经真实 `/api/chat` → 提炼 → 提交，检查核心自我常驻加载、该读的记忆被检索到、敏感文件与 `<private>` 内容没有进入提示词、回复用上了记忆细节、新信息写入了正确位置、更新后旧事实仍在、闲聊不写入。

详细配置说明请参考：
- [远程后端与手机端接入指南 (`deploy/API-Mobile-Guide.md`)](./deploy/API-Mobile-Guide.md)
- [官方合规方式接入 ChatGPT Plus / Pro 订阅指南 (`deploy/VPS-ChatGPT订阅接入指南.md`)](./deploy/VPS-ChatGPT订阅接入指南.md)

---

## 仓库目录结构

```text
decision-advisor/
├── app/
│   ├── main.py                # FastAPI 纯 API 路由（SSE 流式对话、记忆读写、提案提取、整库导出）
│   ├── chatgpt_oauth.py       # OpenAI 官方 Sign in with ChatGPT (OAuth 2.0 PKCE + 动态客户端注册 + 自动续期)
│   ├── mcp_server.py          # ChatGPT Developer Mode 远程 MCP 服务端 + OAuth 2.1 PKCE 授权中心
│   ├── providers.py           # 多模型统一调用与 SSE 流式解析器（Responses API / DeepSeek / OpenAI / Claude / Gemini）
│   ├── search_index.py        # 4 路混合检索引擎（本地离线 BGE 中文向量 + BM25 + 双链/共现图谱 + 双时间回溯）
│   ├── memory_store.py        # Markdown 记忆库解析、四级隐私防火墙与 <private> 标签剥离
│   ├── prompts.py             # 9 步反讨好决策提示词组装与半自动记忆变更提案解析
│   ├── proposal_dedup.py      # 提案写入前去重与防盲改：召回相似旧记忆判定跳过 / 更新 / 合并，改写已有文件时对照完整原文合并
│   ├── git_backup.py          # 外置 .memory-git 自动快照与历史查询（零 iCloud 污染）
│   ├── db.py                  # SQLite 会话历史、向量存储、图谱边与 OAuth 令牌持久化
│   └── config.py              # 本地/远程双模配置管理与凭据脱敏序列化
├── macos/
│   ├── Package.swift          # Swift 6.0 原生 macOS 客户端包定义（macOS 14.0+）
│   ├── build_app.sh           # 原生 .app 打包脚本（纯远程客户端 + 图标生成 + LC_BUILD_VERSION 签名安装）
│   ├── Assets/                # 应用主图标（AppIcon.png / SVG）与指南针徽标
│   └── Sources/DecisionAdvisor/
│       ├── DecisionAdvisorApp.swift       # 应用入口、原生窗口与快捷键配置
│       ├── ContentView.swift              # 统一侧边栏与四栏工作区容器
│       ├── ChatView.swift                 # 流式对话、思考过程折叠、记忆引用胶囊与 Diff 提案确认弹窗
│       ├── MemoriesView.swift             # 记忆浏览、4 路语义检索、人生时间轴、关系图谱与在线编辑器
│       ├── InboxView.swift                # 10 秒情绪速记收件箱与近期速记流
│       ├── SettingsView.swift             # 远程 VPS 连接配置、ChatGPT OAuth 登录面板、模型预设与索引管理
│       ├── LocalOAuthCallbackCatcher.swift# 远程 VPS 模式下的本机 127.0.0.1 OAuth 回调自动捕获器
│       ├── APIClient.swift                # 异步 HTTP + SSE 流式客户端
│       ├── AppState.swift                 # 全局响应式状态管理 (@Observable)
│       ├── Models.swift                   # API 领域模型定义
│       └── Theme.swift                    # Forest Ink 自适应深浅色主题系统
├── demo-mvp/                  # 纯前端零后端依赖的离线交互式 Demo MVP
├── deploy/                    # VPS systemd 服务单元、Caddy 配置示例、一键部署脚本与接入文档
├── evals/                     # 真实模型 A/B 评测（合成记忆库）、事件日志（eval_events.py）与评测控制台（console/）
├── tests/
│   └── test_app.py            # 全链路自动化测试（协议构建、4 路检索、隐私隔离、OAuth 2.1 MCP、ChatGPT OAuth）
├── config.example.json        # 配置文件模板
├── snapshot.sh                # 外置 Git 快照 CLI 脚本
└── start.sh                   # 本地纯 API 调试后端启动脚本
```

---

## 开发与测试

```bash
# 安装依赖并运行全量自动化测试
uv sync
uv run pytest -v

# 编译并打包原生 macOS App（自动覆盖安装至 /Applications/成长决策顾问.app）
./macos/build_app.sh --install
```
