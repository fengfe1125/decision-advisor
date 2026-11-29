import Network
import SwiftUI
import UIKit

typealias Proposal = AdvisorAPI.Proposal

enum AdvisorTab: Hashable {
    case chat
    case memories
    case settings
}

/// 手动新建记忆时可选的类别，路径规则与后端提案保持一致。
enum MemoryKind: String, CaseIterable, Identifiable {
    case experience = "经历与感受"
    case relation = "重要关系"
    case decision = "决策实验室"

    var id: String { rawValue }

    /// 界面显示名（rawValue 是稳定标识，不随语言变化）。
    var title: String {
        switch self {
        case .experience: return String(localized: "经历与感受")
        case .relation: return String(localized: "重要关系")
        case .decision: return String(localized: "决策实验室")
        }
    }

    var type: String {
        switch self {
        case .experience: "经历"
        case .relation: "人物"
        case .decision: "决策"
        }
    }

    func path(title: String, day: String) -> String {
        let name = title
            .components(separatedBy: CharacterSet(charactersIn: "/\\:*?\"<>|#\n\r\t"))
            .joined(separator: "-")
            .trimmingCharacters(in: CharacterSet(charactersIn: " .-"))
        let safe = String((name.isEmpty ? "未命名" : name).prefix(40))
        switch self {
        case .experience: return "02-经历与感受/\(day.prefix(4))/\(day)-\(safe).md"
        case .relation: return "03-重要关系/\(safe).md"
        case .decision: return "04-决策实验室/进行中/\(day)-\(safe).md"
        }
    }
}

enum ChatMode: String, CaseIterable, Identifiable {
    case chat, decision, interview, reflect
    var id: String { rawValue }

    var label: String {
        switch self {
        case .chat: String(localized: "日常倾诉")
        case .decision: String(localized: "9步决策")
        case .interview: String(localized: "深度访谈")
        case .reflect: String(localized: "周期反思")
        }
    }

    var shortLabel: String {
        switch self {
        case .chat: String(localized: "日常")
        case .decision: String(localized: "决策")
        case .interview: String(localized: "访谈")
        case .reflect: String(localized: "复盘")
        }
    }

    var icon: String {
        switch self {
        case .chat: "bubble.left"
        case .decision: "safari"
        case .interview: "mic"
        case .reflect: "sparkles"
        }
    }

    var heroTitle: String {
        switch self {
        case .chat: String(localized: "今天想聊点什么？")
        case .decision: String(localized: "冷静拆解这个重要选择")
        case .interview: String(localized: "建立你的个人记忆档案")
        case .reflect: String(localized: "回望近期轨迹与情绪模式")
        }
    }

    var placeholder: String {
        switch self {
        case .chat: String(localized: "说说今天的经历、情绪或正在思考的事…")
        case .decision: String(localized: "描述你正在权衡的决定与顾虑…")
        case .interview: String(localized: "聊聊你的背景、价值取向或早期经历…")
        case .reflect: String(localized: "指定想回顾的时间段、人物或情绪主题…")
        }
    }
}

@MainActor
final class AdvisorModel: ObservableObject {
    @AppStorage("advisor-server") private var savedServer = "https://decision.sakuramu.edu.kg"
    /// 上次登录的账号用户名，用来判断是否换了账号（换账号要清掉本机缓存）。
    @AppStorage("advisor-account") private(set) var savedAccount = ""
    @Published var server = "https://decision.sakuramu.edu.kg"
    @Published var password = ""
    @Published var connected = false
    @Published var selectedTab: AdvisorTab = .chat
    @Published var isHistoryDrawerOpen = false
    @Published private(set) var pinnedConversationIDs: Set<String> = []
    @Published var error: String?
    @Published var notice: String?
    @Published var busy = false
    @Published private(set) var extracting = false
    @Published private(set) var syncing = false
    @Published private(set) var online = true
    @Published private(set) var conversations: [StoredConversation] = []
    @Published var activeID: String?
    @Published var draft = ""
    @Published var mode = ChatMode.chat
    @Published var useAsOfDate = false
    @Published var asOfDate = Calendar.current.date(byAdding: .month, value: -6, to: Date()) ?? Date()
    @Published var allowSensitive = false
    @Published var proposals: [Proposal] = []
    @Published private(set) var memories: [CachedMemory] = []
    @Published var memoryFile: AdvisorAPI.MemoryFile?
    @Published private(set) var outbox: [OutboxItem] = []
    @Published private(set) var lastSync: Date?
    @Published private(set) var lastSyncFailure: String?

    // MARK: 设置页状态
    @Published private(set) var health: HealthResponseDTO?
    @Published private(set) var config: PublicConfigDTO?
    @Published private(set) var onboardingStatus: OnboardingStatusDTO?
    @Published private(set) var importPromptTemplates: [ImportPromptTemplateDTO] = []
    @Published private(set) var gitHistory: [GitSnapshotItemDTO] = []
    @Published private(set) var accountMe: AccountMeResponseDTO?
    @Published private(set) var invites: [InviteDTO] = []
    @Published var freshInviteCode: String?
    @Published var chatgptAuthURL: String = ""

    @Published private(set) var isLoadingSettings = false
    @Published private(set) var isSavingConfig = false
    @Published private(set) var testingProviderId: String?
    @Published private(set) var isRebuildingIndex = false
    @Published private(set) var isStartingInterview = false
    @Published private(set) var isSubmittingQuickProfile = false
    @Published private(set) var isPreviewingImport = false
    @Published private(set) var isExtractingImport = false
    @Published private(set) var isStartingChatGPTAuth = false
    @Published private(set) var isCompletingChatGPTCallback = false
    @Published private(set) var isRefreshingChatGPTModels = false
    @Published private(set) var isLoadingInvites = false
    @Published private(set) var isCreatingInvite = false
    @Published private(set) var isExportingVault = false

    private var connectionID = UUID()
    private let monitor = NWPathMonitor()
    private var cachedMemories: [CachedMemory] = []
    private var activeStreamTask: Task<Void, Error>?

    private static let pinnedDefaultsKey = "advisor-pinned-conversation-ids"

    init() {
        server = savedServer
        password = AdvisorPassword.load(server: savedServer)
        if let savedPins = UserDefaults.standard.stringArray(forKey: Self.pinnedDefaultsKey) {
            pinnedConversationIDs = Set(savedPins)
        }
        let (snapshot, issue) = AdvisorStore.load()
        switch issue {
        case .quarantined(let fileName):
            notice = String(localized: "本机缓存无法解析，已另存为 \(fileName)，没有覆盖。未上传的内容可能需要重新录入。")
        case .unreadable:
            notice = String(localized: "本机缓存暂时读不出来，本次不会写入手机，请重启 App。")
        case nil:
            break
        }
        conversations = snapshot.conversations
        outbox = snapshot.outbox
        cachedMemories = snapshot.memories
        memories = snapshot.memories
        lastSync = snapshot.lastSync
        // 清理异常退出残留的 streaming 占位消息
        for c in conversations.indices {
            conversations[c].messages.removeAll { $0.state == .streaming && $0.content.isEmpty }
            for m in conversations[c].messages.indices where conversations[c].messages[m].state == .streaming {
                conversations[c].messages[m].state = .sent
            }
        }
        // 钥匙串里有密码就直接进入，离线也能看历史、记东西；联网后再校验。
        connected = !password.isEmpty
        monitor.pathUpdateHandler = { [weak self] path in
            let reachable = path.status == .satisfied
            Task { @MainActor in
                guard let self else { return }
                let cameBack = reachable && !self.online
                self.online = reachable
                if cameBack { await self.sync() }
            }
        }
        monitor.start(queue: DispatchQueue(label: "advisor.network"))
    }

    // MARK: - 派生状态

    var active: StoredConversation? { conversations.first { $0.id == activeID } }
    var messages: [StoredMessage] { active?.messages ?? [] }
    var isReplying: Bool { messages.contains { $0.state == .streaming } }
    var pendingCount: Int { outbox.filter { $0.failure == nil && !isChatAcknowledged($0) }.count }
    var failedItems: [OutboxItem] { outbox.filter { $0.failure != nil } }

    var formattedAsOf: String {
        Self.dayFormatter.string(from: asOfDate)
    }

    var canExtractMemories: Bool {
        guard let active else { return false }
        return !active.messages.isEmpty && !active.isLocal && !busy && !extracting && !isReplying && online
    }

    var accountInitials: String {
        let candidate = (accountMe?.account?.displayName ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let fallback = (accountMe?.account?.username ?? savedAccount)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let source = candidate.isEmpty ? fallback : candidate
        guard !source.isEmpty else { return "" }
        if let first = source.unicodeScalars.first, first.value > 127 {
            return String(source.prefix(1))
        }
        let parts = source.split { !$0.isLetter && !$0.isNumber }
        if parts.count >= 2, let a = parts[0].first, let b = parts[1].first {
            return "\(a)\(b)".uppercased()
        }
        return String(source.prefix(2)).uppercased()
    }

    func isPinned(_ conversationID: String) -> Bool {
        pinnedConversationIDs.contains(conversationID)
    }

    func togglePin(_ conversation: StoredConversation) {
        if pinnedConversationIDs.contains(conversation.id) {
            pinnedConversationIDs.remove(conversation.id)
        } else {
            pinnedConversationIDs.insert(conversation.id)
        }
        UserDefaults.standard.set(Array(pinnedConversationIDs), forKey: Self.pinnedDefaultsKey)
    }

    func outboxItem(for message: StoredMessage) -> OutboxItem? {
        outbox.first {
            if case .chat(_, let id) = $0.kind { return id == message.id }
            return false
        }
    }

    private func api() throws -> AdvisorAPI {
        try AdvisorAPI(baseURL: AdvisorAPI.validateURL(server), password: password)
    }

    @discardableResult
    private func persist() -> Bool {
        do {
            try AdvisorStore.save(AdvisorSnapshot(
                conversations: conversations, outbox: outbox, memories: cachedMemories, lastSync: lastSync
            ))
            return true
        } catch {
            self.error = String(localized: "无法保存到手机：\(error.localizedDescription)")
            return false
        }
    }

    private func checkConnection(_ id: UUID) throws {
        guard id == connectionID else { throw CancellationError() }
    }

    // MARK: - 连接

    /// 与 macOS 一致：用账号登录（或凭邀请码创建账号）连接服务器，拿到的会话令牌存进钥匙串。
    func signIn(username: String, password accountPassword: String) async {
        await connectWithAccount(username: username) { client in
            try await client.accountLogin(username: username, password: accountPassword, device: UIDevice.current.name)
        }
    }

    func register(username: String, password accountPassword: String, inviteCode: String, displayName: String) async {
        await connectWithAccount(username: username) { client in
            try await client.accountRegister(
                username: username,
                password: accountPassword,
                inviteCode: inviteCode.trimmingCharacters(in: .whitespacesAndNewlines),
                displayName: displayName.trimmingCharacters(in: .whitespacesAndNewlines),
                device: UIDevice.current.name
            )
        }
    }

    private func connectWithAccount(
        username rawUsername: String,
        _ authenticate: (AdvisorAPI) async throws -> AccountSessionResponseDTO
    ) async {
        let username = rawUsername.trimmingCharacters(in: .whitespacesAndNewlines)
        await perform {
            var publicClient = try api()
            publicClient.password = ""
            guard !username.isEmpty else {
                throw AdvisorAPI.APIError(errorDescription: String(localized: "请输入用户名。"))
            }
            let session = try await authenticate(publicClient)
            var client = publicClient
            client.password = session.token
            let result: AdvisorAPI.Verification = try await client.request("api/auth/verify", method: "POST")
            guard result.deploymentMode == "remote_vps" else {
                throw AdvisorAPI.APIError(errorDescription: String(localized: "该地址没有启用 VPS 模式。"))
            }
            // 换了服务器或换了账号：本机缓存属于上一个身份，先清掉再进入。
            // 旧版用访问密码连接时没有记账号，同一服务器首次登录保留未上传的内容。
            let switchedAccount = !savedAccount.isEmpty
                && savedAccount.caseInsensitiveCompare(session.account.username) != .orderedSame
            if server != savedServer || switchedAccount { eraseLocalData() }
            try AdvisorPassword.save(session.token, server: server)
            password = session.token
            savedServer = server
            savedAccount = session.account.username
            connected = true
        }
        if connected {
            await sync()
            await refreshAccountMe()
        }
    }

    /// 断开并清空本机缓存（包括还没上传的内容）。
    func disconnect() {
        guard !busy else { return }
        if accountMe?.legacyToken != true, !password.isEmpty, let client = try? api() {
            Task { await client.accountLogout() }
        }
        AdvisorPassword.remove(server: server)
        password = ""
        connected = false
        eraseLocalData()
    }

    private func invalidateConnection() {
        connectionID = UUID()
        isHistoryDrawerOpen = false
        stopReplying()
        activeStreamTask = nil
        syncing = false
    }

    private func eraseLocalData() {
        invalidateConnection()
        memoryFile = nil
        conversations = []
        pinnedConversationIDs = []
        UserDefaults.standard.removeObject(forKey: Self.pinnedDefaultsKey)
        outbox = []
        memories = []
        cachedMemories = []
        lastSync = nil
        lastSyncFailure = nil
        health = nil
        config = nil
        onboardingStatus = nil
        importPromptTemplates = []
        gitHistory = []
        accountMe = nil
        invites = []
        freshInviteCode = nil
        chatgptAuthURL = ""
        newConversation()
        AdvisorStore.erase()
    }

    private func handleUnauthorized() {
        invalidateConnection()
        AdvisorPassword.remove(server: server)
        password = ""
        connected = false
        error = String(localized: "登录已失效，请重新登录。未上传的内容仍保留在手机上。")
    }

    // MARK: - 同步

    /// 先把本机排队的内容按顺序传到 VPS，再拉取服务器上的会话列表。
    func sync() async {
        guard connected, !syncing else { return }
        syncing = true
        lastSyncFailure = nil
        let id = connectionID
        defer { if id == connectionID { syncing = false } }
        do {
            let client = try api()
            repeat {
                try await flushOutbox(client, id: id)
                try checkConnection(id)
                try await pullSessions(client, id: id)
                try checkConnection(id)
            } while outbox.contains { $0.failure == nil }
            lastSync = Date()
            lastSyncFailure = nil
            persist()
        } catch is CancellationError {
            guard id == connectionID else { return }
            persist()
        } catch let failure as AdvisorAPI.APIError where failure.status == 401 {
            guard id == connectionID else { return }
            handleUnauthorized()
        } catch {
            // 网络不可用或服务器暂时出错：内容留在队列里，同时记录原因以便界面提示重试。
            guard id == connectionID else { return }
            if online {
                lastSyncFailure = error.localizedDescription
            }
            persist()
        }
    }

    /// 手动中止正在流式输出的回复。
    func stopReplying() {
        activeStreamTask?.cancel()
    }

    private static func isTransient(_ error: Error) -> Bool {
        if let failure = error as? AdvisorAPI.APIError, let status = failure.status {
            return status == 401 || status == 408 || status == 429 || status >= 500
        }
        return true
    }

    private func flushOutbox(_ client: AdvisorAPI, id: UUID) async throws {
        while let item = outbox.first(where: { $0.failure == nil }) {
            do {
                try checkConnection(id)
                switch item.kind {
                case .chat(_, let messageID):
                    try await deliverChat(item, messageID: messageID, client: client)
                case .note(let text):
                    let _: AdvisorAPI.SaveResult = try await client.request(
                        "api/inbox", method: "POST", body: ["text": text, "client_id": item.clientID]
                    )
                    try checkConnection(id)
                    finish(item)
                case .memory(let path, let content, let title):
                    let _: AdvisorAPI.SaveResult = try await client.request(
                        "api/memories/file", method: "PUT",
                        body: ["path": path, "content": content, "create_only": true,
                               "commit_message": "mobile: 手机新建记忆 \(title)"]
                    )
                    try checkConnection(id)
                    finish(item)
                }
            } catch is CancellationError {
                throw CancellationError()
            } catch {
                try checkConnection(id)
                if Self.isTransient(error), !isChatAcknowledged(item) { throw error }
                fail(item, reason: error.localizedDescription)
            }
        }
    }

    private func finish(_ item: OutboxItem) {
        outbox.removeAll { $0.clientID == item.clientID }
        persist()
    }

    private func fail(_ item: OutboxItem, reason: String) {
        guard let index = outbox.firstIndex(where: { $0.clientID == item.clientID }) else { return }
        outbox[index].failure = reason
        if case .chat(_, let messageID) = item.kind, let (c, m) = locate(messageID) {
            if conversations[c].messages[m].state != .sent {
                conversations[c].messages[m].state = .failed
            }
            conversations[c].messages[m].failure = reason
        }
        persist()
    }

    private func isChatAcknowledged(_ item: OutboxItem) -> Bool {
        guard case .chat(_, let messageID) = item.kind, let (c, m) = locate(messageID) else { return false }
        return conversations[c].messages[m].state == .sent
    }

    private func locate(_ messageID: String) -> (Int, Int)? {
        for (c, conversation) in conversations.enumerated() {
            if let m = conversation.messages.firstIndex(where: { $0.id == messageID }) { return (c, m) }
        }
        return nil
    }

    private func deliverChat(
        _ item: OutboxItem, messageID: String, client: AdvisorAPI
    ) async throws {
        guard let (c, m) = locate(messageID) else { return finish(item) }
        let conversation = conversations[c]
        let history = conversation.messages[...m]
            .filter { $0.state == .sent || $0.id == messageID }
            .suffix(20)
            .map { ["role": $0.role, "content": $0.content] }
        var body: [String: Any] = [
            "messages": Array(history),
            "mode": conversation.mode,
            "client_id": item.clientID,
            "allow_sensitive": item.allowSensitive ?? false,
        ]
        if let asOf = item.asOf, !asOf.isEmpty { body["as_of"] = asOf }
        if !conversation.isLocal { body["session_id"] = conversation.id }

        let replyID = "reply-\(item.clientID)"
        conversations[c].messages.removeAll { $0.id == replyID }
        conversations[c].messages.insert(
            StoredMessage(id: replyID, role: "assistant", content: "", state: .streaming), at: m + 1
        )
        let bodyData = try JSONSerialization.data(withJSONObject: body)
        let id = connectionID
        let streamTask = Task {
            try await client.stream("api/chat/stream", bodyData: bodyData) { [weak self] event in
                guard let self, self.connectionID == id else { return }
                switch event.type {
                case "meta":
                    // 服务端已经保存用户消息，保留队列项以便用同一 clientID 重试回复。
                    if let serverID = event.sessionId { self.adopt(serverID: serverID, forMessage: messageID) }
                    self.acknowledgeChat(messageID)
                    self.applyMeta(event, to: replyID)
                    self.persist()
                case "reasoning":
                    self.appendReasoning(event.delta ?? "", to: replyID)
                case "text":
                    self.appendReply(event.delta ?? "", to: replyID)
                default:
                    break
                }
            }
        }
        activeStreamTask = streamTask
        defer { if id == connectionID { activeStreamTask = nil } }

        do {
            try await streamTask.value
        } catch is CancellationError {
            try checkConnection(id)
            handleCancelledStream(item: item, replyID: replyID)
            throw CancellationError()
        } catch {
            try checkConnection(id)
            if streamTask.isCancelled || (error as? URLError)?.code == .cancelled {
                handleCancelledStream(item: item, replyID: replyID)
                throw CancellationError()
            }
            removeReply(replyID)
            throw error
        }

        try checkConnection(id)
        if let (rc, rm) = locate(replyID) {
            conversations[rc].messages[rm].state = .sent
            if conversations[rc].messages[rm].content.isEmpty && (conversations[rc].messages[rm].reasoning ?? "").isEmpty {
                conversations[rc].messages.remove(at: rm)
            }
        }
        acknowledgeChat(messageID)
        finish(item)
    }

    private func acknowledgeChat(_ messageID: String) {
        guard let (c, m) = locate(messageID) else { return }
        conversations[c].messages[m].state = .sent
        conversations[c].messages[m].failure = nil
        conversations[c].updatedAt = Self.now()
    }

    private func handleCancelledStream(item: OutboxItem, replyID: String) {
        if let (rc, rm) = locate(replyID) {
            let hasContent = !conversations[rc].messages[rm].content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            if hasContent {
                conversations[rc].messages[rm].state = .sent
            } else {
                conversations[rc].messages.remove(at: rm)
            }
        }
        if isChatAcknowledged(item) {
            // 服务器已经收到请求，结束排队避免下次同步重复重发。
            finish(item)
        } else {
            // 尚未到达服务器前即手动取消，标记失败以便用户决定重试或删除。
            fail(item, reason: String(localized: "已手动停止"))
        }
    }

    private func applyMeta(_ event: AdvisorAPI.StreamEvent, to replyID: String) {
        guard let (c, m) = locate(replyID) else { return }
        if let model = event.model, !model.isEmpty { conversations[c].messages[m].modelName = model }
        if let provider = event.providerName, !provider.isEmpty { conversations[c].messages[m].providerName = provider }
        if let refs = event.references, !refs.isEmpty { conversations[c].messages[m].references = refs }
    }

    private func appendReasoning(_ delta: String, to replyID: String) {
        guard !delta.isEmpty, let (c, m) = locate(replyID) else { return }
        conversations[c].messages[m].reasoning = (conversations[c].messages[m].reasoning ?? "") + delta
    }

    private func appendReply(_ delta: String, to replyID: String) {
        guard !delta.isEmpty, let (c, m) = locate(replyID) else { return }
        conversations[c].messages[m].content += delta
    }

    private func removeReply(_ replyID: String) {
        guard let (c, m) = locate(replyID) else { return }
        conversations[c].messages.remove(at: m)
    }

    /// 本机新会话第一次上传后换成服务器编号。
    private func adopt(serverID: String, forMessage messageID: String) {
        guard let (c, _) = locate(messageID), conversations[c].id != serverID else { return }
        let old = conversations[c].id
        conversations.removeAll { $0.id == serverID }
        guard let (c2, _) = locate(messageID) else { return }
        conversations[c2].id = serverID
        conversations[c2].loaded = true
        if activeID == old { activeID = serverID }
        if pinnedConversationIDs.remove(old) != nil {
            pinnedConversationIDs.insert(serverID)
            UserDefaults.standard.set(Array(pinnedConversationIDs), forKey: Self.pinnedDefaultsKey)
        }
        for index in outbox.indices {
            if case .chat(let cid, let mid) = outbox[index].kind, cid == old {
                outbox[index].kind = .chat(conversationID: serverID, messageID: mid)
            }
        }
    }

    private func pullSessions(_ client: AdvisorAPI, id: UUID) async throws {
        let response: AdvisorAPI.Items<AdvisorAPI.Session> = try await client.request(
            "api/sessions", query: [.init(name: "limit", value: "200")]
        )
        try checkConnection(id)
        let busyIDs = Set(outbox.compactMap { item -> String? in
            if case .chat(let cid, _) = item.kind { return cid }
            return nil
        })
        var merged: [StoredConversation] = conversations.filter { $0.isLocal || busyIDs.contains($0.id) }
        let kept = Set(merged.map(\.id))
        for remote in response.items where !kept.contains(remote.id) {
            var entry = conversations.first { $0.id == remote.id }
                ?? StoredConversation(id: remote.id, title: remote.title, updatedAt: remote.updatedAt ?? "")
            if entry.updatedAt != remote.updatedAt { entry.loaded = false }
            entry.title = remote.title
            entry.mode = remote.mode ?? entry.mode
            entry.updatedAt = remote.updatedAt ?? entry.updatedAt
            merged.append(entry)
        }
        conversations = merged.sorted { Self.date($0.updatedAt) > Self.date($1.updatedAt) }
        if let activeID, conversations.first(where: { $0.id == activeID }) == nil { newConversation() }
        if let active, !active.loaded, !active.isLocal { try await loadMessages(active.id, client: client) }
        try checkConnection(id)
        persist()
    }

    private func loadMessages(_ id: String, client: AdvisorAPI) async throws {
        let connection = connectionID
        guard !hasQueuedChat(in: id),
              let previousMessages = conversations.first(where: { $0.id == id })?.messages else { return }
        let detail: AdvisorAPI.Session = try await client.request("api/sessions/\(id)")
        guard let index = conversations.firstIndex(where: { $0.id == id }) else { return }
        try checkConnection(connection)
        guard !hasQueuedChat(in: id), conversations[index].messages == previousMessages else { return }
        let unsent = conversations[index].messages.filter { $0.state != .sent }
        conversations[index].messages = (detail.messages ?? []).map {
            StoredMessage(
                id: "srv-\($0.id ?? 0)",
                role: $0.role,
                content: $0.content,
                reasoning: ($0.reasoning?.isEmpty == false) ? $0.reasoning : nil,
                modelName: ($0.model?.isEmpty == false) ? $0.model : nil,
                providerName: ($0.providerName?.isEmpty == false) ? $0.providerName : nil,
                references: ($0.references?.isEmpty == false) ? $0.references : nil
            )
        } + unsent
        conversations[index].loaded = true
        persist()
    }

    private func hasQueuedChat(in id: String) -> Bool {
        outbox.contains {
            if case .chat(let conversationID, _) = $0.kind { return conversationID == id }
            return false
        }
    }

    private static let iso = ISO8601DateFormatter()
    private static let isoFractional: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()
    private static let dayFormatter: DateFormatter = {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        return f
    }()
    private static func now() -> String { iso.string(from: Date()) }
    static func parseISO8601(_ text: String) -> Date? {
        iso.date(from: text) ?? isoFractional.date(from: text)
    }
    private static func date(_ text: String) -> Date { parseISO8601(text) ?? .distantPast }

    // MARK: - 对话

    func newConversation() {
        activeID = nil
        draft = ""
        proposals = []
    }

    func open(_ conversation: StoredConversation) async {
        activeID = conversation.id
        mode = ChatMode(rawValue: conversation.mode) ?? .chat
        proposals = []
        guard !conversation.isLocal, online, let client = try? api() else { return }
        try? await loadMessages(conversation.id, client: client)
    }

    func send() async {
        let content = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !content.isEmpty, !isReplying else { return }
        let previousConversations = conversations
        let previousID = activeID
        if activeID == nil {
            let conversation = StoredConversation(
                id: "local-\(UUID().uuidString)", title: String(content.prefix(40)),
                mode: mode.rawValue, updatedAt: Self.now(), loaded: true
            )
            conversations.insert(conversation, at: 0)
            activeID = conversation.id
        }
        guard let activeID, let index = conversations.firstIndex(where: { $0.id == activeID }) else { return }
        let message = StoredMessage(id: UUID().uuidString, role: "user", content: content, state: .pending)
        conversations[index].messages.append(message)
        conversations[index].updatedAt = Self.now()
        outbox.append(OutboxItem(
            clientID: UUID().uuidString,
            kind: .chat(conversationID: activeID, messageID: message.id),
            createdAt: Date(),
            allowSensitive: allowSensitive ? true : nil,
            asOf: useAsOfDate ? formattedAsOf : nil
        ))
        guard persist() else {
            conversations = previousConversations
            self.activeID = previousID
            outbox.removeLast()
            return
        }
        draft = ""
        await sync()
    }

    /// 把当前聊天草稿直接存进「99-收件箱/inbox.md」，不触发对话。
    func saveDraftToInbox() async {
        let content = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !content.isEmpty else { return }
        guard saveNote(content) else { return }
        draft = ""
        let id = connectionID
        await sync()
        guard id == connectionID else { return }
        if online && error == nil {
            notice = String(localized: "已存入收件箱速记。")
        }
    }

    func retry(_ item: OutboxItem) async {
        guard let index = outbox.firstIndex(where: { $0.clientID == item.clientID }) else { return }
        outbox[index].failure = nil
        if case .chat(_, let messageID) = item.kind, let (c, m) = locate(messageID) {
            if conversations[c].messages[m].state != .sent {
                conversations[c].messages[m].state = .pending
            }
            conversations[c].messages[m].failure = nil
        }
        persist()
        await sync()
    }

    func discard(_ item: OutboxItem) {
        outbox.removeAll { $0.clientID == item.clientID }
        if case .chat(_, let messageID) = item.kind, let (c, m) = locate(messageID) {
            if conversations[c].messages[m].state == .sent {
                conversations[c].messages[m].failure = nil
            } else {
                conversations[c].messages.remove(at: m)
                if conversations[c].isLocal && conversations[c].messages.isEmpty {
                    if activeID == conversations[c].id { newConversation() }
                    conversations.remove(at: c)
                }
            }
        }
        persist()
    }

    func delete(_ conversation: StoredConversation) async {
        if !conversation.isLocal {
            await perform {
                let _: AdvisorAPI.SaveResult = try await api().request(
                    "api/sessions/\(conversation.id)", method: "DELETE"
                )
            }
            guard error == nil else { return }
        }
        outbox.removeAll {
            if case .chat(let cid, _) = $0.kind { return cid == conversation.id }
            return false
        }
        conversations.removeAll { $0.id == conversation.id }
        if pinnedConversationIDs.remove(conversation.id) != nil {
            UserDefaults.standard.set(Array(pinnedConversationIDs), forKey: Self.pinnedDefaultsKey)
        }
        if activeID == conversation.id { newConversation() }
        persist()
    }

    func rename(_ conversation: StoredConversation, to rawTitle: String) async {
        let trimmed = rawTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed != conversation.title else { return }
        let title = String(trimmed.prefix(80))
        if !conversation.isLocal {
            let id = connectionID
            await perform {
                let res: AdvisorAPI.Session = try await api().request(
                    "api/sessions/\(conversation.id)",
                    method: "PATCH",
                    body: ["title": title]
                )
                guard id == connectionID,
                      let index = conversations.firstIndex(where: { $0.id == conversation.id }) else { return }
                conversations[index].title = res.title
                if let updatedAt = res.updatedAt, !updatedAt.isEmpty {
                    conversations[index].updatedAt = updatedAt
                    conversations.sort { Self.date($0.updatedAt) > Self.date($1.updatedAt) }
                }
                persist()
            }
        } else if let index = conversations.firstIndex(where: { $0.id == conversation.id }) {
            conversations[index].title = title
            persist()
        }
    }

    func changeMode(_ value: ChatMode) {
        mode = value
        guard let activeID, let index = conversations.firstIndex(where: { $0.id == activeID }) else { return }
        conversations[index].mode = value.rawValue
        persist()
    }

    // MARK: - 记忆提案

    func extract() async {
        guard let active, !active.messages.isEmpty, !extracting else { return }
        guard !active.isLocal else {
            notice = String(localized: "这段对话还没上传到 VPS，上传后再提炼记忆。")
            return
        }
        extracting = true
        defer { extracting = false }
        await perform {
            let recent = active.messages.filter { $0.state == .sent }.suffix(16)
                .map { ["role": $0.role, "content": $0.content] }
            let result: AdvisorAPI.ProposalList = try await api().request(
                "api/proposals/extract", method: "POST",
                body: [
                    "session_id": active.id,
                    "messages": Array(recent),
                    "allow_sensitive": allowSensitive,
                ]
            )
            proposals = result.proposals
            if proposals.isEmpty { notice = String(localized: "这段对话暂时没有记忆提案。") }
        }
    }

    func saveProposals(_ ids: Set<String>) async {
        guard !ids.isEmpty else { return }
        var committed = false
        await perform {
            let chosen = proposals.filter { ids.contains($0.id) }
            guard !chosen.isEmpty else { return }
            var body: [String: Any] = ["items": chosen.map(\.writeParameters)]
            if let activeID, !activeID.hasPrefix("local-") {
                body["session_id"] = activeID
            }
            let result: AdvisorAPI.SaveResult = try await api().request(
                "api/proposals/commit", method: "POST",
                body: body
            )
            if result.ok {
                proposals = []
                committed = true
                notice = String(localized: "已保存 \(result.written?.count ?? chosen.count) 条记忆。")
            }
        }
        if committed {
            await refreshHealthAndConfig()
            await refreshOnboardingStatus()
        }
    }

    // MARK: - 记忆库

    func saveNote(_ text: String) -> Bool {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return false }
        return enqueue(.note(text: trimmed))
    }

    func createMemory(kind: MemoryKind, title: String, body: String, importance: Int, privacy: String) -> Bool {
        let cleanTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanTitle.isEmpty else { return false }
        let day = Date().formatted(Date.ISO8601FormatStyle(timeZone: .current).year().month().day())
        let quotedTitle = String(decoding: (try? JSONEncoder().encode(cleanTitle)) ?? Data(), as: UTF8.self)
        let content = """
        ---
        title: \(quotedTitle)
        type: \(kind.type)
        event_time: \(day)
        recorded_at: \(day)
        importance: \(importance)
        privacy: \(privacy)
        source: mobile
        ---

        # \(cleanTitle)

        \(body.trimmingCharacters(in: .whitespacesAndNewlines))
        """
        return enqueue(.memory(path: kind.path(title: cleanTitle, day: day), content: content, title: cleanTitle))
    }

    private func enqueue(_ kind: OutboxItem.Kind) -> Bool {
        outbox.append(OutboxItem(clientID: UUID().uuidString, kind: kind, createdAt: Date()))
        guard persist() else {
            outbox.removeLast()
            return false
        }
        if !online { notice = String(localized: "已存到手机，联网后会自动上传到 VPS。") }
        return true
    }

    func findMemories(_ text: String) async {
        let id = connectionID
        let query = text.trimmingCharacters(in: .whitespacesAndNewlines)
        do {
            let result: AdvisorAPI.Items<AdvisorAPI.Memory> = try await api().request(
                query.isEmpty ? "api/memories" : "api/memories/search",
                query: query.isEmpty ? [] : [.init(name: "q", value: query)]
            )
            guard id == connectionID else { return }
            memories = result.items.map {
                CachedMemory(path: $0.path, title: $0.title, categoryLabel: $0.categoryLabel, snippet: $0.snippet)
            }
            if query.isEmpty {
                cachedMemories = memories
                persist()
            }
        } catch let failure as AdvisorAPI.APIError where failure.status == 401 {
            guard id == connectionID else { return }
            handleUnauthorized()
        } catch {
            guard id == connectionID else { return }
            memories = query.isEmpty ? cachedMemories : cachedMemories.filter {
                $0.title.localizedCaseInsensitiveContains(query) || $0.snippet.localizedCaseInsensitiveContains(query)
            }
        }
    }

    func openMemory(_ path: String) async {
        await perform {
            memoryFile = try await api().request("api/memories/file", query: [.init(name: "path", value: path)])
        }
    }

    func saveMemoryEdit(path: String, raw: String) async {
        await perform {
            let _: AdvisorAPI.SaveResult = try await api().request(
                "api/memories/file", method: "PUT",
                body: ["path": path, "content": raw, "commit_message": "mobile: 手机编辑 \(path)"]
            )
            memoryFile = try await api().request("api/memories/file", query: [.init(name: "path", value: path)])
        }
    }

    private func perform(_ work: () async throws -> Void) async {
        guard !busy else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            try await work()
        } catch let failure as AdvisorAPI.APIError where failure.status == 401 && connected {
            handleUnauthorized()
        } catch {
            self.error = Self.isTransient(error) && !online
                ? String(localized: "当前离线，这个操作需要联网。")
                : error.localizedDescription
        }
    }

    // MARK: - 设置（与 macOS 设置页保持一致）

    /// 服务器是否已部署 API 用量统计接口（v0.25+）。health 尚未加载时先乐观尝试。
    var serverSupportsAPIUsage: Bool {
        guard let caps = health?.capabilities else { return true }
        return caps.contains("usage_stats")
    }

    var activeProvider: ProviderPresetDTO? {
        guard let cfg = config else { return nil }
        return cfg.providers.first(where: { $0.id == cfg.activeProviderId }) ?? cfg.providers.first
    }

    var adminPageURL: URL? {
        try? AdvisorAPI.validateURL(server).appending(path: "admin")
    }

    var mcpEndpointURLString: String {
        if let mcp = config?.mcpEndpointUrl, !mcp.isEmpty {
            return mcp
        }
        let cleaned = server.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        return cleaned.isEmpty ? "" : "\(cleaned)/mcp"
    }

    private func handleSettingsError(_ err: Error, prefix: String? = nil, silent: Bool = false) {
        if err is CancellationError || (err as? URLError)?.code == .cancelled { return }
        if let failure = err as? AdvisorAPI.APIError, failure.status == 401, connected {
            handleUnauthorized()
            return
        }
        guard !silent else { return }
        let message = Self.isTransient(err) && !online
            ? String(localized: "当前离线，这个操作需要联网。")
            : err.localizedDescription
        self.error = prefix.map { "\($0)：\(message)" } ?? message
    }

    func refreshSettingsOverview() async {
        guard connected, online else { return }
        let id = connectionID
        isLoadingSettings = true
        defer { if id == connectionID { isLoadingSettings = false } }

        await withTaskGroup(of: Void.self) { group in
            group.addTask { await self.refreshHealthAndConfig(silent: true) }
            group.addTask { await self.refreshOnboardingStatus() }
            group.addTask { await self.refreshAccountMe() }
            group.addTask { await self.refreshGitHistory() }
        }
    }

    func refreshHealthAndConfig(silent: Bool = true) async {
        guard connected, online else { return }
        let id = connectionID
        do {
            let client = try api()
            async let h = client.fetchHealth()
            async let c = client.fetchConfig()
            let (healthRes, cfgRes) = try await (h, c)
            guard id == connectionID else { return }
            self.health = healthRes
            self.config = cfgRes
        } catch {
            guard id == connectionID else { return }
            handleSettingsError(error, silent: silent)
        }
    }

    func refreshOnboardingStatus() async {
        guard connected, online else { return }
        let id = connectionID
        do {
            let status = try await api().fetchOnboardingStatus()
            guard id == connectionID else { return }
            self.onboardingStatus = status
        } catch {
            guard id == connectionID else { return }
            handleSettingsError(error, silent: true)
        }
    }

    func ensureImportPromptsLoaded() async {
        guard importPromptTemplates.isEmpty, connected, online else { return }
        let id = connectionID
        do {
            let res = try await api().fetchImportPrompts()
            guard id == connectionID else { return }
            self.importPromptTemplates = res.templates
        } catch {
            // 后端未支持或离线时退回内置默认提示词模板
        }
    }

    func refreshGitHistory() async {
        guard connected, online else { return }
        let id = connectionID
        do {
            let res = try await api().fetchGitHistory(limit: 25)
            guard id == connectionID else { return }
            self.gitHistory = res.items
        } catch {
            guard id == connectionID else { return }
            handleSettingsError(error, silent: true)
        }
    }

    func refreshAccountMe() async {
        guard connected, online else { return }
        let id = connectionID
        do {
            let res = try await api().fetchAccountMe()
            guard id == connectionID else { return }
            self.accountMe = res
        } catch {
            guard id == connectionID else { return }
            handleSettingsError(error, silent: true)
        }
    }

    func refreshInvites() async {
        guard connected, online else { return }
        let id = connectionID
        isLoadingInvites = true
        defer { if id == connectionID { isLoadingInvites = false } }
        do {
            let list = try await api().listInvites()
            guard id == connectionID else { return }
            self.invites = list
        } catch {
            guard id == connectionID else { return }
            handleSettingsError(error, prefix: String(localized: "读取邀请码失败"))
        }
    }

    func createInvite(expiresDays: Int, note: String) async {
        guard connected, online, !isCreatingInvite else { return }
        let id = connectionID
        isCreatingInvite = true
        defer { if id == connectionID { isCreatingInvite = false } }
        do {
            let res = try await api().createInvite(expiresDays: expiresDays, note: note)
            guard id == connectionID else { return }
            freshInviteCode = res.code
            UIPasteboard.general.string = res.code
            notice = String(localized: "邀请码已生成并复制到剪贴板。")
            await refreshInvites()
        } catch {
            guard id == connectionID else { return }
            handleSettingsError(error, prefix: String(localized: "生成邀请码失败"))
        }
    }

    func revokeInvite(_ inviteID: String) async {
        guard connected, online else { return }
        let id = connectionID
        do {
            try await api().revokeInvite(id: inviteID)
            guard id == connectionID else { return }
            notice = String(localized: "已撤销邀请码。")
            await refreshInvites()
        } catch {
            guard id == connectionID else { return }
            handleSettingsError(error, prefix: String(localized: "撤销邀请码失败"))
        }
    }

    func changeAccountPassword(old: String, new: String) async -> Bool {
        guard connected, online else {
            error = String(localized: "当前离线，这个操作需要联网。")
            return false
        }
        let id = connectionID
        do {
            try await api().changeAccountPassword(old: old, new: new)
            guard id == connectionID else { return false }
            notice = String(localized: "密码已更新，其他设备已退出登录。")
            return true
        } catch {
            guard id == connectionID else { return false }
            handleSettingsError(error, prefix: String(localized: "修改密码失败"))
            return false
        }
    }

    func signInAccount(username: String, password: String) async -> Bool {
        guard connected, online else {
            error = String(localized: "当前离线，这个操作需要联网。")
            return false
        }
        let id = connectionID
        do {
            var publicClient = try api()
            publicClient.password = ""
            let res = try await publicClient.accountLogin(
                username: username.trimmingCharacters(in: .whitespacesAndNewlines),
                password: password,
                device: UIDevice.current.name
            )
            guard id == connectionID else { return false }
            try AdvisorPassword.save(res.token, server: server)
            self.password = res.token
            savedAccount = res.account.username
            await refreshAccountMe()
            await refreshInvites()
            notice = String(localized: "已登录账号 \(res.account.displayName)。")
            return true
        } catch {
            guard id == connectionID else { return false }
            handleSettingsError(error, prefix: String(localized: "账号登录失败"))
            return false
        }
    }

    func registerAccount(username: String, password: String, inviteCode: String, displayName: String) async -> Bool {
        guard connected, online else {
            error = String(localized: "当前离线，这个操作需要联网。")
            return false
        }
        let id = connectionID
        do {
            var publicClient = try api()
            publicClient.password = ""
            let res = try await publicClient.accountRegister(
                username: username.trimmingCharacters(in: .whitespacesAndNewlines),
                password: password,
                inviteCode: inviteCode.trimmingCharacters(in: .whitespacesAndNewlines),
                displayName: displayName.trimmingCharacters(in: .whitespacesAndNewlines),
                device: UIDevice.current.name
            )
            guard id == connectionID else { return false }
            try AdvisorPassword.save(res.token, server: server)
            self.password = res.token
            savedAccount = res.account.username
            await refreshAccountMe()
            await refreshInvites()
            notice = String(localized: "账号已创建，欢迎 \(res.account.displayName)。")
            return true
        } catch {
            guard id == connectionID else { return false }
            handleSettingsError(error, prefix: String(localized: "创建账号失败"))
            return false
        }
    }

    func exportVaultArchiveFile() async -> URL? {
        guard connected, online, !isExportingVault else { return nil }
        let id = connectionID
        isExportingVault = true
        defer { if id == connectionID { isExportingVault = false } }
        do {
            let zipData = try await api().downloadVaultArchive()
            guard id == connectionID else { return nil }
            let day = Self.dayFormatter.string(from: Date())
            let fileURL = FileManager.default.temporaryDirectory
                .appending(path: "decision-vault-\(day).zip")
            try zipData.write(to: fileURL, options: .atomic)
            return fileURL
        } catch {
            guard id == connectionID else { return nil }
            handleSettingsError(error, prefix: String(localized: "导出记忆库归档失败"))
            return nil
        }
    }

    // MARK: API 用量

    func fetchAPIUsage(range: String) async throws -> APIUsageDTO {
        try await api().fetchAPIUsage(range: range, timeZone: TimeZone.current.identifier)
    }

    // MARK: 大模型与语义索引配置

    @discardableResult
    func saveConfig(
        providers: [ProviderPresetDTO],
        activeProviderId: String,
        embedding: EmbeddingConfigDTO,
        publicBaseUrl: String,
        silentSuccess: Bool = false
    ) async -> Bool {
        guard connected, online else {
            error = String(localized: "当前离线，这个操作需要联网。")
            return false
        }
        let id = connectionID
        isSavingConfig = true
        defer { if id == connectionID { isSavingConfig = false } }

        // api_key 为空字符串时后端会保留已保存的密钥，不会覆盖。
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
                    "temperature": $0.temperature ?? 0.7,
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
            let updated = try await api().saveConfig(payload)
            guard id == connectionID else { return false }
            self.config = updated
            if !silentSuccess {
                notice = String(localized: "设置已保存。")
            }
            return true
        } catch {
            guard id == connectionID else { return false }
            handleSettingsError(error, prefix: String(localized: "保存设置失败"))
            return false
        }
    }

    func testProvider(_ providerId: String) async {
        guard connected, online else {
            error = String(localized: "当前离线，这个操作需要联网。")
            return
        }
        let id = connectionID
        testingProviderId = providerId
        defer { if id == connectionID { testingProviderId = nil } }
        do {
            let res = try await api().testProvider(providerId: providerId)
            guard id == connectionID else { return }
            notice = String(localized: "\(res.provider) 连通成功：\(res.reply)")
        } catch {
            guard id == connectionID else { return }
            handleSettingsError(error, prefix: String(localized: "连通失败"))
        }
    }

    func rebuildVectorIndex() async {
        guard connected, online, !isRebuildingIndex else { return }
        let id = connectionID
        isRebuildingIndex = true
        defer { if id == connectionID { isRebuildingIndex = false } }
        do {
            let res = try await api().rebuildIndex()
            guard id == connectionID else { return }
            notice = String(localized: "索引完成：\(res.embeddedDocs)/\(res.totalDocs) 篇已向量化，\(res.graphEdges) 条图谱边。")
            await refreshHealthAndConfig(silent: true)
        } catch {
            guard id == connectionID else { return }
            handleSettingsError(error, prefix: String(localized: "重建索引失败"))
        }
    }

    // MARK: ChatGPT OAuth

    func startChatGPTAuth(forceRegister: Bool = false) async -> URL? {
        guard connected, online, !isStartingChatGPTAuth else { return nil }
        let id = connectionID
        isStartingChatGPTAuth = true
        defer { if id == connectionID { isStartingChatGPTAuth = false } }
        do {
            let res = try await api().startChatGPTOAuth(forceRegister: forceRegister)
            guard id == connectionID else { return nil }
            chatgptAuthURL = res.authUrl
            return URL(string: res.authUrl)
        } catch {
            guard id == connectionID else { return nil }
            handleSettingsError(error, prefix: String(localized: "生成授权链接失败"))
            return nil
        }
    }

    func completeChatGPTManualCallback(_ callbackURL: String) async -> Bool {
        let trimmed = callbackURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            error = String(localized: "请先粘贴浏览器地址栏里的完整回调链接。")
            return false
        }
        guard connected, online, !isCompletingChatGPTCallback else { return false }
        let id = connectionID
        isCompletingChatGPTCallback = true
        defer { if id == connectionID { isCompletingChatGPTCallback = false } }
        do {
            let res = try await api().completeChatGPTOAuthCallback(callbackUrl: trimmed)
            guard id == connectionID else { return false }
            self.config = res.config
            let email = res.oauth.accountEmail.isEmpty ? String(localized: "ChatGPT 账号") : res.oauth.accountEmail
            let count = res.oauth.availableModels.count
            notice = count > 0
                ? String(localized: "\(email) 授权成功，已同步 \(count) 个可用模型。")
                : String(localized: "\(email) 授权成功，可直接调用 GPT 模型。")
            return true
        } catch {
            guard id == connectionID else { return false }
            handleSettingsError(error, prefix: String(localized: "回调授权失败"))
            return false
        }
    }

    func refreshChatGPTModels() async {
        guard connected, online, !isRefreshingChatGPTModels else { return }
        let id = connectionID
        isRefreshingChatGPTModels = true
        defer { if id == connectionID { isRefreshingChatGPTModels = false } }
        do {
            let res = try await api().refreshChatGPTModels()
            guard id == connectionID else { return }
            self.config = res.config
            notice = String(localized: "已刷新 ChatGPT 可用模型，共 \(res.models.count) 个。")
        } catch {
            guard id == connectionID else { return }
            handleSettingsError(error, prefix: String(localized: "刷新模型失败"))
        }
    }

    func logoutChatGPT(resetClient: Bool = false) async -> Bool {
        guard connected, online else {
            error = String(localized: "当前离线，这个操作需要联网。")
            return false
        }
        let id = connectionID
        do {
            let res = try await api().logoutChatGPTOAuth(resetClient: resetClient)
            guard id == connectionID else { return false }
            self.config = res.config
            self.chatgptAuthURL = ""
            notice = resetClient ? String(localized: "已退出 ChatGPT 并重置客户端注册。") : String(localized: "已退出 ChatGPT 授权登录。")
            return true
        } catch {
            guard id == connectionID else { return false }
            handleSettingsError(error, prefix: String(localized: "退出失败"))
            return false
        }
    }

    // MARK: 个人画像、引导访谈与跨 Agent 记忆导入

    func submitQuickProfile(
        _ payload: QuickProfilePayload,
        commit: Bool,
        onProposals: (([Proposal]) -> Void)? = nil
    ) async -> Bool {
        guard connected, online, !isSubmittingQuickProfile else { return false }
        let id = connectionID
        isSubmittingQuickProfile = true
        defer { if id == connectionID { isSubmittingQuickProfile = false } }

        var req = payload
        req.commit = commit
        do {
            let res = try await api().submitQuickProfile(req)
            guard id == connectionID else { return false }
            self.onboardingStatus = res.status
            if commit {
                notice = String(localized: "已建立 \(res.written.count) 份核心自我档案并生成 Git 快照。")
                await refreshHealthAndConfig(silent: true)
            } else if let onProposals {
                onProposals(res.proposals)
            } else {
                self.proposals = res.proposals
            }
            return true
        } catch {
            guard id == connectionID else { return false }
            handleSettingsError(error, prefix: String(localized: "建档失败"))
            return false
        }
    }

    func startGuidedInterview(focusSlot: String? = nil) async -> Bool {
        guard connected, online, !isStartingInterview else { return false }
        let id = connectionID
        isStartingInterview = true
        defer { if id == connectionID { isStartingInterview = false } }

        do {
            let client = try api()
            let res = try await client.startOnboardingInterview(
                focusSlot: focusSlot,
                providerId: config?.activeProviderId.isEmpty == false ? config?.activeProviderId : nil,
                allowSensitive: allowSensitive
            )
            guard id == connectionID else { return false }
            self.onboardingStatus = res.status
            self.mode = .interview

            let opening = StoredMessage(
                id: "interview-\(UUID().uuidString)",
                role: "assistant",
                content: res.openingMessage,
                state: .sent
            )
            let session = StoredConversation(
                id: res.sessionId,
                title: res.title,
                mode: "interview",
                updatedAt: Self.now(),
                messages: [opening],
                loaded: false
            )
            conversations.removeAll { $0.id == res.sessionId }
            conversations.insert(session, at: 0)
            activeID = res.sessionId
            proposals = []
            persist()

            // 拉取服务端完整消息（含模型标签），再切换到对话页
            try? await loadMessages(res.sessionId, client: client)
            selectedTab = .chat
            notice = res.usedFallback
                ? String(localized: "已开启冷启动访谈（配置大模型后即可继续对话）。")
                : String(localized: "已开启冷启动访谈，直接回复顾问的问题即可。")
            return true
        } catch {
            guard id == connectionID else { return false }
            handleSettingsError(error, prefix: String(localized: "开启访谈失败"))
            return false
        }
    }

    func previewAgentImport(
        rawText: String,
        files: [(name: String, data: Data)],
        sourceHint: String = "auto"
    ) async throws -> ImportPreviewResponseDTO {
        isPreviewingImport = true
        defer { isPreviewingImport = false }
        let encodedFiles: [[String: String]] = files.map { item in
            [
                "filename": item.name,
                "content_base64": item.data.base64EncodedString(),
            ]
        }
        return try await api().previewAgentImport(rawText: rawText, files: encodedFiles, sourceHint: sourceHint)
    }

    func extractAgentImport(
        items: [ImportChunkDTO],
        sourceLabel: String,
        onProposals: (([Proposal]) -> Void)? = nil
    ) async -> Bool {
        guard !items.isEmpty, connected, online, !isExtractingImport else { return false }
        let id = connectionID
        isExtractingImport = true
        defer { if id == connectionID { isExtractingImport = false } }
        do {
            let res = try await api().extractAgentImport(
                items: items,
                sourceLabel: sourceLabel,
                providerId: config?.activeProviderId.isEmpty == false ? config?.activeProviderId : nil,
                allowSensitive: allowSensitive
            )
            guard id == connectionID else { return false }
            if res.proposals.isEmpty {
                notice = String(localized: "未从所选内容中提炼出需要新增或更新的个人记忆。")
                return false
            }
            if let onProposals {
                onProposals(res.proposals)
            } else {
                self.proposals = res.proposals
            }
            return true
        } catch {
            guard id == connectionID else { return false }
            handleSettingsError(error, prefix: String(localized: "记忆提炼失败"))
            return false
        }
    }
}
