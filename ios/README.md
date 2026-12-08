# 成长顾问 iOS

这个客户端采用原生 `UITextView` 悬浮双层聊天输入框（`AdvisorComposer`，兼容 iOS 26+ Liquid Glass 与中文 IME 多行输入），视觉配色与 macOS 端「白玻璃 · 温润薄荷绿」和品牌吉祥物「小思」（线条云朵）保持一致，使用独立的 App 标识（`com.sakura.DecisionAdvisorMobile`）。用 Xcode 打开 `DecisionAdvisorMobile.xcodeproj`，选真机或模拟器运行。改了 `project.yml` 或增删源文件后，在本目录运行 `xcodegen generate` 重新生成工程。

首次打开时与 Mac 一样用账号登录（或凭邀请码创建账号）；同步服务地址内置为顾问 VPS，App 界面不再展示或修改（v0.33 起）；登录令牌存在设备钥匙串里。手机和 Mac 远程模式读写同一个 VPS。

## 签名与真机安装

团队与 App 标识不写死在工程里，统一放在 `Config/Signing.xcconfig`（默认团队 `FZNVTA2X9J`、标识 `com.sakura.DecisionAdvisorMobile`）。

换了 Mac，或 Xcode 里登录的是另一个 Apple ID（例如个人团队）时，不要改默认值：

1. 复制 `Config/Signing.local.xcconfig.example` 为 `Config/Signing.local.xcconfig`（已被 `.gitignore` 忽略）。
2. 填入自己的 `DEVELOPMENT_TEAM`；个人团队不能复用别的团队注册过的标识，再把 `BUNDLE_ID_SUFFIX` 设为 `.<团队 ID>`。

之后 Xcode 直接运行，或命令行安装到真机：

```bash
xcodebuild -project DecisionAdvisorMobile.xcodeproj -scheme DecisionAdvisorMobile -configuration Release \
  -destination 'id=<设备 UDID>' -derivedDataPath /tmp/decision-advisor-ios -allowProvisioningUpdates build
xcrun devicectl device install app --device <设备 UDID> /tmp/decision-advisor-ios/Build/Products/Release-iphoneos/DecisionAdvisorMobile.app
```

个人团队签名 7 天有效，到期后重新安装即可。

## 离线与同步

- 聊天、收件箱速记和「新建一条记忆」都先存在手机上（`Application Support/AdvisorCache/state.json`，受数据保护），再按顺序上传到 VPS。没网时照常写，联网、回到前台或手动「立即同步」时自动补传。
- 每条排队内容带固定的 `client_id`，VPS 用它去重：断网重传不会重复写入消息或速记，已经生成过的回复会直接返回，不会再调用模型。
- 新建记忆用 `create_only` 写入：同路径已有不同内容时 VPS 返回 409，「设置」页会列出失败项，由你重试或放弃。
- 历史会话、记忆列表在本机有缓存，离线可以看。编辑已有记忆、提炼记忆提案、删除会话需要联网。
- 「设置 → 账号与同步」里的「退出登录」会删掉手机上的缓存和没上传的内容，VPS 上的数据不受影响。

**这版 App 依赖新的后端字段（`client_id`、`create_only`），先部署后端再装 App。** 旧后端会忽略这两个字段：重传可能出现重复，新建同名记忆会覆盖原文件。

Debug 版允许连接 `http://127.0.0.1` / `localhost` 上的本机测试后端，Release 版只接受 HTTPS。

## 设置

底部「设置」页与 macOS 端功能对齐，共 8 个分组，顶部显示当前服务器连接与上次同步状态，离线时自动禁用需要联网的配置与管理操作：

- **个人画像**：查看核心自我 5 项档案的完整度，支持 3 分钟快速建档、跨 Agent 记忆导入（粘贴提示词回复或从「文件」选择 JSON/ZIP），以及直接发起 1 对 1 冷启动访谈并切回对话页。
- **大模型**：切换默认对话模型，新增、编辑、删除并测试 API 服务商（保留空 API Key 不覆盖原密钥的语义），以及管理 ChatGPT 订阅授权与可用模型。
- **API 用量**：按 7 天 / 30 天 / 全部查看顾问回复的 Token 总量、输入/输出/缓存命中与按模型调用分布；旧版后端（未开放 `usage_stats` 或返回 404）显示不可用提示。
- **语义索引**：查看向量与图谱索引状态、配置本地 BGE / OpenAI 兼容 Embedding 引擎，并支持手动重建语义索引。
- **账号与同步**：保留手机端离线队列同步、上传失败项重试/放弃和断开清除本机数据，同时支持账号信息与登录/改密、记忆库 ZIP 导出和网页管理后台入口（显示地址，长按可复制）。邀请码管理与 ChatGPT 连接器（MCP）地址从 v0.33 起只在网页后台提供。
- **版本快照**：查看记忆库每次变更自动生成的外置 Git 版本快照列表。
- **MCP 记录**（v0.49）：查看外部 Agent 通过 MCP 读取和修改记忆的记录（近 14 天统计、全部 / 写入 / 读取 / 失败筛选），点进一条看参数与改动 diff，可撤销这次写入或打开那篇记忆编辑。macOS 端对应侧边栏「MCP 记录」。
- **关于与更新**：展示 iOS App 版本与当前服务器版本，并提供 GitHub 发布页链接。

**与 macOS 端的平台差异（替代 / 省略）**：

- **ChatGPT OAuth 回调**：macOS 监听本机回环端口自动捕获回调；iOS 改为在 Safari 打开官方授权页后手动粘贴回调 URL 完成授权（复用后端 `/api/chatgpt-oauth/complete-callback`）。
- **记忆库备份**：macOS 直接解压写入本机 iCloud 目录；iOS 改为从 `/api/vault/export` 下载 ZIP 归档并通过系统分享面板导出（可存入「文件」/ iCloud 云盘）。
- **应用内自动更新**：macOS 支持从 GitHub Releases 自动下载并替换重启；iOS 受平台机制限制省略该功能，仅保留版本号与 GitHub 发布页入口。

## 界面语言

App 支持简体中文与英文，默认跟随系统语言；也可在「设置 → 关于与更新 → 界面语言」或系统「设置 → 成长顾问 → 语言」中单独切换，重新打开 App 后生效。译文在 `Sources/Localizable.xcstrings`，新增界面文案后在 Xcode 构建一次即可同步新键，再补英文。规则见上级目录 `agent.md`「界面多语言」。

## AI 访问（MCP）

支持 MCP 的 AI 客户端可以连接同一个 VPS 的 `/mcp`。授权时勾选「一并允许此 AI 读取已保存的聊天原文」，即可使用 `list_chat_sessions`、`search_chat_history` 和 `get_chat_messages`。所有 MCP 调用都会出现在「设置 → MCP 记录」里。只有记忆权限的旧授权保持不变。返回的聊天内容会隐藏 `<private>` 段落和模型推理字段。
