import Foundation

enum AdvisorSection: String, CaseIterable, Identifiable, Sendable {
    case chat = "顾问对话"
    case memories = "记忆库"
    case inbox = "速记收件箱"
    case mcpLog = "MCP 记录"
    case settings = "设置"

    var id: String { rawValue }

    /// 界面显示名（rawValue 是稳定标识，不随语言变化）。
    var title: String {
        switch self {
        case .chat: return String(localized: "顾问对话")
        case .memories: return String(localized: "记忆库")
        case .inbox: return String(localized: "速记收件箱")
        case .mcpLog: return String(localized: "MCP 记录")
        case .settings: return String(localized: "设置")
        }
    }

    var icon: String {
        switch self {
        case .chat: return "bubble.left.and.text.bubble.right"
        case .memories: return "book.closed"
        case .inbox: return "tray.and.arrow.down"
        case .mcpLog: return "point.3.connected.trianglepath.dotted"
        case .settings: return "gearshape"
        }
    }

    /// 侧边栏主导航中显示的分区（设置移到底部账号栏）。
    static var navigationCases: [AdvisorSection] { [.chat, .memories, .inbox, .mcpLog] }
}

enum SettingsTab: String, CaseIterable, Identifiable, Sendable {
    case profile = "个人画像"
    case models = "大模型"
    case usage = "API 用量"
    case index = "语义索引"
    case account = "账号与同步"
    case snapshots = "版本快照"
    case about = "关于与更新"

    var id: String { rawValue }

    /// 界面显示名（rawValue 是稳定标识，不随语言变化）。
    var title: String {
        switch self {
        case .profile: return String(localized: "个人画像")
        case .models: return String(localized: "大模型")
        case .usage: return String(localized: "API 用量")
        case .index: return String(localized: "语义索引")
        case .account: return String(localized: "账号与同步")
        case .snapshots: return String(localized: "版本快照")
        case .about: return String(localized: "关于与更新")
        }
    }

    var icon: String {
        switch self {
        case .profile: return "person.crop.circle"
        case .models: return "cpu"
        case .usage: return "chart.bar"
        case .index: return "magnifyingglass"
        case .account: return "arrow.triangle.2.circlepath"
        case .snapshots: return "clock.arrow.circlepath"
        case .about: return "info.circle"
        }
    }
}

enum ChatMode: String, CaseIterable, Identifiable, Sendable {
    case chat
    case decision
    case interview
    case reflect

    var id: String { rawValue }

    var label: String {
        switch self {
        case .chat: return String(localized: "日常倾诉")
        case .decision: return String(localized: "9步决策")
        case .interview: return String(localized: "冷启动访谈")
        case .reflect: return String(localized: "周期反思")
        }
    }

    var icon: String {
        switch self {
        case .chat: return "bubble.left"
        case .decision: return "safari"
        case .interview: return "mic"
        case .reflect: return "sparkles"
        }
    }

    var heroTitle: String {
        switch self {
        case .chat: return String(localized: "今天想聊点什么？")
        case .decision: return String(localized: "冷静拆解这个重要选择")
        case .interview: return String(localized: "建立你的个人记忆档案")
        case .reflect: return String(localized: "回望近期轨迹与情绪模式")
        }
    }

    var placeholder: String {
        switch self {
        case .chat: return String(localized: "说说今天的经历、情绪或正在思考的事…")
        case .decision: return String(localized: "描述你正在权衡的决定与顾虑…")
        case .interview: return String(localized: "聊聊你的背景、价值取向或最早的重要经历…")
        case .reflect: return String(localized: "指定想回顾的时间段、人物或情绪主题…")
        }
    }

    var shortSubtitle: String {
        switch self {
        case .chat: return String(localized: "自由倾诉当下情绪，温和陪伴")
        case .decision: return String(localized: "9 步反讨好拆解，强制给出反方")
        case .interview: return String(localized: "温和追问，逐步建立核心档案")
        case .reflect: return String(localized: "回看近期速记，梳理情绪模式")
        }
    }
}

enum ReasoningEffort: String, CaseIterable, Identifiable, Codable, Sendable {
    case auto
    case none
    case low
    case medium
    case high
    case xhigh

    var id: String { rawValue }

    var label: String {
        switch self {
        case .auto: return String(localized: "自动")
        case .none: return String(localized: "关闭思考")
        case .low: return String(localized: "低")
        case .medium: return String(localized: "中")
        case .high: return String(localized: "高")
        case .xhigh: return String(localized: "极高")
        }
    }

    var pillLabel: String {
        switch self {
        case .auto: return String(localized: "自动")
        case .none: return String(localized: "不思考")
        case .low: return String(localized: "低")
        case .medium: return String(localized: "中")
        case .high: return String(localized: "高")
        case .xhigh: return String(localized: "极高")
        }
    }

    var pillIcon: String {
        switch self {
        case .none: return "bolt.slash"
        case .auto, .low, .medium, .high, .xhigh: return "brain"
        }
    }

    var menuIcon: String {
        switch self {
        case .auto: return "wand.and.stars"
        case .none: return "bolt.slash"
        case .low: return "dial.low"
        case .medium: return "dial.medium"
        case .high: return "dial.high"
        case .xhigh: return "flame"
        }
    }

    var subtitle: String {
        switch self {
        case .auto: return String(localized: "由模型默认策略自动决定")
        case .none: return String(localized: "尽量关闭思考链，追求最快响应")
        case .low: return String(localized: "轻度思考，适合日常倾诉与快速问答")
        case .medium: return String(localized: "均衡思考深度与响应速度")
        case .high: return String(localized: "深入推理，适合复杂权衡与 9 步决策")
        case .xhigh: return String(localized: "极限深度推理，适合重大人生决策")
        }
    }

    var isExplicit: Bool {
        self != .auto
    }
}

enum MemoryViewMode: String, CaseIterable, Identifiable, Sendable {
    case list = "列表"
    case semantic = "语义"
    case timeline = "时间轴"
    case graph = "图谱"

    var id: String { rawValue }

    /// 界面显示名（rawValue 是稳定标识，不随语言变化）。
    var title: String {
        switch self {
        case .list: return String(localized: "列表")
        case .semantic: return String(localized: "语义")
        case .timeline: return String(localized: "时间轴")
        case .graph: return String(localized: "图谱")
        }
    }
}

// MARK: - API Response Models

struct HealthResponse: Codable, Sendable {
    let ok: Bool
    let version: String?
    let deploymentMode: String?
    let capabilities: [String]?
    let stats: VaultStats
    let index: IndexStats?
    let activeProviderId: String?

    enum CodingKeys: String, CodingKey {
        case ok, version, capabilities, stats, index
        case deploymentMode = "deployment_mode"
        case activeProviderId = "active_provider_id"
    }
}

// MARK: - API Usage (GET /api/stats，设置 → API 用量只取 Token 与模型部分)

struct APIUsageDTO: Codable, Sendable {
    let range: String
    let overview: APIUsageOverviewDTO
    let models: [APIUsageModelDTO]
    /// 近 26 周逐日用量；与 range 无关。旧服务器可能缺省。
    let heatmap: APIUsageHeatmapDTO?
}

struct APIUsageHeatmapDTO: Codable, Sendable {
    /// 首日（周一），yyyy-MM-dd，按请求时传入的时区
    let start: String
    let counts: [Int]
    /// 每日 Token 总量（v0.30+），与 counts 逐日对齐
    let tokens: [Int]?
}

struct APIUsageOverviewDTO: Codable, Sendable {
    let assistantMessages: Int
    let tokens: APIUsageTokensDTO

    enum CodingKeys: String, CodingKey {
        case tokens
        case assistantMessages = "assistant_messages"
    }
}

struct APIUsageTokensDTO: Codable, Sendable {
    let input: Int
    let output: Int
    let cached: Int
    let total: Int
    let trackedReplies: Int
    let cacheHitRate: Double?

    enum CodingKeys: String, CodingKey {
        case input, output, cached, total
        case trackedReplies = "tracked_replies"
        case cacheHitRate = "cache_hit_rate"
    }
}

struct APIUsageModelDTO: Codable, Identifiable, Sendable {
    let model: String
    let providerName: String
    let replies: Int
    let sessions: Int
    let tokens: Int
    let outputTokens: Int
    let share: Double

    var id: String { model }

    enum CodingKeys: String, CodingKey {
        case model, replies, sessions, tokens, share
        case providerName = "provider_name"
        case outputTokens = "output_tokens"
    }
}

// MARK: - Chat Calendar (GET /api/stats/calendar)

struct ChatCalendarDTO: Codable, Sendable {
    /// yyyy-MM
    let month: String
    let timezone: String
    /// 服务端按客户端时区算出的今天（yyyy-MM-dd）
    let today: String
    let days: [ChatCalendarDayDTO]
    let monthChats: Int
    let activeDays: Int
    let todayChats: Int
    let totalChats: Int
    let earliestMonth: String?

    enum CodingKeys: String, CodingKey {
        case month, timezone, today, days
        case monthChats = "month_chats"
        case activeDays = "active_days"
        case todayChats = "today_chats"
        case totalChats = "total_chats"
        case earliestMonth = "earliest_month"
    }
}

struct ChatCalendarDayDTO: Codable, Identifiable, Sendable {
    /// yyyy-MM-dd
    let date: String
    /// 当天发过言的会话数
    let chats: Int
    /// 当天发出的消息数
    let messages: Int
    var id: String { date }
}

// MARK: - Account

struct AccountDTO: Codable, Hashable, Sendable {
    let username: String
    let displayName: String
    let createdAt: String?
    let lastLoginAt: String?

    enum CodingKeys: String, CodingKey {
        case username
        case displayName = "display_name"
        case createdAt = "created_at"
        case lastLoginAt = "last_login_at"
    }
}

struct AccountSessionResponse: Codable, Sendable {
    let ok: Bool
    let token: String
    let expiresAt: String?
    let account: AccountDTO

    enum CodingKeys: String, CodingKey {
        case ok, token, account
        case expiresAt = "expires_at"
    }
}

struct AccountMeResponse: Codable, Sendable {
    let ok: Bool
    let account: AccountDTO?
    let legacyToken: Bool

    enum CodingKeys: String, CodingKey {
        case ok, account
        case legacyToken = "legacy_token"
    }
}

struct AuthStatusResponse: Codable, Sendable {
    let authRequired: Bool
    let authenticated: Bool
    let hasAccounts: Bool?
    let registrationRequiresInvite: Bool?

    enum CodingKeys: String, CodingKey {
        case authenticated
        case authRequired = "auth_required"
        case hasAccounts = "has_accounts"
        case registrationRequiresInvite = "registration_requires_invite"
    }
}

/// 随消息发送的图片（base64，已在本机压缩到合适尺寸）。
struct ChatImageAttachment: Codable, Identifiable, Hashable, Sendable {
    var id: String = UUID().uuidString
    let mediaType: String
    let data: String

    enum CodingKeys: String, CodingKey {
        case mediaType = "media_type"
        case data
    }

    init(mediaType: String, data: String) {
        self.mediaType = mediaType
        self.data = data
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        mediaType = (try? c.decode(String.self, forKey: .mediaType)) ?? "image/jpeg"
        data = try c.decode(String.self, forKey: .data)
    }

    var jsonObject: [String: String] {
        ["media_type": mediaType, "data": data]
    }
}

struct AuthVerifyResponse: Codable, Sendable {
    let ok: Bool
    let deploymentMode: String?
    let version: String?

    enum CodingKeys: String, CodingKey {
        case ok, version
        case deploymentMode = "deployment_mode"
    }
}

struct VaultStats: Codable, Sendable {
    let total: Int
    let byCategory: [String: Int]
    let highImportanceEvents: Int
    let sensitiveProtected: Int
    let vaultPath: String

    enum CodingKeys: String, CodingKey {
        case total
        case byCategory = "by_category"
        case highImportanceEvents = "high_importance_events"
        case sensitiveProtected = "sensitive_protected"
        case vaultPath = "vault_path"
    }
}

struct IndexStats: Codable, Sendable {
    let totalDocs: Int
    let embeddedDocs: Int
    let embeddingModel: String
    let lastSync: String
    let graphEdges: Int

    enum CodingKeys: String, CodingKey {
        case totalDocs = "total_docs"
        case embeddedDocs = "embedded_docs"
        case embeddingModel = "embedding_model"
        case lastSync = "last_sync"
        case graphEdges = "graph_edges"
    }
}

struct SessionSummary: Codable, Identifiable, Hashable, Sendable {
    let id: String
    let title: String
    let mode: String
    let providerId: String
    let createdAt: String
    let updatedAt: String
    let messageCount: Int

    enum CodingKeys: String, CodingKey {
        case id, title, mode
        case providerId = "provider_id"
        case createdAt = "created_at"
        case updatedAt = "updated_at"
        case messageCount = "message_count"
    }
}

struct SessionsListResponse: Codable, Sendable {
    let items: [SessionSummary]
}

struct MemoryReference: Codable, Identifiable, Hashable, Sendable {
    var id: String { path + source }
    let path: String
    let title: String
    let category: String?
    let importance: Int?
    let source: String
    let reasons: [String]?
}

struct ChatMessageItem: Codable, Identifiable, Hashable, Sendable {
    var id: String
    var role: String
    var content: String
    var reasoning: String
    var model: String
    var providerName: String
    var references: [MemoryReference]
    var images: [ChatImageAttachment] = []
    var isStreaming: Bool = false

    init(
        id: String = UUID().uuidString,
        role: String,
        content: String,
        reasoning: String = "",
        model: String = "",
        providerName: String = "",
        references: [MemoryReference] = [],
        images: [ChatImageAttachment] = [],
        isStreaming: Bool = false
    ) {
        self.id = id
        self.role = role
        self.content = content
        self.reasoning = reasoning
        self.model = model
        self.providerName = providerName
        self.references = references
        self.images = images
        self.isStreaming = isStreaming
    }
}

struct SessionMessageDTO: Codable, Sendable {
    let id: Int?
    let role: String
    let content: String
    let reasoning: String?
    let model: String?
    let providerName: String?
    let references: [MemoryReference]?
    let attachments: [ChatImageAttachment]?

    enum CodingKeys: String, CodingKey {
        case id, role, content, reasoning, model, references, attachments
        case providerName = "provider_name"
    }
}

struct SessionDetailResponse: Codable, Sendable {
    let id: String
    let title: String
    let mode: String
    let providerId: String
    let messages: [SessionMessageDTO]

    enum CodingKeys: String, CodingKey {
        case id, title, mode, messages
        case providerId = "provider_id"
    }
}

// MARK: - Memories / Timeline / Graph

struct CategoryInfo: Codable, Identifiable, Hashable, Sendable {
    let id: String
    let label: String
}

struct MemorySummary: Codable, Identifiable, Hashable, Sendable {
    var id: String { path }
    let path: String
    let title: String
    let category: String
    let categoryLabel: String
    let privacy: String
    let importance: Int
    let eventTime: String
    let recordedAt: String
    let emotions: [String]
    let people: [String]
    let wikilinks: [String]
    let snippet: String
    let score: Double?
    let semantic: Double?
    let reasons: [String]?

    enum CodingKeys: String, CodingKey {
        case path, title, category, privacy, importance, emotions, people, wikilinks, snippet, score, semantic, reasons
        case categoryLabel = "category_label"
        case eventTime = "event_time"
        case recordedAt = "recorded_at"
    }
}

struct MemoriesListResponse: Codable, Sendable {
    let categories: [CategoryInfo]?
    let emotions: [String]?
    let items: [MemorySummary]
    let total: Int
}

struct EmotionDetail: Codable, Identifiable, Hashable, Sendable {
    var id: String { (name ?? "") + (trigger ?? "") }
    let name: String?
    let intensity: Int?
    let valence: String?
    let trigger: String?
    let body: String?
    let thought: String?
}

struct MemoryDetail: Codable, Sendable {
    let path: String
    let title: String
    let category: String
    let categoryLabel: String
    let privacy: String
    let importance: Int
    let eventTime: String
    let recordedAt: String
    let body: String
    let raw: String
    let emotionsDetail: [EmotionDetail]?

    enum CodingKeys: String, CodingKey {
        case path, title, category, privacy, importance, body, raw
        case categoryLabel = "category_label"
        case eventTime = "event_time"
        case recordedAt = "recorded_at"
        case emotionsDetail = "emotions_detail"
    }
}

struct TimelineItem: Codable, Identifiable, Hashable, Sendable {
    var id: String { path }
    let path: String
    let title: String
    let category: String
    let categoryLabel: String
    let eventTime: String
    let recordedAt: String
    let importance: Int
    let privacy: String
    let emotions: [String]
    let people: [String]
    let snippet: String
    let supersededBy: String?

    enum CodingKeys: String, CodingKey {
        case path, title, category, importance, privacy, emotions, people, snippet
        case categoryLabel = "category_label"
        case eventTime = "event_time"
        case recordedAt = "recorded_at"
        case supersededBy = "superseded_by"
    }
}

struct TimelineResponse: Codable, Sendable {
    let items: [TimelineItem]
    let total: Int
}

struct GraphNode: Codable, Identifiable, Hashable, Sendable {
    let id: String
    let title: String
    let category: String
    let categoryLabel: String
    let importance: Int
    let emotions: [String]

    enum CodingKeys: String, CodingKey {
        case id, title, category, importance, emotions
        case categoryLabel = "category_label"
    }
}

struct GraphEdge: Codable, Identifiable, Hashable, Sendable {
    var id: String { "\(source)->\(target):\(relationType)" }
    let source: String
    let target: String
    let label: String
    let relationType: String
    let weight: Double

    enum CodingKeys: String, CodingKey {
        case source, target, label, weight
        case relationType = "relation_type"
    }
}

struct GraphResponse: Codable, Sendable {
    let nodes: [GraphNode]
    let edges: [GraphEdge]
}

// MARK: - Semi-Auto Proposals

struct MemoryProposal: Codable, Identifiable, Sendable {
    let id: String
    let action: String
    let path: String
    let exists: Bool
    let level: Int
    let title: String
    let summary: String
    let importance: Int
    let emotions: [String]
    let relations: [String]
    var privacy: String
    let evidence: String
    var content: String
    let diff: String
    let dedup: ProposalDedupInfo?
    /// 核心自我（Level 3）提案的变化分类；其他提案为 nil。
    let jev: ProposalJevInfo?
    /// 支撑这条提案的新消息 id（会话增量提炼时由后端校验）。
    let sourceMessageIds: [Int]
    var selected: Bool = true

    /// 只是重复确认 / 无实质变化的核心自我提案：默认折叠、不勾选。
    var isFolded: Bool { jev?.folded == true }

    enum CodingKeys: String, CodingKey {
        case id, action, path, exists, level, title, summary, importance, emotions, relations, privacy, evidence, content, diff, dedup, jev
        case sourceMessageIds = "source_message_ids"
    }
}

extension MemoryProposal {
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        action = try c.decode(String.self, forKey: .action)
        path = try c.decode(String.self, forKey: .path)
        exists = try c.decode(Bool.self, forKey: .exists)
        level = try c.decode(Int.self, forKey: .level)
        title = try c.decode(String.self, forKey: .title)
        summary = try c.decode(String.self, forKey: .summary)
        importance = try c.decode(Int.self, forKey: .importance)
        emotions = try c.decode([String].self, forKey: .emotions)
        relations = try c.decode([String].self, forKey: .relations)
        privacy = try c.decode(String.self, forKey: .privacy)
        evidence = try c.decode(String.self, forKey: .evidence)
        content = try c.decode(String.self, forKey: .content)
        diff = try c.decode(String.self, forKey: .diff)
        dedup = try c.decodeIfPresent(ProposalDedupInfo.self, forKey: .dedup)
        jev = try c.decodeIfPresent(ProposalJevInfo.self, forKey: .jev)
        sourceMessageIds = try c.decodeIfPresent([Int].self, forKey: .sourceMessageIds) ?? []
        // 去重判定为「已有记忆覆盖」、或核心自我只是重复确认的提案默认不勾选，仍可手动勾回。
        selected = dedup?.action != "skip" && jev?.folded != true
    }
}

/// JEV gate：核心自我更新前先给变化分类。
/// conflict / boundary_change / new_rule 才触发画像重写；reinforcement / none 默认折叠。
struct ProposalJevInfo: Codable, Sendable {
    let changeType: String
    let triggersRewrite: Bool
    let folded: Bool
    let reason: String
    /// 与新信息冲突（或被改变适用范围）的原文句子，已在后端核对确实出现在原文中。
    let conflictQuote: String
    /// nil：该类型无需引用；false：模型给出的引用在原文中找不到，已丢弃。
    let quoteVerified: Bool?
    let newStatement: String

    enum CodingKeys: String, CodingKey {
        case folded, reason
        case changeType = "change_type"
        case triggersRewrite = "triggers_rewrite"
        case conflictQuote = "conflict_quote"
        case quoteVerified = "quote_verified"
        case newStatement = "new_statement"
    }
}

struct ProposalJevSummary: Codable, Sendable {
    let checked: Int
    let folded: Int
    let conflict: Int
    let error: String?
}

/// 会话增量提炼的检查点：本次只读了检查点之后的新消息。
struct ExtractCheckpointInfo: Codable, Sendable {
    let mode: String
    let newMessages: Int
    let remainingMessages: Int
    let upToDate: Bool
    let droppedFromBackground: Int

    enum CodingKeys: String, CodingKey {
        case mode
        case newMessages = "new_messages"
        case remainingMessages = "remaining_messages"
        case upToDate = "up_to_date"
        case droppedFromBackground = "dropped_from_background"
    }
}

/// 后端写入前去重检查的结果：召回相似旧记忆后由模型判定 store / skip / update / merge。
struct ProposalDedupInfo: Codable, Sendable {
    let action: String
    let reason: String
    let originalPath: String
    let targetPath: String
    let backfill: Bool
    let candidates: [ProposalDedupCandidate]
    /// 提炼时想直接改写一篇没读过原文的已有文件，已改为与原文合并（或追加）。
    let blindUpdate: Bool?

    enum CodingKeys: String, CodingKey {
        case action, reason, backfill, candidates
        case originalPath = "original_path"
        case targetPath = "target_path"
        case blindUpdate = "blind_update"
    }
}

struct ProposalDedupCandidate: Codable, Sendable {
    let path: String
    let title: String
    let eventTime: String

    enum CodingKeys: String, CodingKey {
        case path, title
        case eventTime = "event_time"
    }
}

struct ProposalDedupSummary: Codable, Sendable {
    let checked: Int
    let skipped: Int
    let redirected: Int
    let guarded: Int?
    let error: String?
}

struct ExtractProposalsResponse: Codable, Sendable {
    let proposals: [MemoryProposal]
    let providerName: String?
    let dedup: ProposalDedupSummary?
    let jev: ProposalJevSummary?
    let checkpoint: ExtractCheckpointInfo?

    enum CodingKeys: String, CodingKey {
        case proposals, dedup, jev, checkpoint
        case providerName = "provider_name"
    }
}

struct CommitProposalsResponse: Codable, Sendable {
    let ok: Bool
    let written: [String]
}

// MARK: - Config & Git

struct ProviderPresetDTO: Codable, Identifiable, Hashable, Sendable {
    var id: String
    var name: String
    var kind: String
    var baseUrl: String
    var apiKey: String
    var apiKeyMasked: String?
    var hasApiKey: Bool?
    var model: String
    var temperature: Double?
    var reasoningEffort: String?

    enum CodingKeys: String, CodingKey {
        case id, name, kind, model, temperature
        case baseUrl = "base_url"
        case apiKey = "api_key"
        case apiKeyMasked = "api_key_masked"
        case hasApiKey = "has_api_key"
        case reasoningEffort = "reasoning_effort"
    }
}

extension ProviderPresetDTO {
    /// 是否已完成密钥配置或 OAuth 订阅授权
    var isConfigured: Bool {
        hasApiKey == true
    }

    var displayModelName: String {
        let trimmed = model.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? name : trimmed
    }

    var defaultReasoningEffort: ReasoningEffort {
        ReasoningEffort(rawValue: (reasoningEffort ?? "auto").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()) ?? .auto
    }

    /// 判断当前模型是否支持思考强度参数（仅对明确不支持思考链的旧模型返回 false）
    var supportsReasoningEffort: Bool {
        let raw = model.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let name = raw.split(separator: "/").last.map(String.init) ?? raw
        guard !name.isEmpty else { return true }
        let legacyPrefixes = [
            "gpt-3.5", "gpt-4o", "gpt-4.1", "gpt-4-turbo", "chatgpt-4o",
            "gemini-1.5", "gemini-2.0",
            "claude-3-haiku", "claude-3-sonnet", "claude-3-opus", "claude-3-5", "claude-3.5",
        ]
        if name == "gpt-4" || legacyPrefixes.contains(where: { name.hasPrefix($0) }) {
            return false
        }
        return true
    }

    var kindIcon: String {
        switch kind {
        case "chatgpt_oauth": return "person.badge.key"
        case "deepseek": return "cpu"
        case "openai_compatible": return "network"
        case "claude": return "sparkle"
        case "gemini": return "diamond"
        default: return "cube"
        }
    }
}

struct EmbeddingConfigDTO: Codable, Sendable {
    var mode: String
    var localModel: String
    var apiBaseUrl: String
    var apiKey: String
    var apiKeyMasked: String?
    var hasApiKey: Bool?
    var apiModel: String

    enum CodingKeys: String, CodingKey {
        case mode
        case localModel = "local_model"
        case apiBaseUrl = "api_base_url"
        case apiKey = "api_key"
        case apiKeyMasked = "api_key_masked"
        case hasApiKey = "has_api_key"
        case apiModel = "api_model"
    }
}

struct NetworkInfoDTO: Codable, Sendable {
    let localUrl: String?
    let lanUrl: String?
    let tailscaleUrl: String?

    enum CodingKeys: String, CodingKey {
        case localUrl = "local_url"
        case lanUrl = "lan_url"
        case tailscaleUrl = "tailscale_url"
    }
}

struct ChatGPTModelOption: Codable, Identifiable, Hashable, Sendable {
    var id: String { slug }
    let slug: String
    let displayName: String
    let description: String?

    enum CodingKeys: String, CodingKey {
        case slug, description
        case displayName = "display_name"
    }
}

struct ChatGPTOAuthFlowDTO: Codable, Sendable {
    let state: String
    let status: String
    let error: String
}

struct ChatGPTOAuthStatusDTO: Codable, Sendable {
    let connected: Bool
    let accountEmail: String
    let accountName: String
    let planType: String
    let hasPlanUsageScope: Bool
    let hasIssuedClientId: Bool
    let clientIdMasked: String
    let expiresAt: Int
    let isExpired: Bool
    let canRefresh: Bool
    let availableModels: [ChatGPTModelOption]
    let redirectUri: String
    let updatedAt: String
    let flow: ChatGPTOAuthFlowDTO?

    enum CodingKeys: String, CodingKey {
        case connected, flow
        case accountEmail = "account_email"
        case accountName = "account_name"
        case planType = "plan_type"
        case hasPlanUsageScope = "has_plan_usage_scope"
        case hasIssuedClientId = "has_issued_client_id"
        case clientIdMasked = "client_id_masked"
        case expiresAt = "expires_at"
        case isExpired = "is_expired"
        case canRefresh = "can_refresh"
        case availableModels = "available_models"
        case redirectUri = "redirect_uri"
        case updatedAt = "updated_at"
    }
}

struct ChatGPTOAuthStartResponse: Codable, Sendable {
    let authUrl: String
    let state: String
    let redirectUri: String
    let isFirstRegistration: Bool
    let clientIdUsed: String

    enum CodingKeys: String, CodingKey {
        case state
        case authUrl = "auth_url"
        case redirectUri = "redirect_uri"
        case isFirstRegistration = "is_first_registration"
        case clientIdUsed = "client_id_used"
    }
}

struct ChatGPTOAuthCompleteResponse: Codable, Sendable {
    let ok: Bool
    let oauth: ChatGPTOAuthStatusDTO
    let config: PublicConfigDTO
}

struct ChatGPTOAuthRefreshModelsResponse: Codable, Sendable {
    let ok: Bool
    let models: [ChatGPTModelOption]
    let oauth: ChatGPTOAuthStatusDTO
    let config: PublicConfigDTO
}

struct ChatGPTOAuthLogoutResponse: Codable, Sendable {
    let ok: Bool
    let oauth: ChatGPTOAuthStatusDTO
    let config: PublicConfigDTO
}

struct PublicConfigDTO: Codable, Sendable {
    var deploymentMode: String?
    var vaultPath: String
    var publicBaseUrl: String
    var mcpEndpointUrl: String
    var hasAccessToken: Bool
    var activeProviderId: String
    var providers: [ProviderPresetDTO]
    var embedding: EmbeddingConfigDTO
    var network: NetworkInfoDTO?
    var chatgptOauth: ChatGPTOAuthStatusDTO?

    enum CodingKeys: String, CodingKey {
        case providers, embedding, network
        case deploymentMode = "deployment_mode"
        case vaultPath = "vault_path"
        case publicBaseUrl = "public_base_url"
        case mcpEndpointUrl = "mcp_endpoint_url"
        case hasAccessToken = "has_access_token"
        case activeProviderId = "active_provider_id"
        case chatgptOauth = "chatgpt_oauth"
    }
}

struct GitSnapshotItem: Codable, Identifiable, Hashable, Sendable {
    var id: String { hash + date }
    let hash: String
    let date: String
    let message: String
}

struct GitHistoryResponse: Codable, Sendable {
    let items: [GitSnapshotItem]
}

struct RebuildIndexResponse: Codable, Sendable {
    let ok: Bool
    let totalDocs: Int
    let embeddedDocs: Int
    let graphEdges: Int

    enum CodingKeys: String, CodingKey {
        case ok
        case totalDocs = "total_docs"
        case embeddedDocs = "embedded_docs"
        case graphEdges = "graph_edges"
    }
}

struct TestProviderResponse: Codable, Sendable {
    let ok: Bool
    let provider: String
    let model: String
    let reply: String
}

enum StreamEvent: Sendable {
    case meta(sessionId: String, providerName: String, model: String, references: [MemoryReference])
    case reasoning(String)
    case text(String)
    case error(String)
    case done(String)
}

// MARK: - Onboarding & Cross-Agent Memory Import

struct OnboardingSlotDTO: Codable, Identifiable, Hashable, Sendable {
    let id: String
    let path: String
    let title: String
    let description: String
    let interviewPrompt: String
    let exists: Bool
    let status: String // "empty" | "partial" | "ready"
    let charCount: Int
    let excerpt: String

    enum CodingKeys: String, CodingKey {
        case id, path, title, description, exists, status, excerpt
        case interviewPrompt = "interview_prompt"
        case charCount = "char_count"
    }
}

struct AdvisorStyleOptionDTO: Codable, Identifiable, Hashable, Sendable {
    let id: String
    let label: String
    let description: String
}

struct OnboardingStatusDTO: Codable, Sendable {
    let needsOnboarding: Bool
    let completed: Bool
    let dismissed: Bool
    let onboardingState: String
    let completeness: Int
    let readyCount: Int
    let partialCount: Int
    let emptyCount: Int
    let totalSlots: Int
    let nonCoreMemories: Int
    let hasProtocol: Bool
    let missingSlots: [String]
    let partialSlots: [String]
    let nextSlotId: String
    let slots: [OnboardingSlotDTO]
    let advisorStyles: [AdvisorStyleOptionDTO]?

    enum CodingKeys: String, CodingKey {
        case completed, dismissed, completeness, slots
        case needsOnboarding = "needs_onboarding"
        case onboardingState = "onboarding_state"
        case readyCount = "ready_count"
        case partialCount = "partial_count"
        case emptyCount = "empty_count"
        case totalSlots = "total_slots"
        case nonCoreMemories = "non_core_memories"
        case hasProtocol = "has_protocol"
        case missingSlots = "missing_slots"
        case partialSlots = "partial_slots"
        case nextSlotId = "next_slot_id"
        case advisorStyles = "advisor_styles"
    }
}

struct OnboardingStateResponse: Codable, Sendable {
    let ok: Bool
    let status: OnboardingStatusDTO
}

struct QuickProfilePayload: Encodable, Sendable {
    let preferredName: String
    let lifeStage: String
    let currentFocus: String
    let coreValues: [String]
    let valuesNote: String
    let boundaries: String
    let patterns: String
    let goals: String
    let advisorStyle: String
    let advisorStyleNote: String
    var commit: Bool

    enum CodingKeys: String, CodingKey {
        case boundaries, patterns, goals, commit
        case preferredName = "preferred_name"
        case lifeStage = "life_stage"
        case currentFocus = "current_focus"
        case coreValues = "core_values"
        case valuesNote = "values_note"
        case advisorStyle = "advisor_style"
        case advisorStyleNote = "advisor_style_note"
    }
}

struct QuickProfileResponse: Codable, Sendable {
    let ok: Bool
    let written: [String]
    let proposals: [MemoryProposal]
    let status: OnboardingStatusDTO
}

struct InterviewStartResponse: Codable, Sendable {
    let ok: Bool
    let sessionId: String
    let title: String
    let mode: String
    let openingMessage: String
    let usedFallback: Bool
    let status: OnboardingStatusDTO

    enum CodingKeys: String, CodingKey {
        case ok, title, mode, status
        case sessionId = "session_id"
        case openingMessage = "opening_message"
        case usedFallback = "used_fallback"
    }
}

struct ImportPromptTemplateDTO: Codable, Identifiable, Hashable, Sendable {
    let id: String
    let title: String
    let subtitle: String
    let prompt: String
}

struct ImportPromptsResponse: Codable, Sendable {
    let templates: [ImportPromptTemplateDTO]
}

struct ImportChunkDTO: Codable, Identifiable, Hashable, Sendable {
    let id: String
    let sourceType: String
    let sourceLabel: String
    let title: String
    let date: String
    let charCount: Int
    let signalScore: Int
    let recommended: Bool
    var selected: Bool
    let preview: String
    let content: String

    enum CodingKeys: String, CodingKey {
        case id, title, date, recommended, selected, preview, content
        case sourceType = "source_type"
        case sourceLabel = "source_label"
        case charCount = "char_count"
        case signalScore = "signal_score"
    }
}

struct ImportPreviewResponse: Codable, Sendable {
    let detectedSource: String
    let detectedLabel: String
    let summary: String
    let totalItems: Int
    let shownItems: Int
    let recommendedItems: Int
    let selectedItems: Int
    let totalChars: Int
    let selectedChars: Int
    let warnings: [String]
    let items: [ImportChunkDTO]

    enum CodingKeys: String, CodingKey {
        case summary, warnings, items
        case detectedSource = "detected_source"
        case detectedLabel = "detected_label"
        case totalItems = "total_items"
        case shownItems = "shown_items"
        case recommendedItems = "recommended_items"
        case selectedItems = "selected_items"
        case totalChars = "total_chars"
        case selectedChars = "selected_chars"
    }
}

struct ImportExtractResponse: Codable, Sendable {
    let proposals: [MemoryProposal]
    let providerName: String?
    let batchesProcessed: Int?
    let dedup: ProposalDedupSummary?

    enum CodingKeys: String, CodingKey {
        case proposals, dedup
        case providerName = "provider_name"
        case batchesProcessed = "batches_processed"
    }
}
