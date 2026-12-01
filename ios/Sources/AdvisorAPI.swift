import Foundation
import Security

struct AdvisorAPI: Sendable {
    private static let session = URLSession(configuration: .ephemeral)
    var baseURL: URL
    var password: String

    struct APIError: LocalizedError {
        let errorDescription: String?
        var status: Int? = nil
    }

    /// `/api/chat/stream` 推送的一个事件。
    struct StreamEvent: Decodable, Sendable {
        let type: String
        let delta: String?
        let detail: String?
        let sessionId: String?
        let model: String?
        let providerName: String?
        let references: [MessageReference]?
    }
    private struct Failure: Decodable { let detail: String }

    struct Items<T: Decodable>: Decodable { let items: [T] }
    struct Verification: Decodable { let deploymentMode: String }
    struct AuthStatus: Decodable { let authRequired: Bool }
    struct SaveResult: Decodable { let ok: Bool; let written: [String]? }
    struct ChatReply: Decodable { let reply: String }
    struct ProposalList: Decodable { let proposals: [Proposal] }

    /// /api/proposals/extract 的返回：提案 + 核心自我变化分类汇总 + 会话增量检查点。
    struct ExtractResult: Decodable {
        let proposals: [Proposal]
        let jev: JevSummary?
        let checkpoint: Checkpoint?

        struct JevSummary: Decodable {
            let checked: Int
            let folded: Int
            let conflict: Int
            let error: String?
        }

        struct Checkpoint: Decodable {
            let mode: String
            let newMessages: Int
            let remainingMessages: Int
            let upToDate: Bool
        }
    }

    struct Session: Decodable, Identifiable {
        let id: String
        let title: String
        let mode: String?
        let updatedAt: String?
        let messages: [Message]?
    }

    struct Message: Codable, Identifiable {
        var id: Int? = nil
        let role: String
        let content: String
        var reasoning: String? = nil
        var model: String? = nil
        var providerName: String? = nil
        var references: [MessageReference]? = nil

        enum CodingKeys: String, CodingKey {
            case id, role, content, reasoning, model, providerName, references
        }
    }

    struct Memory: Decodable, Identifiable {
        let path: String
        let title: String
        let categoryLabel: String
        let snippet: String
        var id: String { path }
    }

    struct MemoryFile: Decodable {
        let path: String
        let title: String
        let body: String
        let raw: String
    }

    struct Proposal: Decodable, Identifiable, Sendable {
        let id: String
        let action: String
        let path: String
        let title: String
        let summary: String
        let privacy: String
        let content: String
        let evidence: String
        let diff: String
        let level: Int
        let dedup: Dedup?
        /// 核心自我（Level 3）提案的变化分类；其他提案为 nil。
        let jev: Jev?
        let sourceMessageIds: [Int]?

        /// 写入前去重检查结论：store / skip / update / merge。
        /// 解码器使用 convertFromSnakeCase，属性名直接对应 camelCase，不能再写 snake_case 的 CodingKeys。
        struct Dedup: Decodable, Sendable {
            let action: String
            let reason: String
            let originalPath: String
            let targetPath: String
            let backfill: Bool
            let blindUpdate: Bool?
        }

        /// JEV gate：conflict / boundary_change / new_rule 才触发画像重写；
        /// reinforcement / none 默认折叠、不勾选。
        struct Jev: Decodable, Sendable {
            let changeType: String
            let triggersRewrite: Bool
            let folded: Bool
            let reason: String
            let conflictQuote: String
            let quoteVerified: Bool?
            let newStatement: String
        }

        var isFolded: Bool { jev?.folded == true }

        /// 去重判定为与已有记忆重复、或核心自我只是重复确认的提案默认不勾选。
        var selectedByDefault: Bool { dedup?.action != "skip" && !isFolded }

        var writeParameters: [String: String] {
            ["action": action, "path": path, "title": title, "privacy": privacy, "content": content]
        }
    }

    static func validateURL(_ value: String) throws -> URL {
        let text = value.trimmingCharacters(in: .whitespacesAndNewlines)
        var allowed: Set<String> = ["https"]
        #if DEBUG
        // 仅调试版：允许连本机测试后端。
        if let host = URLComponents(string: text)?.host, ["127.0.0.1", "localhost"].contains(host) {
            allowed.insert("http")
        }
        #endif
        guard let parts = URLComponents(string: text),
              allowed.contains(parts.scheme?.lowercased() ?? ""), parts.host?.isEmpty == false,
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              let url = parts.url else {
            throw APIError(errorDescription: String(localized: "同步服务地址无效。"))
        }
        return url
    }

    func request<T: Decodable>(
        _ path: String,
        method: String = "GET",
        query: [URLQueryItem] = [],
        body: [String: Any]? = nil,
        timeout: TimeInterval = 120
    ) async throws -> T {
        var components = URLComponents(url: baseURL.appending(path: path), resolvingAgainstBaseURL: false)
        components?.queryItems = query.isEmpty ? nil : query
        // URLComponents 不转义 "+"，服务端会把它当空格。
        let encodedQuery = components?.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        components?.percentEncodedQuery = encodedQuery
        guard let url = components?.url else {
            throw APIError(errorDescription: String(localized: "同步服务地址无效。"))
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        request.httpMethod = method
        request.setValue(password, forHTTPHeaderField: "X-Access-Token")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let (data, response) = try await Self.session.data(for: request, delegate: NoRedirects.shared)
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            let detail = try? JSONDecoder().decode(Failure.self, from: data).detail
            let status = (response as? HTTPURLResponse)?.statusCode
            throw APIError(errorDescription: detail ?? String(localized: "请求失败（\(status ?? 0)）。"), status: status)
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: data)
    }

    func downloadData(_ path: String, timeout: TimeInterval = 180) async throws -> Data {
        let url = baseURL.appending(path: path)
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        request.httpMethod = "GET"
        request.setValue(password, forHTTPHeaderField: "X-Access-Token")
        let (data, response) = try await Self.session.data(for: request, delegate: NoRedirects.shared)
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            let detail = try? JSONDecoder().decode(Failure.self, from: data).detail
            let status = (response as? HTTPURLResponse)?.statusCode
            throw APIError(errorDescription: detail ?? String(localized: "下载失败（\(status ?? 0)）。"), status: status)
        }
        return data
    }

    /// 读取 SSE 流。按字节拆行，因为 `AsyncBytes.lines` 会吞掉分隔事件的空行。
    func stream(
        _ path: String, body: [String: Any], onEvent: @MainActor @Sendable (StreamEvent) -> Void
    ) async throws {
        let bodyData = try JSONSerialization.data(withJSONObject: body)
        try await stream(path, bodyData: bodyData, onEvent: onEvent)
    }

    func stream(
        _ path: String, bodyData: Data, onEvent: @MainActor @Sendable (StreamEvent) -> Void
    ) async throws {
        var request = URLRequest(url: baseURL.appending(path: path), timeoutInterval: 180)
        request.httpMethod = "POST"
        request.setValue(password, forHTTPHeaderField: "X-Access-Token")
        request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = bodyData
        let (bytes, response) = try await Self.session.bytes(for: request, delegate: NoRedirects.shared)
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            var data = Data()
            for try await byte in bytes { data.append(byte) }
            let status = (response as? HTTPURLResponse)?.statusCode
            let detail = try? JSONDecoder().decode(Failure.self, from: data).detail
            throw APIError(errorDescription: detail ?? String(localized: "请求失败（\(status ?? 0)）。"), status: status)
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        var buffer: [UInt8] = []
        var dataLines: [String] = []
        func dispatch() async throws -> Bool {
            defer { dataLines.removeAll() }
            guard !dataLines.isEmpty,
                  let event = try? decoder.decode(StreamEvent.self, from: Data(dataLines.joined(separator: "\n").utf8))
            else { return false }
            if event.type == "error" {
                throw APIError(errorDescription: event.detail ?? String(localized: "模型没有回应。"), status: 400)
            }
            if event.type == "done" { return true }
            await onEvent(event)
            return false
        }
        for try await byte in bytes {
            try Task.checkCancellation()
            guard byte == 0x0A else { buffer.append(byte); continue }
            if buffer.last == 0x0D { buffer.removeLast() }
            let line = String(decoding: buffer, as: UTF8.self)
            buffer.removeAll(keepingCapacity: true)
            if line.isEmpty {
                if try await dispatch() { return }
            } else if line.hasPrefix("data:") {
                dataLines.append(String(line.dropFirst(5)).trimmingCharacters(in: .whitespaces))
            }
        }
        try Task.checkCancellation()
        if try await dispatch() { return }
        throw APIError(errorDescription: String(localized: "回复连接中断，请重试。"))
    }
}

// MARK: - 设置相关接口

extension AdvisorAPI {
    func fetchHealth() async throws -> HealthResponseDTO {
        try await request("api/health")
    }

    func fetchConfig() async throws -> PublicConfigDTO {
        try await request("api/config")
    }

    func saveConfig(_ payload: [String: Any]) async throws -> PublicConfigDTO {
        try await request("api/config", method: "PUT", body: payload)
    }

    func testProvider(providerId: String) async throws -> TestProviderResponseDTO {
        try await request("api/config/test", method: "POST", body: ["provider_id": providerId], timeout: 45)
    }

    // MARK: ChatGPT OAuth

    func fetchChatGPTOAuthStatus(state: String? = nil) async throws -> ChatGPTOAuthStatusDTO {
        let query: [URLQueryItem] = if let state, !state.isEmpty {
            [URLQueryItem(name: "state", value: state)]
        } else {
            []
        }
        return try await request("api/chatgpt-oauth/status", query: query)
    }

    func startChatGPTOAuth(forceRegister: Bool = false) async throws -> ChatGPTOAuthStartResponse {
        try await request("api/chatgpt-oauth/start", method: "POST", body: ["force_register": forceRegister])
    }

    func completeChatGPTOAuthCallback(callbackUrl: String) async throws -> ChatGPTOAuthCompleteResponse {
        try await request("api/chatgpt-oauth/complete-callback", method: "POST", body: ["callback_url": callbackUrl])
    }

    func refreshChatGPTModels() async throws -> ChatGPTOAuthRefreshModelsResponse {
        try await request("api/chatgpt-oauth/models/refresh", method: "POST")
    }

    func logoutChatGPTOAuth(resetClient: Bool = false) async throws -> ChatGPTOAuthLogoutResponse {
        try await request("api/chatgpt-oauth/logout", method: "POST", body: ["reset_client": resetClient])
    }

    // MARK: API Usage

    func fetchAPIUsage(range: String, timeZone: String) async throws -> APIUsageDTO {
        try await request("api/stats", query: [
            URLQueryItem(name: "range", value: range),
            URLQueryItem(name: "tz", value: timeZone),
        ])
    }

    // MARK: Semantic Index & Git Snapshots

    func rebuildIndex() async throws -> RebuildIndexResponseDTO {
        try await request("api/index/rebuild", method: "POST", timeout: 180)
    }

    func fetchGitHistory(limit: Int = 25) async throws -> GitHistoryResponseDTO {
        try await request("api/git/history", query: [URLQueryItem(name: "limit", value: String(limit))])
    }

    // MARK: Onboarding & Cross-Agent Memory Import

    func fetchOnboardingStatus() async throws -> OnboardingStatusDTO {
        try await request("api/onboarding/status")
    }

    func submitQuickProfile(_ payload: QuickProfilePayload) async throws -> QuickProfileResponseDTO {
        try await request("api/onboarding/quick-profile", method: "POST", body: payload.requestBody)
    }

    func startOnboardingInterview(
        focusSlot: String?,
        providerId: String?,
        allowSensitive: Bool
    ) async throws -> InterviewStartResponseDTO {
        var body: [String: Any] = ["allow_sensitive": allowSensitive]
        if let focusSlot, !focusSlot.isEmpty { body["focus_slot"] = focusSlot }
        if let providerId, !providerId.isEmpty { body["provider_id"] = providerId }
        return try await request("api/onboarding/interview/start", method: "POST", body: body, timeout: 60)
    }

    func fetchImportPrompts() async throws -> ImportPromptsResponseDTO {
        try await request("api/import/prompts")
    }

    func previewAgentImport(
        rawText: String,
        files: [[String: String]],
        sourceHint: String = "auto"
    ) async throws -> ImportPreviewResponseDTO {
        let body: [String: Any] = [
            "raw_text": rawText,
            "files": files,
            "source_hint": sourceHint,
        ]
        return try await request("api/import/preview", method: "POST", body: body, timeout: 90)
    }

    func extractAgentImport(
        items: [ImportChunkDTO],
        sourceLabel: String,
        providerId: String?,
        allowSensitive: Bool
    ) async throws -> ImportExtractResponseDTO {
        var body: [String: Any] = [
            "source_label": sourceLabel,
            "allow_sensitive": allowSensitive,
            "items": items.map {
                [
                    "id": $0.id,
                    "source_type": $0.sourceType,
                    "source_label": $0.sourceLabel,
                    "title": $0.title,
                    "date": $0.date,
                    "content": $0.content,
                ]
            },
        ]
        if let providerId, !providerId.isEmpty { body["provider_id"] = providerId }
        return try await request("api/import/extract", method: "POST", body: body, timeout: 180)
    }

    // MARK: Account & Vault Export

    func fetchAccountMe() async throws -> AccountMeResponseDTO {
        try await request("api/account/me")
    }

    func accountLogin(username: String, password: String, device: String) async throws -> AccountSessionResponseDTO {
        try await request(
            "api/account/login",
            method: "POST",
            body: ["username": username, "password": password, "device": device],
            timeout: 30
        )
    }

    func accountRegister(
        username: String,
        password: String,
        inviteCode: String,
        displayName: String,
        device: String
    ) async throws -> AccountSessionResponseDTO {
        try await request(
            "api/account/register",
            method: "POST",
            body: [
                "username": username,
                "password": password,
                "invite_code": inviteCode,
                "display_name": displayName,
                "device": device,
            ],
            timeout: 30
        )
    }

    func accountLogout() async {
        let _: SimpleAckDTO? = try? await request("api/account/logout", method: "POST", timeout: 10)
    }

    func changeAccountPassword(old: String, new: String) async throws {
        let _: SimpleAckDTO = try await request(
            "api/account/password",
            method: "POST",
            body: ["old_password": old, "new_password": new],
            timeout: 30
        )
    }

    func downloadVaultArchive() async throws -> Data {
        try await downloadData("api/vault/export")
    }
}

private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    static let shared = NoRedirects()

    func urlSession(
        _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

@MainActor
enum AdvisorPassword {
    private static func account(_ server: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "com.sakura.DecisionAdvisorMobile",
            kSecAttrAccount as String: server,
        ]
    }

    static func load(server: String) -> String {
        var query = account(server)
        query[kSecReturnData as String] = true
        var data: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &data) == errSecSuccess,
              let bytes = data as? Data else { return "" }
        return String(decoding: bytes, as: UTF8.self)
    }

    static func save(_ value: String, server: String) throws {
        let account = account(server)
        let bytes = Data(value.utf8)
        let status = SecItemUpdate(account as CFDictionary, [kSecValueData: bytes] as CFDictionary)
        if status == errSecItemNotFound {
            var entry = account
            entry[kSecValueData as String] = bytes
            entry[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
            guard SecItemAdd(entry as CFDictionary, nil) == errSecSuccess else {
                throw AdvisorAPI.APIError(errorDescription: String(localized: "登录凭据无法写入钥匙串。"))
            }
        } else if status != errSecSuccess {
            throw AdvisorAPI.APIError(errorDescription: String(localized: "登录凭据无法更新。"))
        }
    }

    static func remove(server: String) {
        SecItemDelete(account(server) as CFDictionary)
    }
}
