import Foundation

// MARK: - 设置分组（与 macOS SettingsTab 保持一致）

enum SettingsTab: String, CaseIterable, Identifiable, Hashable, Sendable {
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

// MARK: - 思考强度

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
}

// MARK: - API 用量范围与格式化

enum APIUsageRange: String, CaseIterable, Identifiable, Hashable, Sendable {
    case days7 = "7d"
    case days30 = "30d"
    case all

    var id: String { rawValue }

    var label: String {
        switch self {
        case .days7: return String(localized: "7 天")
        case .days30: return String(localized: "30 天")
        case .all: return String(localized: "全部")
        }
    }
}

/// 中文习惯的数字格式：万 / 亿
enum APIUsageFormat {
    static func integer(_ n: Int) -> String {
        n.formatted(.number.grouping(.automatic))
    }

    static func compact(_ n: Int) -> String {
        let v = Double(n)
        guard AppLanguage.isChineseUI else {
            // 英文界面：48,800 → "48.8K"；488,300,000 → "488M"
            return v >= 10_000
                ? v.formatted(.number.notation(.compactName).precision(.fractionLength(0...1)).locale(AppLanguage.locale))
                : integer(n)
        }
        if v >= 100_000_000 {
            return (v / 100_000_000).formatted(.number.precision(.fractionLength(0...2))) + "亿"
        }
        if v >= 10_000 {
            return (v / 10_000).formatted(.number.precision(.fractionLength(0...1))) + "万"
        }
        return integer(n)
    }

    static func percent(_ fraction: Double) -> String {
        fraction.formatted(.percent.precision(.fractionLength(0...1)))
    }
}

// MARK: - Health & Index (decoder 使用 .convertFromSnakeCase，属性全用 camelCase)

struct VaultStatsDTO: Decodable, Sendable {
    let total: Int
    let byCategory: [String: Int]?
    let highImportanceEvents: Int?
    let sensitiveProtected: Int?
    let vaultPath: String?
}

struct IndexStatsDTO: Decodable, Sendable {
    let totalDocs: Int
    let embeddedDocs: Int
    let embeddingModel: String
    let lastSync: String
    let graphEdges: Int
}

struct HealthResponseDTO: Decodable, Sendable {
    let ok: Bool
    let version: String?
    let deploymentMode: String?
    let capabilities: [String]?
    let stats: VaultStatsDTO
    let index: IndexStatsDTO?
    let activeProviderId: String?
}

struct RebuildIndexResponseDTO: Decodable, Sendable {
    let ok: Bool
    let totalDocs: Int
    let embeddedDocs: Int
    let graphEdges: Int
}

// MARK: - API Usage (/api/stats)

struct APIUsageDTO: Decodable, Sendable {
    let range: String
    let overview: APIUsageOverviewDTO
    let models: [APIUsageModelDTO]
    /// 近 26 周逐日用量；与 range 无关。旧服务器可能缺省。
    let heatmap: APIUsageHeatmapDTO?
}

struct APIUsageHeatmapDTO: Decodable, Sendable {
    /// 首日（周一），yyyy-MM-dd，按请求时传入的时区
    let start: String
    let counts: [Int]
    /// 每日 Token 总量（v0.30+），与 counts 逐日对齐
    let tokens: [Int]?
}

struct APIUsageOverviewDTO: Decodable, Sendable {
    let assistantMessages: Int
    let tokens: APIUsageTokensDTO
}

struct APIUsageTokensDTO: Decodable, Sendable {
    let input: Int
    let output: Int
    let cached: Int
    let total: Int
    let trackedReplies: Int
    let cacheHitRate: Double?
}

struct APIUsageModelDTO: Decodable, Identifiable, Sendable {
    let model: String
    let providerName: String
    let replies: Int
    let sessions: Int
    let tokens: Int
    let outputTokens: Int
    let share: Double

    var id: String { model }
}

// MARK: - Token 热力图（GET /api/stats → heatmap，v0.30+ 带每日 Token）

/// 把服务器返回的逐日数组排成「列 = 周、行 = 周一…周日」的网格，并按 Token 量分 5 档着色。
struct TokenHeatmapLayout: Sendable {
    struct Day: Identifiable, Hashable, Sendable {
        let index: Int
        let year: Int
        let month: Int
        let day: Int
        let tokens: Int
        let messages: Int
        var id: Int { index }
        /// 0 = 周一 … 6 = 周日（服务器保证首日是周一）
        var weekday: Int { index % 7 }

        var title: String {
            guard !AppLanguage.isChineseUI,
                  let date = Calendar(identifier: .gregorian).date(from: DateComponents(year: year, month: month, day: day))
            else { return "\(month)月\(day)日 周\(TokenHeatmapLayout.weekdayNames[weekday])" }
            return date.formatted(.dateTime.weekday(.abbreviated).month(.abbreviated).day().locale(AppLanguage.locale))
        }
    }

    static let weekdayNames = [
        String(localized: "calendar.weekday.mon", defaultValue: "一"),
        String(localized: "calendar.weekday.tue", defaultValue: "二"),
        String(localized: "calendar.weekday.wed", defaultValue: "三"),
        String(localized: "calendar.weekday.thu", defaultValue: "四"),
        String(localized: "calendar.weekday.fri", defaultValue: "五"),
        String(localized: "calendar.weekday.sat", defaultValue: "六"),
        String(localized: "calendar.weekday.sun", defaultValue: "日"),
    ]

    /// 列顶部的月份标签：中文「11月」，英文「Nov」。
    static func monthLabel(_ month: Int) -> String {
        guard !AppLanguage.isChineseUI else { return "\(month)月" }
        var calendar = Calendar(identifier: .gregorian)
        calendar.locale = AppLanguage.locale
        let symbols = calendar.shortMonthSymbols
        return (1...symbols.count).contains(month) ? symbols[month - 1] : "\(month)"
    }

    let days: [Day]
    let weeks: Int
    let totalTokens: Int
    let maxTokens: Int
    let activeDays: Int
    /// 每一列（周）顶部的月份标签；只在该周包含某月 1 号时显示。
    let monthLabels: [String?]

    /// 旧服务器（v0.30 之前）没有 `tokens` 数组时返回 nil。
    init?(start: String, counts: [Int], tokens: [Int]?) {
        guard let tokens, !tokens.isEmpty else { return nil }
        let parts = start.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3 else { return nil }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = .current
        guard let first = calendar.date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2], hour: 12)) else {
            return nil
        }

        var items: [Day] = []
        items.reserveCapacity(tokens.count)
        for (i, value) in tokens.enumerated() {
            guard let date = calendar.date(byAdding: .day, value: i, to: first) else { continue }
            let c = calendar.dateComponents([.year, .month, .day], from: date)
            items.append(Day(
                index: i,
                year: c.year ?? 0,
                month: c.month ?? 0,
                day: c.day ?? 0,
                tokens: max(0, value),
                messages: i < counts.count ? counts[i] : 0
            ))
        }
        days = items
        weeks = (items.count + 6) / 7
        totalTokens = items.reduce(0) { $0 + $1.tokens }
        maxTokens = items.map(\.tokens).max() ?? 0
        activeDays = items.filter { $0.tokens > 0 }.count

        var labels = [String?](repeating: nil, count: weeks)
        for d in items where d.day == 1 {
            labels[d.index / 7] = Self.monthLabel(d.month)
        }
        // 第一列没有 1 号时也标上月份，除非紧挨着下一个标签会重叠。
        if let firstDay = items.first, !labels.prefix(3).contains(where: { $0 != nil }) {
            labels[0] = Self.monthLabel(firstDay.month)
        }
        monthLabels = labels
    }

    func day(week: Int, weekday: Int) -> Day? {
        let i = week * 7 + weekday
        return i < days.count ? days[i] : nil
    }

    /// 0 = 无用量；1…4 按 √(当日 / 最高) 分档，避免一两天的高峰把其余日子都压成最浅色。
    func level(of day: Day) -> Int {
        guard day.tokens > 0, maxTokens > 0 else { return 0 }
        let ratio = (Double(day.tokens) / Double(maxTokens)).squareRoot()
        return min(4, max(1, Int((ratio * 4).rounded(.up))))
    }

    func detail(for day: Day) -> String {
        guard day.tokens > 0 else {
            return day.messages > 0 ? String(localized: "\(day.title) · \(day.messages) 条消息，未记录 Token") : String(localized: "\(day.title) · 没有用量")
        }
        return String(localized: "\(day.title) · \(APIUsageFormat.compact(day.tokens)) Token · \(day.messages) 条消息")
    }
}

// MARK: - Config, Providers & ChatGPT OAuth

struct ProviderPresetDTO: Decodable, Identifiable, Hashable, Sendable {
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

    var isConfigured: Bool {
        hasApiKey == true
    }

    var displayModelName: String {
        let trimmed = model.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? name : trimmed
    }

    var defaultReasoningEffort: ReasoningEffort {
        ReasoningEffort(
            rawValue: (reasoningEffort ?? "auto").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        ) ?? .auto
    }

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
}

struct EmbeddingConfigDTO: Decodable, Equatable, Sendable {
    var mode: String
    var localModel: String
    var apiBaseUrl: String
    var apiKey: String
    var apiKeyMasked: String?
    var hasApiKey: Bool?
    var apiModel: String
}

struct NetworkInfoDTO: Decodable, Sendable {
    let localUrl: String?
    let lanUrl: String?
    let tailscaleUrl: String?
}

struct ChatGPTModelOption: Decodable, Identifiable, Hashable, Sendable {
    var id: String { slug }
    let slug: String
    let displayName: String
    let description: String?
}

struct ChatGPTOAuthFlowDTO: Decodable, Sendable {
    let state: String
    let status: String
    let error: String
}

struct ChatGPTOAuthStatusDTO: Decodable, Sendable {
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
}

struct ChatGPTOAuthStartResponse: Decodable, Sendable {
    let authUrl: String
    let state: String
    let redirectUri: String
    let isFirstRegistration: Bool
    let clientIdUsed: String
}

struct ChatGPTOAuthCompleteResponse: Decodable, Sendable {
    let ok: Bool
    let oauth: ChatGPTOAuthStatusDTO
    let config: PublicConfigDTO
}

struct ChatGPTOAuthRefreshModelsResponse: Decodable, Sendable {
    let ok: Bool
    let models: [ChatGPTModelOption]
    let oauth: ChatGPTOAuthStatusDTO
    let config: PublicConfigDTO
}

struct ChatGPTOAuthLogoutResponse: Decodable, Sendable {
    let ok: Bool
    let oauth: ChatGPTOAuthStatusDTO
    let config: PublicConfigDTO
}

struct PublicConfigDTO: Decodable, Sendable {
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
}

struct TestProviderResponseDTO: Decodable, Sendable {
    let ok: Bool
    let provider: String
    let model: String
    let reply: String
}

// MARK: - Git Snapshots

struct GitSnapshotItemDTO: Decodable, Identifiable, Hashable, Sendable {
    var id: String { hash + date }
    let hash: String
    let date: String
    let message: String
}

struct GitHistoryResponseDTO: Decodable, Sendable {
    let items: [GitSnapshotItemDTO]
}

// MARK: - Account & Invites

struct AccountDTO: Decodable, Hashable, Sendable {
    let username: String
    let displayName: String
    let createdAt: String?
    let lastLoginAt: String?
}

struct AccountSessionResponseDTO: Decodable, Sendable {
    let ok: Bool
    let token: String
    let expiresAt: String?
    let account: AccountDTO
}

struct AccountMeResponseDTO: Decodable, Sendable {
    let ok: Bool
    let account: AccountDTO?
    let legacyToken: Bool
    let sessionId: String?
}

struct InviteDTO: Decodable, Identifiable, Hashable, Sendable {
    let id: String
    let hint: String
    let note: String
    let createdBy: String
    let createdAt: String
    let expiresAt: String
    let usedBy: String?
    let usedAt: String?
    let state: String
}

struct InviteListResponseDTO: Decodable, Sendable {
    let items: [InviteDTO]
}

struct InviteCreateResponseDTO: Decodable, Sendable {
    let code: String
    let invite: InviteDTO
}

struct SimpleAckDTO: Decodable, Sendable {
    let ok: Bool
}

// MARK: - Onboarding & Cross-Agent Memory Import

struct OnboardingSlotDTO: Decodable, Identifiable, Hashable, Sendable {
    let id: String
    let path: String
    let title: String
    let description: String
    let interviewPrompt: String
    let exists: Bool
    let status: String // "empty" | "partial" | "ready"
    let charCount: Int
    let excerpt: String
}

struct AdvisorStyleOptionDTO: Decodable, Identifiable, Hashable, Sendable {
    let id: String
    let label: String
    let description: String
}

struct OnboardingStatusDTO: Decodable, Sendable {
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
}

struct QuickProfilePayload: Sendable {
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

    var requestBody: [String: Any] {
        [
            "preferred_name": preferredName,
            "life_stage": lifeStage,
            "current_focus": currentFocus,
            "core_values": coreValues,
            "values_note": valuesNote,
            "boundaries": boundaries,
            "patterns": patterns,
            "goals": goals,
            "advisor_style": advisorStyle,
            "advisor_style_note": advisorStyleNote,
            "commit": commit,
        ]
    }
}

struct QuickProfileResponseDTO: Decodable, Sendable {
    let ok: Bool
    let written: [String]
    let proposals: [AdvisorAPI.Proposal]
    let status: OnboardingStatusDTO
}

struct InterviewStartResponseDTO: Decodable, Sendable {
    let ok: Bool
    let sessionId: String
    let title: String
    let mode: String
    let openingMessage: String
    let usedFallback: Bool
    let status: OnboardingStatusDTO
}

struct ImportPromptTemplateDTO: Decodable, Identifiable, Hashable, Sendable {
    let id: String
    let title: String
    let subtitle: String
    let prompt: String
}

struct ImportPromptsResponseDTO: Decodable, Sendable {
    let templates: [ImportPromptTemplateDTO]
}

struct ImportChunkDTO: Decodable, Identifiable, Hashable, Sendable {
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
}

struct ImportPreviewResponseDTO: Decodable, Sendable {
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
}

struct ImportExtractResponseDTO: Decodable, Sendable {
    let proposals: [AdvisorAPI.Proposal]
    let providerName: String?
    let batchesProcessed: Int?
}
