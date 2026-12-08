import AppKit
import Foundation
import Observation

@MainActor
@Observable
final class AppState {
    var selectedSection: AdvisorSection = .chat
    var activeSettingsTab: SettingsTab = .profile
    var previousNonSettingsSection: AdvisorSection = .chat
    var isSidebarVisible: Bool = true
    var isOnline: Bool = false
    var statusBanner: String? = nil

    // Connection (server address is fixed; only overridable via `defaults write`)
    var remoteServerURL: String
    var remoteAccessToken: String
    var isBackingUpVault: Bool = false

    // Account
    var accountUsername: String
    var accountDisplayName: String
    var showAccountSheet: Bool = false
    var isSigningIn: Bool = false
    var accountError: String? = nil

    var isSignedIn: Bool { !accountUsername.isEmpty && !remoteAccessToken.isEmpty }

    /// 头像上显示的首字（中文取首字，英文取首字母大写）。
    var accountInitial: String {
        let name = accountDisplayName.isEmpty ? accountUsername : accountDisplayName
        guard let first = name.trimmingCharacters(in: .whitespaces).first else { return "?" }
        return String(first).uppercased()
    }

    /// 网页后台（服务状态、邀请码、账号与设备）地址。
    var statusPageURL: URL? { URL(string: "\(activeBaseURL)/admin") }

    private enum PrefKeys {
        static let remoteURL = "da.remote_server_url"
        static let remoteToken = "da.remote_access_token"
        static let reasoningEffort = "da.reasoning_effort"
        static let accountUsername = "da.account_username"
        static let accountDisplayName = "da.account_display_name"
    }

    init() {
        let defaults = UserDefaults.standard
        let savedURL = defaults.string(forKey: PrefKeys.remoteURL)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        self.remoteServerURL = savedURL.isEmpty ? APIClient.defaultRemoteURL : savedURL

        if let savedToken = defaults.string(forKey: PrefKeys.remoteToken), !savedToken.isEmpty {
            self.remoteAccessToken = savedToken
        } else {
            let seeded = APIClient.readSeedAccessToken()
            self.remoteAccessToken = seeded
            if !seeded.isEmpty {
                defaults.set(seeded, forKey: PrefKeys.remoteToken)
            }
        }

        self.accountUsername = defaults.string(forKey: PrefKeys.accountUsername) ?? ""
        self.accountDisplayName = defaults.string(forKey: PrefKeys.accountDisplayName) ?? ""

        if let savedEffort = defaults.string(forKey: PrefKeys.reasoningEffort),
           let parsed = ReasoningEffort(rawValue: savedEffort) {
            self.reasoningEffort = parsed
        }
    }

    var activeBaseURL: String {
        let cleaned = remoteServerURL.trimmingCharacters(in: .whitespacesAndNewlines)
        return cleaned.isEmpty ? APIClient.defaultRemoteURL : cleaned
    }

    var activeAccessToken: String {
        remoteAccessToken
    }

    var localICloudVaultPath: String {
        (NSHomeDirectory() as NSString).appendingPathComponent("Library/Mobile Documents/com~apple~CloudDocs/决策")
    }

    // Health & Config
    var health: HealthResponse?
    var config: PublicConfigDTO?
    var gitHistory: [GitSnapshotItem] = []

    // Chat & SQLite Sessions
    var sessions: [SessionSummary] = []
    var currentSessionId: String? = nil
    var messages: [ChatMessageItem] = []
    var chatMode: ChatMode = .chat
    var selectedProviderId: String = ""
    var reasoningEffort: ReasoningEffort = .auto
    var allowSensitive: Bool = false
    var useAsOfDate: Bool = false
    var asOfDate: Date = Date()
    var chatInput: String = ""
    var pendingImages: [ChatImageAttachment] = []
    var isStreaming: Bool = false

    static let maxPendingImages = 6

    func addPendingImages(_ images: [ChatImageAttachment]) {
        let room = Self.maxPendingImages - pendingImages.count
        guard room > 0 else {
            showBanner(String(localized: "每条消息最多附带 \(Self.maxPendingImages) 张图片"))
            return
        }
        pendingImages.append(contentsOf: images.prefix(room))
        if images.count > room {
            showBanner(String(localized: "每条消息最多附带 \(Self.maxPendingImages) 张图片"))
        }
    }

    func removePendingImage(_ id: String) {
        pendingImages.removeAll { $0.id == id }
    }

    func setReasoningEffort(_ effort: ReasoningEffort) {
        reasoningEffort = effort
        UserDefaults.standard.set(effort.rawValue, forKey: PrefKeys.reasoningEffort)
    }

    func switchChatGPTModel(_ slug: String) async {
        guard let previousConfig = config,
              let idx = previousConfig.providers.firstIndex(where: { $0.kind == "chatgpt_oauth" }) else { return }
        let previousSelectedProviderId = selectedProviderId
        var updatedProviders = previousConfig.providers
        updatedProviders[idx].model = slug
        let targetId = updatedProviders[idx].id

        // Optimistic update so the collapsed picker reflects the chosen model immediately
        var optimisticConfig = previousConfig
        optimisticConfig.providers = updatedProviders
        optimisticConfig.activeProviderId = targetId
        config = optimisticConfig
        selectedProviderId = targetId

        let ok = await saveSettings(
            providers: updatedProviders,
            activeProviderId: targetId,
            embedding: previousConfig.embedding,
            publicBaseUrl: previousConfig.publicBaseUrl,
            silentSuccess: true
        )
        if !ok {
            config = previousConfig
            selectedProviderId = previousSelectedProviderId
        }
    }

    // Semi-Auto Proposals
    var isExtractingProposals: Bool = false
    var proposals: [MemoryProposal] = []
    var showProposalSheet: Bool = false
    var isCommittingProposals: Bool = false

    // Onboarding & Cross-Agent Memory Import
    var onboardingStatus: OnboardingStatusDTO? = nil
    var importPromptTemplates: [ImportPromptTemplateDTO] = []
    var showOnboardingSheet: Bool = false
    var onboardingInitialRoute: String = "hub" // "hub" | "quick" | "import"
    var showImportSheet: Bool = false
    var isSubmittingQuickProfile: Bool = false
    var isStartingInterview: Bool = false
    var isPreviewingImport: Bool = false
    var isExtractingImport: Bool = false
    private var hasAutoPromptedOnboarding: Bool = false

    // Memories / Search / Timeline / Graph
    var memoryViewMode: MemoryViewMode = .list
    var categories: [CategoryInfo] = []
    var allEmotions: [String] = []
    var selectedCategory: String = "all"
    var selectedEmotion: String = ""
    var highImportanceOnly: Bool = false
    var memoryQuery: String = ""
    var searchUseAsOf: Bool = false
    var searchAsOfDate: Date = Date()
    var memories: [MemorySummary] = []
    var timelineItems: [TimelineItem] = []
    var graphData: GraphResponse = GraphResponse(nodes: [], edges: [])
    var selectedMemoryPath: String? = nil
    var currentMemoryDetail: MemoryDetail? = nil
    var isEditingMemory: Bool = false
    var editorText: String = ""

    // In-Chat Memory Preview & Memory Library Navigation
    var chatPreviewMemoryPath: String? = nil
    var chatPreviewMemoryDetail: MemoryDetail? = nil
    var isLoadingChatPreviewMemory: Bool = false
    var chatPreviewMemoryError: String? = nil
    var isMemoryListVisible: Bool = true
    var userClosedMemoryDetail: Bool = false
    var isLoadingMemoryDetail: Bool = false
    var memoryReturnSection: AdvisorSection? = nil

    var hasOpenMemory: Bool {
        selectedMemoryPath != nil || currentMemoryDetail != nil
    }

    var memoryReturnLabel: String {
        switch memoryReturnSection {
        case .chat: return String(localized: "返回对话")
        case .inbox: return String(localized: "返回收件箱")
        case .mcpLog: return String(localized: "返回 MCP 记录")
        default: return String(localized: "返回")
        }
    }

    // Inbox
    var inboxMood: String = ""
    var inboxText: String = ""
    var inboxRawContent: String = ""

    // Settings Feedback
    var isRebuildingIndex: Bool = false
    var testingProviderId: String? = nil

    // Sign in with ChatGPT OAuth
    var chatgptAuthURL: String = ""
    var chatgptPendingState: String? = nil
    var isStartingChatGPTAuth: Bool = false
    var isAwaitingChatGPTCallback: Bool = false
    var isRefreshingChatGPTModels: Bool = false
    var isCompletingChatGPTCallback: Bool = false
    private let oauthCallbackCatcher = LocalOAuthCallbackCatcher()
    private var oauthPollingTask: Task<Void, Never>? = nil

    private var api: APIClient {
        APIClient(baseURL: activeBaseURL, accessToken: activeAccessToken)
    }

    /// MCP 记录页直接使用的接口客户端（与其他页面共用同一服务地址与登录令牌）。
    var mcpAPI: APIClient { api }

    func showBanner(_ message: String) {
        statusBanner = message
        Task {
            try? await Task.sleep(for: .seconds(3.2))
            if self.statusBanner == message {
                self.statusBanner = nil
            }
        }
    }

    func openAccountSettings() {
        activeSettingsTab = .account
        selectSection(.settings)
    }

    func openStatusPage() {
        guard let url = statusPageURL else { return }
        NSWorkspace.shared.open(url)
    }

    // MARK: - Account

    private func applyAccountSession(_ res: AccountSessionResponse) {
        remoteAccessToken = res.token
        accountUsername = res.account.username
        accountDisplayName = res.account.displayName
        let defaults = UserDefaults.standard
        defaults.set(res.token, forKey: PrefKeys.remoteToken)
        defaults.set(res.account.username, forKey: PrefKeys.accountUsername)
        defaults.set(res.account.displayName, forKey: PrefKeys.accountDisplayName)
    }

    private func clearAccountSession() {
        remoteAccessToken = ""
        accountUsername = ""
        accountDisplayName = ""
        let defaults = UserDefaults.standard
        defaults.removeObject(forKey: PrefKeys.remoteToken)
        defaults.removeObject(forKey: PrefKeys.accountUsername)
        defaults.removeObject(forKey: PrefKeys.accountDisplayName)
        currentSessionId = nil
        messages = []
        sessions = []
        memories = []
        health = nil
        config = nil
        selectedMemoryPath = nil
        currentMemoryDetail = nil
        isEditingMemory = false
        closeChatMemoryPreview()
        memoryReturnSection = nil
        isMemoryListVisible = true
        userClosedMemoryDetail = false
        isLoadingMemoryDetail = false
        isOnline = false
    }

    private var deviceName: String {
        Host.current().localizedName ?? "Mac"
    }

    func signIn(username: String, password: String) async {
        guard !isSigningIn else { return }
        isSigningIn = true
        accountError = nil
        defer { isSigningIn = false }
        let client = APIClient(baseURL: activeBaseURL, accessToken: "")
        do {
            let res = try await client.login(
                username: username.trimmingCharacters(in: .whitespacesAndNewlines),
                password: password,
                device: deviceName
            )
            let switchingAccount = !accountUsername.isEmpty && accountUsername.lowercased() != res.account.username.lowercased()
            if switchingAccount { clearAccountSession() }
            applyAccountSession(res)
            showAccountSheet = false
            await bootstrap()
            showBanner(String(localized: "✅ 欢迎回来，\(res.account.displayName)"))
        } catch {
            accountError = Self.accountErrorText(error)
        }
    }

    func register(username: String, password: String, inviteCode: String, displayName: String) async {
        guard !isSigningIn else { return }
        isSigningIn = true
        accountError = nil
        defer { isSigningIn = false }
        let client = APIClient(baseURL: activeBaseURL, accessToken: "")
        do {
            let res = try await client.register(
                username: username.trimmingCharacters(in: .whitespacesAndNewlines),
                password: password,
                inviteCode: inviteCode.trimmingCharacters(in: .whitespacesAndNewlines),
                displayName: displayName.trimmingCharacters(in: .whitespacesAndNewlines),
                device: deviceName
            )
            applyAccountSession(res)
            showAccountSheet = false
            await bootstrap()
            showBanner(String(localized: "✅ 账号已创建，欢迎 \(res.account.displayName)"))
        } catch {
            accountError = Self.accountErrorText(error)
        }
    }

    func signOut() async {
        await api.logout()
        clearAccountSession()
        accountError = nil
        selectedSection = .chat
        showAccountSheet = true
    }

    func changeAccountPassword(old: String, new: String) async -> Bool {
        do {
            try await api.changePassword(old: old, new: new)
            showBanner(String(localized: "✅ 密码已更新，其他设备已退出登录"))
            return true
        } catch {
            showBanner("❌ \(Self.accountErrorText(error))")
            return false
        }
    }

    /// 校验已保存的登录状态；会话失效时弹出登录窗口。
    func refreshAccount() async {
        guard !remoteAccessToken.isEmpty else {
            showAccountSheet = true
            return
        }
        do {
            let me = try await api.fetchAccount()
            if let account = me.account {
                accountUsername = account.username
                accountDisplayName = account.displayName
                UserDefaults.standard.set(account.username, forKey: PrefKeys.accountUsername)
                UserDefaults.standard.set(account.displayName, forKey: PrefKeys.accountDisplayName)
            }
        } catch let error as APIError where error.isUnauthorized {
            clearAccountSession()
            accountError = String(localized: "登录已失效，请重新登录")
            showAccountSheet = true
        } catch {
            // Offline: keep the cached account and try again later.
        }
    }

    private static func accountErrorText(_ error: Error) -> String {
        if let api = error as? APIError {
            switch api {
            case .httpError(401, let detail):
                return detail.isEmpty ? String(localized: "账号或密码不正确") : detail
            default:
                return api.localizedDescription
            }
        }
        return error.localizedDescription
    }

    func openModelsSettings() {
        activeSettingsTab = .models
        selectSection(.settings)
    }

    func openAboutAndUpdates() {
        activeSettingsTab = .about
        selectSection(.settings)
    }

    func bootstrap() async {
        await refreshAccount()
        guard !remoteAccessToken.isEmpty else { return }
        await refreshHealthAndConfig()
        await refreshSessions()
        await refreshMemories()
        await refreshOnboardingStatus(autoPresent: true)
    }

    func backupRemoteVaultToLocalICloud() async {
        guard !isBackingUpVault else { return }
        isBackingUpVault = true
        defer { isBackingUpVault = false }

        do {
            let zipData = try await api.downloadVaultArchive()
            let tempZip = FileManager.default.temporaryDirectory
                .appendingPathComponent("decision-vault-\(UUID().uuidString).zip")
            try zipData.write(to: tempZip)
            defer { try? FileManager.default.removeItem(at: tempZip) }

            let dstDir = URL(fileURLWithPath: localICloudVaultPath, isDirectory: true)
            try FileManager.default.createDirectory(at: dstDir, withIntermediateDirectories: true)

            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/unzip")
            proc.arguments = ["-oq", tempZip.path, "-d", dstDir.path]
            try proc.run()
            proc.waitUntilExit()

            if proc.terminationStatus == 0 {
                showBanner(String(localized: "✅ 已将记忆库备份到本机 iCloud 目录"))
            } else {
                showBanner(String(localized: "❌ 解压同步失败 (exit \(proc.terminationStatus))"))
            }
        } catch {
            showBanner(String(localized: "❌ 备份失败：\(error.localizedDescription)"))
        }
    }

    func selectSection(_ section: AdvisorSection) {
        if section == .settings && selectedSection != .settings {
            previousNonSettingsSection = selectedSection
        }
        if section != .memories {
            memoryReturnSection = nil
        }
        selectedSection = section
        Task {
            if section == .memories { await refreshMemories() }
            if section == .inbox { await refreshInbox() }
            if section == .settings {
                await refreshHealthAndConfig()
                await refreshGitHistory()
            }
        }
    }

    func exitSettings() {
        let target = previousNonSettingsSection == .settings ? .chat : previousNonSettingsSection
        selectSection(target)
    }

    private func syncSelectedProviderIfNeeded(using cfg: PublicConfigDTO) {
        if let current = cfg.providers.first(where: { $0.id == self.selectedProviderId }), current.isConfigured {
            return
        }
        if let active = cfg.providers.first(where: { $0.id == cfg.activeProviderId && $0.isConfigured }) {
            self.selectedProviderId = active.id
        } else if let firstConfigured = cfg.providers.first(where: \.isConfigured) {
            self.selectedProviderId = firstConfigured.id
        } else if self.selectedProviderId.isEmpty || !cfg.providers.contains(where: { $0.id == self.selectedProviderId }) {
            self.selectedProviderId = cfg.activeProviderId
        }
    }

    func refreshHealthAndConfig() async {
        guard !remoteAccessToken.isEmpty else {
            self.isOnline = false
            return
        }
        do {
            async let h = api.fetchHealth()
            async let c = api.fetchConfig()
            let (healthRes, cfgRes) = try await (h, c)
            self.health = healthRes
            self.config = cfgRes
            self.isOnline = true
            syncSelectedProviderIfNeeded(using: cfgRes)
        } catch let error as APIError where error.isUnauthorized {
            self.isOnline = false
            clearAccountSession()
            accountError = String(localized: "登录已失效，请重新登录")
            showAccountSheet = true
        } catch {
            self.isOnline = false
            self.showBanner(error.localizedDescription)
        }
    }

    // MARK: - API Usage

    /// 服务器是否已部署用量统计接口（v0.25+）。health 尚未加载时先乐观尝试。
    var serverSupportsAPIUsage: Bool {
        guard let caps = health?.capabilities else { return true }
        return caps.contains("usage_stats")
    }

    func fetchAPIUsage(range: String) async throws -> APIUsageDTO {
        try await api.fetchAPIUsage(range: range, timeZone: TimeZone.current.identifier)
    }

    // MARK: - Chat Calendar

    /// 服务器是否已部署聊天日历接口（v0.25+）。health 尚未加载时先乐观尝试。
    var serverSupportsChatCalendar: Bool {
        guard let caps = health?.capabilities else { return true }
        return caps.contains("chat_calendar")
    }

    func fetchChatCalendar(month: String) async throws -> ChatCalendarDTO {
        try await api.fetchChatCalendar(month: month, timeZone: TimeZone.current.identifier)
    }

    // MARK: - Sessions & Streaming Chat

    func refreshSessions() async {
        do {
            let res = try await api.fetchSessions()
            self.sessions = res.items
        } catch {
            // Keep silent if offline
        }
    }

    func openSession(_ id: String) async {
        memoryReturnSection = nil
        closeChatMemoryPreview()
        do {
            let detail = try await api.fetchSession(id: id)
            self.currentSessionId = detail.id
            self.chatMode = ChatMode(rawValue: detail.mode) ?? .chat
            if !detail.providerId.isEmpty {
                self.selectedProviderId = detail.providerId
            }
            self.messages = detail.messages.map { dto in
                ChatMessageItem(
                    id: dto.id.map(String.init) ?? UUID().uuidString,
                    role: dto.role,
                    content: dto.content,
                    reasoning: dto.reasoning ?? "",
                    model: dto.model ?? "",
                    providerName: dto.providerName ?? "",
                    references: dto.references ?? [],
                    images: dto.attachments ?? []
                )
            }
        } catch {
            self.showBanner(String(localized: "加载历史对话失败：\(error.localizedDescription)"))
        }
    }

    func startNewChat() {
        currentSessionId = nil
        messages = []
        memoryReturnSection = nil
        closeChatMemoryPreview()
    }

    func deleteSession(_ id: String) async {
        do {
            try await api.deleteSession(id: id)
            if currentSessionId == id {
                startNewChat()
            }
            await refreshSessions()
            showBanner(String(localized: "已删除历史对话"))
        } catch {
            showBanner(error.localizedDescription)
        }
    }

    private func formatDate(_ date: Date) -> String {
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyy-MM-dd"
        return fmt.string(from: date)
    }

    func sendChat(overrideText: String? = nil) async {
        guard !isStreaming else { return }
        let text = (overrideText ?? chatInput).trimmingCharacters(in: .whitespacesAndNewlines)
        let images = overrideText == nil ? pendingImages : []
        guard !text.isEmpty || !images.isEmpty else { return }

        if overrideText == nil {
            chatInput = ""
            pendingImages = []
        }
        let userMessage = ChatMessageItem(role: "user", content: text, images: images)
        let historyToSend = messages + [userMessage]
        messages.append(userMessage)

        let assistantIdx = messages.count
        messages.append(ChatMessageItem(role: "assistant", content: "", isStreaming: true))
        isStreaming = true

        let asOfStr = useAsOfDate ? formatDate(asOfDate) : nil
        let stream = api.streamChat(
            sessionId: currentSessionId,
            messages: historyToSend,
            mode: chatMode,
            providerId: selectedProviderId.isEmpty ? nil : selectedProviderId,
            allowSensitive: allowSensitive,
            asOf: asOfStr,
            reasoningEffort: reasoningEffort
        )

        do {
            for try await event in stream {
                guard assistantIdx < messages.count else { break }
                switch event {
                case .meta(let sid, let pname, let model, let refs):
                    if !sid.isEmpty { currentSessionId = sid }
                    messages[assistantIdx].providerName = pname
                    messages[assistantIdx].model = model
                    messages[assistantIdx].references = refs
                case .reasoning(let delta):
                    messages[assistantIdx].reasoning += delta
                case .text(let delta):
                    messages[assistantIdx].content += delta
                case .error(let detail):
                    messages[assistantIdx].content = String(localized: "⚠️ 调用失败：\(detail)\n\n请在「设置 → 大模型」中检查对应模型的 API Key 与 Base URL。")
                case .done(let sid):
                    if !sid.isEmpty { currentSessionId = sid }
                }
            }
        } catch {
            if assistantIdx < messages.count {
                messages[assistantIdx].content = String(localized: "⚠️ 连接失败：\(error.localizedDescription)")
            }
        }

        if assistantIdx < messages.count {
            messages[assistantIdx].isStreaming = false
        }
        isStreaming = false
        await refreshSessions()
    }

    // MARK: - Semi-Auto Proposals

    /// - Parameter reprocess: 忽略会话检查点，重新提炼最近的消息（例如上次的提案被误关掉）。
    func extractProposals(reprocess: Bool = false) async {
        guard !messages.isEmpty, !isExtractingProposals else { return }
        isExtractingProposals = true
        defer { isExtractingProposals = false }
        do {
            let res = try await api.extractProposals(
                sessionId: currentSessionId,
                messages: messages,
                providerId: selectedProviderId.isEmpty ? nil : selectedProviderId,
                allowSensitive: allowSensitive,
                reprocess: reprocess
            )
            if res.checkpoint?.upToDate == true {
                showBanner(String(localized: "这段对话的新消息都已提炼过；如需重来，可右键「提炼记忆」选择重新提炼最近消息"))
                return
            }
            let remaining = res.checkpoint?.remainingMessages ?? 0
            if res.proposals.isEmpty {
                showBanner(remaining > 0
                    ? String(localized: "这批消息暂无需要沉淀的记忆，还有 \(remaining) 条新消息未提炼，可再次点击提炼")
                    : String(localized: "本轮对话暂无需要新沉淀的正式记忆"))
                return
            }
            self.proposals = res.proposals
            self.showProposalSheet = true
            let notes = [
                dedupBannerText(res.dedup),
                jevBannerText(res.jev),
                remaining > 0 ? String(localized: "还有 \(remaining) 条新消息未提炼，写入后可再次提炼") : nil,
            ].compactMap { $0 }
            if !notes.isEmpty { showBanner(notes.joined(separator: "；")) }
        } catch {
            showBanner(String(localized: "提炼失败：\(error.localizedDescription)"))
        }
    }

    /// 核心自我变化分类的提示：有冲突或折叠了重复确认时才提示。
    private func jevBannerText(_ summary: ProposalJevSummary?) -> String? {
        guard let summary else { return nil }
        if let err = summary.error, !err.isEmpty { return err }
        var parts: [String] = []
        if summary.conflict > 0 { parts.append(String(localized: "\(summary.conflict) 条核心自我更新与现有画像冲突，请重点核对")) }
        if summary.folded > 0 { parts.append(String(localized: "\(summary.folded) 条只是重复确认已有画像，已折叠且默认不写入")) }
        return parts.isEmpty ? nil : parts.joined(separator: "；")
    }

    /// 去重检查有结果（或失败）时给出一句提示；没有命中相似记忆时返回 nil。
    private func dedupBannerText(_ summary: ProposalDedupSummary?) -> String? {
        guard let summary else { return nil }
        if let err = summary.error, !err.isEmpty { return err }
        let guarded = summary.guarded ?? 0
        guard summary.skipped > 0 || summary.redirected > 0 || guarded > 0 else { return nil }
        var note = String(localized: "已核对相似记忆：\(summary.skipped) 条与已有记忆重复（默认不勾选），\(summary.redirected) 条改为更新已有文档")
        if guarded > 0 {
            note += String(localized: "；\(guarded) 条对已有文件的改写已与原文合并")
        }
        return note
    }

    func commitSelectedProposals() async {
        let chosen = proposals.filter { $0.selected }
        guard !chosen.isEmpty else {
            showBanner(String(localized: "请至少勾选 1 条记忆"))
            return
        }
        isCommittingProposals = true
        defer { isCommittingProposals = false }
        do {
            let res = try await api.commitProposals(sessionId: currentSessionId, proposals: chosen)
            showProposalSheet = false
            showBanner(String(localized: "已写入 \(res.written.count) 篇记忆并生成 Git 快照"))
            await refreshHealthAndConfig()
            await refreshMemories()
            await refreshOnboardingStatus(autoPresent: false)
        } catch {
            showBanner(String(localized: "写入失败：\(error.localizedDescription)"))
        }
    }

    // MARK: - Onboarding & Cross-Agent Memory Import

    func refreshOnboardingStatus(autoPresent: Bool = false) async {
        do {
            let st = try await api.fetchOnboardingStatus()
            self.onboardingStatus = st
            if autoPresent && st.needsOnboarding && !hasAutoPromptedOnboarding {
                hasAutoPromptedOnboarding = true
                onboardingInitialRoute = "hub"
                showOnboardingSheet = true
            }
        } catch {
            // Keep silent if backend doesn't support onboarding yet or is offline
        }
    }

    func openOnboardingWizard(route: String = "hub") {
        onboardingInitialRoute = route
        showOnboardingSheet = true
        Task {
            await refreshOnboardingStatus(autoPresent: false)
            await ensureImportPromptsLoaded()
        }
    }

    func openMemoryImportSheet() {
        showImportSheet = true
        Task {
            await ensureImportPromptsLoaded()
        }
    }

    func dismissOnboarding() async {
        showOnboardingSheet = false
        do {
            let res = try await api.updateOnboardingState("dismissed")
            self.onboardingStatus = res.status
            showBanner(String(localized: "已暂跳过引导，随时可在「设置 → 个人画像」或菜单栏重新打开"))
        } catch {
            // Still dismiss locally even if request fails
        }
    }

    func submitQuickProfile(_ payload: QuickProfilePayload, commit: Bool) async -> Bool {
        guard !isSubmittingQuickProfile else { return false }
        isSubmittingQuickProfile = true
        defer { isSubmittingQuickProfile = false }

        var req = payload
        req.commit = commit
        do {
            let res = try await api.submitQuickProfile(req)
            self.onboardingStatus = res.status
            if commit {
                showOnboardingSheet = false
                showBanner(String(localized: "✅ 已建立 \(res.written.count) 份核心自我档案并生成 Git 快照"))
                await refreshHealthAndConfig()
                await refreshMemories()
            } else {
                self.proposals = res.proposals
                showOnboardingSheet = false
                showProposalSheet = true
            }
            return true
        } catch {
            showBanner(String(localized: "❌ 建档失败：\(error.localizedDescription)"))
            return false
        }
    }

    func startGuidedInterview(focusSlot: String? = nil) async {
        guard !isStartingInterview else { return }
        isStartingInterview = true
        defer { isStartingInterview = false }

        do {
            let res = try await api.startOnboardingInterview(
                focusSlot: focusSlot,
                providerId: selectedProviderId.isEmpty ? nil : selectedProviderId,
                allowSensitive: allowSensitive
            )
            self.onboardingStatus = res.status
            showOnboardingSheet = false
            selectedSection = .chat
            chatMode = .interview
            await refreshSessions()
            await openSession(res.sessionId)
            if res.usedFallback {
                showBanner(String(localized: "已开启冷启动访谈（配置大模型后即可继续对话）"))
            } else {
                showBanner(String(localized: "已开启冷启动访谈，直接回复顾问的问题即可"))
            }
        } catch {
            showBanner(String(localized: "❌ 开启访谈失败：\(error.localizedDescription)"))
        }
    }

    func ensureImportPromptsLoaded() async {
        if !importPromptTemplates.isEmpty { return }
        do {
            let res = try await api.fetchImportPrompts()
            self.importPromptTemplates = res.templates
        } catch {
            // Use fallback templates inside UI if backend call fails
        }
    }

    func previewAgentImport(rawText: String, files: [(name: String, data: Data)], sourceHint: String = "auto") async throws -> ImportPreviewResponse {
        isPreviewingImport = true
        defer { isPreviewingImport = false }
        let encodedFiles: [[String: String]] = files.map { item in
            [
                "filename": item.name,
                "content_base64": item.data.base64EncodedString(),
            ]
        }
        return try await api.previewAgentImport(rawText: rawText, files: encodedFiles, sourceHint: sourceHint)
    }

    func extractAgentImport(items: [ImportChunkDTO], sourceLabel: String) async -> Bool {
        guard !items.isEmpty, !isExtractingImport else { return false }
        isExtractingImport = true
        defer { isExtractingImport = false }
        do {
            let res = try await api.extractAgentImport(
                items: items,
                sourceLabel: sourceLabel,
                providerId: selectedProviderId.isEmpty ? nil : selectedProviderId,
                allowSensitive: allowSensitive
            )
            if res.proposals.isEmpty {
                showBanner(String(localized: "未从所选内容中提炼出需要新增或更新的个人记忆"))
                return false
            }
            self.proposals = res.proposals
            showOnboardingSheet = false
            showImportSheet = false
            showProposalSheet = true
            showBanner(dedupBannerText(res.dedup) ?? String(localized: "✅ 已提炼 \(res.proposals.count) 条记忆提案，请审阅 Diff 后确认写入"))
            return true
        } catch {
            showBanner(String(localized: "❌ 记忆提炼失败：\(error.localizedDescription)"))
            return false
        }
    }

    // MARK: - Memories / Timeline / Graph

    func refreshMemories() async {
        do {
            switch memoryViewMode {
            case .list:
                let res = try await api.fetchMemories(
                    category: selectedCategory,
                    query: memoryQuery,
                    emotion: selectedEmotion,
                    minImportance: highImportanceOnly ? 7 : 1
                )
                if let cats = res.categories {
                    self.categories = [CategoryInfo(id: "all", label: String(localized: "全部"))] + cats
                }
                if let emos = res.emotions {
                    self.allEmotions = emos
                }
                self.memories = res.items
                if self.selectedMemoryPath == nil && !self.userClosedMemoryDetail, let first = res.items.first {
                    await self.openMemory(path: first.path)
                }
            case .semantic:
                let q = memoryQuery.trimmingCharacters(in: .whitespacesAndNewlines)
                if q.isEmpty {
                    self.memories = []
                } else {
                    let res = try await api.semanticSearch(
                        query: q,
                        asOf: searchUseAsOf ? formatDate(searchAsOfDate) : ""
                    )
                    self.memories = res.items
                    if self.selectedMemoryPath == nil && !self.userClosedMemoryDetail, let first = res.items.first {
                        await self.openMemory(path: first.path)
                    }
                }
            case .timeline:
                let res = try await api.fetchTimeline()
                self.timelineItems = res.items
            case .graph:
                self.graphData = try await api.fetchGraph()
            }
        } catch {
            showBanner(String(localized: "加载记忆失败：\(error.localizedDescription)"))
        }
    }

    func openChatMemoryPreview(path: String) async {
        if chatPreviewMemoryPath == path && chatPreviewMemoryError == nil && !isLoadingChatPreviewMemory {
            closeChatMemoryPreview()
            return
        }
        chatPreviewMemoryPath = path
        chatPreviewMemoryError = nil
        isLoadingChatPreviewMemory = true
        if chatPreviewMemoryDetail?.path != path {
            chatPreviewMemoryDetail = nil
        }
        do {
            let detail = try await api.fetchMemoryFile(path: path)
            guard self.chatPreviewMemoryPath == path else { return }
            self.chatPreviewMemoryDetail = detail
            self.isLoadingChatPreviewMemory = false
        } catch {
            guard self.chatPreviewMemoryPath == path else { return }
            self.chatPreviewMemoryError = error.localizedDescription
            self.isLoadingChatPreviewMemory = false
        }
    }

    func closeChatMemoryPreview() {
        chatPreviewMemoryPath = nil
        chatPreviewMemoryDetail = nil
        isLoadingChatPreviewMemory = false
        chatPreviewMemoryError = nil
    }

    func openMemory(path: String) async {
        userClosedMemoryDetail = false
        selectedMemoryPath = path
        isLoadingMemoryDetail = true
        if currentMemoryDetail?.path != path {
            currentMemoryDetail = nil
            isEditingMemory = false
        }
        do {
            let detail = try await api.fetchMemoryFile(path: path)
            guard self.selectedMemoryPath == path else { return }
            self.currentMemoryDetail = detail
            self.editorText = detail.raw
            self.isEditingMemory = false
            self.isLoadingMemoryDetail = false
        } catch {
            guard self.selectedMemoryPath == path else { return }
            self.isLoadingMemoryDetail = false
            showBanner(String(localized: "读取记忆失败：\(error.localizedDescription)"))
        }
    }

    func closeCurrentMemory() {
        selectedMemoryPath = nil
        currentMemoryDetail = nil
        isEditingMemory = false
        editorText = ""
        isLoadingMemoryDetail = false
        userClosedMemoryDetail = true
        isMemoryListVisible = true
    }

    func returnFromMemory() {
        let target = memoryReturnSection ?? .chat
        memoryReturnSection = nil
        selectedSection = target
    }

    func jumpToMemory(path: String) async {
        if selectedSection != .memories {
            memoryReturnSection = selectedSection
        }
        let cached = (chatPreviewMemoryDetail?.path == path) ? chatPreviewMemoryDetail : nil
        closeChatMemoryPreview()
        selectedCategory = "all"
        selectedEmotion = ""
        highImportanceOnly = false
        memoryQuery = ""
        userClosedMemoryDetail = false
        isMemoryListVisible = true
        memoryViewMode = .list
        selectedMemoryPath = path
        if let cached {
            currentMemoryDetail = cached
            editorText = cached.raw
            isEditingMemory = false
        }
        selectedSection = .memories
        await openMemory(path: path)
        await refreshMemories()
    }

    func saveEditedMemory() async {
        guard let detail = currentMemoryDetail else { return }
        do {
            try await api.saveMemoryFile(path: detail.path, content: editorText)
            showBanner(String(localized: "已保存并刷新索引与快照"))
            await openMemory(path: detail.path)
            await refreshMemories()
            await refreshHealthAndConfig()
        } catch {
            showBanner(String(localized: "保存失败：\(error.localizedDescription)"))
        }
    }

    func deleteCurrentMemory() async {
        guard let detail = currentMemoryDetail else { return }
        do {
            try await api.deleteMemoryFile(path: detail.path)
            selectedMemoryPath = nil
            currentMemoryDetail = nil
            isEditingMemory = false
            isMemoryListVisible = true
            showBanner(String(localized: "已删除记忆并记录 Git 快照"))
            await refreshMemories()
            await refreshHealthAndConfig()
        } catch {
            showBanner(String(localized: "删除失败：\(error.localizedDescription)"))
        }
    }

    // MARK: - Inbox

    func refreshInbox() async {
        do {
            let doc = try await api.fetchMemoryFile(path: "99-收件箱/inbox.md")
            self.inboxRawContent = doc.body
        } catch {
            self.inboxRawContent = ""
        }
    }

    func submitInbox() async {
        let text = inboxText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else {
            showBanner(String(localized: "先写下此刻的感受或想法吧"))
            return
        }
        do {
            try await api.addInbox(text: text, mood: inboxMood)
            inboxText = ""
            inboxMood = ""
            showBanner(String(localized: "已存入收件箱并同步 iCloud"))
            await refreshInbox()
            await refreshHealthAndConfig()
        } catch {
            showBanner(error.localizedDescription)
        }
    }

    // MARK: - Settings

    func refreshGitHistory() async {
        do {
            let res = try await api.fetchGitHistory()
            self.gitHistory = res.items
        } catch {}
    }

    @discardableResult
    func saveSettings(
        providers: [ProviderPresetDTO],
        activeProviderId: String,
        embedding: EmbeddingConfigDTO,
        publicBaseUrl: String,
        newAccessToken: String? = nil,
        silentSuccess: Bool = false
    ) async -> Bool {
        let payload: [String: Any] = [
            "active_provider_id": activeProviderId,
            "public_base_url": publicBaseUrl,
            "providers": providers.map {
                [
                    "id": $0.id,
                    "name": $0.name,
                    "kind": $0.kind,
                    "base_url": $0.baseUrl,
                    "model": $0.model,
                    "api_key": $0.apiKey,
                    "reasoning_effort": $0.defaultReasoningEffort.rawValue,
                ]
            },
            "embedding": [
                "mode": embedding.mode,
                "local_model": embedding.localModel,
                "api_base_url": embedding.apiBaseUrl,
                "api_model": embedding.apiModel,
                "api_key": embedding.apiKey,
            ],
        ]
        do {
            let updated = try await api.saveConfig(payload)
            self.config = updated
            self.selectedProviderId = updated.activeProviderId
            syncSelectedProviderIfNeeded(using: updated)
            if !silentSuccess {
                showBanner(String(localized: "✅ 设置已保存"))
            }
            return true
        } catch {
            showBanner(String(localized: "保存设置失败：\(error.localizedDescription)"))
            return false
        }
    }

    func testProvider(_ id: String) async {
        testingProviderId = id
        defer { testingProviderId = nil }
        do {
            let res = try await api.testProvider(providerId: id)
            showBanner(String(localized: "✅ \(res.provider) 连通成功：\(res.reply)"))
        } catch {
            showBanner(String(localized: "❌ 连通失败：\(error.localizedDescription)"))
        }
    }

    func rebuildVectorIndex() async {
        isRebuildingIndex = true
        defer { isRebuildingIndex = false }
        do {
            let res = try await api.rebuildIndex()
            showBanner(String(localized: "索引完成：\(res.embeddedDocs)/\(res.totalDocs) 篇已向量化，\(res.graphEdges) 条图谱边"))
            await refreshHealthAndConfig()
        } catch {
            showBanner(String(localized: "重建失败：\(error.localizedDescription)"))
        }
    }

    // MARK: - Sign in with ChatGPT (OAuth 2.0 PKCE + Subscription Quota)

    func cancelChatGPTLoginWait() {
        oauthPollingTask?.cancel()
        oauthPollingTask = nil
        oauthCallbackCatcher.stop()
        isAwaitingChatGPTCallback = false
        chatgptPendingState = nil
    }

    func startChatGPTLogin(forceRegister: Bool = false, openBrowser: Bool = true) async {
        guard !isStartingChatGPTAuth else { return }
        isStartingChatGPTAuth = true
        defer { isStartingChatGPTAuth = false }

        cancelChatGPTLoginWait()

        var redirectPort: Int? = nil
        let remoteClient = self.api
        do {
            let port = try await oauthCallbackCatcher.start { [weak self] callbackURL in
                do {
                    let res = try await remoteClient.completeChatGPTOAuthCallback(callbackUrl: callbackURL)
                    await MainActor.run {
                        guard let self else { return }
                        self.config = res.config
                        self.selectedProviderId = res.config.activeProviderId
                        self.isAwaitingChatGPTCallback = false
                        self.chatgptPendingState = nil
                        let count = res.oauth.availableModels.count
                        let email = res.oauth.accountEmail.isEmpty ? String(localized: "ChatGPT 账号") : res.oauth.accountEmail
                        self.showBanner(
                            count > 0
                                ? String(localized: "✅ \(email) 授权成功，已同步 \(count) 个可用模型")
                                : String(localized: "✅ \(email) 授权成功，可直接调用 GPT 模型")
                        )
                    }
                    let emailText = res.oauth.accountEmail.isEmpty ? String(localized: "你的 ChatGPT 账号") : res.oauth.accountEmail
                    return (
                        true,
                        String(localized: "ChatGPT 授权登录成功"),
                        String(localized: "\(emailText) 已授权完成，现在可以直接调用订阅额度和模型。")
                    )
                } catch {
                    await MainActor.run {
                        guard let self else { return }
                        self.isAwaitingChatGPTCallback = false
                        self.showBanner(String(localized: "❌ 授权回调处理失败：\(error.localizedDescription)"))
                    }
                    return (false, String(localized: "ChatGPT 授权未完成"), error.localizedDescription)
                }
            }
            redirectPort = port
        } catch {
            showBanner(String(localized: "⚠️ 启动本机回调端口失败，将改用手动粘贴回调链接模式：\(error.localizedDescription)"))
        }

        do {
            let res = try await api.startChatGPTOAuth(
                forceRegister: forceRegister,
                redirectPort: redirectPort
            )
            chatgptAuthURL = res.authUrl
            chatgptPendingState = res.state
            isAwaitingChatGPTCallback = true

            if openBrowser, let url = URL(string: res.authUrl) {
                NSWorkspace.shared.open(url)
                showBanner(String(localized: "已在浏览器打开 ChatGPT 官方授权页，完成登录并同意额度权限后将自动回传"))
            } else {
                showBanner(String(localized: "已生成 ChatGPT 官方授权登录链接，可点击复制并在浏览器打开"))
            }

            // Poll backend status so embedded-local callbacks (or manual callback pastes) refresh UI automatically
            let stateToken = res.state
            let client = self.api
            oauthPollingTask = Task { @MainActor [weak self] in
                for _ in 0..<180 {
                    if Task.isCancelled { return }
                    try? await Task.sleep(for: .seconds(1.8))
                    if Task.isCancelled { return }
                    guard let self else { return }
                    if !self.isAwaitingChatGPTCallback { return }
                    do {
                        let st = try await client.fetchChatGPTOAuthStatus(state: stateToken)
                        if let flow = st.flow {
                            if flow.status == "completed" {
                                self.isAwaitingChatGPTCallback = false
                                self.chatgptPendingState = nil
                                self.oauthCallbackCatcher.stop()
                                await self.refreshHealthAndConfig()
                                if let cfg = self.config,
                                   let gpt = cfg.providers.first(where: { $0.kind == "chatgpt_oauth" }) {
                                    self.selectedProviderId = cfg.activeProviderId.isEmpty ? gpt.id : cfg.activeProviderId
                                }
                                let email = st.accountEmail.isEmpty ? String(localized: "ChatGPT 账号") : st.accountEmail
                                self.showBanner(String(localized: "✅ \(email) 授权登录成功，已同步 \(st.availableModels.count) 个模型"))
                                return
                            } else if flow.status == "error" {
                                self.isAwaitingChatGPTCallback = false
                                self.chatgptPendingState = nil
                                self.oauthCallbackCatcher.stop()
                                self.showBanner(String(localized: "❌ ChatGPT 授权失败：\(flow.error)"))
                                return
                            }
                        }
                    } catch {
                        // Keep polling across transient network hiccups
                    }
                }
            }
        } catch {
            cancelChatGPTLoginWait()
            showBanner(String(localized: "❌ 生成 ChatGPT 授权链接失败：\(error.localizedDescription)"))
        }
    }

    func completeChatGPTManualCallback(_ callbackURL: String) async {
        let trimmed = callbackURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            showBanner(String(localized: "请先粘贴浏览器地址栏里的完整回调链接"))
            return
        }
        isCompletingChatGPTCallback = true
        defer { isCompletingChatGPTCallback = false }
        do {
            let res = try await api.completeChatGPTOAuthCallback(callbackUrl: trimmed)
            cancelChatGPTLoginWait()
            self.config = res.config
            self.selectedProviderId = res.config.activeProviderId
            let email = res.oauth.accountEmail.isEmpty ? String(localized: "ChatGPT 账号") : res.oauth.accountEmail
            showBanner(String(localized: "✅ \(email) 授权成功，已同步 \(res.oauth.availableModels.count) 个可用模型"))
        } catch {
            showBanner(String(localized: "❌ 回调授权失败：\(error.localizedDescription)"))
        }
    }

    func refreshChatGPTModels() async {
        guard !isRefreshingChatGPTModels else { return }
        isRefreshingChatGPTModels = true
        defer { isRefreshingChatGPTModels = false }
        do {
            let res = try await api.refreshChatGPTModels()
            self.config = res.config
            showBanner(String(localized: "✅ 已刷新 ChatGPT 可用模型，共 \(res.models.count) 个"))
        } catch {
            showBanner(String(localized: "❌ 刷新模型失败：\(error.localizedDescription)"))
        }
    }

    func logoutChatGPT(resetClient: Bool = false) async {
        cancelChatGPTLoginWait()
        do {
            let res = try await api.logoutChatGPTOAuth(resetClient: resetClient)
            self.config = res.config
            syncSelectedProviderIfNeeded(using: res.config)
            self.chatgptAuthURL = ""
            showBanner(resetClient ? String(localized: "已退出 ChatGPT 并重置客户端注册") : String(localized: "已退出 ChatGPT 授权登录"))
        } catch {
            showBanner(String(localized: "❌ 退出失败：\(error.localizedDescription)"))
        }
    }
}
